"""Bank-qualified transition bridge candidate planning.

Automatic callers plan zero-fade bridges first; only when a selected edge
or transition segment has an authored fade do they plan again with the
documented offset model and the usual unique rule resolution. Explicit
manual fade candidates may use the stated offset and last-match hypotheses.
"""
from . import wmusic_overlap as w, wmusic_output as output
from .wmusic_fades import OFFSET_MODELS


def referenced(manifest):
    def walk(n):
        return any(r.get('bridge') for r in n.get('rules', [])) or any(
            walk(c) for c in n['children'])
    return walk(manifest['tree'])


def extract(manifest, expected_id):
    """Extract an isolated transition segment through existing eligibility checks."""
    w.check_manifest(manifest)
    n = manifest['tree']
    while n['segment'] is None:
        if (n['playlist'] is not None or n['switch'] or n['gain'] or n['delay']
                or n['dynamic'] or n['event'] or n['loop'] not in (None, 1)
                or len(n['children']) != 1 or n['type'] not in ('.','N','L','SC')):
            raise ValueError('not an isolated bridge render')
        n = n['children'][0]
    if n['segment'] != expected_id or n['bank'] is None:
        raise ValueError('bridge identity unresolved')
    # Synthetic outer scope only; reuse exact same segment eligibility logic.
    scope = dict(type='N', bank=n['bank'], playlist=1, segment=None, gain=0,
                 delay=0, dynamic=False, event=False, switch=False, loop=None,
                 rules=[], children=[n])
    _, segments = w.select(dict(schema=2, tree=scope), 1, [expected_id])
    return (n['bank'],expected_id), segments[0]


def prepare(item, media):
    if not item.get('_bridge'):
        return w.prepare(item,media)
    # A transition may have coincident entry and exit cues, unlike a
    # repeating main segment. Prepare its clips on the full duration clock.
    t = item['duration']
    e, x = item['entry'], item['exit']
    if not 0 <= e <= x <= t or t <= 0:
        raise ValueError('invalid bridge cues')
    raw = dict(item, entry=0, exit=t)
    s = w.prepare(raw,media)
    s.update(e=w.frames(e,s['rate']), x=w.frames(x,s['rate']), _bridge=True)
    return s


# Zero-fade planning refuses these; a fade-aware plan may handle them.
FADE_REFUSALS = ('bridge candidate requires zero-fade exit/entry sync', 'bridge fades unsupported')


