"""Opt-in, restricted Wwise overlap audition scheduler.

Never replaces the legacy TXTP. All cue/clip values are bank milliseconds;
the scheduler operates in integer samples at a verified common media rate.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess

from . import wmusic_timeline, wmusic_clips, wmusic_output, wmusic_curves

ANY = 0xffffffff


def is_default_rule(r):
    return list(r['src']) == [-1] and list(r['dst']) == [-1]


def resolve_rule(rules, src, dst, last_match=False):
    """Resolve direct matches only when the playback effect is unambiguous."""
    def matches(ids, value):
        return value in ids or (value != 0 and any(i in (-1, ANY) for i in ids))
    if not (0 <= src < ANY and 0 <= dst < ANY):
        raise ValueError("invalid concrete selector")
    found = [i for i, r in enumerate(rules)
             if matches(r['src'], src) and matches(r['dst'], dst)]
    if not found:
        raise ValueError("no matching direct transition rule")
    if len(found) != 1 and not last_match:
        # If every possible matching rule has the same complete payload
        # (except selector ID lists), the ordering cannot change playback.
        # Keep unknown fields in this comparison: never assume they are inert.
        def effect(r):
            return {k:v for k,v in r.items() if k not in ('src','dst')}
        def same(ids):
            return all(effect(rules[i]) == effect(rules[ids[0]]) for i in ids[1:])
        if not same(found):
            # Wwise pins the Any -> Any default as the first, immovable row,
            # so any other matching row is more specific and overrides it
            # under either reading of serialized order. Ties between the
            # remaining rows stay ambiguous.
            if found[0] == 0 and is_default_rule(rules[0]) and same(found[1:]):
                found = found[1:]
            else:
                raise ValueError("no unique direct transition rule")
    index = found[-1] if last_match else found[0]
    r = rules[index]
    # "Jump to" applies only when the destination object is a Music Playlist
    # Container (Wwise Help, "Transitions tab and Transition category").
    # These rules belong to one playlist and connect its segments, so the
    # jump fields cannot select anything. Cue filters still apply.
    if any(v for k, v in r['selectors'].items() if k not in JUMP_SELECTORS):
        raise ValueError("unsupported cue, jump or custom selector")
    return index


JUMP_SELECTORS = ('dst.uJumpToID', 'dst.eJumpToType')


def has_fades(rules):
    return any(any(r['source_fade'][:2]) or any(r['dest_fade'][:2]) for r in rules)


def edge(rules, src, dst):
    if not src or not dst:
        raise ValueError("start/stop scheduling is unsupported")
    r = rules[resolve_rule(rules, src, dst)]
    if (r['sync'] != 7 or r['entry'] != 0 or r['bridge']
            or any(r['source_fade'][:2]) or any(r['dest_fade'][:2])):
        raise ValueError("unsupported sync, fade or bridge")
    return bool(r['post']), bool(r['pre'])


def capture(root, issues=(), include_segment=False, scope=None):
    """Snapshot authored tree before simplification. Never mutate it."""
    from ..render.bnode_rules import rule_data
    from . import wmusic_automation
    def node(n):
        c = n.config
        d = dict(type=n.type, bank=c.bank_id, segment=c.segment_id,
                 playlist=c.playlist_id, duration=c.duration, entry=c.entry,
                 exit=c.exit, loop=c.loop, loop_range=c.loop_range,
                 gain=c.gain, delay=c.delay, role=getattr(c, "overlap_role", None),
                 dynamic=bool(c.crossfaded or c.silenced or c.silenced_default),
                 event=bool(c.playevent), switch=c.switch_rules is not None)
        if c.silenced_default:
            # Legacy TXTP keeps a lone default-silenced sound audible.
            d['silenced_default'] = True
        if getattr(c, 'switch_id', None) is not None:
            d.update(switch_id=c.switch_id, switch_target=c.switch_target,
                     switch_path=c.switch_path)
        if getattr(c, 'playlist_item', None) is not None:
            d['playlist_item'] = c.playlist_item
        if c.rules is not None:
            d['rules'] = [rule_data(r) for r in c.rules.get_rules()]
        if n.sound:
            s = n.sound
            src = s.source
            d['clip'] = dict(media=src.tid if src else None,
                             bank=src.nsrc.get_root().get_id() if src and src.nsrc else None,
                             extension=src.extension if src else None,
                             play=s.fpa, begin=s.fbt, end=s.fet,
                             duration=s.fsd, automation=bool(s.automations),
                             unsupported=bool(not s.clip or s.silent or
                                              s.unreachable or not src or
                                              src.plugin_id is not None or
                                              src.plugin_external or src.plugin_wmid))
            if s.silent and not src:
                # wwiser's silence placeholder: a segment without tracks or
                # a subtrack without clips (as a switch value may select)
                d['clip']['placeholder'] = True
            # Use the existing wwiser envelope conversion before simplification.
            # Only supported volume/fade automation is carried into the audition.
            if s.automations and src and src.version:
                allowed = (0, 3, 4) if src.version >= 112 else (0, 2, 3)
                # Legacy TXTP ignores low/high-pass filter automation
                # (hnode_envelope ignorable_types); so does this audition.
                filters = (1, 2) if src.version >= 112 else (1,)
                volume = [a for a in s.automations if a.type not in filters]
                if len(volume) != len(s.automations):
                    d['clip']['ignored_filter'] = True
                if all(a.type in allowed and len(a.points) >= 2
                       and all(p.interp in range(10) for p in a.points)
                       and all(p.time <= q.time for p, q in zip(a.points, a.points[1:]))
                       for a in volume):
                    d['clip']['envelopes'] = [dict(vol1=e.vol1, vol2=e.vol2,
                        shape=e.shape, time1=e.time1, time2=e.time2)
                        for e in n.envelopelist.items()] if n.envelopelist else []
                    if s.clip and (s.fbt < 0 or s.fet > 0):
                        tracks = wmusic_automation.capture(s)
                        if tracks:
                            d['clip']['repeat_tracks'] = tracks
        d['children'] = [node(ch) for ch in n.children]
        return d
    def contains(n):
        return (n.config.playlist_id is not None or (include_segment and n.config.segment_id is not None)
                or any(contains(ch) for ch in n.children))
    if not contains(root):
        return None
    data = dict(schema=2, issues=list(issues), tree=node(root))
    if scope is not None:
        data['music_scope'] = scope.snapshot(data['tree'])
    return data


def write_manifest(outname, data):
    wmusic_output.report(wmusic_output.sidecar(outname, '.txtp.overlap.json'), data)


def check_manifest(manifest):
    if manifest['schema'] not in (1, 2):
        raise ValueError("unknown manifest schema")
    if manifest.get('issues'):
        raise ValueError("incomplete render context: " + '; '.join(manifest['issues']))


def valid_action_delay(n):
    # A Play Event action's delay postpones its whole nested event.
    return (n.get('role') in ('play_action', 'play_event_action') and not n['gain']
            and not n['dynamic'] and not n['event'] and not n['switch']
            and n['playlist'] is None and n['segment'] is None
            and n['loop'] in (None, 1) and len(n['children']) == 1
            and math.isfinite(n['delay']) and 0 <= n['delay'] <= 3200000)


def segment_state_only(n):
    """A segment whose volume may follow a state or RTPC but has no gain.

    In the default game state it plays at 0 dB, as the legacy TXTP renders
    it; the same default-state reading as a dynamic track.
    """
    return (n['segment'] is not None and n['dynamic'] and not n['gain']
            and not n['delay'] and not n['event'] and not n['switch']
            and not n.get('silenced_default'))


def has_content(n):
    """Whether any playlist, segment or clip exists in this subtree."""
    return (n['playlist'] is not None or n['segment'] is not None or 'clip' in n
            or any(has_content(ch) for ch in n['children']))


def content_children(n):
    """Children that can produce audio; empty branches (for example an
    action with no target) contribute nothing to any arrangement."""
    return [ch for ch in n['children'] if has_content(ch)]


def scope_objects(manifest):
    scope = manifest.get('music_scope') or {}
    return {(o.get('bank'), o.get('id')): o for o in scope.get('objects', [])}


def _path_leaf(switch, path):
    """The decision-tree leaf the recorded game-sync path selects, or None.

    Every level must name the switch's argument group in order and match
    exactly one key at that depth; the leaf must have no further levels.
    """
    args = (switch.get('Arguments') or {}).get('pArguments') or []
    tree = switch.get('AkDecisionTree') or {}
    roots = tree.get('pNodes') or []
    if (not args or len(path) != len(args) or switch.get('uTreeDepth') != len(args)
            or len(roots) != 1):
        return None
    node = roots[0]
    for step, arg in zip(path, args):
        if (not isinstance(step, (list, tuple)) or len(step) != 3
                or (step[0], step[1]) != (arg.get('eGroupType'), arg.get('ulGroup'))):
            return None
        found = [n for n in node.get('pNodes') or () if n.get('key') == step[2]]
        if len(found) != 1:
            return None
        node = found[0]
    return None if node.get('pNodes') else node


def resolved_switch(n, objects):
    """A switch above the playlist whose branch this TXTP has already fixed.

    wwiser renders one TXTP per switch combination, so a best-match switch
    with a single rendered child that is its recorded target never changes
    branch while the arrangement plays. Its transition rules only apply when
    the switch value changes, which a listening arrangement never requests.
    Weighted or random selection is still rejected.
    """
    if not n['switch'] or not n.get('switch_path') or len(n['children']) != 1:
        return False
    child = n['children'][0]
    target = n.get('switch_target')
    # Bank-qualified identity: the rendered child must come from the
    # switch's own bank, so its ID cannot name another bank's object.
    # The target may itself be a music switch, which must pass this check too.
    rendered = (child['playlist'], child['segment'],
                child.get('switch_id') if child['switch'] else None)
    if (target is None or target not in rendered
            or child.get('bank') != n['bank']
            or n['playlist'] is not None or n['segment'] is not None or 'clip' in n
            or n['gain'] or n['delay'] or n['dynamic'] or n['event']
            or n['loop'] not in (None, 1)):
        return False
    obj = objects.get((n['bank'], n.get('switch_id'))) or {}
    sw = obj.get('switch')
    if not isinstance(sw, dict) or sw.get('uMode') != 0:
        return False  # missing scope, legacy associations or weighted mode
    # The recorded path itself must lead to this target, not merely some
    # other branch of the tree.
    leaf = _path_leaf(sw, n['switch_path'])
    return bool(leaf) and leaf.get('audioNodeId') == target and leaf.get('uProbability') == 100


# Legacy TXTP limits (wproperties clamp) and its silence threshold: a track at
# or below -96 dB is written as a silent "?" line in the default state.
GAIN_LIMIT = 200.0
SILENCE_DB = -96.0


def valid_track_attenuation(n):
    """Track volume as legacy TXTP renders it in the default game state.

    A state/RTPC-controlled (dynamic) track plays at its default volume,
    or is silent at or below SILENCE_DB, exactly like the legacy recipe.
    """
    return (n.get('role') in ('normal_music_track', 'single_step_music_track')
            and not n['delay']
            and not n['event'] and not n['switch']
            and math.isfinite(n['gain']) and -GAIN_LIMIT <= n['gain'] <= GAIN_LIMIT)


def select(manifest, playlist, ids):
    """Explicit audition in a single playlist; do not simulate random paths."""
    check_manifest(manifest)
    objects = scope_objects(manifest)
    def walk(n):
        yield n
        for ch in n['children']:
            yield from walk(ch)
    def unsafe(n):
        return n['gain'] or n['delay'] or n['dynamic'] or n['event']
    def locate(n, inherited=False, delay=0, isolated=True):
        bad = (inherited or n['gain'] or n['dynamic'] or n['event']
               or (n['switch'] and not resolved_switch(n, objects)))
        if n['delay']:
            if valid_action_delay(n) and isolated:
                delay += n['delay']
            else:
                bad = True
        if n['playlist'] == playlist:
            yield n, bad, delay
        bad = bad or n['playlist'] is not None or n['segment'] is not None
        live = len(content_children(n))
        # Delay is only well-defined along an isolated one-shot path.
        if delay and (live != 1 or n['loop'] not in (None, 1)):
            bad = True
        for ch in n['children']:
            yield from locate(ch, bad, delay, isolated and live == 1 and n['loop'] in (None, 1) and n['type'] in ('.', 'N', 'L', 'SC'))
    matches = list(locate(manifest['tree']))
    if len(matches) != 1 or matches[0][1]:
        raise ValueError("playlist absent, ambiguous, or has gain/delay/state")
    p, _, initial_delay = matches[0]
    def descendants(n, inherited=False):
        bad = inherited or (unsafe(n) and not segment_state_only(n)) or n['switch']
        if n is not p and n['playlist'] is not None:
            return  # a different rule scope
        if n['segment'] is not None:
            yield n, bad
            return
        for ch in n['children']:
            yield from descendants(ch, bad)
    available = list(descendants(p))
    # Recorded by the legacy writer after simplification (fake entries count).
    lone = bool(manifest.get('legacy_single_sound'))
    known = {n['segment'] for n, _ in available}
    # Segment children of this playlist that no item plays: a rule naming
    # one as its source or destination can never fire here.
    own = objects.get((p.get('bank'), p['playlist'])) or {}
    known |= {c.get('id') for c in own.get('children') or ()
              if c.get('kind') == 'CAkMusicSegment' and c.get('status') == 'ok'
              and c.get('bank') == p.get('bank')}
    for rule in p['rules']:
        if any(i not in known and i not in (0, -1, ANY)
               for i in rule['src'] + rule['dst']):
            raise ValueError("unresolved non-segment selector in playlist scope")
    segments = []
    for sid in ids:
        candidates = [(n, bad) for n, bad in available if n['segment'] == sid]
        if not candidates or any(bad or n != candidates[0][0] for n, bad in candidates):
            raise ValueError("segment absent, ambiguous, or unsafe path")
        s = candidates[0][0]
        nodes = list(walk(s))
        if any((unsafe(n) and not valid_track_attenuation(n) and not (n is s and segment_state_only(n)))
               or n['switch'] or n['playlist'] is not None
               or (n is not s and n['segment'] is not None)
               or (not n['children'] and 'clip' not in n and n is not s)
               or (n['type'] in ('RS', 'SS') and len(n['children']) != 1)
               or n['type'] == 'RC' or n['loop'] not in (None, 1)
               or (len(n['children']) > 1 and n['type'] != 'L')
               for n in nodes):
            raise ValueError("unsupported segment path")
        def collect(n, gain=0, state=False, default=False, outer=False):
            if n is s and segment_state_only(n):
                outer = True
            elif n['gain'] or n['dynamic']:
                if not valid_track_attenuation(n) or gain or state:
                    raise ValueError("ambiguous or unsupported track gain")
                gain, state = n['gain'], n['dynamic']
                default = n.get('silenced_default', False)
            if 'clip' in n:
                c = dict(n['clip'])
                if gain <= SILENCE_DB and default and lone:
                    # wtxtp_printer.ignore_silenced: a TXTP whose only sound
                    # is silent by default plays it, without its volume.
                    pass
                elif gain <= SILENCE_DB:
                    c['silent'] = True
                elif gain:
                    c['gain_db'] = gain
                if state or outer:
                    c['state'] = True
                yield c
            for ch in n['children']:
                yield from collect(ch, gain, state, default, outer)
        # wwiser's silence placeholder stands for a segment without tracks or
        # a track subtrack without clips: both play nothing. A segment with
        # no other clips is authored silence that still takes its time
        # (legacy TXTP omits it or writes the placeholder).
        clips = [c for c in collect(s) if not c.get('placeholder')]
        if any(c['unsupported'] for c in clips):
            raise ValueError("unsupported or missing clip")
        if any(c['automation'] and 'envelopes' not in c for c in clips):
            raise ValueError("unsupported or old-schema clip automation")
        item = dict(id=sid, bank=s['bank'], duration=s['duration'], entry=s['entry'],
                    exit=s['exit'], clips=clips)
        if len(clips) == 1:
            item['clip'] = clips[0]
        segments.append(item)
    if initial_delay:
        segments[0]['initial_delay_ms'] = initial_delay
    return p['rules'], segments


def frames(ms, rate):
    if not math.isfinite(ms):
        raise ValueError("nonfinite timing")
    return round(ms * rate / 1000)


def media_key(clip):
    return (clip['bank'], clip['media']) if clip.get('bank') is not None else clip['media']


def segment_clips(segment):
    return segment['clips'] if 'clips' in segment else [segment['clip']]


def retime_silent(segments, media):
    """Schedule silenced clips of another format on the audible format.

    vgmstream does not resample: a joined or layered entry of another rate
    is played sample for sample at the output rate. A clip silenced in the
    default game state only contributes its timing, so it is scheduled on
    the audible clips' clock and written as silence (never decoded).
    """
    clips = [c for s in segments for c in segment_clips(s)]
    audible = {media_key(c) for c in clips if not c.get('silent')}
    # Entirely silenced (as in the legacy recipe): the first clip's format
    # is the clock and stays a "?" line; the others are timing only.
    reference = audible or {media_key(clips[0])} if clips else set()
    formats = {(media[k]['rate'], media[k]['channels']) for k in reference}
    if len(formats) != 1:
        return media, []
    rate, channels = next(iter(formats))
    out, retimed = dict(media), []
    for c in clips:
        k = media_key(c)
        m = media[k]
        if k in reference or (m['rate'], m['channels']) == (rate, channels) or m.get('timing_only'):
            continue
        if m['rate'] <= 0 or m['samples'] <= 0:
            raise ValueError("invalid media metadata")
        out[k] = dict(m, rate=rate, channels=channels, timing_only=True, source_rate=m['rate'],
                      samples=round(m['samples'] * rate / m['rate']))
        retimed.append((c['media'], m['rate'], m['channels']))
    return out, retimed


def prepare(segment, media):
    """Retain exact simple-source output, otherwise prepare clip windows."""
    if segment.get('clips') == []:
        result = _prepare_silent(segment, media)
    elif 'clips' not in segment:
        result = _prepare_simple(segment, media)
    else:
        result = None
        if len(segment['clips']) == 1:
            try:
                result = _prepare_simple(segment, media)
            except ValueError:
                pass
        if result is None:
            result = wmusic_clips.prepare(segment, media, frames, media_key)
    if segment.get('bank') is not None:
        result['bank'] = segment['bank']
    if 'segment_id' in segment:
        result['segment_id'] = segment['segment_id']
    if segment.get('initial_delay_ms'):
        result['initial_delay'] = frames(segment['initial_delay_ms'], result['rate'])
    return result


def _prepare_silent(segment, media):
    """A segment without clips: timing only, on the arrangement's format."""
    formats = {(m['rate'], m['channels']) for m in media.values()}
    if len(formats) != 1:
        raise ValueError("silent segment needs one reference format")
    rate, channels = next(iter(formats))
    if rate <= 0:
        raise ValueError("invalid media metadata")
    t, e, x = [frames(segment[k], rate) for k in ('duration', 'entry', 'exit')]
    if not 0 <= e <= x <= t or t <= 0:
        raise ValueError("invalid segment cues")
    return dict(id=segment['id'], t=t, e=e, x=x, rate=rate, channels=channels, clips=[])


