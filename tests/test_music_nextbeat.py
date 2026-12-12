"""Synthetic bank checks for the explicit entry-relative switch experiment."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_music_scope import bank_bytes, item, playlist, row, segment, switch, track
from wwiser.generator.txtp import wmusic_nextbeat as nb

METER = dict(fTempo=150., uTimeSigNumBeatsBar=5, uTimeSigBeatValue=8, fGridPeriod=1234., fGridOffset=7.5)


def direct(**kwargs):
    options = dict(src=(200,), dst=(201,), jump=701, kind=1, sync=3, fade=(50, 8, 50))
    options.update(kwargs)
    return row(**options)


def fixture(version=134, rules=None, probability=100, active=0, ending_entry=0., source_kind=0,
            target_loop=1, flag=255, tempo=150.):
    if rules is None:
        rules = (row(sync=3), direct())
    return bank_bytes(
        track(400, 300, 55, version, duration=1500.),
        segment(300, 200, (400,), duration=1500., entry=100., exit_ms=1400., version=version),
        playlist(200, children=(300,), root=item(601, kind=source_kind, children=(item(602, 300, loop=active),)),
                 flag=flag, beats=5, unit=8, tempo=tempo, grid=1234., offset=7.5, version=version),
        track(401, 301, 56, version, duration=200., lookahead=30),
        segment(tracks=(401,), duration=200., entry=ending_entry, exit_ms=200., version=version),
        playlist(root=item(701, children=(item(702, 301, loop=target_loop),)), version=version),
        switch(rules=rules, flag=1, tempo=96., probability=probability, version=version), version=version)


def arguments(root):
    return ['nextbeat', str(root / 'music.bnk'), '--switch', '100', '--rule-index', '1',
            '--source-item', '602', '--request-frame', '19000', '--ready-delay-frames', '200',
            '--clock', 'entry-bpm', '--fade-offset-model', 'end',
            '--media-dir', str(root), '--cli', str(root / 'decoder')]


class BeatTests(unittest.TestCase):
    def test_strict_boundary_and_explicit_preparation(self):
        for request, delay, expected in [(0, 0, 19200), (19199, 0, 19200), (19200, 0, 38400),
                                         (19201, 0, 38400), (19000, 199, 19200), (19000, 200, 38400)]:
            self.assertEqual(nb.next_beat(METER, 48000, request, delay, 'entry-bpm')[1], expected)
        self.assertEqual(nb.next_beat(METER, 48000, 19000, 200, 'entry-quarter'), (3, 28800))

    def test_round_absolute_beats_without_period_drift(self):
        meter = dict(METER, fTempo=137.)
        # 60 * 44100 / 137 = 19313.8686... frames. Integer multiples of
        # the rounded period drift. Beat 4 rounds down, beat 1 rounds up.
        for n in (1, 4, 5, 100, 9999):
            frame = (2646000*n + 68) // 137
            after = (2646000*(n+1) + 68) // 137
            self.assertEqual(nb.next_beat(meter, 44100, frame-1, 0, 'entry-bpm'), (n, frame))
            self.assertEqual(nb.next_beat(meter, 44100, frame, 0, 'entry-bpm'), (n+1, after))

    def test_invalid_timing_does_not_fall_back_to_grid(self):
        for change in (dict(fTempo=0), dict(fTempo=float('nan')), dict(fTempo=1e12),
                       dict(uTimeSigBeatValue=0), dict(uTimeSigNumBeatsBar=0)):
            with self.assertRaises(ValueError):
                nb.next_beat(dict(METER, **change), 48000, 0, 0, 'entry-bpm')
        for req, delay, clock in ((-1, 0, 'entry-bpm'), (False, 0, 'entry-bpm'), (0, -1, 'entry-bpm'),
                                  (1, 0, 'grid'), (0x7ffffffe, 0, 'entry-bpm')):
            with self.assertRaises(ValueError):
                nb.next_beat(METER, 48000, req, delay, clock)


class RequestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'music.bnk'

    def capture(self, rule=1, source=602, **options):
        self.path.write_bytes(fixture(**options))
        return nb.capture(self.path, 100, rule, source)

    def test_rule_selected_by_explicit_index_in_either_order(self):
        start = row((0,), (-1,), fade=(0, 4, 0))
        for version in (134, 135):
            for idx, rows in ((1, (row(sync=3), direct(), start)), (0, (direct(), row(sync=3), start))):
                segments, fade, report = self.capture(idx, version=version, rules=rows)
                self.assertEqual(report['matching_rules'], [0, 1])
                self.assertEqual(report['selected_rule'], idx)
                self.assertEqual(report['switch_keys'], [7, 8])
                self.assertEqual(report['source_meter']['meter'], METER)
                self.assertEqual(report['destination_meter']['id'], 100)
                self.assertEqual(report['destination_lookahead_ms'], 30)
                self.assertEqual(report['destination_item'], 701)
                self.assertEqual([s['id'] for s in segments], [300, 301])
                self.assertEqual([s['clip']['media'] for s in segments], [55, 56])
                self.assertEqual(fade['iFadeOffset'], 50)

    def test_reject_unresolved_or_unsupported_switch_rows(self):
        for bad in (direct(sync=7), direct(bridge=302), direct(jump=301), direct(kind=2),
                    direct(dst=(-1,)), direct(dst=(200, 201)), direct(src=(999,)),
                    direct(fade=(0, 4, 0)), direct(fade=(50, 10, 50))):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                self.capture(rules=(row(), bad))
        for rule in (-1, 0, 2):
            with self.assertRaises(ValueError):
                self.capture(rule)

    def test_reject_non_neutral_boundaries_and_conditional_paths(self):
        for boundary in (row((0,), (200,)), row((201,), (0,), fade=(0, 4, 0))):
            with self.assertRaises(ValueError):
                self.capture(rules=(boundary, direct()))
        for options in (dict(source=300), dict(source=601), dict(probability=75), dict(source_kind=2),
                        dict(target_loop=0), dict(ending_entry=1.), dict(flag=2), dict(tempo=-1.)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.capture(**options)

    def test_guard_pre_entry_of_next_occurrence_and_fade_window(self):
        segments, fade, report = self.capture()
        media = {(17, k): dict(path=str(k), rate=48000, channels=2, samples=n)
                 for k, n in ((55, 72000), (56, 9600))}
        # The third beat coincides with the next possible pre-entry.
        with self.assertRaisesRegex(ValueError, 'pre-entry'):
            nb.plan(segments, media, fade, METER, 38400, 0, 'entry-bpm', 'end')
        for altered in (dict(iFadeOffset=-5), dict(transitionTime=1100, iFadeOffset=1100)):
            with self.assertRaises(ValueError):
                nb.plan(segments, media, dict(fade, **altered), METER, 0, 0, 'entry-bpm', 'end')
        with self.assertRaises(ValueError):
            nb.plan(segments, media, fade, METER, 67200, 0, 'entry-bpm', 'end')
        self.assertEqual(segments[0]['exit'], 1400.)

    def test_inspection_needs_no_output_and_cli_preserves_user_recipes(self):
        self.path.write_bytes(fixture())
        for filename in ('55.wem', '56.wem', 'decoder'):
            (self.root / filename).touch()
        def probe(cli, path):
            return dict(path=str(path), rate=48000, channels=2, samples=72000 if path.stem == '55' else 9600)
        args = arguments(self.root)
        stdout = io.StringIO()
        with patch.object(nb.w, 'probe', side_effect=probe), redirect_stderr(io.StringIO()), redirect_stdout(stdout):
            with patch('sys.argv', args):
                nb.main()
            info = json.loads(stdout.getvalue())
            self.assertEqual((info['entry_frame'], info['sync_frame'], info['frames']), (4800, 43200, 52800))
            self.assertFalse(list(self.root.glob('*.txtp')))
            for name in ('unsafe.txtp', 'existing-nextbeat-candidate.txtp'):
                out = self.root / name
                if name.startswith('existing'):
                    out.write_text('user edits')
                with patch('sys.argv', args + ['--output', str(out)]), self.assertRaises(SystemExit):
                    nb.main()
                if name.startswith('existing'):
                    self.assertEqual(out.read_text(), 'user edits')
                else:
                    self.assertFalse(out.exists())
