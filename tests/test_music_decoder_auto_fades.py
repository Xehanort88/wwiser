"""Real decoder: automatic transition fades (clipped linear fade-in, delay)."""
import math
import tempfile
import unittest
from pathlib import Path

from test_music_decoder import CLI
import test_music_decoder_extended as extended
import test_music_decoder_curves as curves
from test_music_decoder_curves import phase
from test_music_overlap import rule
from test_music_clips import clip, segment
from test_music_bridges import brule
from wwiser.generator.txtp import wmusic_fades as f, wmusic_bridges as b


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class AutoFadePCMTests(unittest.TestCase):
    render = extended.ExtendedPCMTests.render
    compare = extended.ExtendedPCMTests.compare
    media = curves.CurvePCMTests.media
    isolated = curves.CurvePCMTests.isolated

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_clipped_linear_fade_in_fade_out_and_delay(self):
        # A: entry 48, exit 192. B: entry 144, starts at absolute 48.
        # Fade-out ends 48 after the exit (144..240). The authored fade-in
        # runs from 192 before B's entry, i.e. absolute 0..192, but B has no
        # audio before absolute 48: it starts a quarter of the way up.
        items = self.isolated()
        items[0]['initial_delay'] = 30
        rules = [rule(source_fade=[2, 1, 4], dest_fade=[4, -4, 4])]
        windows = f.schedule(items, rules, False, f.DOCUMENTED_MODEL, last_match=False,
                             allow_delay=True, clip_linear=True)
        self.assertEqual(windows[0][1][0]['transition_fade_in'], (0, 144, 'T', 0.25))
        expected = []
        for i in range(462):
            t = i - 30
            left = 16000*(1-phase(t, 144, 96)) if 0 <= t < 240 else 0
            right = -12345*phase(t, 0, 192) if 48 <= t < 432 else 0
            expected.append((round(left), round(right)))
        actual, _ = self.render(self.root, windows)
        self.compare(actual, expected, tolerance=1)

    def test_constant_power_crossfades_through_a_bridge(self):
        # Automatic combination: unique rule resolution, split offsets and
        # the engine curves. Sine in with SineRecip out is constant power.
        # A: entry 48, exit 144. Bridge: entry 48, exit 96, starts at 96.
        # B starts at 144. Each 96-sample crossfade is centred on its sync.
        info = self.media([(16000, 0)]*192, [(0, -12345)]*192, [(8000, 8000)]*192)
        items = [segment(clip(i, duration=4), id=i, duration=4, entry=1, exit=3) for i in (1, 2)]
        bridge = segment(clip(3, duration=4), id=3, bank=1, duration=4, entry=1, exit=2)
        edge = brule(1, 2, fade_in=[2, -1, 1], fade_out=[2, 1, 7])
        edge.update(source_fade=[2, 1, 7], dest_fade=[2, -1, 1])
        items, rules, start, used = b.plan(items, [rule(), edge], False, 0, {(1, 3): [bridge]},
                                           fade_model=f.DOCUMENTED_MODEL, unique=True)
        windows = f.schedule([b.prepare(s, info) for s in items], rules, False,
                             f.DOCUMENTED_MODEL, start, allow_zero_bridge=used,
                             curve_model=f.DOCUMENTED_CURVES, last_match=False,
                             allow_delay=True, clip_linear=True)
        down = lambda i, at: math.cos(math.pi*phase(i, at, 96)/2)
        up = lambda i, at: math.sin(math.pi*phase(i, at, 96)/2)
        expected = []
        for i in range(336):
            out = [0., 0.]
            for ch in (0, 1):
                if i < 192:
                    out[ch] += (16000, 0)[ch]*down(i, 96)
                if 96 <= i < 240:
                    out[ch] += 8000*up(i, 96)*down(i, 144)
                if 144 <= i:
                    out[ch] += (0, -12345)[ch]*up(i, 144)
            expected.append(tuple(round(v) for v in out))
        actual, _ = self.render(self.root, windows)
        self.compare(actual, expected, tolerance=2)
        # Constant power at the first crossfade midpoint (sample 144).
        self.assertAlmostEqual(down(144, 96)**2 + up(144, 96)**2, 1.0)


if __name__ == '__main__':
    unittest.main()
