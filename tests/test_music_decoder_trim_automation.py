"""Clip automation with a positive source begin trim, on the real decoder.

Legacy wwiser and the repeated-clip scheduler both measure clip automation
from the first played sample, after the begin trim. A clip that starts B
samples into its media must therefore sound exactly like the same clip,
with the same curve, played from a copy of the media without those first
B samples. That copy uses the already validated untrimmed path, so it is an
independent oracle for every arrangement below.
"""
from pathlib import Path
import tempfile
import unittest

import test_music_decoder_extended as extended
from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_overlap import rule
from test_music_clips import clip, segment
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f

TRIM = 48            # frames, 1 ms at 48 kHz
LENGTH = 240         # raw media frames, 5 ms
ENVELOPES = [dict(vol1=1., vol2=.2, shape='T', time1=.0005, time2=.002),
             dict(vol1=.2, vol2=.7, shape='P', time1=.0025, time2=.001)]


def ramp(p, start, end):
    return max(0., min(1., (p-start)/(end-start)))


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class TrimAutomationPCMTests(unittest.TestCase):
    render = extended.ExtendedPCMTests.render
    compare = extended.ExtendedPCMTests.compare

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.raw = [(6000+37*i, -9000+23*i) for i in range(LENGTH)]
        self.info = {}
        for mid, frames in ((1, self.raw), (2, self.raw[TRIM:]), (3, [(400, -400)]*192)):
            path = self.root/('%d.wav' % mid)
            write_pcm(path, frames)
            self.info[mid] = w.probe(CLI, path)

    def trimmed(self, **kw):
        # Media 1, clip starts 1 ms into the source and plays 4 ms.
        return clip(1, play=-1, begin=1, duration=5, automation=True,
                    envelopes=ENVELOPES, **kw)

    def reference(self, **kw):
        # Media 2 already lacks the first 1 ms; the clip is untrimmed.
        return clip(2, duration=4, automation=True, envelopes=ENVELOPES, **kw)

    def pair(self, build, positions=(), loop=False):
        out = []
        for c in (self.trimmed(), self.reference()):
            windows = build(c)
            actual, path = self.render(self.root, windows, loop, ('-r',), name='r%d' % len(out))
            out.append((windows, actual, read_pcm(Path(str(path)+'.reset.wav'))))
        (windows, actual, reset), (_, expected, _) = out
        self.compare(actual, expected, tolerance=0)
        self.compare(reset, expected, tolerance=0)
        for pos in positions:
            with self.subTest(seek=pos):
                part, _ = self.render(self.root, windows, loop, ('-k', str(pos)), name='seek')
                self.compare(part, expected[pos:], tolerance=0)
        return expected

    def test_curve_starts_at_first_played_sample(self):
        expected = self.pair(lambda c: w.schedule(
            [w.prepare(segment(c, duration=4, entry=0, exit=3), self.info)], [rule()]))
        # Independent analytic check of the curve clock (clip elapsed time):
        # the linear segment runs from elapsed 24 to 120 (0.5 ms + 2 ms),
        # measured from the first played sample, not from the media start.
        for q in (0, 23, 24, 48, 72, 96, 119, 120):
            g = 1 - .8*ramp(q, 24, 120)
            for ch in (0, 1):
                self.assertLessEqual(abs(expected[q][ch] - self.raw[TRIM+q][ch]*g), 2,
                                     (q, ch))

    def test_steady_state_loop_with_overlapping_tail(self):
        self.pair(lambda c: w.schedule(
            [w.prepare(segment(c, duration=4, entry=0, exit=3), self.info)], [rule()], True),
            positions=(1, 143, 144, 145, 180, 287, 288), loop=True)

    def test_transition_fades_on_trimmed_automated_clip(self):
        self.pair(lambda c: f.schedule(
            [w.prepare(segment(c, duration=4, entry=1, exit=3), self.info)],
            [rule(source_fade=[1, 1, 4], dest_fade=[1, 0, 4])], True, 'end'),
            positions=(47, 48, 96, 144, 191, 200), loop=True)

    def test_trimmed_automated_clip_beside_another_layer(self):
        self.pair(lambda c: w.schedule(
            [w.prepare(segment(c, clip(3, play=.5, duration=4), duration=4.5, entry=0, exit=3),
                       self.info)], [rule()], True),
            positions=(23, 24, 143, 144, 200), loop=True)


if __name__ == '__main__':
    unittest.main()
