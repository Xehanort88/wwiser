"""Independent gain functions and absolute sample clocks for transition tests."""
import math
from pathlib import Path
import tempfile
import unittest

from test_music_decoder import CLI, write_pcm, read_pcm
import test_music_decoder_extended as extended
from test_music_clips import clip, segment
from test_music_overlap import rule
from test_music_bridges import brule
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f, wmusic_bridges as b


def phase(frame, begin, length):
    return max(0., min(1., (frame-begin)/length))


def progress(curve, t):
    """Ideal forward progress, independent of mixer commands or code tables."""
    return (
        1-(1-t)**3,
        math.sin(math.pi*t/2),
        (3*t-t*t)/2,
        math.sin(math.pi*t)/2 if t < .5 else 1-math.sin(math.pi*t)/2,
        t,
        math.sin(math.pi*t/2)**2,
        (t+t*t)/2,
        1-math.cos(math.pi*t/2),
        t**3,
    )[curve]


def legacy(shape, x):
    # x is the remaining fraction for a fade-out, elapsed for a fade-in.
    if x <= .0001 or x >= .9999:
        return x
    return {
        'T': x, 'E': 10**(2.5*(x-1)), 'L': 1-10**(-2.5*x),
        'P': 2*x-x*x, 'p': 1-math.sqrt(1-x),
        'H': math.sin(math.pi*x/2)**2, 'Q': math.sin(math.pi*x/2),
    }[shape]


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class CurvePCMTests(unittest.TestCase):
    render = extended.ExtendedPCMTests.render
    compare = extended.ExtendedPCMTests.compare

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def media(self, *sources):
        info = {}
        for mid, samples in enumerate(sources, 1):
            path = self.root / ('%d.wav' % mid)
            write_pcm(path, samples)
            info[mid] = w.probe(CLI, path)
        return info

    def isolated(self):
        # A on the left and B on the right. Their exit/entry coincide at
        # absolute 192. B begins at 48 and ends at 432. No cancellation.
        info = self.media([(16000, 0)]*384, [(0, -12345)]*384)
        return [w.prepare(segment(clip(i, duration=8), id=i, duration=8,
                                  entry=e, exit=x), info)
                for i, e, x in ((1, 1, 4), (2, 3, 6))]

    def test_legacy_both_directions_every_shape(self):
        items = self.isolated()
        for curve, (up, down) in enumerate(zip('LPPHTQppE', 'EppQTHPPL')):
            with self.subTest(curve=curve):
                fade = [2, 0, curve]
                windows = f.schedule(items, [rule(source_fade=fade, dest_fade=fade)], False, 'start')
                expected = []
                for i in range(432):
                    t = phase(i, 192, 96)
                    expected.append((round(16000*legacy(down, 1-t)), round(-12345*legacy(up, t))))
                actual, _ = self.render(self.root, windows)
                self.compare(actual, expected, tolerance=1)

    def test_interpolation_both_directions_even_odd_and_one_sample(self):
        items = self.isolated()
        for curve in range(9):
            for duration in (96, 97, 1):
                with self.subTest(curve=curve, duration=duration):
                    fade = [duration/48, duration/48, curve]
                    windows = f.schedule(items, [rule(source_fade=fade, dest_fade=fade)],
                                         False, 'end', curve_model='interpolation')
                    expected = []
                    for i in range(432):
                        gain = progress(curve, phase(i, 192, duration))
                        expected.append((round(16000*(1-gain)), round(-12345*gain)))
                    actual, _ = self.render(self.root, windows)
                    # Float mixer to PCM16 can differ from rounding by one unit.
                    self.compare(actual, expected, tolerance=1)
                    self.assertEqual(actual[192], (16000, 0))
                    self.assertEqual(actual[192+duration], (0, -12345))

    def test_one_second_reciprocal_sine_both_anchors_and_truncated_tail(self):
        # Exit 96, available tail 86154. The late candidate loses 9846
        # samples at the media boundary. Do not rescale its remaining ramp.
        info = self.media([(28000, -20000)]*86250, [(0, 0)]*96096)
        items = [w.prepare(segment(clip(i, duration=d), id=i, duration=d,
                                   entry=e, exit=x), info)
                 for i, d, e, x in ((1, 86250/48, 1, 2), (2, 2002, 2, 3))]
        rules = [rule(), rule((1,), (2,), source_fade=[1000, 1000, 7])]
        for model, start in (('end', 96), ('start', 48096)):
            for approach in ('legacy', 'interpolation'):
                with self.subTest(model=model, approach=approach):
                    windows = f.schedule(items, rules, False, model, curve_model=approach)
                    expected = []
                    for i in range(96096):
                        t = phase(i, start, 48000)
                        # The pinned decoder uses linear index in both endpoint
                        # bands. The first four samples differ measurably here.
                        if i >= 86250:
                            gain = 0
                        elif t <= .0001 or t >= .9999:
                            gain = 1-t
                        else:
                            gain = 1-t*t if approach == 'legacy' else math.cos(math.pi*t/2)
                        expected.append((round(28000*gain), round(-20000*gain)))
                    actual, _ = self.render(self.root, windows)
                    self.compare(actual, expected, tolerance=1)
                    self.assertEqual(actual[start], (28000, -20000))
                    self.assertEqual(actual[min(start+48000, 86250)], (0, 0))

    def check_seeks(self, windows, expected, loop, positions, tolerance):
        actual, path = self.render(self.root, windows, loop, ('-r',))
        self.compare(actual, expected, tolerance=tolerance)
        self.compare(read_pcm(Path(str(path)+'.reset.wav')), expected, tolerance=tolerance)
        for pos in positions:
            with self.subTest(seek=pos):
                part, _ = self.render(self.root, windows, loop, ('-k', str(pos)), name='seek')
                self.compare(part, expected[pos:], tolerance=tolerance)

    def test_partitioned_wraps_nested_fades_stagger_gain_and_negative_offsets(self):
        # B starts at frame 48. Its forty raw cycles cross a staggered
        # layer and two overlapping fades. C starts at 1440.
        raw = [(5000+60*i, -8000+30*i) for i in range(48)]
        info = self.media([(120, -240)]*192, raw, [(350, 500)]*1896, [(-250, 100)]*576)
        items = [segment(clip(1, duration=4), id=1, duration=4, entry=1, exit=2),
                 segment(clip(2, duration=1, end=39, gain_db=-6.02059991328),
                         clip(3, play=.5, duration=39.5), id=2, duration=40, entry=1, exit=30),
                 segment(clip(4, duration=12), id=4, duration=12, entry=1, exit=10)]
        rules = [rule((1,), (2,), dest_fade=[28, -1, 7]),
                 rule((2,), (4,), source_fade=[30, -20, 8])]
        windows = f.schedule([w.prepare(s, info) for s in items], rules, False, 'start',
                             curve_model='interpolation')
        self.assertGreater(len(w.compile_windows(windows)[0]), 32)
        expected = []
        for i in range(2016):
            q = i-48
            out = [120, -240] if i < 192 else [0, 0]
            if i >= 1440:
                out[0] -= 250
                out[1] += 100
            if 0 <= q < 1920:
                up = 1-math.cos(math.pi*phase(q, 0, 1344)/2)
                down = 1-phase(q, 480, 1440)**3
                for ch in (0, 1):
                    extra = (350, 500)[ch] if q >= 24 else 0
                    # Each separate S1 stage truncates PCM16 toward zero.
                    # Keep both stems separate until after the second fade.
                    for sample in (raw[q % 48][ch]*.5, extra):
                        out[ch] += int(int(sample*up)*down)
            expected.append(tuple(round(v) for v in out))
        self.check_seeks(windows, expected, False, (71, 72, 95, 96, 527, 528, 911, 1392, 1967),
                         tolerance=2)  # One rounding unit per independently faded stem.

    def test_split_anchors_four_fades_on_loop_bridge_with_automation(self):
        # A, B and bridge start at 0, 96, 192 and recur every 240 samples.
        # The bridge contributes 48 to the period. Its two ramps overlap.
        info = self.media([(3000, -1000)]*192, [(2500, 1200)]*192, [(-2000, 6000)]*192)
        items = [segment(clip(i, duration=4), id=i, duration=4, entry=1, exit=3) for i in (1, 2)]
        env = dict(vol1=1., vol2=0., shape='T', time1=.001, time2=.003)
        bridge = segment(clip(3, duration=4, gain_db=-6.02059991328,
                              automation=True, envelopes=[env]),
                         id=3, bank=1, duration=4, entry=1, exit=2)
        wrap = brule(2, 1, fade_in=[3, -1, 3], fade_out=[3, 2, 0])
        wrap.update(source_fade=[2, 1, 7], dest_fade=[2, -1, 1])
        items, rules, start, used = b.plan(items, [rule((1,), (2,)), wrap], True, 0,
                                           {(1, 3): [bridge]}, fade_model='split')
        windows = f.schedule([b.prepare(s, info) for s in items], rules, True, 'split', start,
                             allow_zero_bridge=used, curve_model='interpolation')
        # Loop starts at 144: the previous bridge tail (192+192-240) ends.
        self.assertEqual([max(e-l+p for _,l,e,p in win) for win in windows], [144, 240])
        expected = []
        for i in range(624):
            out = [0., 0.]
            for origin in (0, 240, 480):
                a, c, tr = i-origin, i-origin-96, i-origin-192
                for ch in (0, 1):
                    if 0 <= a < 192:
                        gain = math.sin(math.pi*phase(a, 0, 96)/2) if origin else 1
                        out[ch] += (3000, -1000)[ch]*gain
                    if 0 <= c < 192:
                        out[ch] += (2500, 1200)[ch]*math.cos(math.pi*phase(c, 96, 96)/2)
                    if 0 <= tr < 192:
                        t = min(1., tr/144)
                        up = math.sin(math.pi*t)/2 if t < .5 else 1-math.sin(math.pi*t)/2
                        fall = 1-phase(tr, 48, 144)
                        out[ch] += (-1000, 3000)[ch]*up*fall**3*fall
            expected.append(tuple(round(v) for v in out))
        self.check_seeks(windows, expected, True, (96, 143, 144, 145, 191, 192, 239, 240, 241, 264,
                                                   335, 383, 384, 385, 479, 480, 601),
                         tolerance=3)  # Gain, automation and nested ramps on the bridge.

    def test_signed_destination_offsets_across_all_models(self):
        items = self.isolated()
        rules = [rule(source_fade=[2, 1, 5], dest_fade=[2, -1, 5])]
        # Absolute sync at 192. Split aligns the two half-cosines.
        for model, down, up in (('start', 240, 144), ('end', 144, 48), ('split', 144, 144)):
            with self.subTest(model=model):
                windows = f.schedule(items, rules, False, model, curve_model='interpolation')
                expected = [(round(16000*math.cos(math.pi*phase(i, down, 96)/2)**2),
                             round(-12345*math.sin(math.pi*phase(i, up, 96)/2)**2))
                            for i in range(432)]
                actual, _ = self.render(self.root, windows)
                self.compare(actual, expected, tolerance=1)
