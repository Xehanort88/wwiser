"""Occurrence-level unit regressions independent of the generated TXTP."""
import copy
import unittest
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f
from test_music_overlap import seg, rule
from test_music_clips import clip, media, segment


class InstanceTests(unittest.TestCase):
    def test_self_startup_wrap_and_no_mutation(self):
        s=seg()
        before=copy.deepcopy(s)
        r=rule(source_fade=[10,10,4],dest_fade=[10,0,4])
        intro,steady=f.schedule([s],[r],True,'end')
        self.assertEqual(s,before)
        self.assertNotIn('transition_fade_in',intro[0][0])
        self.assertEqual(intro[0][0]['occurrence'],(0,0))
        self.assertEqual(steady[0][0]['occurrence'],(0,0))
        self.assertEqual(steady[-1][0]['occurrence'],(0,1))
        self.assertEqual(steady[-1][0]['transition_fade_in'],(0,10,'T'))
        self.assertEqual(steady[-1][0]['transition_fade'],(100,10,'T'))
        text=w.txtp([intro,steady],'out.txtp',True)
        self.assertIn('#m0^0.0~1.0=T@-1~5+10~-1\ngroup = -S1 #i #m0^1.0~0.0=T@-1~105+10~-1',text)

    def test_finite_middle_has_both(self):
        a,b,c=seg(),seg(2),seg(3)
        r1=rule((1,),(2,),dest_fade=[10,0,4])
        r2=rule((2,),(3,),source_fade=[20,10,4])
        spans=f.schedule([a,b,c],[r1,r2],False,'end')[0]
        self.assertNotIn('transition_fade_in',spans[0][0])
        self.assertNotIn('transition_fade',spans[-1][0])
        self.assertEqual(spans[1][0]['transition_fade_in'],(0,10,'T'))
        self.assertEqual(spans[1][0]['transition_fade'],(90,20,'T'))
        self.assertEqual(spans[1][0]['incoming_rule'],0)
        self.assertEqual(spans[1][0]['outgoing_rule'],1)

    def test_prefix_different_inbound_and_long_fade(self):
        a,b=seg(),seg(2,t=250,samples=255)
        r1=rule((1,),(2,),dest_fade=[180,0,4])
        r2=rule((2,),(2,),dest_fade=[10,0,4])
        intro,steady=f.schedule([a,b],[r1,r2],True,'start',1)
        # B origin 90, first fade ends at local 190: the loop starts at 280,
        # and the steady window uses only the periodic (wrap) variant.
        self.assertEqual(max(e-l+p for _,l,e,p in intro),280)
        self.assertEqual(max(e-l+p for _,l,e,p in steady),90)
        self.assertTrue(all(s['incoming_rule']==1 for s,*_ in steady))
        self.assertNotIn(1,[s['id'] for s,*_ in steady])

    def test_staggered_clip_clock_and_repetition(self):
        s=w.prepare(segment(clip(1,duration=120),clip(2,play=50,duration=60)),
                    {1:media(1,120),2:media(2,60)})
        r=rule(dest_fade=[80,0,4])
        text=w.txtp(f.schedule([s],[r],True,'start'),'out.txtp',True)
        self.assertIn('group = -S1 #p 50\ngroup = -S1 #i #m0^0.0~1.0=T@-1~10+80~-1',text)
        s=w.prepare(segment(clip(1,duration=100,end=20)),{1:media(1)})
        # The first loop occurrence has no incoming fade and a 90-sample
        # periodic window does not include the next occurrence's raw wrap.
        # A finite second occurrence exposes the wrap at local sample 100.
        text=w.txtp(f.schedule([s,s],[r],False,'start'),'out.txtp',False)
        self.assertIn('group = -S1 #p 100\ngroup = -S1 #i #m0^0.0~1.0=T@-1~10+80~-1',text)

    def test_manual_only_and_invalid_boundary(self):
        r=rule(dest_fade=[10,0,4])
        with self.assertRaises(ValueError): w.schedule([seg()],[r],True)
        with self.assertRaises(ValueError): f.schedule([seg()],[r,rule((0,),(1,))],True,'end')
        with self.assertRaises(ValueError): f.schedule([seg()],[r],True,'end',1)

    def test_reused_id_different_neighbours(self):
        a,b,c=seg(bank=42),seg(2,bank=42),seg(3,bank=42)
        rules=[rule((1,),(2,),source_fade=[10,10,4]),
               rule((2,),(1,),dest_fade=[10,0,4]),
               rule((1,),(3,),source_fade=[20,10,4])]
        spans=f.schedule([a,b,a,c],rules,False,'end')[0]
        first,again=spans[0][0],spans[2][0]
        self.assertEqual((first['bank'],first['id']),(again['bank'],again['id']))
        self.assertNotEqual(first['occurrence'],again['occurrence'])
        self.assertNotIn('transition_fade_in',first)
        self.assertEqual(first['transition_fade'],(100,10,'T'))
        self.assertEqual(again['transition_fade_in'],(0,10,'T'))
        self.assertEqual(again['transition_fade'],(90,20,'T'))
        self.assertNotIn('transition_fade',a)

    def test_source_only_reference_form_unchanged(self):
        windows=f.schedule([seg()],[rule(source_fade=[10,10,7])],True,'end',earliest=False)
        self.assertEqual(w.txtp(windows,'out.txtp',True),(
            'source1.wem #i #B 95 #m0^1.0~0.0=P@-1~105+10~-1\n'
            'group = -S1 #r 5\n'
            'source1.wem #i #B 115 #m0^1.0~0.0=P@-1~105+10~-1\n'
            'group = -S1 #r 95\n'
            'source1.wem #i #B 95 #m0^1.0~0.0=P@-1~105+10~-1\n'
            'group = -S1 #r 5\n'
            'group = -L2 #@layer-v\n'
            'mode = segments\nloop_start_segment = 2\nloop_end_segment = 2\n'))