def plan(segments, rules, loop, loop_from, records, *, fade_model=None, last_match=False,
         unique=False):
    """Insert bridges per *edge occurrence*, then use ordinary timeline math.

    Return expanded raw segments, direct rules, expanded loop index and a
    flag. No bridge on a selected edge means return the original inputs.
    """
    if not segments or not 0 <= loop_from < len(segments) or (not loop and loop_from):
        raise ValueError('invalid arrangement')
    pairs = [(i,i+1) for i in range(len(segments)-1)]
    if loop:
        pairs.append((len(segments)-1,loop_from))
    if fade_model is not None and fade_model not in OFFSET_MODELS:
        raise ValueError('invalid bridge fade model')
    # Manual fade models imply the last-match hypothesis unless the caller
    # asks for the usual unique resolution (automatic mode).
    last = (last_match or fade_model is not None) and not unique
    indices = [w.resolve_rule(rules,segments[i]['id'],segments[j]['id'],
                              last_match=last) for i,j in pairs]
    chosen = [rules[index] for index in indices]
    if not any(r.get('bridge') for r in chosen):
        return segments,rules,loop_from,False
    def matches(ids,sid):
        return sid in ids or -1 in ids or w.ANY in ids
    if any(0 in r['src'] and matches(r['dst'],segments[0]['id']) for r in rules) or (
            not loop and any(0 in r['dst'] and matches(r['src'],segments[-1]['id']) for r in rules)):
        raise ValueError('explicit start/stop transition unsupported')
    expanded=[]; direct=[]; positions={}; links=[]
    for i,s in enumerate(segments):
        positions[i]=len(expanded)+1
        item = dict(s,id=positions[i])
        if fade_model:
            item['segment_id'] = s['id']
        expanded.append(item)
        if i >= len(chosen):
            continue
        r=chosen[i]
        if r['sync']!=7 or r['entry']!=0:
            raise ValueError('bridge candidate requires exit/entry sync')
        if not fade_model and (any(r['source_fade'][:2]) or any(r['dest_fade'][:2])):
            raise ValueError('bridge candidate requires zero-fade exit/entry sync')
        bridge_id=r.get('bridge')
        if bridge_id:
            spec=r.get('bridge_spec')
            if not spec or spec.get('bank') is None:
                raise ValueError('bridge metadata missing; regenerate banks')
            if not fade_model and (any(spec['fade_in'][:2]) or any(spec['fade_out'][:2])):
                raise ValueError('bridge fades unsupported')
            key=(spec['bank'],bridge_id)
            options=records.get(key,[])
            if len(options)!=1 or options[0] is None:
                raise ValueError('bridge segment absent, ambiguous or unsafe: %s:%s' % key)
            bridge=options[0]
            if bridge.get('initial_delay_ms'):
                raise ValueError('bridge delay unsupported')
            # A zero-main-duration bridge can still have audible pre/post
            # material. Do not emit an empty segment instance.
            if (bridge['entry']==bridge['exit']
                    and not ((spec['pre'] and bridge['entry']>0)
                             or (spec['post'] and bridge['duration']>bridge['exit']))):
                raise ValueError('zero-duration bridge has no enabled audio')
            bid=len(expanded)+1
            item = dict(bridge,id=bid,_bridge=True)
            if fade_model:
                item.update(segment_id=bridge_id,bank=spec['bank'])
            expanded.append(item)
            links.append((positions[i],bid,None,r['post'],spec['pre'],
                          r['source_fade'],spec['fade_in'],indices[i]))
            links.append((bid,None,pairs[i][1],spec['post'],r['pre'],
                          spec['fade_out'],r['dest_fade'],indices[i]))
        else:
            links.append((positions[i],None,pairs[i][1],r['post'],r['pre'],
                          r['source_fade'],r['dest_fade'],indices[i]))
    for a,b,j,post,pre,source,dest,index in links:
        link = dict(src=[a],dst=[b if b is not None else positions[j]],
                    selectors={},sync=7,entry=0,bridge=None,post=bool(post),
                    pre=bool(pre),source_fade=source if fade_model else [0,0,4],
                    dest_fade=dest if fade_model else [0,0,4])
        if fade_model:
            link['authored_rule'] = index
        direct.append(link)
    # Link rules are unique because occurrence IDs are unique. The scheduler
    # computes the period including only each bridge's entry-to-exit region.
    return expanded,direct,positions[loop_from]-1,True


def registry_data(records, manifests=()):
    """Local operational sidecar; preserve ambiguous and unsafe variants."""
    return dict(schema=1, playlists=sorted({output.manifest_digest(m) for m in manifests}),
                bridges=[dict(bank=bank,segment=sid,variants=variants)
                         for (bank,sid),variants in sorted(records.items())])


def load_registry(data, manifest=None):
    if not isinstance(data,dict) or data.get('schema') != 1 or not isinstance(data.get('bridges'),list):
        raise ValueError('invalid bridge registry schema')
    if manifest is not None:
        playlists=data.get('playlists')
        if not isinstance(playlists,list) or output.manifest_digest(manifest) not in playlists:
            raise ValueError('bridge registry does not match the captured playlist manifest')
    records={}
    for row in data['bridges']:
        if not isinstance(row,dict):
            raise ValueError('invalid bridge registry row')
        bank,sid,variants=row.get('bank'),row.get('segment'),row.get('variants')
        key=(bank,sid)
        if (type(bank) is not int or type(sid) is not int or bank <= 0 or sid <= 0
                or not isinstance(variants,list) or not variants or key in records):
            raise ValueError('invalid or duplicate bridge registry identity')
        for item in variants:
            if item is not None and (not isinstance(item,dict) or item.get('id') != sid
                    or item.get('bank') != bank or not isinstance(item.get('clips'),list)
                    or not item['clips']):
                raise ValueError('bridge registry variant identity mismatch')
        records[key]=variants
    return records
