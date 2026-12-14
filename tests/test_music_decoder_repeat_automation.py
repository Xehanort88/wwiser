"""Sample references use clip elapsed time, independent of scheduler output."""
from pathlib import Path
import tempfile
import unittest

import test_music_decoder_extended as extended
from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_repeat_automation import captured
from test_music_overlap import rule
from test_music_clips import clip, segment
from test_music_bridges import brule
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f, wmusic_bridges as b


def ramp(p, start, end):
    return max(0., min(1., (p-start)/(end-start)))


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class RepeatAutomationPCMTests(unittest.TestCase):
    render = extended.ExtendedPCMTests.render
    compare = extended.ExtendedPCMTests.compare

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.raw = [(8000+31*i, -13000+22*i) for i in range(96)]

    def media(self, *sources):
        info = {}
        for mid, frames in enumerate(sources, 1):
            path = self.root/('%d.wav' % mid)
            write_pcm(path, frames)
            info[mid] = w.probe(CLI, path)
        return info

    def check(self, windows, expected, positions, tolerance, loop=False):
        # Each PCM16 mixer stage may truncate by one unit. For stacked
        # stages model intermediate truncation where it affects the sum.
        actual, path = self.render(self.root, windows, loop, ('-r',))
        self.compare(actual, expected, tolerance)
        self.compare(read_pcm(Path(str(path)+'.reset.wav')), expected, tolerance)
        for size in (37, 257, 4096):
            with self.subTest(buffer=size):
                part, _ = self.render(self.root, windows, loop, ('-B', str(size)), name='buffer')
                self.compare(part, expected, tolerance)
        for pos in positions:
            with self.subTest(seek=pos):
                part, _ = self.render(self.root, windows, loop, ('-k', str(pos)), name='seek')
                self.compare(part, expected[pos:], tolerance)

    def test_negative_start_staggered_fade_across_wrap_and_loop(self):
        # Clip starts 24 into each 144-frame cycle, at raw position -48.
        # Rising P crosses the first wrap at elapsed 48, reaches 1 at 144,
        # and stays there through the following raw wrap.
        c = captured((3, [(0, 0, 1), (3, 1, 9)]), play=1.5, begin=-1, end=2)
        c['gain_db'] = -6.02059991328
        item = segment(c, duration=5.5, entry=1, exit=4)
        win = w.schedule([w.prepare(item, self.media(self.raw))], [rule()], True)
        # Loop starts at 120: 24+240-144, where the previous cycle's clip ends.
        self.assertEqual([max(e-b+p for _,b,e,p in x) for x in win], [120, 144])
        expected = []
        for p in range(408):
            total = [0, 0]
            for origin in (0, 144, 288):
                q = p-origin-24
                if 0 <= q < 240:
                    g = 1-(1-ramp(q, 0, 144))**2
                    for ch in (0, 1):
                        total[ch] += int(int(self.raw[(q-48) % 96][ch]*.5)*g)
            expected.append(tuple(total))
        self.check(win, expected, (23, 24, 71, 72, 73, 119, 120, 121, 143, 144, 167, 168, 215, 216,
                                   263, 264, 265, 288, 399),
                   tolerance=2, loop=True)

    def test_positive_source_trim_continues_three_point_volume(self):
        # Raw frames [24, 264) play at segment [0, 240). The gain vertex
        # at elapsed 120 is between the two wraps at elapsed 72 and 168.
        c = captured((0, [(0, -.75, 4), (2.5, 0, 4), (5, -.5, 9)]),
                     play=-.5, begin=.5, end=3.5)
        item = segment(c, duration=5, entry=0, exit=4)
        win = w.schedule([w.prepare(item, self.media(self.raw))], [rule()])
        expected = []
        for p in range(240):
            g = .25+.75*ramp(p, 0, 120)-.5*ramp(p, 120, 240)
            expected.append(tuple(round(x*g) for x in self.raw[(p+24) % 96]))
        self.check(win, expected, (71, 72, 119, 120, 121, 167, 168, 239), tolerance=1)

    def test_partitioned_fade_out_independent_of_staggered_layer(self):
        # Forty copies, stagger at 24 and final fade lasting 168 frames.
        # The outgoing P spans four pieces, even after partitioning.
        c = captured((4, [(0, 1, 9), (36.5, 1, 7), (40, 0, 9)]), duration=1, end=39)
        item = segment(c, clip(2, play=.5, duration=39.5), duration=40, entry=0, exit=40)
        info = self.media(self.raw[:48], [(120, -360)]*1896)
        win = w.schedule([w.prepare(item, info)], [rule()])
        self.assertGreater(len(w.compile_windows(win)[0]), 32)
        expected = []
        for i in range(1920):
            g = 1-ramp(i, 1752, 1920)**2
            layer = (120, -360) if i >= 24 else (0, 0)
            expected.append(tuple(round(v*g)+layer[ch] for ch, v in enumerate(self.raw[i % 48])))
        self.check(win, expected, (23, 24, 48, 1752, 1775, 1776, 1872, 1919), tolerance=1)

    def test_overlap_of_clip_graphs_and_both_transition_fades(self):
        # B starts at 48, its clip at 72. The clip wraps at B-local 120
        # and 216. Clip fade-in/out overlap on top of a volume ramp.
        c = captured((0, [(0, -.5, 4), (5, 0, 9)]),
                     (3, [(0, 0, 4), (4, 1, 9)]),
                     (4, [(0, 1, 9), (1, 1, 4), (5, 0, 9)]), play=.5, end=3, mid=2)
        items = [segment(clip(1, duration=4), id=1, duration=4, entry=1, exit=2),
                 segment(c, id=2, duration=6, entry=1, exit=4),
                 segment(clip(3, duration=4), id=3, duration=4, entry=1, exit=2)]
        rules = [rule((1,), (2,), dest_fade=[3, 0, 4]),
                 rule((2,), (3,), source_fade=[3, -1, 4])]
        info = self.media([(0, 0)]*192, self.raw, [(0, 0)]*192)
        win = f.schedule([w.prepare(s, info) for s in items], rules, False, 'start')
        expected = []
        for p in range(384):
            t = p-48
            q = t-24
            pair = [0, 0]
            if 0 <= q < 240:
                for ch, v in enumerate(self.raw[q % 96]):
                    v = int(v*(.5+q/480))
                    v = int(v*ramp(q, 0, 192))
                    v = int(v*(1-ramp(q, 48, 240)))
                    v = int(v*ramp(t, 48, 192))
                    pair[ch] = int(v*(1-ramp(t, 144, 288)))
            expected.append(tuple(pair))
        self.check(win, expected, (71, 72, 96, 167, 168, 192, 263, 264, 312), tolerance=2)

    def test_zero_core_bridge_envelope_survives_pre_entry_cut(self):
        # Disable the bridge's pre-entry region. Rendering starts 72 frames
        # into the graph, with only 24 frames left before the first wrap.
        tr = captured((3, [(0, 0, 4), (3, 1, 9)]), mid=3)
        bridge = segment(tr, id=3, bank=1, duration=4, entry=1.5, exit=1.5)
        items = [segment(clip(i, duration=4), id=i, duration=4, entry=1, exit=3) for i in (1, 2)]
        items, rules, _, used = b.plan(items, [brule(pre=False)], False, 0, {(1, 3): [bridge]})
        info = self.media([(0, 0)]*192, [(0, 0)]*192, self.raw)
        win = w.schedule([b.prepare(s, info) for s in items], rules, allow_zero_bridge=used)
        expected = []
        for p in range(288):
            q = p-72
            expected.append(tuple(round(v*ramp(q, 0, 144)) for v in self.raw[q % 96])
                            if 72 <= q < 192 else (0, 0))
        self.check(win, expected, (143, 144, 167, 168, 215, 216, 263, 264), tolerance=1)
