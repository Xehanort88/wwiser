"""Only validated clip-relative graphs can cross a raw source boundary."""
import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from test_music_auto import leaf, manifest
from test_music_clips import media, segment
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as auto
from wwiser.generator.txtp.hnode_misc import NodeConfig, NodeSound
from wwiser.generator.txtp.wtxtp_tree import TxtpNode


def captured(*graphs, duration=2, play=0, begin=0, end=2, version=135, mid=1):
    """Use the real clip capture and legacy envelope conversion. Points use ms."""
    sound = NodeSound()
    sound.clip = True
    sound.fsd, sound.fpa, sound.fbt, sound.fet = duration, play, begin, end
    sound.source = NS(tid=mid, nsrc=None, version=version, extension='wem',
                      plugin_id=None, plugin_external=False, plugin_wmid=False)
    sound.automations = [NS(type=kind, points=[
        NS(time=t/1000, value=v, interp=i) for t, v, i in points]) for kind, points in graphs]
    config = NodeConfig()
    config.segment_id = 1
    node = TxtpNode(None, config, sound=sound)
    return w.capture(node, include_segment=True)['tree']['clip']


def fade_out(end=4):
    return 4, [(0, 1, 9), (1, 1, 4), (end, 0, 9)]


class RepeatAutomationTests(unittest.TestCase):
    def prepare(self, c):
        return w.prepare(segment(c, duration=4, entry=0, exit=3), {1: media(1, 96, 48000)})

    def test_graph_identity_survives_capture_and_window_cut(self):
        c = captured(fade_out())
        self.assertEqual(c['repeat_tracks'], [dict(kind='out', first=0, last=.004, count=1)])
        original = copy.deepcopy(c)
        s = self.prepare(c)
        chunks, _ = w.compile_windows([[(s, 75, 150, 7)]])
        spans, _ = chunks[0]
        self.assertEqual([(p['clip_elapsed'], p['transition_source_start'], lo, hi, pad)
                          for p, lo, hi, pad in spans], [(75, 75, 75, 96, 7), (96, 0, 0, 54, 28)])
        self.assertEqual(c, original)
        self.assertNotIn('repeat_tracks', captured(fade_out(2), end=0))

    def test_absolute_point_rounding_avoids_a_gap(self):
        graph = 0, [(0, 0, 4), (.6/48, -.25, 4), (2.2/48, -.5, 4), (4, 0, 9)]
        s = self.prepare(captured(graph))
        group, = s['clips'][0]['clip_groups']
        self.assertEqual([(e['time1'], e['time2']) for e in group], [(0, 1), (1, 1), (2, 190)])

    def test_reject_missing_or_ambiguous_graphs(self):
        good = captured(fade_out())
        bad = [captured(fade_out(2)), captured(fade_out(), fade_out()),
               captured((0, [(0, 0, 9), (4, -.5, 9)])),
               captured((3, [(0, 0, 4), (0, 1, 9)])),
               captured((1, [(0, 0, 4), (4, 1, 9)])),
               captured((3, [(0, 0, 4), (.001, 1, 9)])),
               captured((0, [(0, 0, 4), (4, 0, 9)])),
               captured((2, [(0, 0, 4), (4, 1, 9)]), version=100),
               dict(good, repeat_tracks=[]), dict(good, automation=False),
               dict(good, envelopes=[]), dict(good, envelopes=good['envelopes']*2)]
        for c in bad:
            with self.subTest(clip=c), self.assertRaises(ValueError):
                self.prepare(c)
        with self.assertRaises(ValueError):
            w.prepare(segment(good), {1: media(1, 95, 48000)})

    def test_automatic_candidate_and_edit_protection(self):
        c = captured(fade_out(120), duration=100, end=20)
        entry = leaf(1, 0)
        entry['children'][0]['children'][0]['clip'] = c
        m = manifest(entry)
        m['schema'] = 2
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            legacy = directory/'track.txtp'
            legacy.write_text('legacy')
            source = directory/'1.wem'
            source.touch()
            decoder = directory/'decoder'
            decoder.touch()
            generator = auto.AutoOverlap(directory, decoder)
            with patch.object(w, 'probe', return_value=dict(media(1), path=str(source))):
                result = generator.generate(legacy, json.loads(json.dumps(m)))
                self.assertEqual(result['status'], 'generated', result)
                self.assertTrue(result['candidate'])
                self.assertIn('-repeat-candidate-automation-candidate', result['output'])
                target = directory/result['output']
                self.assertIn('#m0^1.0~0.0=T@-1~1+119~-1', target.read_text())
                self.assertEqual(generator.generate(legacy, m)['status'], 'unchanged')
                target.write_text('my edits')
                self.assertEqual(generator.generate(legacy, m)['status'], 'skipped')
                self.assertEqual(target.read_text(), 'my edits')
                self.assertEqual(legacy.read_text(), 'legacy')

    def test_malformed_interval_and_gain_guards(self):
        c = captured((0, [(0, -.75, 4), (1, 0, 4), (4, -.5, 9)]))
        for changes in (dict(time1=.0005), dict(time1=.002), dict(vol1=.25),
                        dict(vol2=float('nan')), dict(vol2=3)):
            broken = copy.deepcopy(c)
            broken['envelopes'][1].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.prepare(broken)
        unsupported = captured(fade_out())
        unsupported['envelopes'][0]['shape'] = 'unknown'
        with self.assertRaises(ValueError):
            w.txtp([[(self.prepare(unsupported), 0, 192, 0)]], 'out.txtp')
