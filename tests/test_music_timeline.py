import random
import unittest
from collections import Counter
from wwiser.generator.txtp import wmusic_overlap as w
from test_music_overlap import rule, seg


def length(spans):
    return max(end-begin+pad for _,begin,end,pad in spans)


def at(spans, time):
    return Counter((s['id'], time-pad+begin) for s,begin,end,pad in spans
                   if pad <= time < pad+end-begin)


class TimelineTests(unittest.TestCase):
    def test_repeat_pair(self):
        a,b = seg(), seg(2, e=20)
        intro, steady = w.schedule([a,b], [rule()], True, earliest=False)
        self.assertEqual((length(intro), length(steady)), (170,170))
        self.assertEqual(at(steady,0), Counter({(2,90):1,(1,0):1}))
        # Earliest repeat: once b's 30-sample tail into the wrap has ended.
        intro2, steady2 = w.schedule([a,b], [rule()], True)
        self.assertEqual((length(intro2), length(steady2)), (30,170))
        self.assertEqual(at(steady2,0), Counter({(1,30):1}))
        self.assertEqual(at(steady2,50), Counter({(1,80):1,(2,0):1}))
        self.assertEqual(at(steady2,140), Counter({(2,90):1,(1,0):1}))
        self.assertEqual(at(steady,80), Counter({(1,80):1,(2,0):1}))

    def test_prefix_and_wrap(self):
        a,b,c = seg(),seg(2),seg(3)
        intro, steady = w.schedule([a,b,c],[rule()],True,1)
        # The loop starts once the prefix (and its post-exit) has ended: from
        # sample 120 on, the output repeats every 180 samples.
        self.assertEqual((length(intro),length(steady)),(120,180))
        self.assertNotIn(1,[s['id'] for s,*_ in steady])
        self.assertEqual(at(steady,0),Counter({(2,30):1}))
        self.assertEqual(at(steady,150),Counter({(3,90):1,(2,0):1}))
        # The old cut, at a repeat of the first repeated segment, stays
        # available (and is used when the earliest cut cannot be written).
        old = w.wmusic_timeline.repeating([a,b,c],lambda x,y:(True,True),1,earliest=False)
        self.assertEqual((length(old[0]),length(old[1])),(270,180))

    def test_long_tail(self):
        intro, steady = w.schedule([seg(t=250,samples=255)],[rule()],True,earliest=False)
        self.assertEqual((length(intro),length(steady)),(180,90))
        # Earliest repeat: a pass two periods back would still sound until 160.
        early = w.schedule([seg(t=250,samples=255)],[rule()],True)
        self.assertEqual((length(early[0]),length(early[1])),(160,90))
        self.assertEqual(at(early[1],0),Counter({(1,160):1,(1,70):1}))
        self.assertEqual(at(early[1],20),Counter({(1,180):1,(1,90):1,(1,0):1}))
        self.assertEqual(at(steady,0),Counter({(1,180):1,(1,90):1,(1,0):1}))
        self.assertEqual(at(steady,89),Counter({(1,179):1,(1,89):1}))

    def test_repeats_from_first_sample(self):
        # No tails, no pre-entry: the output repeats from sample 0, so there
        # is no startup segment and the loop covers the whole recipe.
        items=[seg(i+1,t=100,e=0,x=100,begin=0,samples=100) for i in range(2)]
        intro, steady = w.schedule(items,[rule()],True)
        self.assertEqual((intro,length(steady)),([],200))
        self.assertEqual(at(steady,0),Counter({(1,0):1}))
        self.assertEqual(at(steady,150),Counter({(2,50):1}))
        text=w.txtp([intro,steady],'out.txtp',True)
        # A single segment loops fully (vgmstream ignores segment loop points).
        self.assertTrue(text.endswith('group = -L2 #@layer-v\ngroup = -S1 #e\nmode = segments\n'),text)
        # An initial delay needs a startup segment: the segment cut is kept.
        delayed=[dict(items[0],initial_delay=7),items[1]]
        intro, steady = w.schedule(delayed,[rule()],True)
        self.assertEqual((length(intro),length(steady)),(207,200))
        self.assertIn('loop_start_segment = 2',w.txtp([intro,steady],'out.txtp',True))

    def test_wrap_is_resolved(self):
        with self.assertRaises(ValueError):
            w.schedule([seg(),seg(2)],[rule((1,),(2,))],True)
        with self.assertRaises(ValueError):
            w.schedule([seg()],[rule()],True,1)
        with self.assertRaises(ValueError):
            w.schedule([seg(),seg(2)],[rule()],False,1)

    def test_flags_at_seam(self):
        rules=[rule((1,),(2,),pre=False),rule((2,),(1,),post=False)]
        intro, steady=w.schedule([seg(),seg(2)],[*rules],True,earliest=False)
        self.assertEqual(at(steady,0),Counter({(1,0):1,(2,90):1}))
        self.assertEqual(at(steady,10),Counter({(1,10):1}))
        self.assertEqual(at(steady,90),Counter({(1,90):1}))
        self.assertEqual(at(steady,100),Counter({(1,100):1,(2,10):1}))

    def test_samplewise_oracle(self):
        rng=random.Random(2026)
        for _ in range(1000):
            count=rng.randint(1,4)
            items=[seg(i+1,e=rng.randint(0,3),x=rng.randint(5,10),t=rng.randint(11,26),begin=0) for i in range(count)]
            start=rng.randrange(count)
            post=[bool(rng.getrandbits(1)) for s in items]
            pre=[bool(rng.getrandbits(1)) for s in items]
            # Unique IDs ensure each authored edge is unambiguous.
            dest=list(range(2,count+1))+[start+1]
            rules=[rule((i+1,),(dest[i],),post=post[i],pre=pre[i]) for i in range(count)]
            intro, steady=w.schedule(items,rules,True,start)
            a,b=(length(intro) if intro else 0),length(steady)
            self.assertEqual(b,sum(s['x']-s['e'] for s in items[start:]))
            # Independently advance entry-cue time, placing every instance on
            # an absolute sample grid. Compare all startup samples + 3 loops.
            oracle=[Counter() for _ in range(a+3*b)]
            entry=items[0]['e']; idx=0; prev=None
            while entry-max(s['e'] for s in items)<len(oracle):
                s=items[idx]; origin=entry-s['e']
                lo=0 if prev is None or pre[prev] else s['e']
                hi=s['t'] if post[idx] else s['x']
                for t in range(max(0,origin+lo),min(len(oracle),origin+hi)):
                    oracle[t][(s['id'],t-origin)]+=1
                entry+=s['x']-s['e']; prev=idx
                idx=idx+1 if idx+1<count else start
            for t, expected in enumerate(oracle):
                actual=at(intro,t) if t<a else at(steady,(t-a)%b)
                self.assertEqual(actual,expected,(items,start,t))
            # The loop starts at the earliest sample from which the output
            # repeats: the sample just before it does not.
            if a:
                self.assertNotEqual(oracle[a-1],oracle[a-1+b],(items,start))

    def test_automation_group_trim(self):
        env=dict(vol1=1.0,vol2=0.0,shape='p',time1=0.11,time2=0.01)
        s=seg(begin=0,envelopes=[env])
        text=w.txtp(w.schedule([s],[rule()],True,earliest=False),'out.txtp',True)
        self.assertEqual(text.count('#m0^1.0~0.0=p@-1~0.11+0.01~-1'),3)
        self.assertIn('#B 120 #m0^1.0~0.0=p@-1~0.11+0.01~-1\ngroup = -S1 #r 90',text)
        # Source begin trim: the file is trimmed so the curve starts at the
        # first played sample; the window trim stays at group level.
        text=w.txtp(w.schedule([seg(envelopes=[env])],[rule()],True,earliest=False),'out.txtp',True)
        self.assertEqual(text.count('#r 5 #m0^1.0~0.0=p@-1~0.11+0.01~-1'),3)
        self.assertIn('#B 125 #r 5 #m0^1.0~0.0=p@-1~0.11+0.01~-1\ngroup = -S1 #r 90',text)
        with self.assertRaises(ValueError):
            w.envelope_commands([dict(env,shape='?')])

    def test_automation_decimal(self):
        env=dict(vol1=1.0,vol2=0.0,shape='T',time1=0.00001,time2=0.00002)
        self.assertNotIn('e-',w.envelope_commands([env]))


if __name__=='__main__':
    unittest.main()
