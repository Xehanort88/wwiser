import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wwiser.generator.txtp import wmusic_auto as a
from wwiser.generator.txtp import wmusic_overlap as w
from test_music_overlap import rule


def node(**kw):
    n = dict(type='N', bank=1, playlist=None, segment=None, duration=None,
             entry=None, exit=None, loop=None, gain=0, delay=0, dynamic=False,
             event=False, switch=False, children=[])
    n.update(kw)
    return n


def leaf(sid, count=1):
    clip = dict(media=sid, extension='wem', play=0, begin=0, end=0,
                duration=120, automation=False, unsupported=False)
    return node(loop=count, children=[node(segment=sid, duration=120,
                entry=10, exit=100, children=[node(clip=clip)])])


def manifest(*children):
    return dict(schema=1, tree=node(playlist=9, rules=[rule()],
                children=[node(type='SC', loop=1, children=list(children))]))


class AutoTests(unittest.TestCase):
    def test_intro_loop(self):
        self.assertEqual(a.discover(manifest(leaf(1), leaf(2, 0))), (9,[1,2],1,False))

    def test_finite_counts(self):
        self.assertEqual(a.discover(manifest(leaf(1,2), leaf(2))), (9,[1,1,2],None,False))

    def test_repeat_group(self):
        g = node(type='SC',loop=0,children=[leaf(2),leaf(3)])
        self.assertEqual(a.discover(manifest(leaf(1),g)),(9,[1,2,3],1,False))

    def test_random_explicit(self):
        m = manifest(leaf(1),node(type='RC',loop=0,children=[leaf(1),leaf(1),leaf(2)]))
        with self.assertRaises(ValueError): a.discover(m)
        self.assertEqual(a.discover(m,True),(9,[1,1,1,2],1,True))

    def test_entries_after_infinite_loop_are_unreachable(self):
        # A playlist never leaves an infinite loop: later entries never play.
        self.assertEqual(a.discover(manifest(leaf(1,0),leaf(2))), (9,[1],0,False))
        g = node(type='SC',loop=0,children=[leaf(2),leaf(3)])
        self.assertEqual(a.discover(manifest(leaf(1),g,leaf(4))), (9,[1,2,3],1,False))

    def test_empty_sibling_branches_are_ignored(self):
        m = manifest(leaf(1), leaf(2, 0))
        m['tree'] = node(type='L', children=[node(), m['tree'], node(type='L', delay=5)])
        self.assertEqual(a.discover(m), (9,[1,2],1,False))
        rules, items = w.select(m, 9, [1, 2])
        self.assertEqual([s['id'] for s in items], [1, 2])
        # A second branch with content is still a parallel arrangement.
        m['tree']['children'][0] = node(children=[node(segment=7, children=[])])
        with self.assertRaises(ValueError): a.discover(m)

    def test_sequence_step_groups(self):
        # One child per play of the group, each loop is a play.
        once = node(type='SS',loop=1,children=[leaf(2),leaf(3)])
        self.assertEqual(a.discover(manifest(leaf(1),once,leaf(4,0))),(9,[1,2,4],2,False))
        twice = node(type='SS',loop=3,children=[leaf(2),leaf(3)])
        self.assertEqual(a.discover(manifest(twice)),(9,[2,3,2],None,False))
        cycle = node(type='SS',loop=0,children=[leaf(2),leaf(3),leaf(4)])
        self.assertEqual(a.discover(manifest(leaf(1),cycle)),(9,[1,2,3,4],1,False))
        # The position is kept between plays of the parent, so the period
        # of an infinite parent covers every child of the step group.
        inner = node(type='SS',loop=1,children=[leaf(2),leaf(3)])
        outer = node(type='SC',loop=0,children=[leaf(1),inner])
        self.assertEqual(a.discover(manifest(outer)),(9,[1,2,1,3],0,False))
        # An infinitely looping child traps the step group: its first play
        # never returns, so later plays and children are unreachable.
        trap = node(type='SS',loop=0,children=[leaf(2,0),leaf(3)])
        self.assertEqual(a.discover(manifest(trap)),(9,[2],0,False))
        trap = node(type='SS',loop=1,children=[leaf(2,0),leaf(3)])
        self.assertEqual(a.discover(manifest(leaf(1),trap)),(9,[1,2],1,False))

    def test_step_choice_report(self):
        def step(*kids):
            found={}; a.discover(manifest(*kids),report=found); return found.get('step',False)
        self.assertTrue(step(leaf(1),node(type='SS',loop=0,children=[leaf(2),leaf(3)])))
        self.assertFalse(step(leaf(1),node(type='SS',loop=0,children=[leaf(2)])))
        # A step group after an infinite loop is never reached.
        self.assertFalse(step(leaf(1,0),node(type='SS',loop=1,children=[leaf(2),leaf(3)])))

    def test_empty_playlist_items_play_nothing(self):
        empty = node(loop=1, playlist_item=5)
        g = node(type='RS',loop=1,children=[leaf(2),empty])
        loop = node(type='SC',loop=0,children=[leaf(1),g])
        self.assertEqual(a.discover(manifest(loop),True),(9,[1,2,1],0,True))
        self.assertEqual(a.discover(manifest(leaf(1),empty,leaf(2,0))),(9,[1,2],1,False))
        for m in (manifest(empty), manifest(leaf(1), node(type='SC',loop=0,children=[empty]))):
            with self.assertRaises(ValueError): a.discover(m)
        # Without the playlist item marker an empty node is still refused.
        with self.assertRaises(ValueError): a.discover(manifest(leaf(1),node(loop=1),leaf(2,0)))

    def test_random_step_needs_ordered_audition(self):
        g = node(type='RS',loop=0,children=[leaf(2),leaf(3)])
        with self.assertRaises(ValueError): a.discover(manifest(leaf(1),g))
        self.assertEqual(a.discover(manifest(leaf(1),g),True),(9,[1,2,3],1,True))
        g = node(type='RS',loop=1,children=[leaf(2),leaf(3)])
        self.assertEqual(a.discover(manifest(g,leaf(4,0)),True),(9,[2,4],1,True))

    def test_reject_unsupported(self):
        for m in (manifest(node(type='SS',children=[])),
                  manifest(node(type='L',children=[leaf(1),leaf(2)])),
                  manifest(node(loop_range=[1,2],children=[leaf(1)]))):
            with self.assertRaises(ValueError): a.discover(m)

    def test_batch_output_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'1.wem').touch(); (root/'2.wem').touch(); (root/'decoder').touch()
            legacy=root/'Track.txtp'; legacy.write_text('legacy')
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            with patch.object(a.overlap,'probe',side_effect=probe) as mock:
                auto=a.AutoOverlap(root,root/'decoder'); m=manifest(leaf(1),leaf(2,0))
                self.assertEqual(auto.write(legacy,m)['status'],'generated')
                self.assertEqual(auto.write(legacy,m)['status'],'unchanged')
                self.assertEqual(mock.call_count,2)
                target=root/'Track.overlap.txtp'; self.assertIn('loop_start_segment = 2',target.read_text())
                target.write_text('user edit')
                self.assertEqual(auto.write(legacy,m)['status'],'skipped')
                self.assertEqual(target.read_text(),'user edit'); self.assertEqual(legacy.read_text(),'legacy')
                self.assertEqual(json.loads(Path(str(legacy)+'.overlap-result.json').read_text())['status'],'skipped')

    def test_media_mapping_and_ambiguity(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'sub').mkdir(); (root/'1.wem').touch(); (root/'sub'/'1.wem').touch(); (root/'decoder').touch(); (root/'named.wem').touch()
            auto=a.AutoOverlap(root,root/'decoder'); clip=dict(media=1,extension='wem')
            with self.assertRaises(ValueError): auto.media(clip)
            mapping=root/'map.json'; mapping.write_text('{"1":"named.wem"}')
            with patch.object(a.overlap,'probe',return_value={'samples':120}) as mock:
                auto=a.AutoOverlap(root,root/'decoder',media_map=mapping); auto.media(clip)
                self.assertEqual(mock.call_args.args[1].resolve(),(root/'named.wem').resolve())
