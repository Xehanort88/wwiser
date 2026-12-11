import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from wwiser.generator.txtp import wmusic_bridges as b, wmusic_overlap as w, wmusic_auto as a
from test_music_overlap import rule
from test_music_auto import manifest, leaf, node
from test_music_clips import segment, clip, media


def brule(src=1,dst=2,**spec):
    fields=dict(bank=1,pre=True,post=True,fade_in=[0,0,4],fade_out=[0,0,4])
    fields.update(spec)
    return rule((src,),(dst,),bridge=3,bridge_spec=fields)


def inputs(zero=True):
    s1=segment(clip(1,duration=100),id=1,duration=100,entry=0,exit=80)
    s2=segment(clip(2,duration=100),id=2,duration=100,entry=10,exit=90)
    tr=segment(clip(3,duration=40),id=3,duration=40,entry=10,exit=10 if zero else 20)
    return [s1,s2],{(1,3):[tr]}


class BridgeTests(unittest.TestCase):
    def windows(self,zero=True,loop=False,pre=True,post=True):
        items,records=inputs(zero)
        rules=[brule(pre=pre,post=post)]
        if loop:
            rules.append(rule((2,),(1,)))
        items,rules,start,used=b.plan(items,rules,loop,0,records)
        self.assertTrue(used)
        prepared=[b.prepare(s,{1:media(1,100),2:media(2,100),3:media(3,40)}) for s in items]
        return w.schedule(prepared,rules,loop,start,allow_zero_bridge=True)

    def test_zero_and_positive_core(self):
        for zero in (True,False):
            spans=self.windows(zero)[0]
            self.assertEqual([(lo,hi,pad) for _,lo,hi,pad in spans],
                             [(0,100,0),(0,40,70),(0,100,70 if zero else 80)])
            self.assertEqual(spans[1][0]['x']-spans[1][0]['e'],0 if zero else 10)

    def test_bridge_flags(self):
        self.assertEqual([s[1:] for s in self.windows(False,pre=False,post=False)[0]],
                         [(0,100,0),(10,20,80),(0,100,80)])
        with self.assertRaises(ValueError): self.windows(True,pre=False,post=False)

    def test_periodic_bridge(self):
        for zero in (True,False):
            windows=self.windows(zero,True)
            self.assertEqual(max(hi-lo+pad for _,lo,hi,pad in windows[1]),160 if zero else 170)
            self.assertTrue(any(s.get('_bridge') for s,*_ in windows[1]))

    def test_ambiguity_and_missing(self):
        items,records=inputs()
        for rules,recs in (([rule(),brule()],records),([brule()],{}),
                           ([brule()],{(1,3):records[1,3]*2}),
                           ([brule(fade_out=[1,0,4])],records)):
            with self.assertRaises(ValueError): b.plan(items,rules,False,0,recs)

    def test_deferred_render_integration(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch()
            for i in (1,2,3): (root/('%d.wem'%i)).touch()
            m=manifest(leaf(1),leaf(2));m['tree']['rules']=[brule()]
            # Transition is rendered separately after the owning playlist.
            tr=leaf(3)['children'][0];tr.update(duration=120,entry=10,exit=10)
            auto=a.AutoOverlap(root,root/'decoder')
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            with patch.object(w,'probe',side_effect=probe):
                self.assertEqual(auto.write(root/'Track.txtp',m)['status'],'deferred')
                auto.register_bridge(dict(schema=2,tree=node(children=[tr])),3)
                summary=auto.finish(root)
                self.assertEqual(summary['counts'],{'generated':1})
                self.assertTrue((root/'Track.overlap-bridge-candidate.txtp').exists())
