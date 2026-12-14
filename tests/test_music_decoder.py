"""Optional real decoder regression. Set VGMSTREAM_CLI to an executable."""
import os
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from wwiser.generator.txtp import wmusic_overlap as w
from test_music_overlap import rule
from test_music_clips import clip, segment

CLI = os.environ.get('VGMSTREAM_CLI')
RATE = 48000


def write_pcm(path, samples):
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
        f.writeframes(b''.join(struct.pack('<hh', a, b) for a, b in samples))


def read_pcm(path):
    with wave.open(str(path), 'rb') as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (2, 2, RATE):
            raise AssertionError('unexpected decoder output format')
        return list(struct.iter_unpack('<hh', f.readframes(f.getnframes())))


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class DecoderTests(unittest.TestCase):
    def compare(self, looping):
        # Independent authored sample coordinates, not derived from scheduler output.
        # Segment T=960, E=96, X=768, period=672. Stem A ends at 864.
        # Stem B starts at 240, reads source [48,528), ends at 720.
        source_a = [(100 + i % 137, -100 - i % 71) for i in range(864)]
        source_b = [(-200 + i % 113, 200 - i % 83) for i in range(576)]
        starts = [0, 672, 1344] if looping else [0, 672]
        # Looping: the loop starts at 288, where a previous pass's tail
        # (864-768+192) would end; startup 288 + 2 loops of 672.
        length = 1632
        expected = [[0, 0] for _ in range(length)]
        for start in starts:
            for pos, samples in ((start, source_a), (start + 240, source_b[48:528])):
                for i, (a, b) in enumerate(samples):
                    if pos+i < length:
                        expected[pos+i][0] += a
                        expected[pos+i][1] += b
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = {1:root/'1.wav', 2:root/'2.wav'}
            write_pcm(paths[1], source_a)
            write_pcm(paths[2], source_b)
            info = {mid:w.probe(CLI, path) for mid,path in paths.items()}
            s = segment(clip(1,duration=18), clip(2,play=4,begin=1,end=-1,duration=12),
                        duration=20,entry=2,exit=16)
            prepared = w.prepare(s, info)
            windows = w.schedule([prepared] if looping else [prepared,prepared], [rule()], looping)
            recipe = root/'generated.txtp'
            recipe.write_text(w.txtp(windows, recipe, looping), encoding='utf-8')
            out = root/'render.wav'
            flags = ['-l','2','-f','0','-d','0'] if looping else ['-i']
            proc = subprocess.run([CLI,*flags,'-o',str(out),str(recipe)],capture_output=True,text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            actual = read_pcm(out)
            self.assertEqual(len(actual), length, proc.stdout)
            worst = max(abs(a-b) for frame, ref in zip(actual, expected) for a,b in zip(frame,ref))
            self.assertLessEqual(worst, 1, 'PCM mismatch exceeds one quantisation unit')

    def test_finite_multiclip_pcm(self):
        self.compare(False)

    def test_loop_multiclip_pcm(self):
        self.compare(True)
