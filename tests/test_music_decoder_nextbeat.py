"""Independent stereo sample oracles for one explicitly chosen switch row."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_nextbeat import arguments, fixture
from wwiser.generator.txtp import wmusic_nextbeat as nb


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class NextBeatPCMTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'music.bnk').write_bytes(fixture(135))
        self.source = [(12000 + i % 733, -8000 + i % 211) for i in range(72000)]
        self.target = [(-3000 + i % 91, 2100 + i % 59) for i in range(9600)]
        write_pcm(self.root / 'a.wav', self.source)
        write_pcm(self.root / 'b.wav', self.target)
        (self.root / 'map.json').write_text(json.dumps({'17:55': 'a.wav', '17:56': 'b.wav'}))

    def compare(self, clock, model, delay, sync, fade):
        recipe = self.root / (clock + model + '-nextbeat-candidate.txtp')
        args = arguments(self.root)
        for flag, value in (('--cli', CLI), ('--clock', clock), ('--fade-offset-model', model),
                            ('--ready-delay-frames', str(delay))):
            args[args.index(flag)+1] = value
        args.extend(['--output', str(recipe), '--media-map', str(self.root / 'map.json')])
        with patch('sys.argv', args), redirect_stdout(io.StringIO()):
            nb.main()
        self.assertNotIn('loop_start_segment', recipe.read_text())
        # Synthetic continuous source begins 4,800 frames before its entry.
        # The selected row fades it for 2,400 frames. The target starts at
        # sync and lasts exactly 9,600 frames. No clock data from the planner.
        expected = []
        for i in range(sync + 9600):
            t = min(1., max(0., (i-fade)/2400))
            a, b = self.source[i]
            c, d = self.target[i-sync] if i >= sync else (0, 0)
            expected.append((round(a*(1-t**3)+c), round(b*(1-t**3)+d)))

        def check(path, pos):
            actual = read_pcm(path)
            self.assertEqual(len(actual), len(expected)-pos)
            peak = max(abs(a-b) for frame, ref in zip(actual, expected[pos:])
                       for a, b in zip(frame, ref))
            self.assertLessEqual(peak, 2)

        for pos in (0, sync-1, sync, sync+1, fade+1200, fade+2399, fade+2400, sync+9599):
            out = self.root / ('pcm%d.wav' % pos)
            flags = ['-r'] if pos == 0 else ['-k', str(pos)]
            subprocess.run([CLI, '-i', *flags, '-o', str(out), str(recipe)],
                           check=True, timeout=30, capture_output=True)
            check(out, pos)
            if pos == 0:
                check(Path(str(out)+'.reset.wav'), 0)

    def test_ready_on_or_just_before_a_beat(self):
        # 150 BPM. Ready at 19,199 then 19,200. The strictly later beat
        # moves from 19,200 to 38,400 relative to the entry cue.
        self.compare('entry-bpm', 'end', 199, 24000, 24000)
        self.compare('entry-bpm', 'start', 200, 43200, 45600)

    def test_alternate_note_value_and_full_fade(self):
        # For a quarter-note tempo in 5/8 the third eighth falls at 28,800.
        self.compare('entry-quarter', 'end', 200, 33600, 33600)
