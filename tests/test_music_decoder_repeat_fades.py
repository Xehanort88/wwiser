"""Independent PCM oracles for raw-media wrap + occurrence fade clocks."""
import tempfile
from pathlib import Path
import unittest
import test_music_decoder_extended as extended
from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_clips import clip, segment
from test_music_overlap import rule
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f


def ramp(i,a,b):
    return max(0.,min(1.,(i-a)/(b-a)))


@unittest.skipUnless(CLI,'set VGMSTREAM_CLI for real PCM decoder tests')
class RepeatFadePCMTests(unittest.TestCase):
    render=extended.ExtendedPCMTests.render
    compare=extended.ExtendedPCMTests.compare

    def media(self,root,sources):
        info={}
        for mid,samples in sources.items():
            path=root/('%d.wav'%mid);write_pcm(path,samples)
            info[mid]=w.probe(CLI,path)
        return info

    def test_finite_dual_fades_negative_begin_extension_and_other_stem(self):
        # A starts 0, B 48, C 240. B's repeated stem starts local 24,
        # reads raw offset -48, wraps at local 72,168,264. Both fades
        # operate on B's clock, not the raw coordinate.
        raw=[(1000+3*i,-900-2*i) for i in range(96)]
        env=dict(vol1=1.,vol2=0.,shape='T',time1=.001,time2=.005)
        sources={1:[(240,-240)]*192,2:raw,3:[(360,-360)]*192,4:[(480,-480)]*336}
        items=[segment(clip(1,duration=4),id=1,duration=4,entry=1,exit=2),
               segment(clip(2,play=1.5,begin=-1,end=3,duration=2,gain_db=-6.02059991328),
                       clip(4,duration=7,automation=True,envelopes=[env]),
                       id=2,duration=7,entry=1,exit=5),
               segment(clip(3,duration=4),id=3,duration=4,entry=1,exit=3)]
        rules=[rule((1,),(2,),dest_fade=[4,0,4]),rule((2,),(3,),source_fade=[3,-2,4])]
        expected=[]
        for p in range(432):
            q=p-48
            ab=[240 if p<192 else 0,-240 if p<192 else 0]
            if p>=240: ab[0]+=360;ab[1]-=360
            if 0<=q<288:
                g=ramp(q,48,240)*(1-ramp(q,144,288))
                for ch in range(2):
                    ab[ch]+=sources[4][q][ch]*(1-ramp(q,48,288))*g
                    if q>=24:
                        ab[ch]+=raw[(q-72)%96][ch]*.5*g
            expected.append(tuple(round(v) for v in ab))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);info=self.media(root,sources)
            windows=f.schedule([w.prepare(s,info) for s in items],rules,False,'start')
            actual,_=self.render(root,windows)
            self.compare(actual,expected,tolerance=4)

    def test_loop_startup_and_repeated_media_seams_seek_reset(self):
        # One raw file of 96 frames. The clip starts at -24 raw samples,
        # extends to 264, and plays on segment time 0..288. Musical period
        # 144; outgoing fade 144..288, repeating incoming fade 0..144.
        raw=[(600+i*4,-800+i*3) for i in range(96)]
        item=segment(clip(1,play=.5,begin=-.5,end=3.5,duration=2),
                     duration=6,entry=1,exit=4)
        r=rule(source_fade=[3,2,4],dest_fade=[3,2,4])
        expected=[]
        for p in range(432):
            ab=[0.,0.]
            for origin in (0,144,288):
                q=p-origin
                if 0<=q<288:
                    g=(1 if origin==0 else ramp(q,0,144))*(1-ramp(q,144,288))
                    for ch in range(2): ab[ch]+=raw[(q-24)%96][ch]*g
            expected.append(tuple(round(v) for v in ab))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);info=self.media(root,{1:raw})
            windows=f.schedule([w.prepare(item,info)],[r],True,'end')
            self.assertEqual([max(e-b+p for _,b,e,p in win) for win in windows],[144,144])
            actual,out=self.render(root,windows,True,('-r',))
            self.compare(actual,expected,tolerance=3)
            self.compare(read_pcm(Path(str(out)+'.reset.wav')),expected,tolerance=3)
            for pos in (23,24,25,119,120,121,143,144,145,167,168,239,240,287,288,289,400):
                actual,_=self.render(root,windows,True,('-k',str(pos)),name='seek'+str(pos))
                self.compare(actual,expected[pos:],tolerance=3)

    def test_partitioned_many_wraps_and_staggered_layer(self):
        # >32 source pieces trigger partitioning. The extra layer creates
        # cuts inside repeated pieces. B starts at 48; its raw file repeats
        # every 48 samples, fading continuously across all forty wraps.
        raw=[(400+8*i,-600+4*i) for i in range(48)]
        sources={1:[(120,-120)]*96,2:raw,3:[(240,-360)]*1896}
        a=segment(clip(1,duration=2),id=1,duration=2,entry=0,exit=1)
        b=segment(clip(2,duration=1,end=39),clip(3,play=.5,duration=39.5),
                  id=2,duration=40,entry=0,exit=40)
        expected=[]
        for p in range(1968):
            q=p-48
            ab=[120 if p<96 else 0,-120 if p<96 else 0]
            if 0<=q<1920:
                g=ramp(q,0,1920)
                for ch in range(2):
                    ab[ch]+=(raw[q%48][ch]+(sources[3][q-24][ch] if q>=24 else 0))*g
            expected.append(tuple(round(v) for v in ab))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);info=self.media(root,sources)
            windows=f.schedule([w.prepare(a,info),w.prepare(b,info)],[rule(dest_fade=[40,0,4])],False,'start')
            chunks,_=w.compile_windows(windows)
            self.assertGreater(len(chunks),32)
            actual,_=self.render(root,windows)
            self.compare(actual,expected,tolerance=3)
            for pos in (71,72,73,95,96,97,1024,1919):
                actual,_=self.render(root,windows,False,('-k',str(pos)),name='seek'+str(pos))
                self.compare(actual,expected[pos:],tolerance=3)
