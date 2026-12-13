"""Branches that play nothing, nested event delays, segment state volume,
rules naming unplayed segments, media on another drive, empty and
single-step tracks, nested switches, silent segments and infinite loops
inside a repetition."""
import unittest
from unittest.mock import MagicMock, patch

from wwiser.generator.render import rnode_hircs as r
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as a
from test_music_auto import manifest, node, leaf
from test_music_overlap import rule
from test_music_clips import media
from test_music_switch_branch import playlist, switch, objects


class Value(object):
    def __init__(self, v):
        self.v = v

    def value(self):
        return self.v


def switch_track(current):
    rn = r.RN_CAkMusicTrack()
    rn._ws = MagicMock()
    rn._ws.gs_registrable.return_value = False
    rn._ws.gsparams.current.return_value = current
    bnode = MagicMock(type=3, gtype=0, sid=448132270, subtracks=['sub0'], unreachables=[],
                      gvalue_indexes={0: [0]}, gvalue_names={0: Value(0)})
    bnode.ngname = Value(873923739)
    txtp = MagicMock()
    with patch.object(rn, '_calculate_config', return_value=MagicMock()), \
         patch.object(rn, '_render_clips') as clips:
        rn._render_txtp(bnode, txtp)
    return txtp, clips


class SwitchTrackTests(unittest.TestCase):
    def test_known_value_without_subtrack_plays_nothing(self):
        txtp, clips = switch_track(2718354959)
        txtp.mark_overlap_issue.assert_not_called()
        clips.assert_not_called()

    def test_unset_value_stays_undecided(self):
        txtp, clips = switch_track(None)
        txtp.mark_overlap_issue.assert_called_once()
        clips.assert_not_called()

    def test_associated_value_plays_its_subtrack(self):
        txtp, clips = switch_track(0)
        txtp.mark_overlap_issue.assert_not_called()
        clips.assert_called_once()


class SwitchBranchTests(unittest.TestCase):
    def branch(self, target, children, exists):
        rn = r.RN_CAkMusicSwitchCntr()
        rn._builder = MagicMock()
        rn._builder._get_bnode.return_value = object() if exists else None
        bnode = MagicMock()
        bnode.node.find.return_value.finds.return_value = [Value(c) for c in children]
        ntid = MagicMock()
        ntid.value.return_value = target
        config = MagicMock(switch_id=None)
        with patch.object(rn, '_render_next') as nxt:
            rn._render_branch(MagicMock(), config, ntid, (), bnode)
        return nxt

    def test_missing_non_child_plays_nothing(self):
        self.branch(1, [727324382], exists=False).assert_not_called()

    def test_children_and_existing_objects_render_as_before(self):
        self.branch(727324382, [727324382], exists=False).assert_called_once()
        self.branch(1, [727324382], exists=True).assert_called_once()
        self.branch(0, [727324382], exists=False).assert_called_once()


class PlayEventDelayTests(unittest.TestCase):
    def test_nested_event_delay_is_an_initial_delay(self):
        m = manifest(leaf(1), leaf(2, 0))
        play = node(role='play_action', children=[m['tree']])
        m['tree'] = node(role='play_event_action', delay=2000,
                         children=[node(type='L', children=[play])])
        self.assertEqual(a.discover(m), (9, [1, 2], 1, False))
        self.assertEqual(w.select(m, 9, [1, 2])[1][0]['initial_delay_ms'], 2000)
        # Other roles still refuse a delay.
        m['tree']['role'] = None
        with self.assertRaises(ValueError):
            w.select(m, 9, [1, 2])


class SegmentStateTests(unittest.TestCase):
    def test_segment_state_uses_default_volume(self):
        l = leaf(1)
        seg = l['children'][0]
        seg['dynamic'] = True
        m = manifest(l, leaf(2, 0))
        self.assertEqual(a.discover(m)[1], [1, 2])
        clip = w.select(m, 9, [1, 2])[1][0]['clips'][0]
        self.assertTrue(clip['state'])
        self.assertNotIn('gain_db', clip)

    def test_segment_state_with_track_gain(self):
        l = leaf(1)
        seg = l['children'][0]
        seg['dynamic'] = True
        original = seg['children'][0]
        seg['children'] = [node(role='normal_music_track', gain=-5, dynamic=True, children=[original])]
        clip = w.select(manifest(l), 9, [1])[1][0]['clips'][0]
        self.assertEqual((clip['gain_db'], clip['state']), (-5, True))

    def test_segment_gain_still_refused(self):
        l = leaf(1)
        l['children'][0].update(dynamic=True, gain=-3)
        with self.assertRaises(ValueError):
            w.select(manifest(l), 9, [1])
        with self.assertRaises(ValueError):
            a.discover(manifest(l))


