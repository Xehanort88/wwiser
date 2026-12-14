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
    def test_silenced_clip_of_another_rate_is_timing_only(self):
        # 1 and 3 audible at 1000 Hz; 2 silenced at 500 Hz (half the samples).
        segs = [segment(clip(1), id=1), segment(clip(2, silent=True), id=2),
                segment(clip(3), id=3)]
        info = {1: media(1), 2: media(2, samples=50, rate=500), 3: media(3)}
        retimed, changed = w.retime_silent(segs, info)
        self.assertEqual(changed, [(2, 500, 2)])
        self.assertEqual((retimed[2]['rate'], retimed[2]['samples'], retimed[2]['timing_only']),
                         (1000, 100, True))
        self.assertEqual(info[2]['rate'], 500)
        prepared = [w.prepare(s, retimed) for s in segs]
        self.assertEqual([(p['t'], p['e'], p['x']) for p in prepared], [(120, 10, 100)] * 3)
        spans, trailing = c.expand([(prepared[1], 10, 100, 0)], allow_silent=True)
        self.assertEqual((spans, trailing), ([], 90))
        windows = w.schedule(prepared, [rule()])
        text = w.txtp(windows, 'out.txtp')
        self.assertNotIn('2.wem', text)
        self.assertEqual(text.count('1.wem') + text.count('3.wem'), 2)
        # Entirely silenced: the first clip's format is the clock.
        quiet = [segment(clip(2, silent=True), id=2), segment(clip(1, silent=True), id=1)]
        retimed, changed = w.retime_silent(quiet, info)
        self.assertEqual((changed, retimed[1]['rate'], retimed[1]['samples']), ([(1, 1000, 2)], 500, 50))
        # Audible clips of different formats are still refused.
        segs[1]['clips'][0]['silent'] = False
        self.assertIs(w.retime_silent(segs, info)[0], info)
        with self.assertRaises(ValueError):
            w.schedule([w.prepare(s, info) for s in segs], [rule()])
        # A silenced clip in a layer with an audible one of the same rate
        # keeps the audible one only.
        seg = segment(clip(1), clip(2, silent=True))
        retimed, changed = w.retime_silent([seg], info)
        spans, _ = c.expand([(w.prepare(seg, retimed), 0, 120, 0)])
        self.assertEqual([x['path'] for x, *_ in spans], ['1.wem'])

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
        windows = w.schedule([s],[rule()],True,earliest=False)
        spans, trailing = c.expand(windows[1])
        self.assertEqual(trailing,0)
        self.assertEqual([(x['path'], lo, hi, pad) for x,lo,hi,pad in spans],
                         [('1.wem',90,120,0),('2.wem',30,60,0),
                          ('1.wem',0,90,0),('2.wem',0,30,60)])
        # Earliest repeat: both stems cross the cut at sample 30.
        spans, trailing = c.expand(w.schedule([s],[rule()],True)[1])
        self.assertEqual(trailing,0)
        self.assertEqual([(x['path'], lo, hi, pad) for x,lo,hi,pad in spans],
                         [('1.wem',30,120,0),('2.wem',0,60,30),('1.wem',0,30,60)])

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

    def test_untrimmed_clip_tolerates_slightly_shorter_media(self):
        # Authored length 100000, decoded media 99997: the media plays to its
        # end and the last three samples of the clip region are silent.
        long = dict(duration=100000)
        for clips in ((clip(1, **long),), (clip(1, **long), clip(2, **long)),
                      (clip(1, end=-2, **long),)):
            s = w.prepare(segment(*clips, duration=100000, exit=90000),
                          {1: media(1, 99997), 2: media(2, 99997)})
            self.assertEqual(s['t'], 100000)
        s = w.prepare(segment(clip(1, **long), duration=100000, exit=90000),
                      {1: media(1, 99997)})
        spans, trailing = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans], [(0, 99997, 0)])
        self.assertEqual(trailing, 3)

    def test_repeating_clip_wraps_where_slightly_shorter_media_ends(self):
        # Authored length 100000 extended by 500, decoded media 99997: the
        # source wraps at its decoded end, as the game's voice loops its data.
        s = w.prepare(segment(clip(1, duration=100000, end=500), duration=100500, exit=90000),
                      {1: media(1, 99997)})
        spans, trailing = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans],
                         [(0, 99997, 0), (0, 503, 99997)])
        self.assertEqual(trailing, 0)

    def test_negative_begin_seeks_on_the_authored_clock(self):
        # Authored length 100000, decoded media 99990, clip starting 500
        # before the source: it seeks to 99500 as the game does (counting
        # from the start of the file), plays the 490 decoded samples left,
        # then wraps where the data ends.
        s = w.prepare(segment(clip(1, play=500, begin=-500, duration=100000),
                              duration=100500, exit=90000), {1: media(1, 99990)})
        spans, trailing = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans],
                         [(99500, 99990, 0), (0, 99990, 490), (0, 20, 100480)])
        self.assertEqual(trailing, 0)
        # A start in the authored tail that the media lacks is refused.
        with self.assertRaises(ValueError):
            w.prepare(segment(clip(1, play=5, begin=-5, duration=100000),
                              duration=100500, exit=90000), {1: media(1, 99990)})
        # A begin trim past the source end starts in a later pass: the usual
        # wrap with equal lengths, refused when the lengths differ.
        s = w.prepare(segment(clip(1, play=-100500, begin=100500, end=1500, duration=100000),
                              duration=1000, entry=0, exit=1000), {1: media(1, 100000)})
        spans, _ = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans], [(500, 1500, 0)])
        with self.assertRaises(ValueError):
            w.prepare(segment(clip(1, play=-100500, begin=100500, end=1500, duration=100000),
                              duration=1000, entry=0, exit=1000), {1: media(1, 99990)})
        # Equal lengths keep the usual wrap.
        s = w.prepare(segment(clip(1, play=500, begin=-500, duration=100000),
                              duration=100500, exit=90000), {1: media(1, 100000)})
        spans, _ = c.expand(w.schedule([s], [rule()])[0])
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans],
                         [(99500, 100000, 0), (0, 100000, 500)])

    def test_length_difference_still_rejected_when_large(self):
        bad = (
            (clip(1, duration=100000, end=-20000), 99985), # 15 samples exceeds 10 ms
            (clip(1, duration=100000), 100015),            # 15 samples exceeds 10 ms
            (clip(1, duration=100000, end=1), 99985),      # repeat, 15 samples exceeds 10 ms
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
