"""Explicit manual transition fade hypotheses, never enabled automatically."""
from . import wmusic_overlap as w

# Same approximate Wwise fade-out mapping as hnode_envelope.py.
SHAPES = {0:'E', 1:'p', 2:'p', 3:'Q', 4:'T', 5:'H', 6:'P', 7:'P', 8:'L'}
IN_SHAPES = {0:'L', 1:'P', 2:'P', 3:'H', 4:'T', 5:'Q', 6:'p', 7:'p', 8:'E'}


def schedule(segments, rules, loop, model):
    """Restricted finite pair or self-loop, source fade ending at/after exit.

    The authoring UI's bottom-to-top priority is documented; the equivalence
    of that order to the serialized array remains a hypothesis. Do not use
    this resolver as the default. The source fade is measured in segment time.
    """
    if model not in ('start','end') or len(segments) != (1 if loop else 2):
        raise ValueError('fade candidate supports finite pairs and self-loops only')
    if any('clips' in s or s.get('initial_delay') for s in segments):
        raise ValueError('fade candidate requires simple clips without delay')
    if loop and any(s.get('envelopes') or s.get('gain_db') for s in segments):
        raise ValueError('self-loop with layered gain/envelopes not yet validated')
    src, dst = segments[0], segments[-1]
    # Preserve the boundary rejection from the ordinary scheduler.
    def matches(ids,sid):
        return sid in ids or -1 in ids or w.ANY in ids
    if any(0 in r['src'] and matches(r['dst'],src['id']) for r in rules) or (not loop and any(0 in r['dst'] and matches(r['src'],dst['id']) for r in rules)):
        raise ValueError('explicit start/stop transition unsupported')
    r = rules[w.resolve_rule(rules,src['id'],dst['id'],last_match=True)]
    if r['sync'] != 7 or r['entry'] != 0 or r['bridge']:
        raise ValueError('only direct exit/entry transitions supported')
    source = r['source_fade']
    dest = r['dest_fade']
    if not any(source[:2]) and not any(dest[:2]):
        raise ValueError('no authored fade on selected edge')
    if loop and any(dest[:2]):
        raise ValueError('self-loop destination fade requires distinct startup instance')
    outgoing, incoming = dict(src), dict(dst)
    if any(source[:2]):
        if not r['post']:
            raise ValueError('source fade requires post-exit enabled')
        ms, offset, curve = source
        duration = w.frames(ms,src['rate'])
        anchor = src['x'] + w.frames(offset,src['rate'])
        start = anchor-duration if model=='end' else anchor
        end = start+duration
        if duration <= 0 or start < src['e'] or start >= src['t'] or end < src['x'] or curve not in SHAPES:
            raise ValueError('unsupported source fade window or curve')
        outgoing.update(t=min(src['t'],end),transition_fade=(start,duration,SHAPES[curve]))
    if any(dest[:2]):
        ms, offset, curve = dest
        duration = w.frames(ms,dst['rate'])
        anchor = dst['e'] + w.frames(offset,dst['rate'])
        start = anchor-duration if model=='end' else anchor
        begin = 0 if r['pre'] else dst['e']
        if duration <= 0 or start < begin or start+duration > dst['t'] or curve not in IN_SHAPES:
            raise ValueError('unsupported destination fade window or curve')
        incoming['transition_fade_in'] = (start,duration,IN_SHAPES[curve])
    selected = dict(r,src=[src['id']],dst=[dst['id']],source_fade=[0,0,4],dest_fade=[0,0,4])
    return w.schedule([outgoing] if loop else [outgoing,incoming],[selected],loop)
