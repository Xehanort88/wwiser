"""Read-only authored music metadata. Never used to select a playback path."""
from collections import Counter
import math

from ..render import wbuilder_util

SWITCH = 'CAkMusicSwitchCntr'
PLAYLIST = 'CAkMusicRanSeqCntr'
SEGMENT = 'CAkMusicSegment'
TRACK = 'CAkMusicTrack'
_CHILD_TYPES = {SWITCH: (SWITCH, PLAYLIST, SEGMENT), PLAYLIST: (SEGMENT,), SEGMENT: (TRACK,)}


def _fields(node, omit=()):
    """Copy a parser subtree without searching through nested scopes or coercing flags."""
    fields = {}
    for child in node.get_children() or ():
        name = child.get_name()
        if not name or name in omit:
            continue
        if child.get_nodename() == 'field':
            value = child.value()
            if isinstance(value, float) and not math.isfinite(value):
                value = repr(value)  # strict JSON, explicitly invalid for inheritance
        elif child.get_nodename() == 'list':
            value = [_fields(item) for item in child.get_children() or ()]
        else:
            value = _fields(child)
        if name in ('srcID', 'dstID', 'ulChildID') or name in fields:
            prev = fields.setdefault(name, [])
            if not isinstance(prev, list):
                fields[name] = prev = [prev]
            prev.append(value)
        else:
            fields[name] = value
    return fields


def _concrete(value):
    return type(value) is int and 0 < value < 0xffffffff


def _valid_meter(meter):
    tempo = meter.get('fTempo')
    period = meter.get('fGridPeriod')
    offset = meter.get('fGridOffset')
    return (all(type(v) in (int, float) and math.isfinite(v) for v in (tempo, period, offset))
            and tempo > 0 and period > 0 and _concrete(meter.get('uTimeSigNumBeatsBar'))
            and meter.get('uTimeSigBeatValue') in (1, 2, 4, 8, 16, 32, 64))


def _item_index(playlist):
    """Validate the ordered item tree independently of the rendered segment list."""
    data = playlist['playlist']
    roots = data.get('pPlayList', [])
    if len(roots) != 1:
        raise ValueError('missing or ambiguous playlist root')
    segments = {c['id'] for c in playlist['children'] if c['status'] == 'ok'}
    index = {}

    def visit(item, path):
        iid = item.get('playlistItemID')
        if not _concrete(iid) or iid in index:
            raise ValueError('invalid or duplicate playlist item')
        children = item.get('pPlayList', [])
        if len(children) != item.get('NumChildren'):
            raise ValueError('inconsistent item count')
        sid = item.get('SegmentID')
        if children:
            if sid != 0 or item.get('eRSType') not in (0, 1, 2, 3):
                raise ValueError('invalid playlist group')
        elif not _concrete(sid) or sid not in segments or item.get('eRSType') != -1:
            raise ValueError('unresolved playlist leaf')
        index[iid] = (path, item)
        for i, child in enumerate(children):
            visit(child, path + [i])

    visit(roots[0], [0])
    if len(index) != data.get('numPlaylistItems'):
        raise ValueError('inconsistent playlist size')
    return index


def _single_leaf(item):
    # A structural description only. Do not choose among alternatives, run a
    # random/step group, expand a loop, or imply that later siblings cannot play.
    while (item.get('Loop') == 1 and item.get('LoopMin') == 0 and item.get('LoopMax') == 0):
        if item['SegmentID']:
            return item['SegmentID']
        children = item['pPlayList']
        if item['eRSType'] != 0 or len(children) != 1:
            break
        item = children[0]
    return None


