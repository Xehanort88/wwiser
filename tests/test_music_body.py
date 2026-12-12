"""Manual listening policy keeps automatic discovery conservative."""
import copy
import unittest
from test_music_auto import manifest, node, leaf
from test_music_overlap import rule, seg
from wwiser.generator.txtp import wmusic_auto as auto, wmusic_overlap as w


class BodyTests(unittest.TestCase):
    def test_intro_body_suffix(self):
        body = node(type='SC', children=[leaf(2), leaf(3)], loop=0)
        m = manifest(leaf(1), node(type='SC', children=[body, leaf(4)]), leaf(5))
        saved = copy.deepcopy(m)
        # Without a body option the unreachable entries after the infinite
        # loop are dropped (a playlist never leaves an infinite loop).
        self.assertEqual(auto.discover(m), (9, [1,2,3], 1, False))
        self.assertEqual(auto.discover(m, body='loop'), (9, [1,2,3], 1, True))
        self.assertEqual(auto.discover(m, body=2), (9, [1,2,3,2,3,4,5], None, True))
        self.assertEqual(m, saved)

    def test_guards(self):
        for m in (manifest(leaf(1)), manifest(leaf(1,0), leaf(2,0)),
                  manifest(node(type='SC', loop=2, children=[leaf(1,0)])),
                  manifest(leaf(1,0), node(type='RC', children=[leaf(2)]))):
            for policy in ('loop', 2):
                with self.assertRaises(ValueError):
                    auto.discover(m, body=policy)
        for policy in (0, -1, True, 128, 'auto'):
            with self.assertRaises(ValueError):
                auto.discover(manifest(leaf(1), leaf(2,0)), body=policy)

    def test_explicit_boundaries_still_guarded(self):
        m = manifest(leaf(1), leaf(2,0), leaf(3))
        _, ids, _, _ = auto.discover(m, body=2)
        for boundary in (rule((0,), (1,)), rule((3,), (0,))):
            with self.assertRaisesRegex(ValueError, 'explicit'):
                w.schedule([seg(i) for i in ids], [rule(), boundary])
