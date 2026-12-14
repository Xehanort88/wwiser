"""Independent bridge PCM references with four simultaneous fade stages."""
import tempfile
from pathlib import Path
import unittest
import test_music_decoder_extended as extended
from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_overlap import rule
from test_music_bridges import brule
from test_music_clips import clip, segment
from wwiser.generator.txtp import wmusic_bridges as b, wmusic_fades as f, wmusic_overlap as w


def ramp(i,start,end):
    return max(0.,min(1.,(i-start)/(end-start)))


@unittest.skipUnless(CLI,'set VGMSTREAM_CLI for real PCM decoder tests')
class BridgeFadePCMTests(unittest.TestCase):
    render=extended.ExtendedPCMTests.render
    compare=extended.ExtendedPCMTests.compare

    def setup_case(self,root,positive=False):
        info={}
        for mid,amp,count in ((1,480,192),(2,960,192),(3,1440,144)):
            path=root/('%d.wav'%mid);write_pcm(path,[(amp,-amp)]*count)
            info[mid]=w.probe(CLI,path)
        a=segment(clip(1,duration=4),id=1,duration=4,entry=1,exit=3)
        c=segment(clip(2,duration=4),id=2,duration=4,entry=1,exit=3)
        env=dict(vol1=1.,vol2=0.,shape='T',time1=.001,time2=.002)
        bridge=segment(clip(3,duration=3,gain_db=-6.02059991328,automation=True,envelopes=[env]),
                       id=3,bank=1,duration=3,entry=1,exit=2 if positive else 1)
        return [a,c],{(1,3):[bridge]},info

    def compile(self,items,records,info,rules,loop=False,start=0,model='end'):
        items,rules,start,used=b.plan(items,rules,loop,start,records,fade_model=model)
        return f.schedule([b.prepare(s,info) for s in items],rules,loop,model,start,allow_zero_bridge=used)

    def test_zero_core_four_fades_and_bridge_automation(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); items,records,info=self.setup_case(root)
            r=brule(fade_in=[1,0,4],fade_out=[1.5,1.5,4])
            r.update(source_fade=[1,1,4],dest_fade=[1,0,4])
            windows=self.compile(items,records,info,[r])
            # Source exits at 144. Bridge and destination originate at 96;
            # bridge has no core and therefore contributes zero to the period.
            expected=[]
            for p in range(288):
                q=p-96
                val=480*(1-ramp(p,144,192)) if p<192 else 0
                if 0<=q<192:
                    val+=960*ramp(q,0,48)
                if 0<=q<120:
                    val+=720*ramp(q,0,48)*(1-ramp(q,48,120))*(1-ramp(q,48,144))
                expected.append((round(val),round(-val)))
            actual,_=self.render(root,windows)
            self.compare(actual,expected,tolerance=4)

    def test_positive_core_bridge_on_wrap_seek_reset(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); items,records,info=self.setup_case(root,True)
            direct=rule((1,),(2,),dest_fade=[1,0,4])
            wrap=brule(2,1,fade_in=[1,0,4],fade_out=[1,1,4])
            wrap.update(source_fade=[1,1,4],dest_fade=[1,0,4])
            windows=self.compile(items,records,info,[direct,wrap],True)
            # A/B/bridge origins 0/96/192, period 240 (96+96+48).
            # First A has no incoming fade; later A fades in from its bridge.
            # Its 48-sample fade-in ends at 288: the loop starts at 96 only if
            # nothing differs from 96 on, i.e. the first A matches from there.
            self.assertEqual([max(e-l+p for _,l,e,p in win) for win in windows],[96,240])
            expected=[]
            for p in range(576):
                val=0.
                for k in range(3):
                    q=p-240*k
                    if 0<=q<192: val+=480*(1 if k==0 else ramp(q,0,48))
                    q=p-(96+240*k)
                    if 0<=q<192: val+=960*ramp(q,0,48)*(1-ramp(q,144,192))
                    q=p-(192+240*k)
                    if 0<=q<144: val+=720*ramp(q,0,48)*(1-ramp(q,96,144))*(1-ramp(q,48,144))
                expected.append((round(val),round(-val)))
            actual,out=self.render(root,windows,True,('-r',))
            self.compare(actual,expected,tolerance=4)
            self.compare(read_pcm(Path(str(out)+'.reset.wav')),expected,tolerance=4)
            for pos in (95,96,97,191,192,239,240,241,287,335,336,337,479,480,481,575):
                actual,_=self.render(root,windows,True,('-k',str(pos)),name='seek'+str(pos))
                self.compare(actual,expected[pos:],tolerance=4)
