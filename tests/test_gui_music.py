"""GUI manual auditions: argument building and real tool runs."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wwiser import wgui_music as g
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_nextbeat as nb
from test_music_auto import manifest, leaf
from test_music_nextbeat import fixture

MEDIA = dict(media_dir='m', cli='vgm.exe', media_map='')


class OverlapArgsTests(unittest.TestCase):
    def test_segments_loop_and_shared_media(self):
        args = g.overlap_args(dict(MEDIA, manifest='a.txtp.overlap.json', playlist='9',
                                   mode='segments', segments='1, 2 3', loop=True, loop_from='2',
                                   output='out.txtp'))
        self.assertEqual(args, ['a.txtp.overlap.json', '--playlist', '9', '--segments', '1', '2', '3',
                                '--loop', '--loop-from', '2', '--media-dir', 'm', '--cli', 'vgm.exe',
                                '--output', 'out.txtp'])

    def test_playlist_body_ignores_segment_fields(self):
        args = g.overlap_args(dict(MEDIA, manifest='a.json', mode='body', body='3', loop=True,
                                   segments='junk', output='o.txtp', media_map='map.json'))
        self.assertEqual(args, ['a.json', '--playlist-body', '3', '--media-dir', 'm', '--cli',
                                'vgm.exe', '--media-map', 'map.json', '--output', 'o.txtp'])
        self.assertIn('loop', g.overlap_args(dict(MEDIA, manifest='a', mode='body', body='',
                                                  output='o.txtp')))

    def test_fade_and_bridge_choices_fix_the_suffix(self):
        args = g.overlap_args(dict(MEDIA, manifest='a', playlist='9', segments='1 2',
                                   fade_model='split', curve_model='interpolation',
                                   bridge_records='!music-overlap-bridges.json', output='dir/x.txtp'))
        self.assertIn('--fade-offset-model', args)
        self.assertEqual(args[args.index('--fade-curve-model')+1], 'interpolation')
        self.assertEqual(args[-1], str(Path('dir/x-fade-candidate.txtp')))
        args = g.overlap_args(dict(MEDIA, manifest='a', playlist='9', segments='1 2',
                                   bridge_order=True, output='x'))
        self.assertEqual(args[args.index('--bridge-rule-order')+1], 'last-serialized')
        self.assertEqual(args[-1], 'x-bridge-candidate.txtp')
        # The curve choice alone never enables fades.
        self.assertNotIn('--fade-curve-model', g.overlap_args(
            dict(MEDIA, manifest='a', playlist='9', segments='1', curve_model='legacy', output='o.txtp')))

    def test_form_errors(self):
        base = dict(MEDIA, manifest='a', playlist='9', segments='1', output='o.txtp')
        for change, message in ((dict(manifest=''), 'Manifest'), (dict(segments=''), 'Segments'),
                                (dict(segments='1 x'), 'whole numbers'), (dict(playlist='p'), 'Playlist'),
                                (dict(media_dir=''), 'music folder'), (dict(cli=''), 'vgmstream'),
                                (dict(output=''), 'Output'), (dict(loop=True, loop_from='0'), 'at least 1'),
                                (dict(fade_model='split', bridge_order=True), 'either'),
                                (dict(mode='body', body='-2'), 'at least 1')):
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, message):
                    g.overlap_args(dict(base, **change))

    def test_default_output_beside_manifest(self):
        self.assertEqual(g.default_output('d/T.txtp.overlap.json', '-fade-candidate.txtp'),
                         str(Path('d/T.audition-fade-candidate.txtp')))


class NextBeatArgsTests(unittest.TestCase):
    def values(self, **change):
        v = dict(MEDIA, bank='music.bnk', switch='100', rule_index='1', source_item='602',
                 request_frame='19000', ready_delay='200', clock='entry-bpm', fade_model='end',
                 output='')
        v.update(change)
        return v

    def test_inspect_and_output(self):
        args = g.nextbeat_args(self.values(), inspect=True)
        self.assertNotIn('--output', args)
        self.assertEqual(args[:3], ['music.bnk', '--switch', '100'])
        args = g.nextbeat_args(self.values(output='o.txtp'))
        self.assertEqual(args[-1], 'o-nextbeat-candidate.txtp')

    def test_repeat_options_all_or_none(self):
        full = dict(repeat_rule='1', beat_phase='restart', repeat_fade_model='end', overlap_model='live')
        args = g.nextbeat_args(self.values(**full), inspect=True)
        for flag, value in (('--repeat-rule-index', '1'), ('--beat-phase', 'restart'),
                            ('--repeat-fade-offset-model', 'end'), ('--overlap-model', 'live')):
            self.assertEqual(args[args.index(flag)+1], value)
        with self.assertRaisesRegex(ValueError, 'together'):
            g.nextbeat_args(self.values(**dict(full, overlap_model='')), inspect=True)
        with self.assertRaisesRegex(ValueError, 'Switch rule index'):
            g.nextbeat_args(self.values(rule_index=''), inspect=True)


class RunToolTests(unittest.TestCase):
    """Real tool entry points, as the GUI runs them."""

    def test_playlist_audition_end_to_end(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for name in ('1.wem', '2.wem', 'decoder'):
                (root/name).touch()
            m = manifest(leaf(1), leaf(2, 0))
            m['schema'] = 2
            path = root/'Track.txtp.overlap.json'
            path.write_text(json.dumps(m))
            self.assertEqual(g.describe_manifest(path), [(9, [1, 2])])
            values = dict(manifest=str(path), playlist='9', segments='1 2', loop=True, loop_from='2',
                          media_dir=str(root), cli=str(root/'decoder'),
                          output=g.default_output(path, '.txtp'))
            def probe(cli, p):
                return dict(path=str(p), rate=1000, channels=2, samples=120)
            with patch.object(w, 'probe', side_effect=probe):
                code, text = g.run_tool(w.main, g.overlap_args(values))
                self.assertEqual(code, 0, text)
                out = root/'Track.audition.txtp'
                self.assertIn('loop_start_segment', out.read_text())
                # Exclusive create: a second run refuses and keeps the file.
                out.write_text('user edits')
                code, text = g.run_tool(w.main, g.overlap_args(values))
                self.assertEqual(code, 2)
                self.assertIn('Unsupported or failed', text)
                self.assertEqual(out.read_text(), 'user edits')

    def test_nextbeat_inspect_end_to_end(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root/'music.bnk').write_bytes(fixture())
            for name in ('55.wem', '56.wem', 'decoder'):
                (root/name).touch()
            def probe(cli, p):
                return dict(path=str(p), rate=48000, channels=2,
                            samples=72000 if Path(p).stem == '55' else 9600)
            values = dict(bank=str(root/'music.bnk'), switch='100', rule_index='1', source_item='602',
                          request_frame='19000', ready_delay='200', clock='entry-bpm',
                          fade_model='end', media_dir=str(root), cli=str(root/'decoder'))
            with patch.object(nb.w, 'probe', side_effect=probe):
                code, text = g.run_tool(nb.main, g.nextbeat_args(values, inspect=True))
                self.assertEqual(code, 0, text)
                self.assertEqual(json.loads(text)['sync_frame'], 43200)
                code, text = g.run_tool(nb.main, g.nextbeat_args(dict(values, output=str(root/'n.txtp'))))
                self.assertEqual(code, 0, text)
                self.assertTrue((root/'n-nextbeat-candidate.txtp').is_file())

    def test_tool_errors_are_captured(self):
        code, text = g.run_tool(w.main, ['missing.json', '--segments', '1', '--media-dir', '.',
                                         '--cli', 'x', '--output', 'o.txtp'])
        self.assertEqual(code, 2)
        self.assertIn('Unsupported or failed', text)
        code, text = g.run_tool(w.main, ['--bogus'])
        self.assertEqual(code, 2)


class ManualFadeTests(unittest.TestCase):
    """The manual tool accepts the documented pair as automatic mode does."""

    def run_fades(self, fade, curve):
        from test_music_auto_fades import manifest as faded, JUMP
        from test_music_overlap import rule
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for name in ('1.wem', '2.wem', 'decoder'):
                (root/name).touch()
            m = faded([rule(selectors=dict(JUMP), source_fade=[20, 10, 4], dest_fade=[20, -15, 4])],
                      leaf(1), leaf(2, 0))
            m['schema'] = 2
            path = root/'Track.txtp.overlap.json'
            path.write_text(json.dumps(m))
            values = dict(manifest=str(path), playlist='9', segments='1 2', fade_model=fade,
                          curve_model=curve, media_dir=str(root), cli=str(root/'decoder'),
                          output=str(root/'Track.audition'))
            def probe(cli, p):
                return dict(path=str(p), rate=1000, channels=2, samples=120)
            with patch.object(w, 'probe', side_effect=probe):
                code, text = g.run_tool(w.main, g.overlap_args(values))
            out = root/'Track.audition-fade-candidate.txtp'
            return code, text, out.read_text() if out.exists() else None

    def test_documented_pair_clips_early_linear_fade_in(self):
        code, text, recipe = self.run_fades('split', 'interpolation')
        self.assertEqual(code, 0, text)
        self.assertIn('#m0^1.0~0.0=T@-1~90+20~-1', recipe)
        self.assertIn('#m0^0.25~1.0=T@-1~0+15~-1', recipe)

    def test_other_hypotheses_stay_strict(self):
        code, text, recipe = self.run_fades('split', 'legacy')
        self.assertEqual(code, 2)
        self.assertIn('fade window', text)
        self.assertIsNone(recipe)


class WindowTests(unittest.TestCase):
    def test_window_builds_and_collects(self):
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as exc:  # no display
            self.skipTest('no display: %s' % exc)
        root.withdraw()
        try:
            from tkinter import ttk
            ui = g.MusicAuditions(root, ttk.Style(root), lambda: dict(MEDIA))
            self.assertEqual(ui._get('media_dir'), 'm')
            ui.fields['manifest'].set('d/T.txtp.overlap.json')
            ui.fields['playlist'].set('9')
            ui.fields['segments'].set('1 2')
            ui.fields['fade_model'].set('split')
            args = ui._overlap_values()
            self.assertEqual(args[-1], str(Path('d/T.audition-fade-candidate.txtp')))
            ui.fields['bank'].set('b.bnk')
            for key, value in (('switch', '100'), ('rule_index', '0'), ('source_item', '5'),
                               ('request_frame', '0')):
                ui.fields[key].set(value)
            self.assertNotIn('--output', ui._nextbeat_values(True))
            ui._show_command('nextbeat', lambda: ui._nextbeat_values(True))
            self.assertIn('wmusic_nextbeat', ui.text.get('1.0', 'end'))
            ui._show_command('overlap', lambda: g.overlap_args({}))
            self.assertIn('Check the form', ui.text.get('1.0', 'end'))
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
