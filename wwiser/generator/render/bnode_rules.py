# TRANSITION RULES
#
# When a musicswitch or musicranseq changes between objects, wwise can set config
# to tweaks how the audio transitions. Mostly "post-exit" and "pre-entry" info
# (play overlapped audio) and a optional transition object


class AkFade(object):
    def __init__(self, node):
        self.time = 0
        self.offset = 0
        self.curve = None
        self.ncurve = None

        self._build(node)

    def _build(self, node):
        # some early versions have garbage in some cases
        if not node:
            return
        ntt = node.find1(name='transitionTime')
        nfo = node.find1(name='iFadeOffset')
        nfc = node.find1(name='eFadeCurve')

        if ntt:
            self.time = ntt.value()
        if nfo:
            self.offset = nfo.value()
        if nfc:
            self.curve = nfc.value()
            self.ncurve = nfc


class AkMusicTransSrcRule(object):
    def __init__(self, node):
        self.fade = None
        self.type = None
        self.ntype = None
        self.play = False #post exit
        self._build(node)

    def _build(self, node):
        self.fade = AkFade(node)
        self.ntype = node.find1(name='eSyncType')
        self.type = self.ntype.value()
        self.play = node.find1(name='bPlayPostExit').value() != 0

        #ncue = node.find(name='uCueFilterHash')
        #if ncue:
        #    self.cue = ncue.value()


class AkMusicTransDstRule(object):
    def __init__(self, node):
        self.fade = None
        self.type = None
        self.ntype = None
        self.play = False #pre entry
        self._build(node)

    def _build(self, node):
        self.fade = AkFade(node)
        self.ntype = node.find1(name='eEntryType')
        self.type = self.ntype.value()
        self.play = node.find1(name='bPlayPreEntry').value() != 0

        # varies with version
        #uMarkerID
        #uCueFilterHash
        #ncue = node.find(name='uCueFilterHash')
        #if ncue:
        #    self.link_cue = ncue.value()
        #nmrk = node.find(name='uMarkerID')
        #if nmrk:
        #    self.link_id = nmrk.value()

        #uJumpToID
        #eJumpToType
        #bDestMatchSourceCueName

class AkMusicTransitionObject(object):
    def __init__(self, node):
        self.ntid = None
        self.tid = None
        self.fin = None
        self.fout = None
        self.pre = False
        self.post = False

        self._build(node)

    def _build(self, node):
        self.ntid = node.find1(name='segmentID')
        self.tid = self.ntid.value()

        nfin = node.find1(name='fadeInParams')
        self.fin = AkFade(nfin)
        nfout = node.find1(name='fadeOutParams')
        self.fout = AkFade(nfout)

        self.pre  = node.find1(name='bPlayPreEntry').value() != 0
        self.post = node.find1(name='bPlayPostExit').value() != 0


class AkTransitionRule(object):
    def __init__(self, node):
        self.src_ids = []
        self.dst_ids = []
        self.rsrc = None
        self.rdst = None
        self.rtrn = None
        self.selectors = {}

        self._build(node)

    def _build(self, node):
        # id=object, -1=any, 0=nothing

        # v088+ allows N but not sure how it's used, editor only sets one by one (seen in Detroit)
        nsrc_ids = node.finds(name='srcID')
        for nsrc_id in nsrc_ids:
            self.src_ids.append(nsrc_id.value())

        ndst_ids = node.finds(name='dstID')
        for ndst_id in ndst_ids:
            self.dst_ids.append(ndst_id.value())

        nrsrc = node.find(name='AkMusicTransSrcRule')
        self.rsrc = AkMusicTransSrcRule(nrsrc)

        nrdst = node.find(name='AkMusicTransDstRule')
        self.rdst = AkMusicTransDstRule(nrdst)

        # Preserve selector data for the experimental resolver; never infer
        # marker/jump/custom-state semantics from the IDs alone.
        for prefix, scope, names in (
            ('src', nrsrc, ('uMarkerID', 'uCueFilterHash')),
            ('dst', nrdst, ('uMarkerID', 'uCueFilterHash', 'uJumpToID',
                            'eJumpToType', 'bDestMatchSourceCueName')),
            ('custom', node, ('ulStateGroupID?_custom', 'ulStateID?_custom')),
        ):
            for name in names:
                field = scope.find1(name=name)
                if field is not None:
                    self.selectors[prefix + '.' + name] = field.value()

        # older versions use bIsTransObjectEnabled to signal use, but segmentID is 0 if false anyway
        nrtrn = node.find(name='AkMusicTransitionObject')
        if nrtrn:
            self.rtrn = AkMusicTransitionObject(nrtrn)


class AkTransitionRules(object):
    def __init__(self, node):
        self._rules = []
        self._ntrns = [] #existing usable transitions for quick testing

        self._build(node)

    def _build(self, node):
        nrules = node.finds(name='AkMusicTransitionRule')
        for nrule in nrules:
            rule = AkTransitionRule(nrule)
            self._rules.append(rule)
            if rule.rtrn and rule.rtrn.tid: #segment 0 = useless
                self._ntrns.append(rule.rtrn)

    def get_rule(self, src_id, dst_id, experimental=False, scope_complete=False):
        # Legacy callers retain the previous behavior. No precedence is
        # assumed for ambiguous rule tables or unresolved ancestor scope.
        if not experimental or not scope_complete:
            return None
        from ..txtp.wmusic_overlap import resolve_rule
        try:
            index = resolve_rule([rule_data(r) for r in self._rules],
                                 src_id, dst_id)
        except ValueError:
            return None
        return self._rules[index]

    def get_rules(self):
        return self._rules

    def get_transitions(self):
        return self._ntrns

    def has_transitions(self):
        return self._ntrns


def rule_data(rule):
    """Lossless fields needed by the restricted overlap scheduler."""
    def fade(obj):
        return [obj.time, obj.offset, obj.curve]
    data = dict(src=rule.src_ids, dst=rule.dst_ids,
                sync=rule.rsrc.type, entry=rule.rdst.type,
                post=rule.rsrc.play, pre=rule.rdst.play,
                source_fade=fade(rule.rsrc.fade),
                dest_fade=fade(rule.rdst.fade),
                bridge=rule.rtrn.tid if rule.rtrn else None,
                selectors=rule.selectors)
    if rule.rtrn:
        tr = rule.rtrn
        data['bridge_spec'] = dict(bank=tr.ntid.get_root().get_id(),
            pre=tr.pre, post=tr.post, fade_in=fade(tr.fin), fade_out=fade(tr.fout))
    return data