class UnplayedSegmentRuleTests(unittest.TestCase):
    def scoped(self, kind='CAkMusicSegment', status='ok', bank=1):
        m = manifest(leaf(1), leaf(2, 0))
        m['schema'] = 2
        m['tree']['rules'] = [rule(), rule(src=[77], dst=[2])]
        children = [dict(bank=1, id=i, kind='CAkMusicSegment', status='ok') for i in (1, 2)]
        children.append(dict(bank=bank, id=77, kind=kind, status=status))
        m['music_scope'] = dict(version=1, objects=[dict(bank=1, id=9, kind='CAkMusicRanSeqCntr',
                                                         children=children)])
        return m

    def test_rule_from_unplayed_segment_child_is_inert(self):
        rules, items = w.select(self.scoped(), 9, [1, 2])
        self.assertEqual([s['id'] for s in items], [1, 2])

    def test_unknown_selectors_still_refused(self):
        for kw in (dict(kind='CAkMusicRanSeqCntr'), dict(status='missing'), dict(bank=5)):
            with self.subTest(kw=kw), self.assertRaisesRegex(ValueError, 'non-segment selector'):
                w.select(self.scoped(**kw), 9, [1, 2])
        m = self.scoped()
        del m['music_scope']
        with self.assertRaisesRegex(ValueError, 'non-segment selector'):
            w.select(m, 9, [1, 2])


class MediaPathTests(unittest.TestCase):
    def test_relative_on_the_same_drive(self):
        name = w.media_name('/music/wem/1.wem', '/music/txtp/out.txtp')
        self.assertFalse(name.startswith('/'))
        self.assertTrue(name.replace('\\', '/').endswith('wem/1.wem'))

    def test_absolute_across_drives(self):
        with patch.object(w.os.path, 'relpath', side_effect=ValueError('path is on mount')):
            name = w.media_name('/music/wem/1.wem', '/out/out.txtp')
        self.assertTrue(name.replace('\\', '/').endswith('/music/wem/1.wem'))
        self.assertNotIn('..', name)


def render_track(type, subtracks, unreachables=()):
    rn = r.RN_CAkMusicTrack()
    rn._ws = MagicMock()
    bnode = MagicMock(type=type, sid=580270013, subtracks=list(subtracks),
                      unreachables=list(unreachables))
    txtp, config = MagicMock(), MagicMock(overlap_role=None)
    with patch.object(rn, '_calculate_config', return_value=config), \
         patch.object(rn, '_render_clips') as clips:
        rn._render_txtp(bnode, txtp)
    return txtp, config, clips


class TrackTests(unittest.TestCase):
    def test_track_without_clips_or_sources_is_silent(self):
        txtp, _, clips = render_track(0, [])
        txtp.mark_overlap_issue.assert_not_called()
        clips.assert_not_called()

    def test_track_with_only_unused_sources_stays_undecided(self):
        txtp, _, _ = render_track(0, [], unreachables=['source'])
        txtp.mark_overlap_issue.assert_called_once()

    def test_single_subtrack_step_track_is_deterministic(self):
        for type in (1, 2):
            with self.subTest(type=type):
                txtp, config, clips = render_track(type, ['sub0'])
                txtp.mark_overlap_issue.assert_not_called()
                self.assertEqual(config.overlap_role, 'single_step_music_track')
                clips.assert_called_once()

    def test_step_track_with_several_subtracks_stays_undecided(self):
        for type in (1, 2):
            with self.subTest(type=type):
                txtp, config, _ = render_track(type, ['sub0', 'sub1'])
                txtp.mark_overlap_issue.assert_called_once()
                self.assertIsNone(config.overlap_role)

    def test_single_step_track_volume_is_accepted(self):
        l = leaf(1)
        seg = l['children'][0]
        seg['children'] = [node(type='SS', role='single_step_music_track', gain=-8.0,
                                children=[node(type='L', children=seg['children'])])]
        clip = w.select(manifest(l), 9, [1])[1][0]['clips'][0]
        self.assertEqual(clip['gain_db'], -8.0)
        seg['children'][0]['role'] = None
        with self.assertRaises(ValueError):
            w.select(manifest(l), 9, [1])
        seg['children'][0].update(role='single_step_music_track', children=[
            node(type='L', children=[node(clip=dict(leaf(1)['children'][0]['children'][0]['clip']))]),
            node(type='L', children=[node(clip=dict(leaf(2)['children'][0]['children'][0]['clip']))])])
        with self.assertRaises(ValueError):
            w.select(manifest(l), 9, [1])