def _prepare_simple(segment, media):
    """Media info: path, sample rate, channels, decoded sample count."""
    c = segment_clips(segment)[0]
    m = media[media_key(c)]
    rate = m['rate']
    if rate <= 0 or m['samples'] <= 0:
        raise ValueError("invalid media metadata")
    t, e, x = [frames(segment[k], rate) for k in ('duration', 'entry', 'exit')]
    begin = frames(c['begin'], rate)
    if not 0 <= e <= x <= t or t <= 0:
        raise ValueError("invalid segment cues")
    if (begin < 0 or frames(c['play'] + c['begin'], rate) != 0
            or c['end'] > 0 or not wmusic_clips.length_matches(c, m['samples'], rate, frames)
            or begin + t > min(m['samples'], frames(c['duration'] + c['end'], rate))):
        raise ValueError("unsupported clip trim, duration or repetition")
    envelopes = c.get('envelopes', [])
    if c.get('automation') and 'envelopes' not in c:
        raise ValueError("missing automation data")
    item = dict(id=segment['id'], t=t, e=e, x=x, begin=begin,
                envelopes=envelopes, gain_db=c.get('gain_db', 0), **m)
    if c.get('silent'):
        item['silent'] = True
    return item


def schedule(segments, rules, loop=False, loop_from=0, allow_zero_bridge=False,
             *, edge_resolver=None, instance_factory=None, earliest=True):
    """Return windows of (segment, local begin, local end, output pad).
    Finite sequences use absolute positions. Loop mode supports a finite
    prefix followed by a repeating sequence, including multi-cycle tails.
    """
    if not segments:
        raise ValueError("empty sequence")
    for s in segments:
        # Coincident entry/exit cues (an empty body) are valid in Wwise: the
        # next entry aligns there. A repeating region still needs a positive
        # period and every instance a nonempty audible window (checked below).
        valid = 0 <= s['e'] <= s['x'] <= s['t'] and s['t'] > 0
        if not valid:
            raise ValueError("invalid prepared cues")
    if len({(s['rate'], s['channels']) for s in segments}) != 1:
        raise ValueError("mixed sample rates or channel counts")
    if segments[0]['rate'] <= 0:
        raise ValueError("invalid rate")
    # Any uniform channel layout; vgmstream layers and joins same-format
    # entries. Mixed formats are rejected above.
    if not 1 <= segments[0]['channels'] <= 8:
        raise ValueError("unsupported channel count")
    # A manual audition may start without a matching explicit start rule.
    # Do not silently disregard an authored matching boundary rule.
    def matches(ids, sid):
        return sid in ids or -1 in ids or ANY in ids
    if any(0 in r['src'] and matches(r['dst'], segments[0]['id']) for r in rules):
        raise ValueError("explicit start transition unsupported")
    if not loop and any(0 in r['dst'] and matches(r['src'], segments[-1]['id']) for r in rules):
        raise ValueError("explicit stop transition unsupported")
    delay = segments[0].get('initial_delay', 0)
    if delay < 0 or any(s.get('initial_delay') for s in segments[1:]):
        raise ValueError("initial delay must occur only once before the arrangement")
    # Custom edge/instance processing is used only by explicit candidates.
    # Ordinary callers still use the conservative, zero-fade resolver.
    resolve = edge_resolver or (lambda a,b: edge(rules,a,b))
    if loop:
        windows = wmusic_timeline.repeating(segments, resolve, loop_from, instance_factory,
                                            earliest=earliest)
        if delay and not windows[0]:
            # The initial delay needs a startup window to sit in.
            windows = wmusic_timeline.repeating(segments, resolve, loop_from, instance_factory,
                                                earliest=False)
        if delay:
            windows[0] = [(s,b,e,p+delay) for s,b,e,p in windows[0]]
        return windows
    if loop_from:
        raise ValueError("loop_from requires loop mode")
    origins = [0]
    edges = [resolve(a['id'], b['id']) for a,b in zip(segments,segments[1:])]
    for a,b in zip(segments,segments[1:]):
        origins.append(origins[-1] + a['x'] - b['e'])
    spans = []
    for i,(s,o) in enumerate(zip(segments,origins)):
        incoming = edges[i-1] if i else None
        outgoing = edges[i] if i < len(edges) else None
        if instance_factory:
            s = dict(instance_factory(s,incoming,outgoing), occurrence=(i,0), origin=o)
        begin = 0 if incoming is None or incoming[1] else s['e']
        end = s['t'] if outgoing is None or outgoing[0] else s['x']
        spans.append((s,begin,end,o+begin))
    if any(b >= e or p < 0 for s,b,e,p in spans):
        raise ValueError("negative start or empty window")
    return [[(s,b,e,p+delay) for s,b,e,p in spans]] if delay else [spans]


