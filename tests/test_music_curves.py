"""Transition curves and signed offsets are opt-in audition hypotheses."""
import io
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_music_auto import leaf, manifest
from test_music_overlap import rule, seg
from wwiser.generator.render.bnode_rules import AkTransitionRules, rule_data
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_fades as f, wmusic_curves
from wwiser.parser import wio, wmodel, wparser


def parse_rules(version, rows):
    # Synthetic pRules, bypassing only the unrelated common music node prefix.
    stream = io.BytesIO(struct.pack('<I', len(rows)) + b''.join(rows))
    stream.name = 'synthetic.bnk'
    obj = wmodel.NodeRoot(wio.FileReader(stream), version).node('test')
    with patch.object(wparser, 'CAkMusicNode__SetMusicNodeParams'):
        wparser.CAkMusicTransAware__SetMusicTransNodeParams(obj, SimpleNamespace(version=version))
    if stream.tell() != len(stream.getvalue()):
        raise AssertionError('incorrect serialized rule size')
    return [rule_data(r) for r in AkTransitionRules(obj).get_rules()]


class CurveTests(unittest.TestCase):
    def test_serialized_order_is_not_automatic_priority(self):
        def row(src, dst, ms, offset, curve):
            return (struct.pack('<IiIi', 1, src, 1, dst)
                    + struct.pack('<iIiIIB', ms, curve, offset, 7, 0, 1)
                    + struct.pack('<iIiIIHHBBB', ms, curve, -offset, 0, 0, 0, 0, 1, 0, 0))

        wildcard = row(-1, -1, 0, 0, 4)
        specific = row(1, 2, 10, 5, 7)
        for version in (134, 135):
            for index, rows in enumerate(((specific, wildcard), (wildcard, specific))):
                with self.subTest(version=version, index=index):
                    rules = parse_rules(version, rows)
                    self.assertEqual(rules[index]['source_fade'], [10, 5, 7])
                    self.assertEqual(rules[index]['dest_fade'], [10, -5, 7])
                    self.assertEqual(rules[1-index]['src'], [-1])
                    if index == 1:
                        # Wildcard serialized first: the pinned default
                        # row yields to the specific row.
                        self.assertEqual(w.resolve_rule(rules, 1, 2), 1)
                    else:
                        with self.assertRaisesRegex(ValueError, 'no unique'):
                            w.resolve_rule(rules, 1, 2)
                    self.assertEqual(w.resolve_rule(rules, 1, 2, last_match=True), 1)
                    self.assertEqual(w.resolve_rule(rules, 2, 1), 1-index)
                    if index == 0:
                        with self.assertRaisesRegex(ValueError, 'no authored fade'):
                            f.schedule([seg(), seg(2)], rules, False, 'split')

    def test_split_signed_offsets_and_independent_anchors(self):
        # Deliberately asymmetric. Each offset anchors its own side.
        r = rule(source_fade=[12, 5, 7], dest_fade=[6, -3, 1])
        items = [seg(), seg(2)]
        for model, source, dest in [('split', 93, 7), ('start', 105, 7), ('end', 93, 1)]:
            spans = f.schedule(items, [r], False, model, curve_model='interpolation')[0]
            self.assertEqual(spans[0][0]['transition_fade'], (source, 12, 7))
            self.assertEqual(spans[1][0]['transition_fade_in'], (dest, 6, 1))
            self.assertEqual(spans[1][3], 90)
        self.assertEqual(items, [seg(), seg(2)])
        with self.assertRaises(ValueError):
            w.schedule(items, [r])

    def test_invalid_and_unsupported_cases_do_not_fall_back(self):
        for curve in (9, 10, -1, None, True, 1.5, 'Q'):
            for field in ('source_fade', 'dest_fade'):
                with self.subTest(curve=curve, field=field), self.assertRaises(ValueError):
                    f.schedule([seg(), seg(2)], [rule(**{field: [10, 5, curve]})],
                               False, 'split', curve_model='interpolation')
        for change in (dict(sync=0), dict(entry=1), dict(selectors={'custom': 1}),
                       dict(post=False), dict(pre=False, dest_fade=[5, -1, 1])):
            with self.assertRaises(ValueError):
                f.schedule([seg(), seg(2)], [rule(source_fade=[10, 5, 1], **change)],
                           False, 'split', curve_model='interpolation')
        with self.assertRaises(ValueError):
            f.schedule([seg()], [rule(source_fade=[10, 5, 7])], True, 'end', curve_model='unknown')
        with self.assertRaises(ValueError):
            wmusic_curves.command((0x7fffffff-8, 8, 3), True, 1)

    def test_legacy_and_interpolation_are_independent_of_clip_envelopes(self):
        env = dict(vol1=1., vol2=0., shape='p', time1=.003, time2=.002)
        items = [seg(begin=0, envelopes=[env]), seg(2)]
        rules = [rule(source_fade=[10, 10, 7])]
        original = w.txtp(f.schedule(items, rules, False, 'end'), 'out.txtp')
        for model, shape in (('interpolation', 'Q'), ('legacy', 'P')):
            windows = f.schedule(items, rules, False, 'end', curve_model=model)
            text = w.txtp(windows, 'out.txtp')
            self.assertIn('=p@-1~0.003+0.002~-1\ngroup = -S1 #i #m0^1.0~0.0='+shape, text)
            self.assertEqual(text, original.replace('=P@', '='+shape+'@'))

    def test_manual_cli_requires_model_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('1.wem', '2.wem', 'decoder'):
                (root/name).touch()
            m = manifest(leaf(1), leaf(2))
            m['schema'] = 2
            m['tree']['rules'] = [rule(), rule((1,), (2,), source_fade=[10, 5, 7],
                                               dest_fade=[10, -5, 1])]
            path = root/'playlist.json'
            path.write_text(json.dumps(m))
            out = root/'manual-fade-candidate.txtp'
            args = ['overlap', str(path), '--playlist', '9', '--segments', '1', '2',
                    '--media-dir', str(root), '--cli', str(root/'decoder'), '--output', str(out),
                    '--fade-curve-model', 'interpolation']

            def info(cli, media):
                return dict(path=str(media), samples=120, rate=1000, channels=2)

            with patch.object(w, 'probe', side_effect=info), patch('sys.stderr', io.StringIO()):
                with patch('sys.argv', args), self.assertRaises(SystemExit):
                    w.main()
                self.assertFalse(out.exists())
                with patch('sys.argv', args+['--fade-offset-model', 'split']):
                    w.main()
                    text = out.read_text()
                    self.assertIn('Experimental interpolation', text)
                    self.assertIn('split offset hypothesis', text)
                    self.assertIn('last serialized matching rule', text)
                    self.assertIn('=Q@-1~95+10~-1', text)
                    self.assertIn('=Q@-1~5+10~-1', text)
                    out.write_text('my edits')
                    with self.assertRaises(SystemExit):
                        w.main()
                    self.assertEqual(out.read_text(), 'my edits')