class NestedSwitchTests(unittest.TestCase):
    def test_target_may_be_a_resolved_music_switch(self):
        inner = switch(playlist(300), switch_id=200, switch_target=300)
        self.assertTrue(w.resolved_switch(switch(inner), objects()))

    def test_other_switch_or_bank_is_not_the_target(self):
        inner = switch(playlist(300), switch_id=201, switch_target=300)
        self.assertFalse(w.resolved_switch(switch(inner), objects()))
        inner = switch(playlist(300), switch_id=200, switch_target=300, bank=18)
        self.assertFalse(w.resolved_switch(switch(inner), objects()))
        # A switch that is not a switch: its stale ID is ignored.
        inner = dict(switch(playlist(300), switch_id=200), switch=False)
        self.assertFalse(w.resolved_switch(switch(inner), objects()))


class InfiniteInsideRepetitionTests(unittest.TestCase):
    def test_later_plays_of_the_repetition_are_unreachable(self):
        group = node(type='SC', loop=3, children=[leaf(1), leaf(2, 0)])
        self.assertEqual(a.discover(manifest(group)), (9, [1, 2], 1, False))
        group = node(type='SC', loop=0, children=[leaf(1), leaf(2, 0)])
        self.assertEqual(a.discover(manifest(leaf(3), group)), (9, [3, 1, 2], 2, False))

    def test_nested_body_expansion_still_refused(self):
        group = node(type='SC', loop=3, children=[leaf(1), leaf(2, 0)])
        with self.assertRaisesRegex(ValueError, 'nested repetition'):
            a.discover(manifest(group), body=2)


def silent(sid, placeholder=False):
    s = node(segment=sid, duration=50, entry=0, exit=50)
    if placeholder:
        s['children'] = [node(type='snd', clip=dict(
            media=None, bank=None, extension=None, play=0, begin=0, end=0, duration=0,
            automation=False, unsupported=True, placeholder=True))]
    return node(loop=1, children=[s])


class SilentSegmentTests(unittest.TestCase):
    def test_silent_segment_takes_its_time(self):
        for placeholder in (False, True):
            with self.subTest(placeholder=placeholder):
                m = manifest(leaf(1), silent(2, placeholder), leaf(3, 0))
                self.assertEqual(a.discover(m), (9, [1, 2, 3], 2, False))
                rules, items = w.select(m, 9, [1, 2, 3])
                self.assertEqual(items[1]['clips'], [])
                prepared = [w.prepare(s, {1: media(1, 120), 3: media(3, 120)}) for s in items]
                self.assertEqual((prepared[1]['t'], prepared[1]['rate']), (50, 1000))
                windows = w.schedule(prepared, rules, loop=True, loop_from=2)
                text = w.txtp(windows, 'out.txtp', loop=True)
                # 1 exits at 100, the silent segment runs 0-50 from there and
                # 3 enters (at 10) when it ends: 3 starts at 140.
                self.assertIn('#p 140', text)

    def test_placeholder_beside_a_track_plays_nothing(self):
        # A switch value may select a subtrack without clips: silence.
        m = manifest(leaf(1), leaf(3, 0))
        seg = m['tree']['children'][0]['children'][0]['children'][0]
        seg['type'] = 'L'  # a segment layers its tracks
        seg['children'].append(silent(2, True)['children'][0]['children'][0])
        items = w.select(m, 9, [1, 3])[1]
        self.assertEqual([c['media'] for c in items[0]['clips']], [1])
        # Other unsupported clips are still refused.
        seg['children'][-1]['clip'] = dict(seg['children'][-1]['clip'], placeholder=False)
        with self.assertRaisesRegex(ValueError, 'unsupported or missing clip'):
            w.select(m, 9, [1, 3])

    def test_silent_segment_needs_a_reference_format(self):
        items = w.select(manifest(silent(2), leaf(3, 0)), 9, [2, 3])[1]
        with self.assertRaisesRegex(ValueError, 'reference format'):
            w.prepare(items[0], {})


if __name__ == '__main__':
    unittest.main()
