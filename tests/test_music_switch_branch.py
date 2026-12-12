import copy
import unittest
from wwiser.generator.txtp import wmusic_overlap as overlap


def playlist(pid=200):
    return dict(type='N', bank=17, segment=None, playlist=pid, clip=None, gain=0,
                delay=0, dynamic=False, event=False, switch=False, loop=None,
                children=[])


def switch(child, **kw):
    n = dict(type='N', bank=17, segment=None, playlist=None, gain=0, delay=0,
             dynamic=False, event=False, switch=True, loop=None,
             switch_id=100, switch_target=200, switch_path=[[0, 88, 7]],
             children=[child])
    n.pop('clip', None)
    n.update(kw)
    return n


def objects(mode=0, probability=100, target=200):
    tree = dict(pNodes=[dict(key=0, pNodes=[
        dict(key=7, audioNodeId=target, uProbability=probability),
        dict(key=8, audioNodeId=201, uProbability=100)])])
    args = dict(pArguments=[dict(ulGroup=88, eGroupType=0)])
    return {(17, 100): dict(bank=17, id=100,
                            switch=dict(uMode=mode, AkDecisionTree=tree,
                                        Arguments=args, uTreeDepth=1))}


class ResolvedSwitchTests(unittest.TestCase):
    def test_pinned_best_match_branch_is_resolved(self):
        self.assertTrue(overlap.resolved_switch(switch(playlist()), objects()))

    def test_unpinned_or_unsafe_switches_are_rejected(self):
        two = switch(playlist())
        two['children'].append(playlist(201))
        cases = (
            (two, objects()),                                   # several branches rendered
            (switch(playlist(), switch_path=[]), objects()),    # no recorded selection
            (switch(playlist(), switch_target=201), objects()),  # child is not the target
            (switch(playlist(), gain=-3.0), objects()),          # switch-level property
            (switch(playlist(), delay=10), objects()),
            (switch(playlist(), dynamic=True), objects()),
            (switch(playlist()), {}),                            # scope missing
            (switch(playlist()), objects(mode=1)),               # weighted/random mode
            (switch(playlist()), objects(probability=75)),       # weighted branch
            (switch(playlist()), objects(target=999)),           # target absent from tree
            # Recorded path leads to the other branch (201), not the target.
            (switch(playlist(), switch_path=[[0, 88, 8]]), objects()),
            (switch(playlist(), switch_path=[[0, 99, 7]]), objects()),  # other group
            (switch(playlist(), switch_path=[[1, 88, 7]]), objects()),  # state, not switch
            (switch(playlist(), switch_path=[[0, 88, 7], [0, 89, 1]]), objects()),
            # Child rendered from another bank than its switch.
            (switch(dict(playlist(), bank=18)), objects()),
        )
        for node, objs in cases:
            with self.subTest(node={k: node[k] for k in ('switch_path', 'switch_target', 'gain', 'delay', 'dynamic')},
                              objs=bool(objs)):
                self.assertFalse(overlap.resolved_switch(node, objs))

    def test_legacy_associations_are_rejected(self):
        objs = copy.deepcopy(objects())
        objs[17, 100]['switch'] = None
        self.assertFalse(overlap.resolved_switch(switch(playlist()), objs))


if __name__ == '__main__':
    unittest.main()