def envelope_commands(envelopes, *, samples=False):
    def decimal(v):
        text = str(float(v))
        return format(v, '.10f') if 'e' in text.lower() else text
    time = str if samples else decimal
    mods = []
    for e in envelopes:
        vals = [e[k] for k in ('vol1', 'vol2', 'time1', 'time2')]
        if any(not math.isfinite(v) or v < 0 for v in vals) or e['shape'] not in ('L','P','H','T','Q','p','E'):
            raise ValueError("unsupported envelope values")
        a,b,start,length = vals
        mods.append(" #m0^%s~%s=%s@-1~%s+%s~-1" %
                    (decimal(a), decimal(b), e['shape'], time(start), time(length)))
    result = ''.join(mods)
    if len(result) > 1000:
        raise ValueError("automation command budget exceeded")
    return result


def compile_windows(windows):
    """Keep known small-group recipes intact; partition oversized windows."""
    chunks = []
    loop_start = None
    for index, window in enumerate(windows):
        if index == 1:
            loop_start = len(chunks)+1
        if not window and index == 0 and len(windows) > 1:
            # Output repeats from its first sample: no startup segment.
            continue
        spans, trailing = wmusic_clips.expand(window, allow_silent=True)
        length = trailing + max((end-begin+pad for _,begin,end,pad in spans), default=0)
        chunks.extend(wmusic_clips.partition(spans, length, wmusic_timeline.MAX_LAYERS))
    if len(chunks) > 512 or sum(max(1,len(s)) for s,_ in chunks) > 1024:
        raise ValueError('compiled timeline entry budget exceeded')
    if not any(spans for spans,_ in chunks):
        raise ValueError('entirely silent recipe has no format reference')
    return chunks, loop_start


