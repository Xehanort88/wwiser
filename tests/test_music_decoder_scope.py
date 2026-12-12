"""A captured switch must never supply an automatic transition or extra media."""
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

from test_music_decoder import CLI, write_pcm
from test_music_scope import fixture, objects


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class ScopePCMTests(unittest.TestCase):
    def test_isolated_playlist_with_external_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'music.bnk').write_bytes(fixture(135))
            # 120 ms stereo at 48 kHz. The second clip starts 100 - 10 ms later.
            samples = [(i + 100, -2 * i) for i in range(5760)]
            write_pcm(root / 'a.wav', samples)
            write_pcm(root / 'b.wav', [(17000, 17000)] * 5760)
            (root / 'map.json').write_text(json.dumps({'17:55': 'a.wav', '17:56': 'b.wav'}))
            script = Path(__file__).resolve().parents[1] / 'wwiser.py'
            proc = subprocess.run([sys.executable, str(script), 'music.bnk', '-g', '-gd',
                                   '-gf', '200', '-go', 'out', '--music-overlap-auto',
                                   '--overlap-media-dir', '.', '--overlap-media-map', 'map.json',
                                   '--overlap-decoder', str(Path(CLI).resolve())],
                                  cwd=tmp, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            sidecar, = (root / 'out').glob('*.txtp.overlap.json')
            data = json.loads(sidecar.read_text(encoding='utf-8'))
            switch = objects(data['music_scope'])[17, 100]
            self.assertEqual(switch['jumps'][1]['single_leaf'], 301)
            recipe, = (root / 'out').glob('*.overlap.txtp')
            self.assertNotIn('b.wav', recipe.read_text(encoding='utf-8'))

            expected = [[0, 0] for _ in range(10080)]
            for start in (0, 4320):
                for i, (a, b) in enumerate(samples):
                    expected[start+i][0] += a
                    expected[start+i][1] += b
            for pos in (0, 4319, 4320, 5759, 5760, 10079):
                with self.subTest(seek=pos):
                    raw = subprocess.check_output([CLI, '-i', '-p', '-k', str(pos), str(recipe)],
                                                  timeout=30)
                    with wave.open(io.BytesIO(raw), 'rb') as wav:
                        self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()),
                                         (2, 2, 48000))
                        actual = list(struct.iter_unpack('<hh', wav.readframes(wav.getnframes())))
                    self.assertEqual(len(actual), len(expected) - pos)
                    error = max(abs(a-b) for pair, ref in zip(actual, expected[pos:])
                                for a, b in zip(pair, ref))
                    self.assertLessEqual(error, 1)
