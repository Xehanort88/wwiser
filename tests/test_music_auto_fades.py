"""Automatic transition fades and inert playlist jump selectors."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wwiser.generator.txtp import wmusic_auto as a
from wwiser.generator.txtp import wmusic_overlap as w
from wwiser.generator.txtp import wmusic_fades as f
from wwiser.generator.txtp import wmusic_curves as curves
from test_music_overlap import rule, seg
from test_music_auto import node, leaf

JUMP = {'dst.eJumpToType': 1, 'dst.uJumpToID': 0}


def manifest(rules, *children):
    return dict(schema=1, tree=node(playlist=9, rules=rules,
                children=[node(type='SC', loop=1, children=list(children))]))


class JumpSelectorTests(unittest.TestCase):
    def test_jump_fields_do_not_select_segments(self):
        # "Jump to" applies only when the destination is a playlist
        # container; a playlist's own rules connect its segments.
        rules = [rule(selectors=dict(JUMP))]
        self.assertEqual(w.resolve_rule(rules, 1, 2), 0)
        self.assertEqual(w.edge(rules, 1, 2), (True, True))

    def test_cue_filters_still_rejected(self):
        for key in ('src.uCueFilterHash', 'dst.uCueFilterHash', 'dst.bDestMatchSourceCueName'):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, 'selector'):
                    w.resolve_rule([rule(selectors={key: 5})], 1, 2)


class ClippedFadeTests(unittest.TestCase):
    def pair(self):
        # rate 1000: one sample per ms. Destination entry at 10.
        return [seg(1, e=10, x=100, t=120), seg(2, e=10, x=100, t=120)]

    def test_linear_fade_in_before_audio_is_clipped(self):
        rules = [rule(dest_fade=[40, -40, 4])]
        windows = f.schedule(self.pair(), rules, False, 'split', clip_fade_in=True)
        fade = windows[0][1][0]['transition_fade_in']
        # Authored ramp: from -30 to 10. Audio starts at 0, 30/40 through.
        self.assertEqual(fade, (0, 10, 'T', 0.75))
        self.assertEqual(curves.command(fade, True, 0), ' #m0^0.75~1.0=T@-1~0+10~-1')

    def test_fade_finished_before_audio_is_dropped(self):
        rules = [rule(dest_fade=[5, -40, 4])]
        windows = f.schedule(self.pair(), rules, False, 'split', clip_fade_in=True)
        self.assertNotIn('transition_fade_in', windows[0][1][0])

    def test_clipping_is_opt_in(self):
        for curve in (4, 1):
            with self.assertRaisesRegex(ValueError, 'destination fade window'):
                f.schedule(self.pair(), [rule(dest_fade=[40, -40, curve])], False, 'split')
        # Only a linear ramp can resume from a level: other shapes keep it.
        with self.assertRaisesRegex(ValueError, 'clipped'):
            curves.command((0, 10, 'Q', 0.5), True, 0)
        with self.assertRaisesRegex(ValueError, 'clipped'):
            curves.command((0, 10, 'T', 0.5), False, 0)

    def test_curved_fade_in_before_audio_keeps_its_start(self):
        # Sine fade-in authored from -30 to 10: audio starts at 0, 30/40 in.
        rules = [rule(dest_fade=[40, -40, 1])]
        windows = f.schedule(self.pair(), rules, False, 'split', clip_fade_in=True,
                             curve_model=f.DOCUMENTED_CURVES)
        self.assertEqual(windows[0][1][0]['transition_fade_in'], (-30, 40, 1))
        text = w.txtp(windows, 'out.txtp')
        # The segment starts 5 samples into its file, so the curve's start
        # lies 25 samples before the file: pad that much silence, run the
        # whole curve, then trim the padding and the 5-sample source begin.
        self.assertIn('source2.wem #i #B 125\ngroup = -S1 #p 25\n'
                      'group = -S1 #i #m0^0.0~1.0=Q@-1~0+40~-1\n'
                      'group = -S1 #r 30\n', text)

    def test_curved_fade_finished_before_audio_is_dropped(self):
        rules = [rule(dest_fade=[5, -40, 1])]
        windows = f.schedule(self.pair(), rules, False, 'split', clip_fade_in=True,
                             curve_model=f.DOCUMENTED_CURVES)
        self.assertNotIn('transition_fade_in', windows[0][1][0])

    def test_delay_is_opt_in(self):
        items = self.pair()
        items[0]['initial_delay'] = 7
        rules = [rule(source_fade=[20, 10, 4])]
        with self.assertRaisesRegex(ValueError, 'delay'):
            f.schedule(items, rules, False, 'split')
        windows = f.schedule(items, rules, False, 'split', allow_delay=True)
        self.assertEqual([p for _, _, _, p in windows[0]], [7, 97])
        # Split model: the fade-out ends at exit + offset.
        self.assertEqual(windows[0][0][0]['transition_fade'], (90, 20, 'T'))


class AutoFadeTests(unittest.TestCase):
    def generate(self, rules):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for name in ('1.wem', '2.wem', 'decoder'):
                (root/name).touch()
            legacy = root/'Track.txtp'
            legacy.write_text('legacy')
            def probe(cli, path):
                return dict(path=str(path), rate=1000, channels=2, samples=120)
            with patch.object(a.overlap, 'probe', side_effect=probe):
                auto = a.AutoOverlap(root, root/'decoder')
                result = auto.write(legacy, manifest(rules, leaf(1), leaf(2, 0)))
            texts = {p.name: p.read_text() for p in root.glob('Track.overlap*.txtp')}
            return result, texts

    def test_jump_selector_playlist_is_generated(self):
        result, texts = self.generate([rule(selectors=dict(JUMP))])
        self.assertEqual(result['status'], 'generated')
        self.assertEqual(list(texts), ['Track.overlap.txtp'])

    def test_transition_fades_use_documented_offsets(self):
        rules = [rule(selectors=dict(JUMP), source_fade=[20, 10, 4], dest_fade=[20, -15, 4])]
        result, texts = self.generate(rules)
        self.assertEqual(result['status'], 'generated', result)
        text = texts['Track.overlap-fade-candidate.txtp']
        # Fade-out: 90..110 on the segment clock. Fade-in: authored -5..15,
        # clipped at the first sample, 5/20 through the ramp.
        self.assertIn('#m0^1.0~0.0=T@-1~90+20~-1', text)
        self.assertIn('#m0^0.25~1.0=T@-1~0+15~-1', text)

    def test_engine_curves_not_legacy_letters(self):
        # Sine in (1) and SineRecip out (7): quarter-sine ramps, i.e.
        # sin and cos, a constant-power pair. Legacy letters were P / p.
        rules = [rule(source_fade=[20, 10, 7], dest_fade=[20, -10, 1])]
        result, texts = self.generate(rules)
        text = texts['Track.overlap-fade-candidate.txtp']
        self.assertIn('#m0^1.0~0.0=Q@-1~90+20~-1', text)
        self.assertIn('#m0^0.0~1.0=Q@-1~0+20~-1', text)
        self.assertNotIn('=P@', text)
        self.assertNotIn('=p@', text)

    def test_tied_rules_give_a_rule_order_candidate(self):
        # Default row, then two Any -> Any rows with different fades: the
        # bottom (last serialized) row is used, as a labelled candidate.
        rules = [rule(), rule(dest_fade=[20, -15, 4]), rule(source_fade=[20, 10, 4])]
        result, texts = self.generate(rules)
        self.assertEqual(result['status'], 'generated', result)
        name = 'Track.overlap-fade-candidate-rule-order-candidate.txtp'
        self.assertEqual(list(texts), [name])
        self.assertIn('#m0^1.0~0.0=T@-1~90+20~-1', texts[name])
        self.assertNotIn('~1.0=T@', texts[name])  # the other row's fade-in

    def test_tie_with_equal_effects_is_not_a_candidate(self):
        rules = [rule(), rule(source_fade=[20, 10, 4]), rule(source_fade=[20, 10, 4])]
        result, texts = self.generate(rules)
        self.assertEqual(list(texts), ['Track.overlap-fade-candidate.txtp'])

    def test_zero_fade_output_is_unchanged(self):
        # Fades only on an edge that never plays (2 -> 1): plain path.
        rules = [rule(), rule(src=[2], dst=[1], source_fade=[20, 10, 4])]
        result, texts = self.generate(rules)
        self.assertEqual(list(texts), ['Track.overlap.txtp'])


if __name__ == '__main__':
    unittest.main()
