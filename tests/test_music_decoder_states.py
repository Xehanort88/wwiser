"""Default-state track volume, mono media and empty-body segments on the
real decoder. Expected PCM is computed from the raw samples."""
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import wave

from test_music_decoder import CLI, RATE, write_pcm, read_pcm
from test_music_overlap import rule
from test_music_clips import clip, segment
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as auto
from test_music_auto import node, leaf, manifest


def write_mono(path, samples):
    with wave.open(str(path), 'wb') as f:
        f.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        f.writeframes(b''.join(struct.pack('<h', a) for a in samples))


def read_mono(path):
    with wave.open(str(path), 'rb') as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, RATE):
            raise AssertionError('unexpected decoder output format')
        return [v for (v,) in struct.iter_unpack('<h', f.readframes(f.getnframes()))]


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class StatePCMTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.raw = [(3000+17*i, -2000-11*i) for i in range(96)]
        self.other = [(9000-23*i, 7000-29*i) for i in range(96)]
        self.info = {}
        for mid, frames in ((1, self.raw), (2, self.other)):
            path = self.root/('%d.wav' % mid)
            write_pcm(path, frames)
            self.info[mid] = w.probe(CLI, path)

    def render(self, windows, name, reader=read_pcm, loop=False, extra=()):
        recipe = self.root/(name + '.txtp')
        text = w.txtp(windows, recipe, loop)
        recipe.write_text(text, encoding='utf-8')
        out = self.root/(name + '.wav')
        proc = subprocess.run([CLI, '-i', *extra, '-o', str(out), str(recipe)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
        return reader(out), text

    def looped(self, mid=1, frames=None):
        # 2 ms segment, entry 0.5 ms, exit 1.5 ms: period 48 frames and
        # every instance layers the previous post-exit tail.
        # The recipe holds the 48-frame startup and one 48-frame steady window.
        frames = frames or self.raw
        expected = []
        for p in range(96):
            expected.append(tuple(sum(frames[p-o][ch] for o in range(0, p+1, 48) if p-o < 96)
                                  for ch in range(len(frames[0]))))
        return expected

    def test_silenced_layer_keeps_timing_and_mixes_nothing(self):
        both = segment(clip(1, duration=2), dict(clip(2, duration=2), silent=True),
                       duration=2, entry=.5, exit=1.5)
        windows = w.schedule([w.prepare(both, self.info)], [rule()], True)
        actual, text = self.render(windows, 'silent')
        self.assertEqual(text.count('?2.wav'), text.count('2.wav'))
        self.assertTrue(all(l.endswith('##silenced') for l in text.splitlines() if '2.wav' in l))
        self.assertEqual(actual, self.looped())
        # Removing "?" restores the layer: the recipe stays usable.
        unmuted = self.root/'unmuted.txtp'
        unmuted.write_text(text.replace('?2.wav', '2.wav'), encoding='utf-8')
        out = self.root/'unmuted.wav'
        subprocess.run([CLI, '-i', '-o', str(out), str(unmuted)], check=True,
                       capture_output=True, timeout=60)
        both_expected = [tuple(a+b for a, b in zip(x, y))
                         for x, y in zip(self.looped(), self.looped(frames=self.other))]
        self.assertEqual(read_pcm(out), both_expected)

    def test_entirely_silenced_arrangement_is_silent_with_same_length(self):
        item = segment(dict(clip(1, duration=2), silent=True), duration=2, entry=.5, exit=1.5)
        windows = w.schedule([w.prepare(item, self.info)], [rule()], True)
        actual, _ = self.render(windows, 'allsilent')
        self.assertEqual(actual, [(0, 0)]*96)

    def test_positive_track_gain(self):
        item = segment(clip(1, duration=2, gain_db=6.020599913279624), duration=2, entry=.5, exit=1.5)
        windows = w.schedule([w.prepare(item, self.info)], [rule()], True)
        actual, text = self.render(windows, 'boost')
        self.assertIn('#v 6.02059991328dB', text)
        expected = [tuple(2*v for v in f) for f in self.looped()]
        worst = max(abs(a-b) for x, y in zip(actual, expected) for a, b in zip(x, y))
        self.assertEqual(len(actual), len(expected))
        self.assertLessEqual(worst, 2)

    def test_mono_media(self):
        mono = [5000+31*i for i in range(96)]
        path = self.root/'3.wav'
        write_mono(path, mono)
        info = {3: w.probe(CLI, path)}
        self.assertEqual(info[3]['channels'], 1)
        item = segment(clip(3, duration=2), duration=2, entry=.5, exit=1.5)
        windows = w.schedule([w.prepare(item, info)], [rule()], True)
        actual, _ = self.render(windows, 'mono', read_mono)
        self.assertEqual(actual, [v for (v,) in self.looped(frames=[(m,) for m in mono])])

    def test_empty_body_intro_then_loop(self):
        # Intro: 2 ms, entry = exit = 1 ms (48). Body: 2 ms, entry 0.5 ms
        # (24), exit 1.5 ms (72). Body instance k starts at 48-24+48k.
        intro = segment(clip(1, duration=2), id=1, duration=2, entry=1, exit=1)
        body = segment(clip(2, duration=2), id=2, duration=2, entry=.5, exit=1.5)
        windows = w.schedule([w.prepare(s, self.info) for s in (intro, body)], [rule()], True, 1)
        actual, _ = self.render(windows, 'intro')
        expected = []
        for p in range(len(actual)):
            v = list(self.raw[p]) if p < 96 else [0, 0]
            for o in range(24, p+1, 48):
                if p-o < 96:
                    v = [a+b for a, b in zip(v, self.other[p-o])]
            expected.append(tuple(v))
        self.assertGreaterEqual(len(actual), 96)
        self.assertEqual(actual, expected)

    def test_looping_sequence_step_alternates_children(self):
        # An infinitely looping sequence-step group plays its next child on
        # every loop: 1, 2, 1, 2 ... each layering the previous post-exit.
        steps = node(type='SS', loop=0, children=[leaf(1), leaf(2)])
        _, ids, loop_from, candidate = auto.discover(manifest(steps))
        self.assertEqual((ids, loop_from, candidate), ([1, 2], 0, False))
        segs = {i: segment(clip(i, duration=2), id=i, duration=2, entry=.5, exit=1.5) for i in (1, 2)}
        windows = w.schedule([w.prepare(segs[i], self.info) for i in ids], [rule()], True, loop_from)
        actual, _ = self.render(windows, 'steps')
        media = (self.raw, self.other)
        expected = [tuple(sum(media[k % 2][p-48*k][ch] for k in range(p//48 + 1) if p-48*k < 96)
                          for ch in range(2)) for p in range(len(actual))]
        self.assertGreaterEqual(len(actual), 144)
        self.assertEqual(actual, expected)

    def test_silenced_segment_of_another_rate_keeps_timing(self):
        # vgmstream plays a 44.1 kHz entry sample for sample at 48 kHz.
        # A silenced 44.1 kHz segment between two 48 kHz ones is scheduled
        # on the 48 kHz clock and written as silence, so the third segment
        # still starts exactly at 48 + 48 = 96.
        slow = self.root/'3.wav'
        with wave.open(str(slow), 'wb') as f:
            f.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
            f.writeframes(b''.join(struct.pack('<hh', 5000, 5000) for _ in range(88)))
        info = dict(self.info)
        info[3] = w.probe(CLI, slow)
        self.assertEqual((info[3]['rate'], info[3]['samples']), (44100, 88))
        segs = [segment(clip(1, duration=2), id=1, duration=2, entry=.5, exit=1.5),
                segment(clip(3, duration=2, silent=True), id=3, duration=2, entry=.5, exit=1.5),
                segment(clip(2, duration=2), id=2, duration=2, entry=.5, exit=1.5)]
        retimed, changed = w.retime_silent(segs, info)
        self.assertEqual(changed, [(3, 44100, 2)])
        windows = w.schedule([w.prepare(s, retimed) for s in segs], [rule()])
        actual, text = self.render(windows, 'rates')
        self.assertNotIn('3.wav', text)
        expected = [self.raw[p] if p < 96 else self.other[p-96] for p in range(192)]
        self.assertEqual(actual, expected)


if __name__ == '__main__':
    unittest.main()
