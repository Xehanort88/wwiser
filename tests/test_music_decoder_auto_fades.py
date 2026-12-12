"""Real decoder: automatic transition fades (clipped linear fade-in, delay)."""
import tempfile
import unittest
from pathlib import Path

from test_music_decoder import CLI
import test_music_decoder_extended as extended
import test_music_decoder_curves as curves
from test_music_decoder_curves import phase
from test_music_overlap import rule
from wwiser.generator.txtp import wmusic_fades as f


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


if __name__ == '__main__':
    unittest.main()
