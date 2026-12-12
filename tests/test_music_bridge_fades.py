"""Explicit bridge fade planning; ordinary automatic recipes remain conservative."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wwiser.generator.txtp import wmusic_bridges as b, wmusic_fades as f, wmusic_overlap as w, wmusic_auto as a
from test_music_bridges import brule, inputs
from test_music_overlap import rule
from test_music_clips import media
from test_music_auto import manifest, leaf, node


class BridgeFadeTests(unittest.TestCase):
    def prepare(self,items,rules,records,loop=False,start=0,model='end'):
        items,rules,start,used=b.plan(items,rules,loop,start,records,fade_model=model)
        prepared=[b.prepare(s,{1:media(1,100),2:media(2,100),3:media(3,40)}) for s in items]
        return f.schedule(prepared,rules,loop,model,start,allow_zero_bridge=used)

    def test_four_fades_zero_core_and_identity(self):
        items,records=inputs()
        r=brule(fade_in=[10,0,4],fade_out=[10,10,4])
        r.update(source_fade=[10,10,4],dest_fade=[10,0,4])
        before=copy.deepcopy((items,records,r))
        spans=self.prepare(items,[r],records)[0]
        self.assertEqual([s[1:] for s in spans],[(0,90,0),(0,20,70),(0,100,70)])
        src,bridge,dst=[s for s,*_ in spans]
        self.assertEqual((bridge['bank'],bridge['segment_id'],bridge['e'],bridge['x']),(1,3,10,10))
        self.assertEqual(src['transition_fade'],(80,10,'T'))
        self.assertEqual(bridge['transition_fade_in'],(0,10,'T'))
        self.assertEqual(bridge['transition_fade'],(10,10,'T'))
        self.assertEqual(dst['transition_fade_in'],(0,10,'T'))
        self.assertEqual(bridge['incoming_authored_rule'],0)
        self.assertEqual(bridge['outgoing_authored_rule'],0)
        self.assertEqual((items,records,r),before)
        with self.assertRaises(ValueError): b.plan(items,[r],False,0,records)

    def test_pre_only_zero_core_fades_and_disabled_ranges(self):
        items,records=inputs()
        r=brule(post=False,fade_in=[5,-5,4],fade_out=[5,0,4])
        spans=self.prepare(items,[r],records)[0]
        self.assertEqual(spans[1][1:],(0,10,70))
        self.assertEqual(spans[1][0]['transition_fade'],(5,5,'T'))
        for bad in (brule(pre=False,fade_in=[10,0,4]),
                    brule(post=False,fade_out=[10,10,4]),
                    brule(pre=False,post=False,fade_in=[1,0,4])):
            with self.assertRaises(ValueError): self.prepare(items,[bad],records)

    def test_positive_core_wrap_bridge_and_prefix(self):
        items,records=inputs(False)
        wrap=brule(2,2,fade_in=[10,0,4],fade_out=[10,10,4])
        direct=rule((1,),(2,),dest_fade=[5,0,4])
        windows=self.prepare(items,[direct,wrap],records,True,1)
        self.assertEqual(max(e-b+p for _,b,e,p in windows[1]),90)
        self.assertTrue(any(s.get('_bridge') for s,*_ in windows[1]))
        self.assertTrue(all(s['segment_id']!=1 for s,*_ in windows[1]))

    def test_registry_round_trip_and_ambiguity(self):
        items,records=inputs()
        records[1,3][0]['bank']=1
        data=b.registry_data(records)
        self.assertEqual(b.load_registry(json.loads(json.dumps(data))),records)
        r=brule(fade_in=[10,0,4])
        for bad in ({}, {(1,3):[records[1,3][0],None]}):
            with self.assertRaises(ValueError): self.prepare(items,[r],bad)
        with self.assertRaises(ValueError):
            b.load_registry(dict(schema=1,bridges=data['bridges']*2))
        data['bridges'][0]['variants'][0]['bank']=2
        with self.assertRaises(ValueError): b.load_registry(data)

    def test_auto_registry_and_manual_cli(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch()
            for i in (1,2,3): (root/('%d.wem'%i)).touch()
            m=manifest(leaf(1),leaf(2)); m['schema']=2
            m['tree']['rules']=[brule(fade_in=[10,0,4],fade_out=[10,10,4])]
            tr=leaf(3)['children'][0];tr.update(duration=120,entry=10,exit=10)
            auto=a.AutoOverlap(root,root/'decoder')
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            legacy=root/'Track.txtp'; legacy.write_text('legacy')
            with patch.object(w,'probe',side_effect=probe):
                self.assertEqual(auto.write(legacy,m)['status'],'deferred')
                auto.register_bridge(dict(schema=2,tree=node(children=[tr])),3)
                # Automatic mode renders the bridge's own fades (split model).
                self.assertEqual(auto.finish(root)['counts'],{'generated':1})
                text=(root/'Track.overlap-fade-candidate-bridge-candidate.txtp').read_text()
                self.assertIn('#m0^0.0~1.0=T',text)
                self.assertIn('#m0^1.0~0.0=T',text)
                registry=root/'!music-overlap-bridges.json'
                self.assertTrue(registry.is_file())
                manifest_path=root/'playlist.json'; manifest_path.write_text(json.dumps(m))
                target=root/'Track-bridge-fade-candidate.txtp'
                args=['wmusic_overlap',str(manifest_path),'--playlist','9','--segments','1','2',
                      '--media-dir',str(root),'--cli',str(root/'decoder'),'--output',str(target),
                      '--fade-offset-model','end','--bridge-records',str(registry)]
                with patch('sys.argv',args):
                    w.main()
                    self.assertIn('Experimental bridge fade anchors',target.read_text())
                    self.assertIn('#m0^0.0~1.0=T',target.read_text())
                    self.assertIn('#m0^1.0~0.0=T',target.read_text())
                    with self.assertRaises(SystemExit): w.main()
                self.assertEqual(legacy.read_text(),'legacy')
                stale=dict(m,issues=['different render'])
                with self.assertRaises(ValueError):
                    b.load_registry(json.loads(registry.read_text()),stale)
                # A subsequent run with no transition captures must not
                # silently leave the old registry usable in this directory.
                a.AutoOverlap(root,root/'decoder').finish(root)
                self.assertEqual(b.load_registry(json.loads(registry.read_text())),{})
                with self.assertRaises(ValueError):
                    b.load_registry(json.loads(registry.read_text()),m)


    def test_zero_fade_conflicting_rule_order_explicit_cli(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch()
            for i in (1,2,3): (root/('%d.wem'%i)).touch()
            m=manifest(leaf(1),leaf(2)); m['schema']=2
            m['tree']['rules']=[rule(),brule()]
            tr=leaf(3)['children'][0];tr.update(duration=120,entry=10,exit=10)
            auto=a.AutoOverlap(root,root/'decoder')
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            legacy=root/'Track.txtp'; legacy.write_text('legacy')
            with patch.object(w,'probe',side_effect=probe):
                self.assertEqual(auto.write(legacy,m)['status'],'deferred')
                auto.register_bridge(dict(schema=2,tree=node(children=[tr])),3)
                # The bridge row overrides the pinned Any -> Any default row.
                self.assertEqual(auto.finish(root)['counts'],{'generated':1})
                automatic=(root/'Track.overlap-bridge-candidate.txtp').read_text()
                self.assertIn('3.wem',automatic)
                registry=root/'!music-overlap-bridges.json'
                manifest_path=root/'playlist.json'; manifest_path.write_text(json.dumps(m))
                target=root/'Track-manual-bridge-candidate.txtp'
                args=['wmusic_overlap',str(manifest_path),'--playlist','9','--segments','1','2',
                      '--media-dir',str(root),'--cli',str(root/'decoder'),'--output',str(target),
                      '--bridge-records',str(registry)]
                with patch('sys.argv',args+['--bridge-rule-order','last-serialized']):
                    w.main()
                recipe=target.read_text()
                self.assertIn('last serialized matching rule hypothesis',recipe)
                self.assertIn('3.wem',recipe)
                self.assertNotIn('#m0^',recipe)
                self.assertEqual(legacy.read_text(),'legacy')
            # Specific row first: neither row is the pinned default, refuse.
            m['tree']['rules']=[brule(),rule()]
            auto=a.AutoOverlap(root,root/'decoder')
            with patch.object(w,'probe',side_effect=probe):
                (root/'Track.overlap-bridge-candidate.txtp').unlink()
                auto.write(legacy,m)
                auto.register_bridge(dict(schema=2,tree=node(children=[tr])),3)
                self.assertEqual(auto.finish(root)['counts'],{'skipped':1})
        items,records=inputs()
        r=brule(fade_out=[10,10,4])
        with self.assertRaises(ValueError):
            b.plan(items,[rule(),r],False,0,records,last_match=True)
