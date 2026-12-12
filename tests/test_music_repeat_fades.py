"""Continuous segment fade coordinates through raw-source wraps."""
import copy
import unittest
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_clips as c, wmusic_fades as f
from test_music_clips import clip, media, segment
from test_music_overlap import rule


class RepeatFadeTests(unittest.TestCase):
    def test_negative_begin_and_positive_extension_piece_clocks(self):
        s=w.prepare(segment(clip(1,play=37,begin=-30,end=200),
                            duration=340,entry=10,exit=300),{1:media(1)})
        s.update(transition_fade_in=(10,220,'T'),transition_fade=(200,120,'T'))
        before=copy.deepcopy(s)
        spans,tail=c.expand([(s,20,320,4)])
        self.assertEqual(tail,0)
        for item,lo,hi,pad in spans:
            for i in range(hi-lo):
                q=20+pad-4+i
                self.assertEqual(lo+i,(q-37)%100)
                self.assertEqual(item['transition_clip_start']+lo+i-item['transition_source_start'],q)
            self.assertEqual(item['transition_fade_in'],(10,220,'T'))
            self.assertEqual(item['transition_fade'],(200,120,'T'))
        self.assertEqual(s,before)

    def test_partition_keeps_piece_anchors_and_fade_phase(self):
        s=w.prepare(segment(clip(1,play=7,begin=-7,end=400,duration=10),
                            clip(2,play=3,duration=400),
                            duration=400,entry=0,exit=400),
                    {1:media(1,10),2:media(2,400)})
        s['transition_fade_in']=(0,400,'T')
        windows=[[(s,0,400,0)]]
        spans,_=c.expand(windows[0])
        self.assertGreater(len(spans),32)
        parts,_=w.compile_windows(windows)
        p=0
        for chunk,tail in parts:
            length=max((hi-lo+pad for _,lo,hi,pad in chunk),default=0)+tail
            for item,lo,hi,pad in chunk:
                if item.get('repeated'):
                    for i in range(hi-lo):
                        q=p+pad+i
                        self.assertEqual(lo+i,(q-7)%10)
                        self.assertEqual(item['transition_clip_start']+lo+i-item['transition_source_start'],q)
            p+=length
        self.assertEqual(p,400)
        self.assertIn('#m0^0.0~1.0=T@-1~0+400~-1',w.txtp(windows,'out.txtp'))

    def test_unchanged_plain_repetition_and_automation_guard(self):
        s=w.prepare(segment(clip(1,end=20)),{1:media(1)})
        text=w.txtp(w.schedule([s],[rule()]),'out.txtp')
        self.assertEqual(text,('1.wem #i #B 100 #r 0\n'
                              '1.wem #i #B 20 #r 0\n'
                              'group = -S1 #p 100\n'
                              'group = -L2 #@layer-v\nmode = segments\n'))
        env=dict(vol1=1.,vol2=0.,shape='T',time1=.01,time2=.02)
        with self.assertRaises(ValueError):
            w.prepare(segment(clip(1,end=20,automation=True,envelopes=[env])),{1:media(1)})
        with self.assertRaises(ValueError):
            w.schedule([s],[rule(dest_fade=[10,0,4])],True)

    def test_piece_budget_still_enforced(self):
        s=w.prepare(segment(clip(1,duration=1,end=600),duration=601,entry=0,exit=600),
                    {1:media(1,1)})
        s['transition_fade_in']=(0,600,'T')
        with self.assertRaisesRegex(ValueError,'piece budget'):
            w.txtp([[(s,0,601,0)]],'out.txtp')