class MusicScope:
    """Index registered audio identities before the legacy builder deduplicates them."""

    def __init__(self):
        self._nodes = {}
        self._records = {}
        self._items = {}
        self._snapshots = {}

    def register(self, bank, sid, node):
        if wbuilder_util.get_builder_hirc_idtype(node.get_name()) == wbuilder_util.IDTYPE_AUDIO:
            self._nodes.setdefault((bank, sid), []).append(node)

    def _unique(self, key):
        if not all(_concrete(v) for v in key):
            raise ValueError('invalid identity')
        nodes = self._nodes.get(key)
        if not nodes:
            raise ValueError('missing in bank')
        if len(nodes) != 1:
            raise ValueError('ambiguous in bank')
        return nodes[0]

    @staticmethod
    def _parent(node):
        field = node.find1(name='DirectParentID')
        return field.value() if field is not None else None

    def _children(self, bank, sid, node, raw):
        ids = raw.get('ulChildID', [])
        counts = Counter(ids)
        for child in ids:
            ref = dict(bank=bank, id=child, status='ok')
            try:
                other = self._unique((bank, child))
                ref['kind'] = other.get_name()
                if len(ids) != raw.get('ulNumChilds') or counts[child] != 1:
                    raise ValueError('inconsistent child list')
                if other.get_name() not in _CHILD_TYPES[node.get_name()]:
                    raise ValueError('unsupported child type')
                if self._parent(other) != sid:
                    raise ValueError('parent mismatch')
            except ValueError as exc:
                ref['status'] = str(exc)
            yield ref

    def _record(self, key):
        if key in self._records:
            return self._records[key]
        bank, sid = key
        node = self._unique(key)
        kind = node.get_name()
        params = node.find1(name='MusicNodeParams')
        if kind not in _CHILD_TYPES or params is None:
            raise ValueError('unsupported music object')
        raw = _fields(params, ('NodeBaseParams', 'pStingers', 'NumStingers'))
        children = raw.pop('Children', {})
        record = dict(bank=bank, id=sid, kind=kind, version=node.get_root().get_version(),
                      DirectParentID=self._parent(node), ulNumChilds=children.get('ulNumChilds'),
                      children=list(self._children(bank, sid, node, children)), **raw)
        if kind in (SWITCH, PLAYLIST):
            trans = node.find1(name='MusicTransNodeParams')
            if trans is None:
                raise ValueError('missing transition scope')
            record.update(_fields(trans, ('MusicNodeParams',)))
            # The siblings of MusicTransNodeParams contain the complete decision
            # tree or ordered playlist. Never derive these from a chosen branch.
            record['switch' if kind == SWITCH else 'playlist'] = _fields(
                trans.get_parent(), ('MusicTransNodeParams',))
        self._records[key] = record
        return record

    @staticmethod
    def _direct(parent, sid):
        match = [ref for ref in parent['children'] if ref['id'] == sid]
        if len(match) != 1:
            raise ValueError('missing or duplicate direct child')
        if match[0]['status'] != 'ok':
            raise ValueError(match[0]['status'])
        return match[0]

    def _ancestry(self, key):
        path = []
        while True:
            if key in path:
                return path, 'parent cycle'
            try:
                obj = self._record(key)
                if path:
                    self._direct(obj, path[-1][1])
            except ValueError as exc:
                return path, str(exc)
            path.append(key)
            parent = obj['DirectParentID']
            if parent == 0:
                return path, 'ok'
            key = key[0], parent

    def _meter(self, path, status):
        if status != 'ok':
            return dict(status=status)
        for key in path:
            obj = self._record(key)
            flag = obj.get('bMeterInfoFlag')
            if flag == 0:
                continue
            if flag not in (1, 255):
                return dict(status='missing or unsupported meter flag')
            meter = obj.get('AkMeterInfo', {})
            if not _valid_meter(meter):
                return dict(status='invalid meter override')
            return dict(status='ok', bank=key[0], id=key[1], meter=meter)
        return dict(status='no meter override')

    def _index(self, playlist):
        key = playlist['bank'], playlist['id']
        if key not in self._items:
            self._items[key] = _item_index(playlist)
        return self._items[key]

    def _jump(self, switch, rule):
        dest = rule.get('AkMusicTransDstRule', {})
        kind = dest.get('eJumpToType')
        if kind != 1:
            return dict(status='not SpecificItem' if kind == 0 else 'unsupported jump type')
        target = {}
        try:
            ids = rule.get('dstID', [])
            if len(ids) != 1 or rule.get('uNumDst') != 1:
                raise ValueError('ambiguous destination')
            ref = self._direct(switch, ids[0])
            if ref['kind'] != PLAYLIST:
                raise ValueError('destination is not a playlist')
            playlist = self._record((ref['bank'], ref['id']))
            target = dict(bank=ref['bank'], playlist=ref['id'], item=dest.get('uJumpToID'))
            match = self._index(playlist).get(target['item'])
            if not match:
                raise ValueError('missing destination item')
            path, item = match
            return dict(target, status='ok', path=path, single_leaf=_single_leaf(item))
        except ValueError as exc:
            return dict(target, status=str(exc))

    def _describe(self, key):
        if key not in self._snapshots:
            path, status = self._ancestry(key)
            if not path:
                return dict(bank=key[0], id=key[1], status=status), []
            obj = dict(self._record(key), status=status, effective_meter=self._meter(path, status))
            if obj['kind'] == SWITCH:
                obj['jumps'] = [self._jump(obj, rule) if status == 'ok' else dict(status=status)
                                for rule in obj.get('pRules', [])]
            elif obj['kind'] == PLAYLIST:
                try:
                    self._index(obj)
                    obj['item_status'] = 'ok'
                except ValueError as exc:
                    obj['item_status'] = str(exc)
            self._snapshots[key] = obj, path[1:]
        return self._snapshots[key]

    def snapshot(self, tree):
        """Include authored ancestors even for an isolated playlist capture."""
        objects = {}

        def add(key):
            if key not in objects:
                objects[key], ancestors = self._describe(key)
                for parent in ancestors:
                    if parent not in objects:
                        objects[parent] = self._describe(parent)[0]

        def visit(rendered):
            for field in ('switch_id', 'playlist', 'segment'):
                if rendered.get(field) is not None:
                    add((rendered['bank'], rendered[field]))
            for child in rendered['children']:
                visit(child)

        visit(tree)
        # Keep the other end of a direct named jump inspectable in isolation.
        # One hop only. Never expand wildcards or add nodes to the playback tree.
        for source in list(objects.values()):
            if source['status'] != 'ok' or source.get('kind') != PLAYLIST:
                continue
            parent = objects.get((source['bank'], source['DirectParentID']))
            if not parent or parent.get('kind') != SWITCH:
                continue
            for rule, jump in zip(parent.get('pRules', []), parent['jumps']):
                if rule.get('srcID') != [source['id']] or rule.get('uNumSrc') != 1:
                    continue
                if 'playlist' in jump:
                    add((jump['bank'], jump['playlist']))
                if jump.get('single_leaf') is not None:
                    add((jump['bank'], jump['single_leaf']))
        return dict(version=1, objects=list(objects.values()))
