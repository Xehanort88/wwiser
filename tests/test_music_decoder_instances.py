"""Independent PCM amplitude and seek/reset oracles for instance fades."""
import tempfile
from pathlib import Path
import unittest
from test_music_decoder import CLI, write_pcm, read_pcm
from test_music_decoder_extended import ExtendedPCMTests
from test_music_overlap import rule
from test_music_clips import clip, segment
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f


def ramp(i,start,end):
    return max(0.,min(1.,(i-start)/(end-start)))


@unittest.skipUnless(CLI,'set VGMSTREAM_CLI for real PCM decoder tests')
class InstancePCMTests(unittest.TestCase):
    render=ExtendedPCMTests.render
    compare=ExtendedPCMTests.compare

    def test_finite_middle_product_automation_and_gain(self):
        # A/B/C start at 0/48/96. B's inbound fade at local 48..144,
        # outbound at 72..192; both overlap the independent clip envelope.
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); info={}
            for mid,amp in ((1,240),(2,1920),(3,360)):
                path=root/('%d.wav'%mid);write_pcm(path,[(amp,-amp)]*192)
                info[mid]=w.probe(CLI,path)
            env=dict(vol1=1.,vol2=0.,shape='T',time1=.001,time2=.003)
            items=[segment(clip(i,duration=4,**(
                       dict(automation=True,envelopes=[env],gain_db=-6.02059991328) if i==2 else {})),
                       id=i,duration=4,entry=1,exit=2) for i in (1,2,3)]
            rules=[rule((1,),(2,),dest_fade=[2,0,4]),
                   rule((2,),(3,),source_fade=[2.5,-.5,4])]
            expected=[]
            for p in range(288):
                q=p-48
                a=240 if p<192 else 0
                b=960*ramp(q,48,144)*(1-ramp(q,72,192))*(1-ramp(q,48,192)) if 0<=q<192 else 0
                c=360 if p>=96 else 0
                expected.append((round(a+b+c),round(-a-b-c)))
            windows=f.schedule([w.prepare(s,info) for s in items],rules,False,'start')
            actual,_=self.render(root,windows)
            self.compare(actual,expected,tolerance=3)

    def test_self_loop_destination_startup_and_seek_reset(self):
        # 192 samples, entry 48, exit 144, period 96. The first instance
        # has no incoming fade, subsequent ones fade at local 0..48.
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); path=root/'1.wav'
            write_pcm(path,[(960,-960)]*192)
            item=segment(clip(1,duration=4,gain_db=-6.02059991328),
                         duration=4,entry=1,exit=3)
            windows=f.schedule([w.prepare(item,{1:w.probe(CLI,path)})],
                    [rule(source_fade=[1,1,4],dest_fade=[1,0,4])],True,'end')
            expected=[]
            for p in range(288):
                val=sum(480*(1-ramp(p-o,144,192))*(1 if o==0 else ramp(p-o,0,48))
                        for o in (0,96,192) if 0<=p-o<192)
                expected.append((round(val),round(-val)))
            actual,out=self.render(root,windows,True,('-r',))
            self.compare(actual,expected,tolerance=3)
            self.compare(read_pcm(Path(str(out)+'.reset.wav')),expected,tolerance=3)
            for pos in (1,47,95,96,97,143,191,192,193,250):
                actual,_=self.render(root,windows,True,('-k',str(pos)),name='seek'+str(pos))
                self.compare(actual,expected[pos:],tolerance=3)

    def test_staggered_stem_in_fade(self):
        # B begins at global 48. Its second stem starts at B local 72
        # (inside a destination fade starting at 48, ending at 144).
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); info={}
            for mid,amp,count in ((1,240,192),(2,480,192),(3,960,96)):
                path=root/('%d.wav'%mid);write_pcm(path,[(amp,-amp)]*count)
                info[mid]=w.probe(CLI,path)
            a=segment(clip(1,duration=4),id=1,duration=4,entry=1,exit=2)
            b=segment(clip(2,duration=4),clip(3,play=1.5,duration=2),
                      id=2,duration=4,entry=1,exit=2)
            expected=[]
            for p in range(240):
                q=p-48
                val=(240 if p<192 else 0)
                if 0<=q<192:
                    val+=(480+(960 if 72<=q<168 else 0))*ramp(q,48,144)
                expected.append((round(val),round(-val)))
            windows=f.schedule([w.prepare(a,info),w.prepare(b,info)],
                       [rule(dest_fade=[2,0,4])],False,'start')
            actual,_=self.render(root,windows)
            self.compare(actual,expected,tolerance=3)
