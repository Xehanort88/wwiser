"""Explicit manual transition fade hypotheses, never enabled automatically."""
from . import wmusic_overlap as w

OFFSET_MODELS = ('end', 'start', 'split')
# Wwise Help, "Setting source and destination properties": the fade-out
# offset is the time "between the exit cue and the end of the fade-out", the
# fade-in offset the time "between the entry cue and the beginning of the
# fade-in". That is the split model, used by automatic generation.
DOCUMENTED_MODEL = 'split'
# The sound engine's curve function (AkInterpolation::InterpolateNoCheck, as
# ported in wwiser's RTPC code) evaluates a fade-out with the same curve from
# 1 to 0: Sine in and SineRecip out form a constant-power pair. The
# 'interpolation' model renders exactly that; 'legacy' letters approximate.
DOCUMENTED_CURVES = 'interpolation'
CURVE_MODELS = ('legacy', 'interpolation')

# Preserve the original manual candidate and hnode_envelope mappings.
SHAPES = {0:'E', 1:'p', 2:'p', 3:'Q', 4:'T', 5:'H', 6:'P', 7:'P', 8:'L'}
IN_SHAPES = {0:'L', 1:'P', 2:'P', 3:'H', 4:'T', 5:'Q', 6:'p', 7:'p', 8:'E'}


def schedule(segments, rules, loop, model, loop_from=0, *, allow_zero_bridge=False,
             curve_model='legacy', last_match=True, allow_delay=False, clip_fade_in=False,
             earliest=True):
    """Compile explicit per-occurrence fade candidates on the segment clock.

    Last serialized match, offset anchors and curves remain manual hypotheses.
    Only direct exit/entry edges are accepted. Automatic generation uses the
    documented split model with allow_delay (an action delay only moves the
    whole arrangement) and clip_fade_in: a fade-in that would start before
    the destination's first audible sample resumes at the level the authored
    curve reaches there. A linear one is rewritten as a shorter ramp from that
    level; another curve keeps its authored start, and the writer runs it
    over silence until the audio begins.
    """
    if model not in OFFSET_MODELS or curve_model not in CURVE_MODELS or not segments:
        raise ValueError('invalid fade candidate model or sequence')
    if not allow_delay and any(s.get('initial_delay') for s in segments):
        raise ValueError('fade candidate delay not validated')
    found_fade = False

    def resolve(src,dst):
        nonlocal found_fade
        index = w.resolve_rule(rules,src,dst,last_match=last_match)
        r = rules[index]
        if r['sync'] != 7 or r['entry'] != 0 or r['bridge']:
            raise ValueError('only direct exit/entry transitions supported')
        found_fade |= bool(any(r['source_fade'][:2]) or any(r['dest_fade'][:2]))
        return bool(r['post']),bool(r['pre']),index

    def envelope(s, fade, incoming):
        ms,offset,curve = fade
        duration = w.frames(ms,s['rate'])
        anchor = s['e' if incoming else 'x'] + w.frames(offset,s['rate'])
        # Split treats an outgoing offset as an end and an incoming
        # offset as a start, including each side of a transition segment.
        end_anchor = model == 'end' or (model == 'split' and not incoming)
        start = anchor-duration if end_anchor else anchor
        shapes = IN_SHAPES if incoming else SHAPES
        if duration <= 0 or type(curve) is not int or curve not in shapes:
            raise ValueError('unsupported transition duration or curve')
        shape = shapes[curve] if curve_model == 'legacy' else curve
        return start,duration,shape

    def instance(s,incoming,outgoing):
        item = dict(s, incoming_rule=incoming[2] if incoming else None,
                    outgoing_rule=outgoing[2] if outgoing else None)
        if incoming and 'authored_rule' in rules[incoming[2]]:
            item['incoming_authored_rule'] = rules[incoming[2]]['authored_rule']
        if outgoing and 'authored_rule' in rules[outgoing[2]]:
            item['outgoing_authored_rule'] = rules[outgoing[2]]['authored_rule']
        begin = 0 if incoming is None or incoming[1] else s['e']
        enabled_end = s['t'] if outgoing is None or outgoing[0] else s['x']
        bridge = allow_zero_bridge and s.get('_bridge')
        if incoming:
            r = rules[incoming[2]]
            fade = r['dest_fade']
            if any(fade[:2]):
                start,duration,shape = envelope(s,fade,True)
                begin = 0 if incoming[1] else s['e']
                level = None
                clipped = clip_fade_in and start < begin
                if clipped and fade[2] == 4:
                    cut = begin-start
                    level = cut/duration if cut < duration else 1
                    start,duration = begin,duration-cut
                if level == 1 or (clipped and start+duration <= begin):
                    pass  # the authored fade ended before any audio
                elif (start < begin and not clipped) or start+duration > (enabled_end if bridge else s['t']):
                    raise ValueError('unsupported destination fade window')
                else:
                    item['transition_fade_in'] = ((start,duration,shape) if level is None
                                                  else (start,duration,shape,level))
        if outgoing:
            r = rules[outgoing[2]]
            fade = r['source_fade']
            if any(fade[:2]):
                if not outgoing[0] and not bridge:
                    raise ValueError('source fade requires post-exit enabled')
                start,duration,shape = envelope(s,fade,False)
                end = start+duration
                # A bridge can fade within enabled pre-entry audio, even
                # when entry and exit coincide. A disabled post-exit region
                # must never be enabled by the fade hypothesis.
                if (start < (begin if bridge else s['e']) or start >= enabled_end
                        or end < s['x'] or (not outgoing[0] and end != s['x'])):
                    raise ValueError('unsupported source fade window')
                item.update(t=min(s['t'],end),transition_fade=(start,duration,shape))
        return item

    windows = w.schedule(segments,rules,loop,loop_from,allow_zero_bridge=allow_zero_bridge,
                         edge_resolver=resolve,instance_factory=instance,earliest=earliest)
    if not found_fade:
        raise ValueError('no authored fade on selected edges')
    return windows
