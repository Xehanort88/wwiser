import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as a
from wwiser.generator.txtp import wmusic_clips as c
from test_music_overlap import rule
from test_music_auto import node, leaf, manifest


def clip(mid, play=0, begin=0, end=0, duration=100, **kw):
    data = dict(media=mid, extension='wem', play=play, begin=begin, end=end,
                duration=duration, unsupported=False, automation=False)
    data.update(kw)
    return data


def media(mid, samples=100, rate=1000, channels=2):
    return dict(path='%d.wem' % mid, samples=samples, rate=rate, channels=channels)


def segment(*clips, **kw):
    data = dict(id=1, duration=120, entry=10, exit=100, clips=list(clips))
    data.update(kw)
    return data


class ClipTests(unittest.TestCase):
    def test_stagger_and_trim(self):
        s = w.prepare(segment(clip(1), clip(2, play=50, begin=10, end=-20)),
                      {1: media(1), 2: media(2)})
        spans, trailing = c.expand([(s, 40, 110, 5)])
        self.assertEqual([(x['path'], x['begin']+lo, x['begin']+hi, pad)
                          for x, lo, hi, pad in spans],
                         [('1.wem',40,100,5), ('2.wem',10,60,25)])
        self.assertEqual(trailing, 0)

    def test_trailing_silence(self):
        s = w.prepare(segment(clip(1), clip(2, end=-20)), {1:media(1),2:media(2)})
        text = w.txtp(w.schedule([s],[rule()]), 'out.txtp')
        self.assertIn('group = -L2 #@layer-v\ngroup = -S1 #P 20', text)

    def test_loop_crossing_multiple_stems(self):
        s = w.prepare(segment(clip(1, duration=120), clip(2, play=60, duration=60)),
                      {1:media(1,120),2:media(2,60)})
        windows = w.schedule([s],[rule()],True)
        spans, trailing = c.expand(windows[1])
        self.assertEqual(trailing,0)
        self.assertEqual([(x['path'], lo, hi, pad) for x,lo,hi,pad in spans],
                         [('1.wem',90,120,0),('2.wem',30,60,0),
                          ('1.wem',0,90,0),('2.wem',0,30,60)])

    def test_clip_automation_clock(self):
        env = dict(vol1=1.,vol2=0.,shape='T',time1=.05,time2=.05)
        s = w.prepare(segment(clip(1,play=20,automation=True,envelopes=[env])),{1:media(1)})
        text = w.txtp([[(s,40,110,5)]],'out.txtp')
        self.assertIn('#m0^1.0~0.0=T@-1~0.05+0.05~-1\ngroup = -S1 #r 20\ngroup = -S1 #p 5',text)

    def test_reject_repetition_and_mixed_media(self):
        for bad in (clip(2,begin=-1), clip(2,end=1,automation=True,envelopes=[]),
                    clip(2,play=-1), clip(2,duration=95)):
            with self.assertRaises(ValueError):
                w.prepare(segment(clip(1),bad),{1:media(1),2:media(2)})
        with self.assertRaises(ValueError):
            w.prepare(segment(clip(1),clip(2)),{1:media(1),2:media(2,rate=48000)})

    def test_silent_window_rejected(self):
        s = w.prepare(segment(clip(1,end=-80)),{1:media(1)})
        with self.assertRaises(ValueError):
            c.expand([(s,30,100,0)])

    def test_scope_and_auto_candidate(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch()
            for i in (1,2,3): (root/('%d.wem'%i)).touch()
            a1=leaf(1); s=a1['children'][0]; s['type']='L'
            s['children'].append(node(clip=clip(3,play=50,duration=120)))
            m=manifest(a1,leaf(2,0)); legacy=root/'Track.txtp'; legacy.write_text('legacy')
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            with patch.object(w,'probe',side_effect=probe):
                result=a.AutoOverlap(root,root/'decoder').generate(legacy,m)
                self.assertEqual(result['status'],'generated'); self.assertTrue(result['candidate'])
                self.assertTrue((root/'Track.overlap-multiclip-candidate.txtp').exists())
            s['type']='SC'
            with self.assertRaises(ValueError): w.select(m,9,[1,2])

    def test_expanded_layer_budget(self):
        s = w.prepare(segment(*[clip(1)]*33),{1:media(1)})
        with self.assertRaises(ValueError): w.txtp(w.schedule([s],[rule()]),'out.txtp')

    # Realistic lengths at 1 kHz: 100 s clips, so the 10 ms limit (10 samples)
    # applies rather than the 0.1% one (100 samples).
    def test_trimmed_clip_tolerates_small_length_difference(self):
        # Authored length 100000, decoded media 99997: the end trim stops at
        # 80000, inside the decoded media, so the difference is never played.
        long = dict(duration=100000)
        for clips in ((clip(1, end=-20000, **long),),
                      (clip(1, end=-20000, **long), clip(2, end=-20000, **long))):
            s = w.prepare(segment(*clips, duration=80000, exit=70000),
                          {1: media(1, 99997), 2: media(2, 99997)})
            self.assertEqual(s['t'], 80000)
        s = w.prepare(segment(clip(1, end=-20000, **long), duration=80000, exit=70000),
                      {1: media(1, 99997)})
        spans, trailing = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans], [(0, 80000, 0)])
        self.assertEqual(trailing, 0)

    def test_untrimmed_clip_tolerates_slightly_longer_media(self):
        # Authored length 100000, decoded media 100008: the clip stops at
        # 100000, so the eight extra decoded samples are never played.
        long = dict(duration=100000)
        for clips in ((clip(1, **long),), (clip(1, **long), clip(2, **long))):
            s = w.prepare(segment(*clips, duration=100000, exit=90000),
                          {1: media(1, 100008), 2: media(2, 100008)})
            self.assertEqual(s['t'], 100000)
        s = w.prepare(segment(clip(1, **long), duration=100000, exit=90000),
                      {1: media(1, 100008)})
        spans, trailing = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans], [(0, 100000, 0)])
        self.assertEqual(trailing, 0)

    def test_length_difference_still_rejected_when_reachable_or_large(self):
        bad = (
            (clip(1, duration=100000), 99997),             # media ends before the clip does
            (clip(1, duration=100000, end=-2), 99997),     # trimmed end 99998 past media
            (clip(1, duration=100000, end=-20000), 99985), # 15 samples exceeds 10 ms
            (clip(1, duration=100000), 100015),            # 15 samples exceeds 10 ms
            (clip(1, duration=100000, end=1), 99997),      # repeats need an exact length
        )
        # The proportional limit on its own: 3 samples is 3% of a short clip.
        self.assertFalse(c.length_matches(clip(1, duration=100), 103, 1000, w.frames))
        self.assertTrue(c.length_matches(clip(1, duration=100000), 100008, 1000, w.frames))
        for item, samples in bad:
            with self.subTest(clip=item, samples=samples):
                with self.assertRaises(ValueError):
                    w.prepare(segment(item, duration=80000, exit=70000),
                              {1: media(1, samples)})
                with self.assertRaises(ValueError):
                    w.prepare(segment(item, clip(2), duration=80000, exit=70000),
                              {1: media(1, samples), 2: media(2)})
