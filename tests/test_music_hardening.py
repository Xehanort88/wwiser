import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as a
from test_music_overlap import rule, seg
from test_music_auto import node, leaf, manifest


class HardeningTests(unittest.TestCase):
    def test_switch_ancestor(self):
        m = manifest(leaf(1), leaf(2))
        m['tree'] = node(switch=True, children=[m['tree']])
        with self.assertRaises(ValueError): w.select(m, 9, [1, 2])

    def test_nested_playlist_scope(self):
        m = manifest(leaf(1), leaf(2))
        m['tree'] = node(playlist=8, children=[m['tree']])
        with self.assertRaises(ValueError): w.select(m, 9, [1, 2])

    def test_nested_segment(self):
        l = leaf(1); l['children'][0]['children'].append(leaf(2))
        with self.assertRaises(ValueError): w.select(manifest(l), 9, [1])

    def test_unresolved_child(self):
        l = leaf(1); l['children'][0]['children'].append(node())
        with self.assertRaises(ValueError): w.select(manifest(l), 9, [1])

    def test_incomplete_manifest(self):
        m = manifest(leaf(1), leaf(2)); m.update(schema=2, issues=['unresolved child'])
        for fn in (lambda: w.select(m, 9, [1]), lambda: a.discover(m)):
            with self.assertRaisesRegex(ValueError, 'incomplete render context'): fn()

    def test_explicit_boundaries(self):
        for r in (rule((0,), (1,)), rule((-1,), (0,))):
            with self.assertRaisesRegex(ValueError, 'explicit .* transition'):
                w.schedule([seg(1), seg(2)], [rule(), r])
        self.assertTrue(w.schedule([seg(1)], [rule(), rule((-1,), (0,))], True))
        self.assertTrue(w.schedule([seg(1)], [rule(), rule((0,), (2,))]))

    def test_probe_timeout(self):
        with patch.object(w.subprocess, 'run') as mock:
            mock.return_value.stdout = 'sample rate: 48000\nchannels: 2\nstream total samples: 100\n'
            self.assertEqual(w.probe('cli','media')['samples'], 100)
            self.assertEqual(mock.call_args.kwargs['timeout'],60)

    def test_empty_media_dir(self):
        with self.assertRaises(ValueError): a.AutoOverlap('', 'cli')

    def test_stale_recipe_report(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch()
            legacy=root/'Track.txtp'; old=root/'Track.overlap.txtp'; old.write_text('user edit')
            result=a.AutoOverlap(root, root/'decoder').generate(legacy, manifest(leaf(1)))
            self.assertEqual(result['status'], 'skipped')
            self.assertEqual(result['existing_recipes'], [old.name])
            self.assertEqual(old.read_text(), 'user edit')
