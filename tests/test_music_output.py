import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wwiser.generator.txtp import wmusic_auto as a, wmusic_output as o
from test_music_auto import manifest, leaf


class OutputTests(unittest.TestCase):
    def test_long_names_and_collision(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for base in ['a'*240, 'é'*120, '😀'*100]:
                first = root/(base+'1.txtp'); second = root/(base+'2.txtp')
                x = o.sidecar(first, '.overlap.txtp'); y = o.sidecar(second, '.overlap.txtp')
                self.assertNotEqual(x,y); self.assertLessEqual(len(x.name.encode()),240)
                x.touch(); self.assertEqual(o.existing_recipes(first),[x.name])
            self.assertEqual(o.sidecar(root/'Track.txtp','.overlap.txtp').name,'Track.overlap.txtp')
            self.assertEqual(o.sidecar(root/'CON.txtp','.overlap.txtp').name,'_CON.overlap.txtp')

    def test_windows_budget(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t)/('a'*230)/('b'*80+'.txtp')
            with self.assertRaisesRegex(ValueError,'path too long'): o.sidecar(p,'.overlap.txtp',windows=True)

    def test_independent_duplicates_and_summary(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch(); (root/'1.wem').touch(); (root/'2.wem').touch()
            m=manifest(leaf(1),leaf(2,0)); n=manifest(leaf(2),leaf(1,0))
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            with patch.object(a.overlap,'probe',side_effect=probe):
                auto=a.AutoOverlap(root,root/'decoder')
                r=auto.write_duplicate(root,'same',m); s=auto.write_duplicate(root,'same',n)
                self.assertEqual(r['status'],'generated'); self.assertEqual(s['status'],'generated')
                self.assertNotEqual(r['output'],s['output'])
                self.assertIsNone(auto.write_duplicate(root,'same',m))
                auto.write(root/'selected.txtp',m,reason='selectable variant')
                summary=auto.finish(root)
                self.assertEqual(summary['counts'],{'generated':2,'skipped':1})
                self.assertEqual(json.loads((root/'!music-overlap-summary.json').read_text()),summary)
                self.assertFalse((root/'same.txtp').exists())

    def test_tag_entries_and_short_duplicate_names(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch(); (root/'1.wem').touch(); (root/'2.wem').touch()
            m=manifest(leaf(1),leaf(2,0)); n=manifest(leaf(2),leaf(1,0))
            def probe(cli,path): return dict(path=str(path),rate=1000,channels=2,samples=120)
            with patch.object(a.overlap,'probe',side_effect=probe):
                auto=a.AutoOverlap(root,root/'decoder')
                auto.write(root/'bank-00001.txtp',m,title='Music_Play (State=A)')
                d=auto.write_duplicate(root,'Music_Play (State=B)',n,short_prefix='bank')
                self.assertTrue(d['output'].startswith('bank-dupe0001~'))
                # The same duplicate again is still written once.
                self.assertIsNone(auto.write_duplicate(root,'Music_Play (State=B)',n,short_prefix='bank'))
                auto.write(root/'untitled.txtp',n)
                auto.write(root/'skipped.txtp',m,reason='selectable variant')
                auto.finish(root)
                entries=dict(auto.tag_entries(root))
                outputs=[r['output'] for r in auto.results if r['status']=='generated']
                self.assertEqual(sorted(entries),sorted(outputs))
                self.assertEqual(sorted(entries.values()),
                                 ['Music_Play (State=A) [overlap]','Music_Play (State=B) [overlap]',
                                  'untitled [overlap]'])
                # Entries are relative to the tags folder.
                self.assertEqual(dict(auto.tag_entries(root.parent)),
                                 {str(Path(root.name)/k): v for k,v in entries.items()})

    def test_bank_qualified_mapping(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); (root/'decoder').touch(); (root/'one.wem').touch(); (root/'two.wem').touch()
            p=root/'map.json'; p.write_text('{"1:7":"one.wem","2:7":"two.wem"}')
            clips=[dict(bank=1,media=7,extension='wem'),dict(bank=2,media=7,extension='wem')]
            segments=[dict(clips=clips)]
            with patch.object(a.overlap,'probe',side_effect=lambda cli,path: dict(path=str(path))):
                auto=a.AutoOverlap(root,root/'decoder',media_map=p)
                info=auto.resolve_media(segments)
                self.assertEqual(set(info),{(1,7),(2,7)})
                self.assertNotEqual(info[1,7],info[2,7])
                del auto.mapping['2:7']
                with self.assertRaisesRegex(ValueError,'reused across banks'): auto.resolve_media(segments)
