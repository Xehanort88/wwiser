"""Independent synthetic PCM references; require the pinned real decoder."""
import tempfile
import subprocess
from pathlib import Path
from test_music_decoder import CLI, RATE, write_pcm, read_pcm
from test_music_overlap import rule
from test_music_clips import clip, segment
from wwiser.generator.txtp import wmusic_overlap as w
import unittest


@unittest.skipUnless(CLI, 'set VGMSTREAM_CLI for real PCM decoder tests')
class ExtendedPCMTests(unittest.TestCase):
    def render(self, root, windows, loop=False, extra=(), name='render'):
        recipe = root / 'generated.txtp'
        recipe.write_text(w.txtp(windows, recipe, loop), encoding='utf-8')
        out = root / (name + '.wav')
        flags = ['-l','2','-f','0','-d','0'] if loop else ['-i']
        proc = subprocess.run([CLI,*flags,*extra,'-o',str(out),str(recipe)],
                              capture_output=True,text=True,timeout=60)
        self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
        return read_pcm(out), out

    def compare(self, actual, expected, tolerance=1):
        self.assertEqual(len(actual),len(expected))
        worst = max((abs(a-b) for pair, ref in zip(actual,expected)
                     for a,b in zip(pair,ref)), default=0)
        self.assertLessEqual(worst,tolerance)

    def media(self, root, samples):
        path = root / '1.wav'
        write_pcm(path,samples)
        return {1:w.probe(CLI,path)}

    def test_wrap_and_trailing_silence(self):
        source = [(100+i,-100-i) for i in range(96)]
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); media=self.media(root,source)
            s=segment(clip(1,play=1,begin=-1,end=1,duration=2),
                      duration=5,entry=0,exit=4)
            expected=source[48:]+source+source[:48]+[(0,0)]*48
            windows=w.schedule([w.prepare(s,media)],[rule()])
            actual,_=self.render(root,windows)
            self.compare(actual,expected)

    def test_gain_and_initial_delay(self):
        source=[(1000+i,-1000-i) for i in range(192)]
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); media=self.media(root,source)
            s=segment(clip(1,duration=4,gain_db=-6.02059991328),
                      duration=4,entry=0,exit=4,initial_delay_ms=2)
            expected=[(0,0)]*96+[(round(a*.5),round(b*.5)) for a,b in source]
            actual,_=self.render(root,w.schedule([w.prepare(s,media)],[rule()]))
            self.compare(actual,expected)

    def test_seek_and_reset_across_loop_seam(self):
        source=[(100+i%107,-100-i%83) for i in range(960)]
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); media=self.media(root,source)
            s=segment(clip(1,duration=20),duration=20,entry=2,exit=16)
            windows=w.schedule([w.prepare(s,media)],[rule()],True)
            # Loop starts at 288 (960-672: a previous instance's tail).
            self.assertEqual([max(e-b+p for _,b,e,p in win) for win in windows],[288,672])
            # independent sum of three 960-sample instances 672 samples apart,
            # rendered as startup + 2 loops
            expected=[[0,0] for _ in range(1632)]
            for start in (0,672,1344):
                for i,(a,b) in enumerate(source):
                    if start+i<len(expected):
                        expected[start+i][0]+=a
                        expected[start+i][1]+=b
            actual,out=self.render(root,windows,True,('-r',))
            self.compare(actual,expected)
            self.compare(read_pcm(Path(str(out)+'.reset.wav')),expected)
            for pos in (1,287,288,289,671,672,673,959,960,961,1343,1344,1500):
                seek,_=self.render(root,windows,True,('-k',str(pos)),name='seek'+str(pos))
                self.compare(seek,expected[pos:])

    def test_loop_from_first_sample(self):
        # Two back-to-back segments without tails repeat from sample 0: the
        # recipe is one looping segment and every pass matches the sources.
        a=[(100+i%53,-100-i%47) for i in range(96)]
        b=[(-300+i%59,300-i%61) for i in range(144)]
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); info={}
            for mid,samples in ((1,a),(2,b)):
                path=root/('%d.wav'%mid); write_pcm(path,samples); info[mid]=w.probe(CLI,path)
            items=[segment(clip(1,duration=2),id=1,duration=2,entry=0,exit=2),
                   segment(clip(2,duration=3),id=2,duration=3,entry=0,exit=3)]
            windows=w.schedule([w.prepare(s,info) for s in items],[rule()],True)
            self.assertEqual(windows[0],[])
            self.assertIn('group = -S1 #e\n',w.txtp(windows,root/'x.txtp',True))
            # No startup: two loops of the 240-sample pass.
            expected=[list(x) for x in (a+b)*2]
            actual,out=self.render(root,windows,True,('-r',))
            self.compare(actual,expected)
            self.compare(read_pcm(Path(str(out)+'.reset.wav')),expected)
            for pos in (1,95,96,97,239,240,241,335,336,479):
                seek,_=self.render(root,windows,True,('-k',str(pos)),name='seek'+str(pos))
                self.compare(seek,expected[pos:])

    def test_zero_core_bridge_pcm(self):
        from wwiser.generator.txtp import wmusic_bridges as b
        from test_music_bridges import brule
        source=[(100+i%37,-100-i%31) for i in range(192)]
        dest=[(-200+i%41,200-i%43) for i in range(192)]
        bridge=[(50+i%17,80-i%19) for i in range(96)]
        # Source exit at 144; bridge coincident cues at 48, destination entry
        # at 48. Both bridge and destination start at 96, not at 144+96.
        expected=[[0,0] for _ in range(288)]
        for start,samples in ((0,source),(96,dest),(96,bridge)):
            for i,(a,c) in enumerate(samples):
                expected[start+i][0]+=a;expected[start+i][1]+=c
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);info={}
            for mid,samples in ((1,source),(2,dest),(3,bridge)):
                path=root/('%d.wav'%mid);write_pcm(path,samples);info[mid]=w.probe(CLI,path)
            items=[segment(clip(1,duration=4),id=1,duration=4,entry=0,exit=3),
                   segment(clip(2,duration=4),id=2,duration=4,entry=1,exit=3)]
            tr=segment(clip(3,duration=2),id=3,duration=2,entry=1,exit=1)
            items,rules,start,used=b.plan(items,[brule()],False,0,{(1,3):[tr]})
            windows=w.schedule([b.prepare(s,info) for s in items],rules,
                               allow_zero_bridge=used)
            actual,_=self.render(root,windows)
            self.compare(actual,expected)

    def test_linear_transition_fades_with_clip_gain_pcm(self):
        from wwiser.generator.txtp import wmusic_fades as f
        source=[(960,-960)]*192
        dest=[(1920,-1920)]*192
        # A exits at 144; fade out 144..192; B starts at 96
        # and fades in 96..144. Independent reference on the 48k clock.
        expected=[]
        for t in range(288):
            av=960*max(0,min(1,(192-t)/48)) if t<192 else 0
            bv=960*max(0,min(1,(t-96)/48)) if t>=96 else 0
            expected.append((round(av+bv),round(-av-bv)))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);info={}
            for mid,samples in ((1,source),(2,dest)):
                path=root/('%d.wav'%mid);write_pcm(path,samples);info[mid]=w.probe(CLI,path)
            a=segment(clip(1,duration=4),id=1,duration=4,entry=0,exit=3)
            b=segment(clip(2,duration=4,gain_db=-6.02059991328),id=2,duration=4,entry=1,exit=3)
            windows=f.schedule([w.prepare(a,info),w.prepare(b,info)],
                [rule(source_fade=[1,1,4],dest_fade=[1,0,4])],False,'end')
            actual,_=self.render(root,windows)
            self.compare(actual,expected,tolerance=2)