def media_name(path, output):
    """Media path as written in the TXTP: relative to the output folder,
    or absolute when they are on different drives (no relative path)."""
    try:
        return os.path.relpath(path, Path(output).resolve().parent)
    except ValueError:
        return str(Path(path).resolve())


def txtp(windows, output, loop=False, master_db=0.0):
    """master_db: the regular TXTP's master volume, added to every audible line."""
    if not math.isfinite(master_db) or abs(master_db) > GAIN_LIMIT:
        raise ValueError("unsupported master volume")
    lines = []
    chunks, loop_start = compile_windows(windows)
    for spans, trailing in chunks:
        if not spans:
            # Decoder derives silence rate/channels from a non-silent entry.
            lines.append("?.silence #i #b %d" % trailing)
            continue
        for s, begin, end, pad in spans:
            name = media_name(s['path'], output)
            if any(ch in name for ch in ('#', '\n', '\r')) or name.startswith(('?', 'group =', 'mode =')):
                raise ValueError("unsafe TXTP media name")
            envelopes = s.get('envelopes', [])
            gain = s.get('gain_db', 0)
            if not math.isfinite(gain) or not SILENCE_DB < gain <= GAIN_LIMIT:
                raise ValueError("unsupported track gain")
            gain = gain + master_db + 0.0  # printed to 12 decimals below
            first_line = len(lines)
            gain_mod = ' #v %sdB' % format(gain, '.12f').rstrip('0').rstrip('.') if gain else ''
            transition = s.get('transition_fade')
            fade_in = s.get('transition_fade_in')
            groups = s.get('clip_groups')
            if transition or fade_in or groups:
                # Each transition envelope gets an independent mixer stage.
                # The decoder otherwise coalesces full-range adjacent fades.
                def fade_mods(clock):
                    # A clipped curved fade-in starts before the audio (and
                    # the decoder's first sample). Pad silence ahead of the
                    # fade stage so the whole curve runs from its authored
                    # start; the caller trims the padding afterwards.
                    lead = max(0, -(clock + fade_in[0])) if fade_in else 0
                    return lead, [wmusic_curves.command(f,inc,clock+lead) for f,inc in
                                  ((fade_in,True),(transition,False)) if f]
                if envelopes and s['begin'] and ('transition_clip_start' in s or groups):
                    raise ValueError('automated source begin trim not validated')
                base = '%s #i #B %d' % (name,s['begin']+end)
                if 'transition_clip_start' in s:
                    # Reconstruct this clip on its segment clock before
                    # applying fades, including when it starts inside a fade.
                    clock = s['transition_clip_start']
                    source_start = s.get('transition_source_start',0)
                    if 'transition_source_start' in s:
                        if (envelopes and not groups) or not 0 <= source_start <= begin < end <= s['samples']:
                            raise ValueError('invalid repeated fade piece')
                    lines.append(base + ('' if groups else envelope_commands(envelopes)) + gain_mod)
                    # For repeated pieces first remove the raw-media prefix,
                    # then position the result at its continuous segment time.
                    # Partitioning may slice begin further but must not change
                    # these two anchors or the fade shape/phase.
                    raw_trim = s['begin']+source_start
                    if raw_trim:
                        lines.append('group = -S1 #r %d' % raw_trim)
                    elapsed = 0
                    if groups:
                        # Restore clip time before independent graph stages.
                        # Then advance to segment time for transition fades.
                        elapsed = s['clip_elapsed']
                        if not 0 <= elapsed <= clock or clock - elapsed != s['start']:
                            raise ValueError('invalid repeated automation anchor')
                        if elapsed:
                            lines.append('group = -S1 #p %d' % elapsed)
                        # #i enables the configured playback clock. A short
                        # child in a longer layer can otherwise report a
                        # negative mixer position on its final decode buffer.
                        for group in groups:
                            lines.append('group = -S1 #i' + envelope_commands(group, samples=True))
                        clock = s['start'] if transition or fade_in else 0
                    if clock:
                        lines.append('group = -S1 #p %d' % clock)
                    trim = elapsed + clock + begin - source_start
                    lead, mods = fade_mods(0)
                elif envelopes and s['begin']:
                    # Clip automation is relative to the first played sample
                    # (after the source begin trim), as in legacy TXTP. Trim
                    # the file so both the curve and the fades share that clock.
                    trim = begin
                    lead, mods = fade_mods(0)
                    lines.append(base + ' #r %d' % s['begin']
                                 + envelope_commands(envelopes) + gain_mod)
                else:
                    trim = s['begin']+begin
                    lead, mods = fade_mods(s['begin'])
                    if envelopes or gain or lead:
                        lines.append(base + envelope_commands(envelopes) + gain_mod)
                    else:
                        # Preserve the exact old single-fade recipe form.
                        lines.append(base + mods.pop(0))
                if lead:
                    lines.append('group = -S1 #p %d' % lead)
                    trim += lead
                for mod in mods:
                    # #i: in a layer longer than this piece (a loop cut can
                    # make one) the decoder otherwise shifts a group fade.
                    lines.append('group = -S1 #i' + mod)
                if trim:
                    lines.append('group = -S1 #r %d' % trim)
                if pad:
                    lines.append('group = -S1 #p %d' % pad)
            elif envelopes:
                mods = envelope_commands(envelopes) + gain_mod
                if s['begin']:
                    # Clip automation is relative to the first played sample
                    # (after the source begin trim), as in legacy TXTP: a
                    # file-level trim moves the curve's clock to that sample.
                    lines.append("%s #i #B %d #r %d%s" % (name, s['begin'] + end, s['begin'], mods))
                else:
                    lines.append("%s #i #B %d%s" % (name, end, mods))
                # Trim at group level so the fade clock remains at clip origin.
                if begin:
                    lines.append("group = -S1 #r %d" % begin)
                if pad:
                    lines.append("group = -S1 #p %d" % pad)
            else:
                lines.append("%s #i #B %d #r %d%s" %
                             (name, s['begin'] + end, s['begin'] + begin, gain_mod))
                if pad:
                    lines.append("group = -S1 #p %d" % pad)
            # Manual NextBeat only. Apply this additional envelope after
            # the internal repeat envelopes, trim and placement. Partition
            # cuts can put the first audible sample partway into the fade.
            switch = s.get('switch_fade')
            if switch:
                clock = pad - begin
                elapsed = max(0, -clock - switch[0])
                if elapsed:
                    lines.append('group = -S1 #p %d' % elapsed)
                lines.append('group = -S1 #i' + wmusic_curves.command(switch, False, clock + elapsed))
                if elapsed:
                    lines.append('group = -S1 #r %d' % elapsed)
            if s.get('silent'):
                # Silenced in the default game state, as in the legacy
                # recipe: same timing, decoded as silence. Remove "?" to hear.
                if lines[first_line].startswith(('group =', '?')):
                    raise ValueError('invalid silent clip line')
                lines[first_line] = '?' + lines[first_line] + '  ##silenced'
        if len(spans) > 1:
            lines.append("group = -L%d #@layer-v" % len(spans))
        if trailing:
            lines.append("group = -S1 #P %d" % trailing)
    if loop and loop_start == 1 and len(chunks) == 1:
        # The whole recipe repeats: vgmstream ignores segment loop points
        # with a single segment, so loop the one top-level entry fully.
        lines.append("group = -S1 #e")
    lines.append("mode = segments")
    if loop:
        if loop_start is None:
            raise ValueError("missing repeating window")
        if not (loop_start == 1 and len(chunks) == 1):
            lines.extend(["loop_start_segment = %d" % loop_start,
                          "loop_end_segment = %d" % len(chunks)])
    return '\n'.join(lines) + '\n'


