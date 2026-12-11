"""Explicit manual source fade hypotheses, never enabled by automatic generation."""
from . import wmusic_overlap as w

# Same approximate Wwise fade-out mapping as hnode_envelope.py.
SHAPES = {0:'E', 1:'p', 2:'p', 3:'Q', 4:'T', 5:'H', 6:'P', 7:'P', 8:'L'}


def schedule(segments, rules, loop, model):
    """Restricted finite pair or self-loop, source fade ending at/after exit.

    The authoring UI's bottom-to-top priority is documented; the equivalence
    of that order to the serialized array remains a hypothesis. Do not use
    this resolver as the default. The source fade is measured in segment time.
    """
    if model not in ('start','end') or len(segments) != (1 if loop else 2):
        raise ValueError('fade candidate supports finite pairs and self-loops only')
    if any('clips' in s or s.get('envelopes') or s.get('gain_db') or s.get('initial_delay') for s in segments):
        raise ValueError('fade candidate requires simple unautomated unity-gain clips without delay')
    src, dst = segments[0], segments[-1]
    # Preserve the boundary rejection from the ordinary scheduler.
    def matches(ids,sid):
        return sid in ids or -1 in ids or w.ANY in ids
    if any(0 in r['src'] and matches(r['dst'],src['id']) for r in rules) or (not loop and any(0 in r['dst'] and matches(r['src'],dst['id']) for r in rules)):
        raise ValueError('explicit start/stop transition unsupported')
    r = rules[w.resolve_rule(rules,src['id'],dst['id'],last_match=True)]
    if r['sync'] != 7 or r['entry'] != 0 or r['bridge'] or any(r['dest_fade'][:2]) or not r['post']:
        raise ValueError('only source fade with exit/entry sync and post-exit enabled')
    ms, offset, curve = r['source_fade']
    duration = w.frames(ms,src['rate'])
    anchor = src['x'] + w.frames(offset,src['rate'])
    start = anchor-duration if model=='end' else anchor
    end = start+duration
    if duration <= 0 or start < 0 or start >= src['t'] or end < src['x'] or curve not in SHAPES:
        raise ValueError('unsupported source fade window or curve')
    # Reject pre-entry fade windows so startup and steady self-loop cues remain
    # well-defined under the existing periodic scheduler.
    if start < src['e']:
        raise ValueError('source fade starts before entry cue')
    outgoing = dict(src,t=min(src['t'],end),transition_fade=(start,duration,SHAPES[curve]))
    selected = dict(r,src=[src['id']],dst=[dst['id']],source_fade=[0,0,4])
    return w.schedule([outgoing] if loop else [outgoing,dst],[selected],loop)
