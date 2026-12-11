"""Bounded periodic timeline windows for deterministic music auditions."""

MAX_INSTANCES = 256
MAX_LAYERS = 32


def repeating(segments, edge, loop_from=0):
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
        post = (edges[i] if i < len(edges) else wrap)[0]
        pre = edges[i-1][1] if i else True
        begin = 0 if pre else s['e']
        end = s['t'] if post else s['x']
        if origin + begin < 0:
            raise ValueError("negative initial instance start")
        initial.append((s, origin, begin, end))
        if i >= loop_from:
            if i == loop_from:
                begin = 0 if wrap[1] else s['e']
            periodic.append((s, origin, begin, end))
    # A cut at the first repeated segment's audible start preserves the old
    # self-loop seam. Warm up until every prefix/initial exception has ended
    # and all hypothetical pre-start periodic tails would have ended.
    anchor = periodic[0][1] + periodic[0][2]
    boundary = anchor + period
    prefix_end = max((o+e for _,o,_,e in initial[:loop_from]), default=0)
    missing_end = max(o+e-period for _,o,_,e in periodic)
    special_end = initial[loop_from][1] + max(initial[loop_from][2], periodic[0][2])
    need = max(prefix_end, missing_end, special_end)
    if need > boundary:
        boundary += ((need-boundary+period-1)//period)*period
    finish = boundary + period
    earliest = min(o+b for _,o,b,_ in periodic)
    last_cycle = max(0, (finish-1-earliest)//period)
    if len(initial) + last_cycle*len(periodic) > MAX_INSTANCES:
        raise ValueError("periodic instance budget exceeded")
    instances = list(initial)
    for k in range(1, last_cycle+1):
        instances.extend((s,o+k*period,b,e) for s,o,b,e in periodic)
    def window(left, right):
        spans = []
        for s,o,b,e in instances:
            lo, hi = max(left,o+b), min(right,o+e)
            if lo < hi:
                spans.append((s,lo-o,hi-o,lo-left))
        if not spans or len(spans) > MAX_LAYERS:
            raise ValueError("empty window or layer budget exceeded")
        if max(hi-lo+pad for _,lo,hi,pad in spans) != right-left:
            raise ValueError("timeline window is not fully covered")
        return spans
    if boundary <= 0:
        raise ValueError("invalid loop boundary")
    return [window(0,boundary), window(boundary,finish)]