def probe(cli, path):
    out = subprocess.run([str(cli), '-m', str(path)], check=True,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, timeout=60).stdout
    def number(pattern):
        m = re.search(pattern, out, re.MULTILINE)
        if not m:
            raise ValueError("decoder metadata missing: " + pattern)
        return int(m.group(1))
    return dict(path=str(path), rate=number(r'^sample rate:\s*(\d+)'),
                channels=number(r'^channels:\s*(\d+)'),
                samples=number(r'^stream total samples:\s*(\d+)'))


def main(argv=None):
    from . import wmusic_fades
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('manifest', type=Path)
    p.add_argument('--playlist', type=int)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--segments', type=int, nargs='+')
    mode.add_argument('--playlist-body', metavar='loop|N',
                      help='Isolated playlist audition. Keep intro and loop body, or play N cycles then the suffix.')
    p.add_argument('--media-dir', type=Path, required=True)
    p.add_argument('--media-map', type=Path,
                   help='JSON object: numerical media ID -> filename relative to media-dir')
    p.add_argument('--cli', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--loop', action='store_true')
    p.add_argument('--loop-from', type=int,
                   help='1-based first repeating segment (requires --loop)')
    p.add_argument('--fade-offset-model', choices=wmusic_fades.OFFSET_MODELS,
                   help='Manual last-serialized match hypothesis. Split anchors outgoing ends and incoming starts.')
    p.add_argument('--fade-curve-model', choices=wmusic_fades.CURVE_MODELS,
                   help='With --fade-offset-model only. Default legacy. Interpolation is a manual curve hypothesis.')
    p.add_argument('--bridge-records', type=Path,
                   help='Local !music-overlap-bridges.json from automatic overlap generation; manual candidates only')
    p.add_argument('--bridge-rule-order', choices=('last-serialized',),
                   help='Explicit zero-fade bridge rule-order hypothesis, not runtime verified')
    args = p.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
        if manifest.get('schema') != 2:
            raise ValueError('regenerate metadata with the current wwiser before scheduling')
        from .wmusic_auto import AutoOverlap, discover
        if args.playlist_body is not None:
            if args.loop or args.loop_from is not None:
                raise ValueError('playlist body determines the loop boundaries')
            policy = args.playlist_body
            if policy != 'loop':
                policy = int(policy)
            pid, ids, first, _ = discover(manifest, body=policy)
            if args.playlist is not None and args.playlist != pid:
                raise ValueError('playlist ID differs from the isolated playlist')
            args.playlist, args.segments = pid, ids
            args.loop = first is not None
            args.loop_from = first+1 if args.loop else 1
            if args.output.suffix.lower() != '.txtp':
                raise ValueError('playlist audition requires a .txtp output')
        elif args.playlist is None:
            raise ValueError('explicit segments require --playlist')
        elif args.loop_from is None:
            args.loop_from = 1
        resolver = AutoOverlap(args.media_dir, args.cli, media_map=args.media_map)
        rules, segments = select(manifest, args.playlist, args.segments)
        from . import wmusic_bridges
        loop_from = args.loop_from-1
        bridged = False
        if args.fade_curve_model and not args.fade_offset_model:
            raise ValueError('a curve model requires a manual fade-offset model')
        if args.bridge_rule_order and args.fade_offset_model:
            raise ValueError('choose either the zero-fade bridge hypothesis or a fade-offset model')
        manual_bridge = args.bridge_rule_order is not None
        if args.bridge_records and not (args.fade_offset_model or manual_bridge):
            raise ValueError('bridge records require an explicit manual candidate model')
        if args.fade_offset_model or manual_bridge:
            suffix = '-bridge-candidate.txtp' if manual_bridge else '-fade-candidate.txtp'
            if not args.output.name.endswith(suffix):
                raise ValueError('manual candidate requires output ending ' + suffix)
            records = (wmusic_bridges.load_registry(json.loads(args.bridge_records.read_text(encoding='utf-8')),manifest)
                       if args.bridge_records else {})
            segments,rules,loop_from,bridged = wmusic_bridges.plan(
                segments,rules,args.loop,loop_from,records,fade_model=args.fade_offset_model,
                last_match=manual_bridge)
            if manual_bridge and not bridged:
                raise ValueError('selected edges have no bridge')
        media = resolver.resolve_media(segments)
        prepared = [wmusic_bridges.prepare(s, media) for s in segments]
        if args.fade_offset_model:
            curves = args.fade_curve_model or 'legacy'
            # The documented pair is the one automatic mode uses and the
            # decoder tests validate: it may also shift by an action delay
            # and clip an early linear fade-in. Other hypotheses stay strict.
            documented = (args.fade_offset_model == wmusic_fades.DOCUMENTED_MODEL
                          and curves == wmusic_fades.DOCUMENTED_CURVES)
            windows = wmusic_fades.schedule(prepared, rules, args.loop, args.fade_offset_model,
                                            loop_from, allow_zero_bridge=bridged, curve_model=curves,
                                            allow_delay=documented, clip_fade_in=documented)
        else:
            windows = schedule(prepared, rules, args.loop, loop_from, allow_zero_bridge=bridged)
        recipe = txtp(windows, args.output, args.loop, manifest.get('master_gain_db', 0.0))
        if args.playlist_body is not None:
            label = ('intro and repeating body, later entries excluded' if args.loop else
                     '%d body cycles followed by same-playlist suffix' % policy)
            recipe = '# Listening arrangement: %s (no runtime trigger inferred)\n' % label + recipe
        if manual_bridge:
            recipe = '# Experimental zero-fade bridge: last serialized matching rule hypothesis; not runtime validated\n' + recipe
        if args.fade_offset_model:
            recipe = '# Experimental transition fades: %s offset hypothesis; last serialized matching rule; not runtime validated\n' % args.fade_offset_model + recipe
            if args.fade_curve_model == 'interpolation':
                recipe = '# Experimental interpolation curves (approximate, not runtime validated)\n' + recipe
            if bridged:
                recipe = '# Experimental bridge fade anchors: entry/exit cue hypotheses; not runtime validated\n' + recipe
        with args.output.open('x', encoding='utf-8') as f:
            f.write(recipe)
        print("Experimental deterministic audition:", args.output)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        p.exit(2, "Unsupported or failed: %s. Legacy TXTP unchanged.\n" % exc)


if __name__ == '__main__':
    main()
