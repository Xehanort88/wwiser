"""Sample oracles for independently phased repeats and a finite external ending."""
from contextlib import redirect_stdout
from ctypes import c_float
import io
import json
import math
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_music_decoder import CLI, read_pcm, write_pcm
from test_music_nextbeat import arguments
from test_music_nextbeat_repeat import bank, self_edge
from test_music_scope import row
from wwiser.generator.txtp import wmusic_nextbeat as nb


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class RepeatSwitchPCMTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = [(7000 + i % 691, -5000 + i % 743) for i in range(33600)]
        self.b = [(-3110 + i % 29, 2710 + i % 113) for i in range(2400)]
        for name, pcm in [('a.wav', self.a), ('b.wav', self.b)]:
            write_pcm(self.root / name, pcm)
        (self.root / 'map.json').write_text(json.dumps({'17:55': 'a.wav', '17:56': 'b.wav'}))

    def compare(self, name, req, delay, phase, overlap, sync, length, origins, exits, switched,
                duration=150, internal='end', model='end'):
        # The test supplies absolute onsets and the exact copies affected by
        # each envelope. No timing or span data is read back from the planner.
        # Keep both offset hypotheses within the available post-exit.
        offset = 250 if internal == 'end' else 125
        rules = (row(fade=(0, 4, 0)), self_edge(fade=(250, 7, offset)))
        (self.root / 'music.bnk').write_bytes(bank(135, duration=duration, rules=rules))
        recipe = self.root / (name + '-nextbeat-candidate.txtp')
        args = arguments(self.root)
        for flag, val in (('--request-frame', req), ('--ready-delay-frames', delay),
                          ('--fade-offset-model', model), ('--cli', CLI)):
            args[args.index(flag)+1] = str(val)
        args += ['--repeat-rule-index', '1', '--beat-phase', phase, '--overlap-model', overlap,
                 '--repeat-fade-offset-model', internal, '--media-map', str(self.root / 'map.json'),
                 '--output', str(recipe)]
        output = io.StringIO()
        with patch('sys.argv', args), redirect_stdout(output):
            nb.main()
        self.assertNotIn('loop_start_segment', recipe.read_text())
        self.assertEqual(json.loads(output.getvalue())['frames'], length)
        expected = [[0, 0] for i in range(length)]
        switch_len = 48 * duration
        switch_at = sync + (switch_len if model == 'start' else 0)
        for k, origin in enumerate(origins):
            # E=7200, X=21600, T=33600, P=14400. The incoming linear
            # ramp lasts 4800 frames. Repeat out is cosine, switch out cubic.
            fade_in = 2400 if internal == 'end' else 7200
            fade_out = 21600 if internal == 'end' else 27600
            for j, (left, right) in enumerate(self.a):
                i = j + origin
                if i >= length:
                    break
                # The PCM16 source is truncated toward zero at each
                # independent gain stage (pinned decoder's src/base/sbuf.c).
                if k:
                    gain = min(1., max(0., (j-fade_in)/4800))
                    left, right = int(gain*left), int(gain*right)
                if k in exits and j >= fade_out:
                    gain = math.cos(math.pi * (j-fade_out)/24000)
                    left, right = int(gain*left), int(gain*right)
                if k in switched and i >= switch_at:
                    gain = 1. - min(1., (i-switch_at)/switch_len)**3
                    # Tiny cubic losses near unity round back to the same
                    # float32 value before conversion on each voice.
                    left = int(c_float(gain*left).value)
                    right = int(c_float(gain*right).value)
                expected[i][0] += left
                expected[i][1] += right
        for i, (left, right) in enumerate(self.b, sync):
            expected[i][0] += left
            expected[i][1] += right

        def check(file, pos):
            got = read_pcm(file)
            self.assertEqual(len(got), len(expected)-pos)
            peak = max(abs(a-b) for frame, ref in zip(got, expected[pos:]) for a,b in zip(frame, ref))
            self.assertLessEqual(peak, 1, (name, pos))

        out = self.root / 'render.wav'
        for pos in sorted({0, origins[-1]-1, origins[-1], sync-1, sync, sync+1,
                           switch_at+switch_len//2, switch_at+switch_len-1, length-1}):
            flags = ['-r'] if not pos else ['-k', str(pos)]
            if pos == sync:
                flags = ['-k', str(length-1), '-K', str(pos), '-B', '73']
            subprocess.run([CLI, '-i', *flags, '-o', str(out), str(recipe)],
                           check=True, timeout=30, capture_output=True)
            check(out, pos)
            if not pos:
                check(Path(str(out)+'.reset.wav'), 0)

    def test_live_three_sources_and_external_ending(self):
        # The third copy is already in pre-entry and the first still fading.
        self.compare('live', 14200, 200, 'restart', 'live', 31200, 38400,
                     [0, 14400, 28800], [0], [0, 1, 2])

    def test_independent_tail_outlasts_both_switch_and_outro(self):
        self.compare('tails', 14400, 0, 'continuous', 'tails', 26400, 33600,
                     [0, 14400], [0], [1], duration=50)

    def test_running_starts_another_pre_entry_during_fade(self):
        self.compare('running', 14400, 0, 'continuous', 'running', 26400, 33600,
                     [0, 14400, 28800], [0], [0, 1, 2])

    def test_exact_boundary_and_independent_offsets(self):
        self.compare('at-exit', 14200, 199, 'restart', 'live', 21600, 36000,
                     [0, 14400], [], [0, 1], model='start')
        self.compare('late-internal', 14400, 0, 'restart', 'running', 31200, 38400,
                     [0, 14400, 28800], [0, 1], [0, 1, 2], internal='start')

    def test_partition_does_not_restart_envelopes(self):
        # Beat 50 of the continuous clock. The final window starts inside
        # both a repeat fade and the outgoing switch envelope.
        self.compare('split', 33*14400, 0, 'continuous', 'running', 487200, 494400,
                     range(0, 35*14400, 14400), range(33), [32, 33, 34])
