"""Bounded periodic timeline windows for deterministic music auditions."""

MAX_INSTANCES = 256
MAX_LAYERS = 32


def repeating(segments, edge, loop_from=0, instance_factory=None):
    """Return startup and steady-state windows, with an optional one-shot prefix.

    The prefix is not repeated. Every edge, including the wrap, is resolved.
    Build instances at absolute integer-sample coordinates, then intersect
    their audible intervals with startup and steady-state output windows.
    """
    if not 0 <= loop_from < len(segments):
        raise ValueError("loop start outside sequence")
    if len(segments) > MAX_INSTANCES:
        raise ValueError("too many playlist entries")
    edges = [edge(a['id'], b['id']) for a, b in zip(segments, segments[1:])]
    wrap = edge(segments[-1]['id'], segments[loop_from]['id'])
    origins = [0]
    for a, b in zip(segments, segments[1:]):
        origins.append(origins[-1] + a['x'] - b['e'])
    period = sum(s['x'] - s['e'] for s in segments[loop_from:])
    if period <= 0:
        raise ValueError("nonpositive period")
    initial = []
    periodic = []
    for i, (s, origin) in enumerate(zip(segments, origins)):
        outgoing = edges[i] if i < len(edges) else wrap
        incoming = edges[i-1] if i else None
        def variant(incoming):
            item = instance_factory(s, incoming, outgoing) if instance_factory else s
            begin = 0 if incoming is None or incoming[1] else s['e']
            end = item['t'] if outgoing[0] else s['x']
            if instance_factory and begin >= end:
                raise ValueError("empty periodic instance")
            return item, origin, begin, end
        first = variant(incoming)
        if origin + first[2] < 0:
            raise ValueError("negative initial instance start")
        initial.append(first)
        if i >= loop_from:
            periodic.append(variant(wrap if i == loop_from else incoming))
    # A cut at the first repeated segment's audible start preserves the old
    # self-loop seam. Warm up until every prefix/initial exception has ended
    # and all hypothetical pre-start periodic tails would have ended.
    anchor = periodic[0][1] + periodic[0][2]
    boundary = anchor + period
    prefix_end = max((o+e for _,o,_,e in initial[:loop_from]), default=0)
    missing_end = max(o+e-period for _,o,_,e in periodic)
    special_end = initial[loop_from][1] + max(initial[loop_from][2], periodic[0][2])
    # Even when pre-entry flags agree, the first repeat may have arrived
    # from a different edge (or no edge). Its fade must be finished before
    # reusing a steady window. After a fade-in ends its multiplier is unity.
    if instance_factory:
        first, steady = initial[loop_from][0], periodic[0][0]
        a, b = first.get('transition_fade_in'), steady.get('transition_fade_in')
        if a != b:
            fade_end = max((f[0]+f[1] for f in (a,b) if f), default=0)
            special_end = max(special_end, initial[loop_from][1] +
                              min(fade_end, max(first['t'], steady['t'])))
    need = max(prefix_end, missing_end, special_end)
    if need > boundary:
        boundary += ((need-boundary+period-1)//period)*period
    finish = boundary + period
    earliest = min(o+b for _,o,b,_ in periodic)
    last_cycle = max(0, (finish-1-earliest)//period)
    if len(initial) + last_cycle*len(periodic) > MAX_INSTANCES:
        raise ValueError("periodic instance budget exceeded")
    def occurrence(row, index, cycle):
        s,o,b,e = row
        origin = o + cycle*period
        if instance_factory:
            s = dict(s, occurrence=(index,cycle), origin=origin)
        return s,origin,b,e
    instances = [occurrence(row,i,0) for i,row in enumerate(initial)]
    for k in range(1, last_cycle+1):
        instances.extend(occurrence(row,i+loop_from,k) for i,row in enumerate(periodic))
    def window(left, right):
        spans = []
        for s,o,b,e in instances:
            lo, hi = max(left,o+b), min(right,o+e)
            if lo < hi:
                spans.append((s,lo-o,hi-o,lo-left))
        if not spans:
            raise ValueError("empty window")
        if max(hi-lo+pad for _,lo,hi,pad in spans) != right-left:
            raise ValueError("timeline window is not fully covered")
        return spans
    if boundary <= 0:
        raise ValueError("invalid loop boundary")
    return [window(0,boundary), window(boundary,finish)]
