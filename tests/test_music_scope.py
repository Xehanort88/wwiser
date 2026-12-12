"""Full synthetic music HIRCs. No external bank, decoder or media required."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from wwiser.generator.txtp import wmusic_auto as auto, wmusic_overlap as overlap
from wwiser.generator.txtp.wmusic_scope import MusicScope
from wwiser.parser import wparser


def pack(fmt, *values):
    return struct.pack('<' + fmt, *values)


def chunk(tag, data):
    return pack('4sI', tag, len(data)) + data


def bank_bytes(*nodes, bank=17, version=134):
    return (chunk(b'BKHD', pack('5I', version, bank, 0, 0, 0))
            + chunk(b'HIRC', pack('I', len(nodes)) + b''.join(nodes)))


def hirc(kind, sid, data):
    return pack('BII', kind, len(data) + 4, sid) + data


def base(parent, version=134):
    # No effects, properties, position overrides, state groups or RTPCs.
    # Version 135 adds the reflections auxiliary bus in the zero-filled tail.
    return pack('7xI15x' if version == 134 else '7xI19x', parent)


def music(parent, children, flag=0, tempo=120., beats=4, unit=4, grid=1000., offset=0., version=134):
    return (pack('B', 6) + base(parent, version) + pack('I', len(children))
            + b''.join(pack('I', i) for i in children)
            + pack('ddfBBBI', grid, offset, tempo, beats, unit, flag, 0))


def row(src=(-1,), dst=(-1,), jump=0, kind=0, sync=7, bridge=None, fade=(50, 8, -12),
        fade_in=(0, 4, 0), pre=1, post=255):
    def ids(values):
        return pack('I', len(values)) + b''.join(pack('i', i) for i in values)
    raw = (ids(src) + ids(dst) + pack('iIiIIB', *fade, sync, 0, post)
           + pack('iIiIIHHBBB', *fade_in, 0, jump, kind, 0, pre, 0, int(bridge is not None)))
    if bridge is not None:
        raw += pack('IiIiiIiBB', bridge, 20, 3, -5, 40, 5, 10, 255, 0)
    return raw


def switch(sid=100, parent=0, children=(200, 201), rules=None, probability=75, **meter):
    if rules is None:
        rules = (row(sync=3), row((200,), (201,), 701, 1, 3))
    # A two-level serialized decision tree, one argument and two leaf keys.
    tree = pack('IHHHH', 0, 1, 2, 50, 100) + pack('IIHHIIHH', 7, 200, 9, 100, 8, 201, 11, probability)
    return hirc(12, sid, music(parent, children, **meter) + pack('I', len(rules))
                + b''.join(rules) + pack('BIIBIB', 1, 1, 88, 0, len(tree), 0) + tree)


def item(iid, sid=0, children=(), kind=None, loop=1, low=0, high=0):
    kind = (-1 if sid else 0) if kind is None else kind
    return (pack('IIIihhhIHBB', sid, iid, len(children), kind, loop, low, high, 42, 2, 1, 1)
            + b''.join(children))


def playlist(sid=201, parent=100, children=(301,), root=None, count=2, rules=None, **meter):
    if root is None:
        root = item(701, children=(item(702, 301),))
    if rules is None:
        rules = (row(fade=(0, 4, 0)),)
    return hirc(13, sid, music(parent, children, **meter) + pack('I', len(rules)) + b''.join(rules)
                + pack('I', count) + root)


def segment(sid=301, parent=201, tracks=(), duration=120., entry=10., exit_ms=100., **meter):
    return hirc(10, sid, music(parent, tracks, **meter)
                + pack('dIIdIIdI', duration, 2, 0, entry, 0, 1, exit_ms, 0))


def track(sid, parent, media, version=134, duration=120., lookahead=0):
    return hirc(11, sid, pack('BIIBIIB', 0, 1, 0x40001, 2, media, 0, 0)
                + pack('IIIIddddII', 1, 0, media, 0, 0., 0., 0., duration, 1, 0)
                + base(parent, version) + pack('Bi', 0, lookahead))


def fixture(version):
    nested = item(601, children=(item(602, 300), item(603, children=(item(604, 300),))))
    return bank_bytes(track(400, 300, 55, version), segment(300, 200, (400,), version=version),
                      playlist(200, children=(300,), root=nested, count=4, flag=255,
                               beats=5, unit=8, tempo=105., grid=3500., offset=-8.25, version=version),
                      track(401, 301, 56, version), segment(tracks=(401,), version=version),
                      playlist(version=version),
                      switch(flag=1, tempo=96., beats=3, version=version), version=version)


def objects(scope):
    return {(o['bank'], o['id']): o for o in scope['objects']}


class ScopeTests(unittest.TestCase):
    def parse(self, *banks):
        index = MusicScope()
        with tempfile.TemporaryDirectory() as tmp:
            for i, data in enumerate(banks):
                path = Path(tmp) / ('bank%d.bnk' % i)
                path.write_bytes(data)
                parser = wparser.Parser()
                self.assertTrue(parser.parse_bank(str(path)))
                bank, = parser.get_banks()
                self.assertEqual(bank.get_error_count(), 0)
                self.assertEqual(bank.get_skip_count(), 0)
                for node in bank.find(name='listLoadedItem').get_children():
                    index.register(bank.get_id(), node.find1(type='sid').value(), node)
        return index

    def capture(self, *nodes, sid=301, field='segment'):
        index = self.parse(bank_bytes(*nodes))
        return objects(index.snapshot({'bank': 17, field: sid, 'children': []}))

    def render(self, version, sid, experimental=True):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'music.bnk'
            path.write_bytes(fixture(version))
            args = [sys.executable, str(Path(__file__).resolve().parents[1] / 'wwiser.py'),
                    str(path), '-g', '-gd', '-gf', str(sid), '-go', 'out']
            if experimental:
                args.append('--music-overlap')
            proc = subprocess.run(args, cwd=tmp, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            out = path.parent / 'out'
            recipes = {p.name: p.read_bytes() for p in out.glob('*.txtp')}
            metadata = [json.loads(p.read_text(encoding='utf-8')) for p in out.glob('*.overlap.json')]
            self.assertTrue(recipes, proc.stdout + proc.stderr)
            return recipes, metadata

    def test_real_renderer_preserves_switch_and_legacy_recipes(self):
        for version in (134, 135):
            with self.subTest(version=version):
                legacy, empty = self.render(version, 100, False)
                recipes, manifests = self.render(version, 100)
                self.assertEqual(legacy, recipes)
                self.assertEqual(empty, [])
                self.assertEqual(len(manifests), 2)
                for m in manifests:
                    self.assertEqual(m['schema'], 2)
                    self.assertEqual(m['issues'], [])
                    sw = m['tree']['children'][0]
                    self.assertTrue(sw['switch'])
                    self.assertEqual((sw['switch_id'], sw['bank']), (100, 17))
                    active = sw['children'][0]['playlist']
                    self.assertEqual(sw['switch_target'], active)
                    self.assertEqual(sw['switch_path'], [[0, 88, {200: 7, 201: 8}[active]]])
                    obj = objects(m['music_scope'])[17, 100]
                    self.assertEqual(obj['version'], version)
                    self.assertEqual([c['id'] for c in obj['children']], [200, 201])
                    self.assertEqual(obj['switch']['Arguments']['pArguments'], [dict(ulGroup=88, eGroupType=0)])
                    leaves = obj['switch']['AkDecisionTree']['pNodes'][0]['pNodes']
                    self.assertEqual([(n['key'], n['audioNodeId'], n['uProbability']) for n in leaves],
                                     [(7, 200, 100), (8, 201, 75)])
                    self.assertEqual(obj['jumps'][1], dict(status='ok', bank=17, playlist=201,
                                                           item=701, path=[0], single_leaf=301))
                    if active == 200:
                        # Best-match branch at 100%: fixed for this TXTP, same
                        # arrangement as the isolated playlist below.
                        self.assertEqual(auto.discover(m, ordered_random=True),
                                         (200, [300, 300], None, False))
                        overlap.select(m, 200, [300])
                    else:
                        # Weighted branch (75%) is still rejected.
                        with self.assertRaises(ValueError):
                            auto.discover(m, ordered_random=True)
                        with self.assertRaises(ValueError):
                            overlap.select(m, active, [301])

    def test_isolated_renderer_keeps_authored_ancestors_out_of_playback(self):
        _, (m,) = self.render(134, 200)
        self.assertEqual(auto.discover(m), (200, [300, 300], None, False))
        rules, segments = overlap.select(m, 200, [300, 300])
        self.assertEqual([r['sync'] for r in rules], [7])
        self.assertEqual([s['clip']['media'] for s in segments], [55, 55])
        group = m['tree']['children'][0]['children'][0]
        self.assertEqual(group['playlist_item'], 601)
        self.assertEqual([c['playlist_item'] for c in group['children']], [602, 603])
        obj = objects(m['music_scope'])
        self.assertEqual(set(obj), {(17, 100), (17, 200), (17, 300), (17, 201), (17, 301)})
        self.assertEqual(obj[17, 201]['playlist']['pPlayList'][0]['playlistItemID'], 701)
        self.assertEqual(obj[17, 301]['effective_meter']['id'], 100)
        self.assertEqual(obj[17, 301]['effective_meter']['meter']['fTempo'], 96.)
        self.assertEqual(obj[17, 100]['jumps'][1]['single_leaf'], 301)
        self.assertEqual(obj[17, 300]['AkMeterInfo']['fTempo'], 120.)
        self.assertEqual(obj[17, 300]['bMeterInfoFlag'], 0)
        self.assertEqual(obj[17, 200]['bMeterInfoFlag'], 255)
        self.assertEqual(obj[17, 300]['effective_meter'],
                         dict(status='ok', bank=17, id=200, meter=dict(fTempo=105.,
                              uTimeSigNumBeatsBar=5, uTimeSigBeatValue=8, fGridPeriod=3500., fGridOffset=-8.25)))

    def test_raw_multi_selector_rules_and_bridge_flags(self):
        rows = (row(), row((200, 201), (201, 200), 701, 1, 3, bridge=900))
        sw = self.capture(switch(rules=rows), sid=100, field='switch_id')[17, 100]
        self.assertEqual((sw['numRules'], sw['pRules'][0]['srcID']), (2, [-1]))
        rule = sw['pRules'][1]
        self.assertEqual((rule['srcID'], rule['dstID']), ([200, 201], [201, 200]))
        self.assertEqual(rule['AkMusicTransSrcRule'],
                         dict(transitionTime=50, iFadeOffset=-12, eFadeCurve=8,
                              eSyncType=3, uCueFilterHash=0, bPlayPostExit=255))
        self.assertEqual(rule['AkMusicTransDstRule']['uJumpToID'], 701)
        self.assertEqual(rule['AkMusicTransDstRule']['bPlayPreEntry'], 1)
        self.assertEqual(rule['AllocTransObjectFlag'], 1)
        self.assertEqual(rule['AkMusicTransitionObject'],
                         dict(segmentID=900, bPlayPreEntry=255, bPlayPostExit=0,
                              fadeInParams=dict(transitionTime=20, eFadeCurve=3, iFadeOffset=-5),
                              fadeOutParams=dict(transitionTime=40, eFadeCurve=5, iFadeOffset=10)))
        self.assertEqual(sw['jumps'][1]['status'], 'ambiguous destination')

    def test_item_path_repetition_and_separate_id_namespaces(self):
        # One item ID is numerically equal to its sibling's referenced segment.
        root = item(700, children=(item(301, 302), item(704, children=(item(701, 301), item(705, 301)))))
        rows = tuple(row((200,), (201,), target, 1) for target in (301, 701, 302, 704, 0))
        obj = self.capture(switch(rules=rows), playlist(children=(301, 302), root=root, count=5),
                           segment(), segment(302))
        jumps = obj[17, 100]['jumps']
        self.assertEqual((jumps[0]['path'], jumps[0]['single_leaf']), ([0, 0], 302))
        self.assertEqual((jumps[1]['path'], jumps[1]['single_leaf']), ([0, 1, 0], 301))
        self.assertEqual(jumps[2]['status'], 'missing destination item')
        self.assertIsNone(jumps[3]['single_leaf'])
        self.assertEqual(jumps[4]['status'], 'missing destination item')

    def test_preserve_random_step_loop_and_weight_without_choosing(self):
        for kind, loop, low, high in ((2, 1, 0, 0), (3, 1, 0, 0), (1, 1, 0, 0),
                                      (0, 0, 0, 0), (0, 2, -1, 3)):
            root = item(701, children=(item(702, 301),), kind=kind, loop=loop, low=low, high=high)
            obj = self.capture(switch(), playlist(root=root), segment())
            entry = obj[17, 201]['playlist']['pPlayList'][0]
            self.assertEqual([entry[k] for k in ('eRSType', 'Loop', 'LoopMin', 'LoopMax',
                                                 'Weight', 'wAvoidRepeatCount', 'bIsUsingWeight', 'bIsShuffle')],
                             [kind, loop, low, high, 42, 2, 1, 1])
            self.assertIsNone(obj[17, 100]['jumps'][1]['single_leaf'])

    def test_never_guess_a_missing_or_ambiguous_item(self):
        for bad, reason in (
                (playlist(root=item(701, children=(item(701, 301),))), 'duplicate playlist item'),
                (playlist(root=item(701, children=(item(702, 999),))), 'unresolved playlist leaf'),
                (playlist(root=item(701, children=(item(702),))), 'unresolved playlist leaf'),
                (playlist(count=1), 'inconsistent playlist size'),
                (playlist(root=item(701, 301, children=(item(702, 301),))), 'invalid playlist group')):
            obj = self.capture(switch(), bad, segment())
            self.assertIn(reason, obj[17, 201]['item_status'])
            self.assertIn(reason, obj[17, 100]['jumps'][1]['status'])
            self.assertEqual(len(obj[17, 201]['playlist']['pPlayList'][0]['pPlayList']), 1)

    def test_unsupported_and_indirect_destinations(self):
        rows = (row((200,), (201,), 701, 2), row((200,), (301,), 701, 1),
                row((200,), (-1,), 701, 1), row((200,), (302,), 701, 1))
        obj = self.capture(switch(children=(201, 302), rules=rows), playlist(),
                           segment(), segment(302, 100))
        self.assertEqual([j['status'] for j in obj[17, 100]['jumps']],
                         ['unsupported jump type', 'missing or duplicate direct child',
                          'missing or duplicate direct child', 'destination is not a playlist'])

    def test_bank_qualification_and_same_bank_duplicates(self):
        index = self.parse(bank_bytes(switch(), playlist(), segment()),
                           bank_bytes(switch(), playlist(flag=1, tempo=81.), segment(), bank=18),
                           bank_bytes(switch(), bank=19))
        data = index.snapshot(dict(children=[dict(bank=b, switch_id=100, children=[])
                                             for b in (17, 18, 19)]))
        table = objects(data)
        for b in (17, 18):
            self.assertEqual(table[b, 100]['jumps'][1]['bank'], b)
        self.assertEqual(table[19, 100]['jumps'][1], dict(status='missing in bank'))
        obj = self.capture(switch(), playlist(), playlist(), segment(), sid=100, field='switch_id')
        self.assertEqual(obj[17, 100]['jumps'][1], dict(status='ambiguous in bank'))

    def test_transitive_meter_and_nearest_override(self):
        outer = switch(sid=99, children=(100,), flag=1, tempo=75., unit=2)
        inner = switch(parent=99)
        for pflag, sflag, owner, bpm in ((0, 0, 99, 75.), (255, 0, 201, 90.), (1, 1, 301, 101.)):
            obj = self.capture(outer, inner, playlist(flag=pflag, tempo=90.),
                               segment(flag=sflag, tempo=101.))
            self.assertEqual(len(obj), 4)
            result = obj[17, 301]['effective_meter']
            self.assertEqual((result['id'], result['meter']['fTempo']), (owner, bpm))
            self.assertEqual(obj[17, 301]['uFlags'], 6)  # MIDI bits never override meter
            self.assertEqual(obj[17, 301]['DirectParentID'], 201)

    def test_no_default_clock_for_incomplete_ancestry(self):
        for ancestors, reason in (
                ([], 'missing in bank'),
                ([playlist(parent=0)], 'no meter override'),
                ([playlist(), switch(children=(200,))], 'missing or duplicate direct child'),
                ([playlist(), switch(children=(201, 201))], 'missing or duplicate direct child'),
                ([playlist(), switch(parent=99), switch(99, 0, (101,))], 'missing or duplicate direct child'),
                ([playlist(), switch(parent=99, children=(201, 99)), switch(99, 100, (100,))], 'parent cycle')):
            obj = self.capture(*ancestors, segment())
            self.assertEqual(obj[17, 301]['effective_meter'], dict(status=reason))
            self.assertEqual(obj[17, 301]['AkMeterInfo']['fTempo'], 120.)

    def test_invalid_override_never_falls_through_to_parent(self):
        for bad in (dict(tempo=0.), dict(tempo=float('nan')), dict(offset=float('inf')),
                    dict(grid=-1.), dict(beats=0), dict(unit=3)):
            obj = self.capture(switch(flag=1), playlist(flag=255, **bad), segment())
            self.assertEqual(obj[17, 301]['effective_meter'], dict(status='invalid meter override'))
            json.dumps(list(obj.values()), allow_nan=False)
        obj = self.capture(switch(flag=1), playlist(flag=2), segment())
        self.assertEqual(obj[17, 201]['bMeterInfoFlag'], 2)
        self.assertEqual(obj[17, 301]['effective_meter'], dict(status='missing or unsupported meter flag'))
