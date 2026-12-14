import copy
import unittest
from wwiser.generator.txtp import wmusic_overlap as w


def rule(src=(-1,), dst=(-1,), **changes):
    r = dict(src=list(src), dst=list(dst), selectors={}, sync=7, entry=0,
             bridge=None, source_fade=[0, 0, 4], dest_fade=[0, 0, 4],
             post=True, pre=True)
    r.update(changes)
    return r


def seg(sid=1, **changes):
    s = dict(id=sid, t=120, e=10, x=100, begin=5, rate=1000,
             channels=2, samples=125, path='source%d.wem' % sid)
    s.update(changes)
    return s


class OverlapTests(unittest.TestCase):
    def test_exact_and_lists(self):
        self.assertEqual(w.resolve_rule([rule((1, 2), (3, 4))], 2, 4), 0)

    def test_wildcard_and_none(self):
        self.assertEqual(w.resolve_rule([rule((w.ANY,), (w.ANY,))], 2, 4), 0)
        with self.assertRaises(ValueError):
            w.resolve_rule([rule()], 0, 4)
        self.assertEqual(w.resolve_rule([rule((0,), (4,))], 0, 4), 0)
        with self.assertRaises(ValueError):
            w.edge([rule((0,), (4,))], 0, 4)

    def test_no_speculative_precedence(self):
        specific = rule((1,), (2,), pre=False)
        # The pinned Any -> Any default (serialized first) yields to a more
        # specific row. No other order or tie is resolved automatically.
        self.assertEqual(w.resolve_rule([rule(), specific], 1, 2), 1)
        self.assertEqual(w.resolve_rule([rule(), specific], 2, 1), 0)
        for rules in ([specific, rule()], [rule(), specific, rule((1,), (-1,))],
                      [rule((1,), (-1,)), specific], [rule(), rule((1,), (-1,), post=False), specific]):
            with self.assertRaises(ValueError):
                w.resolve_rule(rules, 1, 2)
        self.assertEqual(w.resolve_rule([rule(), specific, rule((1,), (2,), pre=False)], 1, 2), 1)

    def test_coincident_cues(self):
        # An empty body (entry == exit) is valid: the next entry aligns there.
        a, b = seg(e=60, x=60), seg(2)
        windows = w.schedule([a, b], [rule()])
        self.assertEqual([(s['id'], lo, hi, pad) for s, lo, hi, pad in windows[0]],
                         [(1, 0, 120, 0), (2, 0, 120, 50)])
        w.schedule([a, b], [rule()], True, 1)
        with self.assertRaises(ValueError):  # zero repeating period
            w.schedule([b, a], [rule()], True, 1)
        with self.assertRaises(ValueError):  # nothing audible
            w.schedule([seg(), a, seg(3)], [rule(pre=False, post=False)])

    def test_equivalent_matches_do_not_need_precedence(self):
        for rules in ([rule(), rule((1,), (2,))], [rule((1,), (2,)), rule()]):
            self.assertEqual(w.resolve_rule(rules, 1, 2), 0)
            self.assertEqual(w.schedule([seg(),seg(2)],rules),w.schedule([seg(),seg(2)],[rule()]))
        with self.assertRaises(ValueError):
            w.resolve_rule([rule((1,),(2,), future_field=1),rule()],1,2)
        with self.assertRaises(ValueError):
            w.resolve_rule([rule(selectors={'cue':42}),rule((1,),(2,),selectors={'cue':42})],1,2)

    def test_direction_and_no_match(self):
        with self.assertRaises(ValueError):
            w.resolve_rule([rule((1,), (2,))], 2, 1)

    def test_unsupported_rule_fields(self):
        for changes in (dict(sync=1), dict(entry=1), dict(bridge=8),
                        dict(source_fade=[1, 0, 4]), dict(dest_fade=[0, 2, 4]),
                        dict(selectors={'cue': 42})):
            with self.assertRaises(ValueError):
                w.edge([rule(**changes)], 1, 2)

    def test_finite_pair(self):
        a, b = seg(), seg(2, e=20)
        spans = w.schedule([a, b], [rule()])[0]
        self.assertEqual([(lo, hi, pad) for _, lo, hi, pad in spans],
                         [(0, 120, 0), (0, 120, 80)])
        self.assertEqual(max(hi-lo+pad for _, lo, hi, pad in spans), 200)

    def test_flags(self):
        for post in (False, True):
            for pre in (False, True):
                spans = w.schedule([seg(), seg(2)], [rule(post=post, pre=pre)])[0]
                self.assertEqual(spans[0][2], 120 if post else 100)
                self.assertEqual(spans[1][1:], (0, 120, 90) if pre else (10, 120, 100))

    def test_self_loop(self):
        # Earliest repeat: after the 30-sample tail a previous pass would
        # have left, the output repeats every 90 samples.
        windows = w.schedule([seg()], [rule()], True)
        self.assertEqual([[(lo, hi, pad) for _, lo, hi, pad in part] for part in windows],
                         [[(0, 30, 0)], [(30, 120, 0), (0, 30, 60)]])
        self.assertIn('loop_start_segment = 2', w.txtp(windows, 'out.txtp', True))
        # The segment cut is still available.
        windows = w.schedule([seg()], [rule()], True, earliest=False)
        self.assertEqual([[(lo, hi, pad) for _, lo, hi, pad in part] for part in windows],
                         [[(0, 90, 0)], [(90, 120, 0), (0, 90, 0)]])

    def test_zero_overlap(self):
        windows = w.schedule([seg(e=0, x=120)], [rule()], True)
        self.assertEqual(len(windows[1]), 1)

    def test_invalid_timing(self):
        for args in ([seg(e=101)], [seg(), seg(2, e=110, x=115)], [seg(rate=0), seg(2)]):
            with self.assertRaises(ValueError):
                w.schedule(args, [rule()])
        with self.assertRaises(ValueError):
            w.schedule([seg(t=50000)], [rule()], True)

    def test_mixed_media(self):
        for b in (seg(2, rate=48000), seg(2, channels=1)):
            with self.assertRaises(ValueError):
                w.schedule([seg(), b], [rule()])

    def test_clip_mapping(self):
        s = dict(id=1, duration=120, entry=10, exit=100,
                 clip=dict(media=99, play=-5, begin=5, end=0, duration=125))
        media = {99: dict(rate=1000, channels=2, samples=125, path='x.wem')}
        self.assertEqual(w.prepare(s, media)['begin'], 5)
        for changes in (dict(begin=-5), dict(play=0), dict(end=3), dict(duration=130)):
            bad = copy.deepcopy(s)
            bad['clip'].update(changes)
            with self.assertRaises(ValueError):
                w.prepare(bad, media)

    def test_explicit_scope_and_automation_fallback(self):
        def n(**kw):
            d = dict(type='N', bank=1, playlist=None, segment=None, duration=None,
                     entry=None, exit=None, loop=None, gain=0, delay=0, dynamic=False,
                     event=False, switch=False, children=[])
            d.update(kw)
            return d
        clip = n(clip=dict(media=9, extension='wem', play=0, begin=0, end=0,
                           duration=120, automation=False, unsupported=False))
        segment = n(segment=1, duration=120, entry=10, exit=100, children=[clip])
        path = n(type='RC', children=[segment])
        p = n(playlist=2, rules=[rule()], children=[path])
        manifest = dict(schema=1, tree=p)
        self.assertEqual(w.select(manifest, 2, [1])[1][0]['id'], 1)
        clip['clip']['automation'] = True
        with self.assertRaises(ValueError):
            w.select(manifest, 2, [1])
        clip['clip']['automation'] = False
        path['gain'] = 1
        with self.assertRaises(ValueError):
            w.select(manifest, 2, [1])
        path['gain'] = 0
        p['rules'] = [rule((99,), (1,))]
        with self.assertRaises(ValueError):
            w.select(manifest, 2, [1])


if __name__ == '__main__':
    unittest.main()
