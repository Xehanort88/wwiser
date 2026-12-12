"""Opt-in resampled copies of audible media of another sample rate."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import wave

from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_overlap import rule
from test_music_clips import clip, media, segment
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_resample as r

FFMPEG = os.environ.get('FFMPEG') or shutil.which('ffmpeg')


class PlanTests(unittest.TestCase):
    def test_highest_audible_rate_wins(self):
        segs = [segment(clip(1), id=1), segment(clip(2), id=2), segment(clip(3, silent=True), id=3)]
        info = {1: media(1, rate=1000), 2: media(2, rate=500), 3: media(3, rate=250)}
        self.assertEqual(r.plan(segs, info), (1000, [2]))
        # Same rate everywhere, or audible channel layouts differ: nothing.
        info[2] = media(2, rate=1000)
        self.assertEqual(r.plan(segs, info), (None, []))
        info[2] = media(2, rate=500, channels=1)
        self.assertEqual(r.plan(segs, info), (None, []))

    def test_requires_executable(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):
                r.Resampler(Path(t) / 'missing.exe', Path(t) / 'decoder')


@unittest.skipUnless(CLI and FFMPEG, 'set VGMSTREAM_CLI and FFMPEG (or PATH) for resampling tests')
class ResamplePCMTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'txtp'
        self.out.mkdir()
        self.tool = r.Resampler(FFMPEG, CLI)

    def slow(self, name='3.wav', frames=4410, impulse=2205):
        path = self.root / name
        with wave.open(str(path), 'wb') as f:
            f.setparams((2, 2, 44100, 0, 'NONE', 'not compressed'))
            f.writeframes(b''.join(struct.pack('<hh', *((20000, -20000) if i == impulse else (0, 0)))
                                   for i in range(frames)))
        return w.probe(CLI, path)

    def test_copy_keeps_timeline_and_is_reused(self):
        src = self.slow()
        copy = self.tool.copy(src, 48000, self.out)
        self.assertEqual((copy['rate'], copy['channels'], copy['samples']), (48000, 2, 4800))
        self.assertEqual(Path(copy['path']).parent, self.out / r.FOLDER)
        pcm = read_pcm(copy['path'])
        # 50 ms impulse stays at 50 ms.
        self.assertEqual(max(range(len(pcm)), key=lambda i: pcm[i][0]), 2400)
        stamp = Path(copy['path']).stat().st_mtime_ns
        again = r.Resampler(FFMPEG, CLI).copy(src, 48000, self.out)
        self.assertEqual((again, Path(copy['path']).stat().st_mtime_ns), (copy, stamp))
        self.assertEqual(sorted(p.name for p in (self.out / r.FOLDER).iterdir()),
                         ['3.wav.48000.wav', '3.wav.48000.wav.json'])
        # A changed source regenerates its own copy.
        src = self.slow(impulse=441)
        pcm = read_pcm(r.Resampler(FFMPEG, CLI).copy(src, 48000, self.out)['path'])
        self.assertEqual(max(range(len(pcm)), key=lambda i: pcm[i][0]), 480)

    def test_never_replaces_other_files(self):
        src = self.slow()
        (self.out / r.FOLDER).mkdir()
        foreign = self.out / r.FOLDER / '3.wav.48000.wav'
        foreign.write_bytes(b'user file')
        with self.assertRaises(ValueError):
            self.tool.copy(src, 48000, self.out)
        self.assertEqual(foreign.read_bytes(), b'user file')

    def test_failure_cleanup_keeps_unrelated_files(self):
        # Files named like the old fixed intermediates must survive a
        # failed run; only the run's own private directory is removed.
        src = self.slow()
        folder = self.out / r.FOLDER
        folder.mkdir()
        names = ['3.wav.48000.wav.decoded.tmp.wav', '3.wav.48000.wav.part.wav', 'other.wav']
        for n in names:
            (folder / n).write_bytes(b'user file')
        broken = r.Resampler(FFMPEG, CLI)
        broken.decoder = self.root / 'missing-decoder.exe'
        with self.assertRaisesRegex(ValueError, 'resampling failed'):
            broken.copy(src, 48000, self.out)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(names))
        self.assertTrue(all((folder / n).read_bytes() == b'user file' for n in names))

    def test_resampled_segment_in_recipe(self):
        # 48 kHz segment, then a 44.1 kHz one (2 ms each, entry 0.5,
        # exit 1.5 ms): the second starts at 48 with the resampled audio.
        raw = [(3000 + 17 * i, -2000 - 11 * i) for i in range(96)]
        write_pcm(self.root / '1.wav', raw)
        info = {1: w.probe(CLI, self.root / '1.wav'), 3: self.slow(frames=88, impulse=44)}
        segs = [segment(clip(1, duration=2), id=1, duration=2, entry=.5, exit=1.5),
                segment(clip(3, duration=2), id=3, duration=2, entry=.5, exit=1.5)]
        with self.assertRaises(ValueError):
            w.schedule([w.prepare(s, info) for s in segs], [rule()])
        info, notes = self.tool.apply(segs, info, self.out)
        self.assertEqual([(a['rate'], b['rate']) for a, b in notes], [(44100, 48000)])
        windows = w.schedule([w.prepare(s, info) for s in segs], [rule()])
        recipe = self.out / 'rates.txtp'
        recipe.write_text(w.txtp(windows, recipe), encoding='utf-8')
        out = self.root / 'rates.wav'
        proc = subprocess.run([CLI, '-i', '-o', str(out), str(recipe)], capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        actual = read_pcm(out)
        copy = read_pcm(info[3]['path'])
        expected = [tuple(a + b for a, b in zip(raw[p] if p < 96 else (0, 0),
                                                copy[p - 48] if 48 <= p < 48 + len(copy) else (0, 0)))
                    for p in range(48 + len(copy))]
        self.assertEqual(actual, expected)


if __name__ == '__main__':
    unittest.main()
