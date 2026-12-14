import unittest
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f
from test_music_overlap import seg, rule


class FadeTests(unittest.TestCase):
    def test_explicit_models_and_precedence(self):
        a,b=seg(),seg(2)
        rules=[rule(),rule((1,),(2,),source_fade=[10,10,7])]
        with self.assertRaises(ValueError): w.schedule([a,b],rules)
        end=f.schedule([a,b],rules,False,'end')[0]
        start=f.schedule([a,b],rules,False,'start')[0]
        self.assertEqual(end[0][0]['transition_fade'],(100,10,'P'))
        self.assertEqual(start[0][0]['transition_fade'],(110,10,'P'))
        self.assertEqual((end[0][2],start[0][2]),(110,120))
        self.assertEqual(end[1],start[1])
        self.assertNotIn('transition_fade',a)
        self.assertNotIn('transition_fade',end[1][0])

    def test_self_loop_raw_clock(self):
        s=seg(); rules=[rule(source_fade=[10,10,7])]
        windows=f.schedule([s],rules,True,'end',earliest=False)
        txt=w.txtp(windows,'out.txtp',True)
        self.assertIn('#m0^1.0~0.0=P@-1~105+10~-1',txt)
        self.assertIn('group = -S1 #r 95',txt)
        self.assertEqual(txt.count('#m0^1.0~0.0=P@-1~105+10~-1'),3)
        self.assertIn('loop_start_segment = 2',txt)
        # Earliest repeat at sample 30: the fade keeps its raw-clock anchor
        # on every piece, including the one cut at the loop start.
        txt=w.txtp(f.schedule([s],rules,True,'end'),'out.txtp',True)
        self.assertEqual(txt.count('#m0^1.0~0.0=P@-1~105+10~-1'),3)
        self.assertIn('#B 115 #m0^1.0~0.0=P@-1~105+10~-1\ngroup = -S1 #r 25',txt)
        self.assertIn('loop_start_segment = 2',txt)

    def test_unsupported(self):
        for kw in (dict(source_fade=[0,10,7]),dict(source_fade=[10,100,7]),dict(source_fade=[10,-20,7]),dict(source_fade=[10,10,9]),dict(bridge=1,source_fade=[10,10,7]),dict(dest_fade=[15,0,4],source_fade=[10,10,7])):
            with self.assertRaises(ValueError): f.schedule([seg()],[rule(**kw)],True,'end')
        text=w.txtp(f.schedule([seg(gain_db=-3)],[rule(source_fade=[10,10,7])],True,'end'),'out.txtp',True)
        self.assertIn('#v -3dB\ngroup = -S1 #i #m0^1.0~0.0=P',text)
        with self.assertRaises(ValueError): f.schedule([seg()],[rule(source_fade=[10,10,7]),rule((0,),(1,))],True,'end')

    def test_finite_destination_and_source(self):
        a,b=seg(),seg(2)
        rules=[rule(source_fade=[10,10,4],dest_fade=[10,0,4])]
        windows=f.schedule([a,b],rules,False,'end')
        self.assertEqual(windows[0][0][0]['transition_fade'],(100,10,'T'))
        self.assertEqual(windows[0][1][0]['transition_fade_in'],(0,10,'T'))
        self.assertNotIn('transition_fade_in',b)
        text=w.txtp(windows,'out.txtp')
        self.assertIn('#m0^1.0~0.0=T@-1~105+10~-1',text)
        self.assertIn('#m0^0.0~1.0=T@-1~5+10~-1',text)

    def test_destination_only_and_separate_gain_stage(self):
        a,b=seg(),seg(2,gain_db=-6)
        windows=f.schedule([a,b],[rule(dest_fade=[10,0,4])],False,'start')
        text=w.txtp(windows,'out.txtp')
        self.assertIn('#v -6dB\ngroup = -S1 #i #m0^0.0~1.0=T@-1~15+10~-1',text)
        with self.assertRaises(ValueError):
            f.schedule([a,b],[rule(pre=False,dest_fade=[10,0,4])],False,'end')
