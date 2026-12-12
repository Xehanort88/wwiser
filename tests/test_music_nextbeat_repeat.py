"""Finite switch after a deliberately chosen internal repeat edge."""
from contextlib import redirect_stderr
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_music_scope import bank_bytes, item, playlist, row, segment, switch, track
from test_music_nextbeat import arguments, direct, METER
from wwiser.generator.txtp import wmusic_nextbeat as nb


def self_edge(**options):
    args = dict(src=(300,), dst=(300,), fade=(250, 7, 250), fade_in=(100, 4, 0))
    return row(**dict(args, **options))


def bank(version=134, rules=None, loop=0, duration=150, exit_ms=450., entry=150.):
    if rules is None:
        rules = (row(fade=(0, 4, 0)), self_edge())
    root = item(601, children=(item(602, 300, loop=loop),))
    return bank_bytes(
        track(400, 300, 55, version, duration=700.),
        segment(300, 200, (400,), duration=700., entry=entry, exit_ms=exit_ms, version=version),
        playlist(200, children=(300,), root=root, flag=255, rules=rules,
                 beats=5, unit=8, tempo=300., version=version),
        track(401, 301, 56, version, duration=50., lookahead=15),
        segment(tracks=(401,), duration=50., entry=0., exit_ms=50., version=version),
        playlist(version=version),
        switch(rules=(row(sync=3), direct(fade=(duration, 8, duration))),
               flag=1, probability=100, version=version), version=version)


class RepeatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'music.bnk'
        self.media = {(17, k): dict(path=str(k), rate=48000, channels=2, samples=n)
                      for k, n in ((55, 33600), (56, 2400))}

    def capture(self, index=1, **kwargs):
        self.path.write_bytes(bank(**kwargs))
        return nb.capture(self.path, 100, 1, 602, repeat_rule_index=index)

    def plan(self, capture, request=14400, delay=0, phase='restart', overlap='live',
             internal='end', model='end', clock='entry-bpm'):
        segments, fade, info = capture
        return nb.plan(segments, self.media, fade, info['source_meter']['meter'],
                       request, delay, clock, model, beat_phase=phase,
                       repeat_fade_model=internal, overlap_model=overlap)

    def test_separate_matrix_indices_and_matching_rows(self):
        for version in (134, 135):
            for i in (0, 1):
                rs = [row(fade=(0, 4, 0))]
                rs.insert(i, self_edge())
                data = self.capture(i, version=version, rules=rs)
                info = data[2]
                self.assertEqual(info['selected_rule'], 1)
                self.assertEqual(info['matching_repeat_rules'], [0, 1])
                self.assertEqual(info['repeat_rule_index'], i)
                self.assertEqual(info['repeat_rule']['source_fade'], [250, 250, 7])
                self.assertTrue(self.plan(data)[0][0][0][0].get('transition_fade'))
        # An explicitly chosen wildcard is distinct from the named row.
        spans, _ = self.plan(self.capture(0))
        self.assertNotIn('transition_fade', spans[0][0][0])

    def test_no_repeat_selection_by_inference(self):
        data = self.capture(None)
        with self.assertRaisesRegex(ValueError, 'explicit'):
            self.plan(data)
        for flag, value in (('--repeat-rule-index', '0'), ('--beat-phase', 'continuous'),
                            ('--overlap-model', 'live'), ('--repeat-fade-offset-model', 'start')):
            args = arguments(self.path.parent) + [flag, value]
            err = io.StringIO()
            with patch('sys.argv', args), redirect_stderr(err), self.assertRaises(SystemExit):
                nb.main()
            self.assertIn('together', err.getvalue())
        for i in (-1, True, 2):
            with self.assertRaises(ValueError):
                self.capture(i)
        with self.assertRaisesRegex(ValueError, 'infinite'):
            self.capture(loop=1)

    def test_reject_invalid_repeat_edges(self):
        for opts in (dict(sync=3), dict(bridge=301), dict(dst=(301,)), dict(src=(0,)),
                     dict(kind=1, jump=601), dict(pre=0), dict(post=0), dict(src=(300, -1)),
                     dict(fade=(50, 9, 50)), dict(fade=(50, 4, 25)), dict(fade_in=(200, 4, 0))):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.plan(self.capture(0, rules=(self_edge(**opts),)))

    def test_ready_crossing_repeat_and_strict_boundary(self):
        data = self.capture()
        # 14,400 frames per repeat, 9,600 per beat. Readiness is measured
        # once from the first entry, even across multiple complete iterations.
        for delay, phase, expected in ((199, 'restart', 14400), (200, 'restart', 24000),
                                       (201, 'restart', 24000), (200, 'continuous', 19200),
                                       (14599, 'restart', 28800), (14600, 'restart', 38400)):
            _, r = self.plan(data, 14200, delay, phase)
            self.assertEqual(r['beat_frame'], expected)
            self.assertEqual(r['sync_frame'], expected + 7200)
            self.assertEqual(r['request_iteration'], 0)
            self.assertEqual(r['ready_iteration'], (14200 + delay)//14400)
            self.assertEqual((r['beat_iteration'], r['beat_in_iteration']), divmod(expected, 14400))
            self.assertGreater(r['beat_frame'], r['ready_frame'])
        self.assertEqual(self.plan(data, clock='entry-quarter')[1]['beat_frame'], 19200)

    def test_fractional_clocks_diverge_at_one_frame(self):
        # 44.1 kHz at 137 BPM. A loop with one rounded beat lasts
        # 19,314 frames. Continuous beat four lands one sample earlier.
        meter = dict(METER, fTempo=137.)
        def beat(ready, phase):
            return nb.next_beat(meter, 44100, ready, 0, 'entry-bpm',
                                restart_period=19314 if phase == 'restart' else None)
        self.assertEqual(beat(77254, 'continuous'), (4, 77255))
        self.assertEqual(beat(77254, 'restart'), (0, 77256))
        self.assertEqual(beat(77255, 'continuous'), (5, 96569))
        self.assertEqual(beat(77255, 'restart'), (0, 77256))

    def test_older_tail_active_pre_entry_and_finite_ending(self):
        data = self.capture()
        spans, report = self.plan(data)
        self.assertEqual([v['role'] for v in report['source_instances']], ['previous', 'active', 'pre-entry'])
        self.assertEqual([v['end'] for v in report['source_instances']], [33600, 38400, 38400])
        self.assertEqual([s[3] for s in spans[0]], [0, 14400, 28800, 31200])
        self.assertEqual(report['frames'], 38400)
        self.assertEqual(spans[0][0][0]['transition_fade'], (21600, 12000, 7))
        self.assertEqual(spans[0][2][0]['transition_fade_in'], (2400, 4800, 4))
        self.assertNotIn('switch_fade', spans[0][-1][0])
        self.assertNotIn('switch_fade', data[0][0])
        self.assertNotIn('transition_fade', data[0][0])
        # No incoming start at the exclusive cutoff. Exact switch at exit
        # supersedes that repeat fade unless the source keeps running.
        for mode in ('live', 'running'):
            _, r = self.plan(data, 14399, overlap=mode)
            self.assertEqual(len(r['source_instances']), 2)
            self.assertEqual((r['active_before_sync'], r['beat_iteration']), (0, 1))
            self.assertEqual(r['source_instances'][0]['repeat_out'], mode == 'running')

    def test_bad_models_media_and_budgets(self):
        data = self.capture()
        for options in (dict(phase=None), dict(internal='auto'), dict(overlap=None),
                        dict(request=-1), dict(delay=2**31-1), dict(request=14400*255)):
            with self.assertRaises(ValueError):
                self.plan(data, **options)
        with self.assertRaisesRegex(ValueError, 'layer budget'):
            self.plan(self.capture(0, entry=1., exit_ms=2.), request=2000)
        self.assertEqual(self.plan(self.capture(duration=650))[1]['frames'], 62400)
        with self.assertRaisesRegex(ValueError, 'covers'):
            self.plan(self.capture(duration=651))
        # Coincident entry and exit cues: refused, never a division by zero.
        for phase in ('continuous', 'restart'):
            with self.assertRaisesRegex(ValueError, 'no musical period'):
                self.plan(self.capture(entry=300., exit_ms=300.), phase=phase)
        for bad in (dict(rate=44100), dict(channels=1)):
            self.media[17, 56].update(bad)
            with self.assertRaises(ValueError):
                self.plan(data)
            self.media[17, 56].update(rate=48000, channels=2)

    def test_many_iterations_and_selection_stays_manual(self):
        data = self.capture()
        for n in (1, 2, 7, 35, 180):
            with self.subTest(n=n):
                windows, r = self.plan(data, n*14400 - 1)
                self.assertEqual((r['beat_number'], r['beat_frame']), (0, n*14400))
                self.assertEqual(r['active_before_sync'], n-1)
                self.assertEqual([s[3] for s in windows[0][:-1]], list(range(0, (n+1)*14400, 14400)))
                self.assertEqual(windows[0][-1][3], n*14400+7200)
        with self.assertRaisesRegex(ValueError, 'compiled timeline entry budget'):
            self.plan(data, 210*14400 - 1)
        # A conflicting specific row overrides only the pinned default row
        # (serialized first); in the other order resolution still fails.
        rules = [self.capture(i)[2]['repeat_rule'] for i in (0, 1)]
        default = [i for i, r in enumerate(rules) if nb.w.is_default_rule(r)]
        if default == [0]:
            self.assertEqual(nb.w.resolve_rule(rules, 300, 300), 1)
            rules.reverse()
        with self.assertRaisesRegex(ValueError, 'unique'):
            nb.w.resolve_rule(rules, 300, 300)

    def test_decoder_range_and_unlimited_input_guards(self):
        for p in (0, -1, True, 2**31):
            with self.assertRaises(ValueError):
                nb.next_beat(METER, 48000, 0, 0, 'entry-bpm', restart_period=p)
        with self.assertRaises(ValueError):
            nb.next_beat(METER, 48000, 2**31-2, 0, 'entry-bpm', restart_period=1000)
        # A long, independently ringing tail must also fit the decoder.
        data = self.capture(0)
        s = data[0][0]
        s['duration'] = s['clip']['duration'] = (nb.MAX_FRAME - 1) / 48
        self.media[17, 55]['samples'] = nb.MAX_FRAME - 1
        with self.assertRaisesRegex(ValueError, 'tail outside'):
            self.plan(data, 2*14400, overlap='tails')
