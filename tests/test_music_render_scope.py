"""Branches that play nothing, nested event delays, segment state volume,
rules naming unplayed segments and media on another drive."""
import unittest
from unittest.mock import MagicMock, patch

from wwiser.generator.render import rnode_hircs as r
from wwiser.generator.txtp import wmusic_overlap as w, wmusic_auto as a
from test_music_auto import manifest, node, leaf
from test_music_overlap import rule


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


if __name__ == '__main__':
    unittest.main()
