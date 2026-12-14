"""Round trip a synthetic listening recipe through the unmodified CLI."""
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_music_auto import leaf, manifest
from test_music_decoder import CLI, write_pcm, read_pcm
from wwiser.generator.txtp import wmusic_overlap as w


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class BodyPCMTests(unittest.TestCase):
    def test_intro_body_suffix_and_loop_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = manifest(leaf(1), leaf(2, 0), leaf(3))
            data['schema'] = 2
            for i, item in enumerate(data['tree']['children'][0]['children'], 1):
                item['children'][0]['children'][0]['clip']['extension'] = 'wav'
                write_pcm(root/('%d.wav' % i), [(100*i,-100*i)]*5760)
            path = root/'playlist.json'
            path.write_text(json.dumps(data))
            args = ['overlap', str(path), '--cli', CLI, '--media-dir', temp]
            for mode in ('loop', '2'):
                recipe = root/(mode+'.txtp')
                with patch('sys.argv', args+['--playlist-body', mode, '--output', str(recipe)]):
                    w.main()
                out = root/(mode+'.lwav')
                loop = mode == 'loop'
                subprocess.run([CLI, '-L' if loop else '-i', '-o', str(out), str(recipe)],
                               check=True, capture_output=True, timeout=30)
                # 120 ms duration, cues 10 and 100 ms, origins 4320 apart.
                # The loop starts at 5760, where the one-shot intro ends.
                expected = [0]*(10080 if loop else 18720)
                for index, amp in enumerate((100,200,200) if loop else (100,200,200,300)):
                    for pos in range(index*4320, min(len(expected),index*4320+5760)):
                        expected[pos] += amp
                self.assertEqual(read_pcm(out), [(v,-v) for v in expected])
                if loop:
                    header = out.read_bytes()[:128]
                    offset = header.index(b'smpl')
                    self.assertEqual(struct.unpack_from('<II', header, offset+52), (5760,10079))
                    meta = subprocess.check_output([CLI, '-m', str(out)], text=True)
                    self.assertIn('loop start: 5760 samples', meta)
                    self.assertIn('loop end: 10080 samples', meta)
                else:
                    self.assertNotIn('loop_start_segment', recipe.read_text())
