import unittest
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as a
from test_music_auto import manifest, node, leaf
from test_music_overlap import rule, seg


def length(window):
    return max(end-begin+pad for _,begin,end,pad in window)


class PropertyTests(unittest.TestCase):
    def test_initial_delay_once(self):
        m=manifest(leaf(1),leaf(2,0))
        m['tree']=node(role='play_action',delay=2000,children=[m['tree']])
        self.assertEqual(a.discover(m),(9,[1,2],1,False))
        rules,items=w.select(m,9,[1,2])
        self.assertEqual(items[0]['initial_delay_ms'],2000)
        self.assertNotIn('initial_delay_ms',items[1])
        media={i:dict(path='%d.wem'%i,rate=1000,channels=2,samples=120) for i in (1,2)}
        prepared=[w.prepare(s,media) for s in items]
        windows=w.schedule(prepared,rules,True,1)
        baseline=w.schedule([dict(s,initial_delay=0) for s in prepared],rules,True,1)
        self.assertEqual(length(windows[0]),length(baseline[0])+2000)
        self.assertEqual(windows[1],[(prepared[1] if s['id']==2 else prepared[0],lo,hi,pad) for s,lo,hi,pad in baseline[1]])
        self.assertEqual(min(pad for _,_,_,pad in windows[0]),2000)
        self.assertEqual(length(w.schedule(prepared,rules)[0]),length(w.schedule([dict(s,initial_delay=0) for s in prepared],rules)[0])+2000)

    def test_delay_scope_rejection(self):
        for kw in (dict(role='play_action',delay=-1),dict(role='play_action',delay=10,loop=0),dict(delay=10),dict(role='play_action',delay=10,dynamic=True)):
            m=manifest(leaf(1));m['tree']=node(children=[m['tree']],**kw)
            with self.assertRaises(ValueError): w.select(m,9,[1])
        m=manifest(leaf(1));m['tree']=node(type='L',children=[node(role='play_action',delay=10,children=[m['tree']]),node(children=[leaf(2)])])
        with self.assertRaises(ValueError): w.select(m,9,[1])
        # An empty sibling plays nothing, so the delayed path is still isolated.
        m['tree']['children'][1]=node()
        self.assertEqual(w.select(m,9,[1])[1][0]['initial_delay_ms'],10)

    def test_static_track_gain(self):
        l=leaf(1);s=l['children'][0];original=s['children'][0]
        s['children']=[node(role='normal_music_track',gain=-6,children=[original])]
        m=manifest(l)
        rules,items=w.select(m,9,[1])
        self.assertEqual(items[0]['clips'][0]['gain_db'],-6)
        self.assertNotIn('gain_db',original['clip'])
        prepared=w.prepare(items[0],{1:dict(path='1.wem',rate=1000,channels=2,samples=120)})
        txt=w.txtp(w.schedule([prepared],rules,True),'out.txtp',True)
        self.assertEqual(txt.count(' #v -6dB'),3)
        # Like legacy TXTP: boosts are kept, and a track at or below -96 dB is
        # silent in the default state (same timing, "?" line).
        s['children'][0]['gain']=1
        prepared=w.prepare(w.select(m,9,[1])[1][0],{1:dict(path='1.wem',rate=1000,channels=2,samples=120)})
        self.assertEqual(w.txtp(w.schedule([prepared],rules,True),'out.txtp',True).count(' #v 1dB'),3)
        for gain in (-96,-128):
            s['children'][0]['gain']=gain
            item=w.select(m,9,[1])[1][0]
            self.assertTrue(item['clips'][0]['silent'])
            self.assertNotIn('gain_db',item['clips'][0])
            prepared=w.prepare(item,{1:dict(path='1.wem',rate=1000,channels=2,samples=120)})
            txt=w.txtp(w.schedule([prepared],rules,True),'out.txtp',True)
            files=[l for l in txt.splitlines() if '.wem' in l]
            self.assertEqual(len(files),3)
            self.assertTrue(all(l.startswith('?1.wem') and l.endswith('##silenced') and '#v' not in l for l in files))
        for gain in (float('nan'),201,-201):
            s['children'][0]['gain']=gain
            with self.assertRaises(ValueError): w.select(m,9,[1])

    def test_lone_default_silenced_sound_stays_audible(self):
        # wtxtp_printer.ignore_silenced: the only sound of a TXTP that is
        # silent by default is played without its volume.
        l=leaf(1);s=l['children'][0];original=s['children'][0]
        s['children']=[node(role='normal_music_track',gain=-128,dynamic=True,
                            silenced_default=True,children=[original])]
        m=manifest(l)
        self.assertTrue(w.select(m,9,[1])[1][0]['clips'][0]['silent'])
        m['legacy_single_sound']=True
        clip=w.select(m,9,[1])[1][0]['clips'][0]
        self.assertNotIn('silent',clip); self.assertNotIn('gain_db',clip)
        # Not default silence (user-set game values), or a second sound
        # anywhere in the tree: silenced as usual.
        del s['children'][0]['silenced_default']
        self.assertTrue(w.select(m,9,[1])[1][0]['clips'][0]['silent'])
        s['children'][0]['silenced_default']=True
        m=manifest(l,leaf(2))
        self.assertTrue(w.select(m,9,[1,2])[1][0]['clips'][0]['silent'])
        m['legacy_single_sound']=True  # only as recorded by the legacy writer
        self.assertNotIn('silent',w.select(m,9,[1,2])[1][0]['clips'][0])

    def test_state_controlled_track_uses_default_volume(self):
        l=leaf(1);s=l['children'][0];original=s['children'][0]
        s['children']=[node(role='normal_music_track',gain=-5.5,dynamic=True,children=[original])]
        m=manifest(l)
        clip=w.select(m,9,[1])[1][0]['clips'][0]
        self.assertEqual((clip['gain_db'],clip['state']),(-5.5,True))
        s['children'][0]['gain']=0
        clip=w.select(m,9,[1])[1][0]['clips'][0]
        self.assertEqual((clip.get('gain_db'),clip['state']),(None,True))
        # Only music tracks; nested volume levels stay ambiguous.
        s['children'][0]['role']=None
        with self.assertRaises(ValueError): w.select(m,9,[1])
        s['children'][0]['role']='normal_music_track'
        s['children'][0]['children']=[node(role='normal_music_track',gain=-2,children=[original])]
        with self.assertRaises(ValueError): w.select(m,9,[1])

    def test_multiple_stems_and_no_double_count(self):
        l=leaf(1);s=l['children'][0];s['type']='L';c=s['children'][0]
        other=leaf(2)['children'][0]['children'][0]
        s['children']=[node(role='normal_music_track',gain=-3,children=[c]),node(role='normal_music_track',gain=-9,children=[other])]
        m=manifest(l);rules,items=w.select(m,9,[1]);self.assertEqual([c['gain_db'] for c in items[0]['clips']],[-3,-9])
        prepared=w.prepare(items[0],{i:dict(path='%d.wem'%i,rate=1000,channels=2,samples=120) for i in (1,2)})
        txt=w.txtp(w.schedule([prepared],rules),'out.txtp')
        self.assertIn(' #v -3dB',txt);self.assertIn(' #v -9dB',txt)
        s['children'][0]['children']=[node(role='normal_music_track',gain=-2,children=[c])]
        with self.assertRaises(ValueError):w.select(m,9,[1])
