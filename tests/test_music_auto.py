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

    def test_reject_unsupported(self):
        for m in (manifest(node(type='SS',children=[leaf(1)])),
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
