import unittest
from collections import Counter
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_clips as c
from test_music_overlap import rule, seg
from test_music_clips import clip, media, segment


class RepeatTests(unittest.TestCase):
    def test_positive_extension(self):
        s = w.prepare(segment(clip(1,end=21)),{1:media(1)})
        spans, tail = c.expand(w.schedule([s],[rule()])[0])
        self.assertEqual([(lo,hi,pad) for _,lo,hi,pad in spans],[(0,100,0),(0,20,100)])
        self.assertEqual(tail,0)

    def test_negative_begin(self):
        s = w.prepare(segment(clip(1,play=20,begin=-20)),{1:media(1)})
        spans, tail = c.expand(w.schedule([s],[rule()])[0])
        self.assertEqual([(lo,hi,pad) for _,lo,hi,pad in spans],[(80,100,0),(0,100,20)])
        self.assertEqual(tail,0)

    def test_repeat_intersection(self):
        s = w.prepare(segment(clip(1,play=210,begin=-210,end=230),duration=540,exit=500),{1:media(1)})
        spans, tail = c.expand([(s,195,525,7)])
        for t in range(7,337):
            active=[lo+t-pad for _,lo,hi,pad in spans if pad<=t<pad+hi-lo]
            self.assertEqual(active,[(195+t-7-210)%100])
        self.assertEqual(tail,0)

    def test_mismatched_repeat_duration(self):
        with self.assertRaises(ValueError):
            w.prepare(segment(clip(1,end=1,duration=99)),{1:media(1)})

    def test_large_sequence_partitions(self):
        items=[seg(i+1,t=100,e=0,x=100,begin=0,samples=100) for i in range(60)]
        windows=w.schedule(items,[rule()]); chunks,_=w.compile_windows(windows)
        self.assertEqual(len(chunks),60)
        self.assertTrue(all(len(s)==1 and tail==0 for s,tail in chunks))
        self.assertEqual(w.txtp(windows,'out.txtp').count('#i #B 100 #r 0'),60)

    def test_partition_loop_indices_and_sample_grid(self):
        items=[seg(i+1,t=12,e=0,x=10,begin=0,samples=12) for i in range(40)]
        # Segment cut: a long partitioned startup (the earliest repeat here
        # is only 2 samples in).
        windows=w.schedule(items,[rule()],True,earliest=False)
        chunks, start=w.compile_windows(windows)
        self.assertGreater(start,2)
        text=w.txtp(windows,'out.txtp',True)
        self.assertIn('loop_start_segment = %d'%start,text)
        self.assertIn('loop_end_segment = %d'%len(chunks),text)
        def at(spans,t):
            return Counter((s['id'],lo+t-p) for s,lo,hi,p in spans if p<=t<p+hi-lo)
        for window, parts in zip(windows,(chunks[:start-1],chunks[start-1:])):
            time=0
            for spans,tail in parts:
                duration=max((hi-lo+p for _,lo,hi,p in spans),default=0)+tail
                for t in range(duration): self.assertEqual(at(spans,t),at(window,time+t))
                time+=duration
            self.assertEqual(time,max(hi-lo+p for _,lo,hi,p in window))

    def test_silent_window_in_nonempty_recipe(self):
        s=w.prepare(segment(clip(1,end=-90)),{1:media(1)})
        text=w.txtp([[(s,0,10,0)],[(s,20,100,0)]],'out.txtp',True)
        self.assertIn('?.silence #i #b 80',text)
        with self.assertRaises(ValueError): w.txtp([[(s,20,100,0)]],'out.txtp')
