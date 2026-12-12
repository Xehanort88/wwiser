"""Explicit finite NextBeat experiment for a direct, named switch transition.

The source starts with its own pre-entry. Requests count from the first entry cue.
No event, stream readiness, rule priority or switch change is inferred.
"""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import tempfile

from ...parser import wparser
from .. import wgenerator, wlocator
from . import wmusic_fades, wmusic_overlap as w, wmusic_scope as scope, wmusic_timeline
from .wmusic_auto import AutoOverlap

MAX_FRAME = 0x7fffffff


def next_beat(meter, rate, request, delay, clock, *, restart_period=None):
    """First rounded beat strictly after the ready frame, relative to entry."""
    if (not scope._valid_meter(meter) or type(rate) is not int or rate <= 0 or
            any(type(n) is not int or not 0 <= n <= MAX_FRAME for n in (request, delay))):
        raise ValueError('invalid meter, rate or request timing')
    period = Fraction(60 * rate, 1) / Fraction(meter['fTempo'])
    if clock == 'entry-quarter':
        period *= Fraction(4, meter['uTimeSigBeatValue'])
    elif clock != 'entry-bpm':
        raise ValueError('choose an explicit entry-relative beat model')
    ready = request + delay
    if period < 1 or ready >= MAX_FRAME:
        raise ValueError('unsupported beat period or ready frame')
    base = 0
    if restart_period is not None:
        if type(restart_period) is not int or not 0 < restart_period <= MAX_FRAME:
            raise ValueError('invalid repeat period')
        # Apply preparation once, then choose the clock for the ready frame.
        base = ready - (ready % restart_period)
        ready -= base
    # Round each absolute beat once. A rational beat just above ready can
    # round back onto ready, in which case the next distinct beat is needed.
    number = ready // period + 1
    if round(number * period) <= ready:
        number += 1
    beat = round(number * period)
    if restart_period is not None and beat >= restart_period:
        # Entry is local beat zero, including a non-integral beat count.
        number, beat = 0, restart_period
    beat += base
    if beat > MAX_FRAME:
        raise ValueError('beat outside decoder range')
    return number, beat


def _switch(index, bank, switch_id, row):
    tree = dict(bank=bank, switch_id=switch_id, children=[])
    if index._unique((bank, switch_id)).get_name() != scope.SWITCH:
        raise ValueError('expected a music switch ID')
    obj, = index.snapshot(tree)['objects']
    if (obj['status'] != 'ok' or obj['kind'] != scope.SWITCH or obj['DirectParentID'] != 0
            or any(c['status'] != 'ok' for c in obj['children'])):
        raise ValueError('requires a complete top-level switch in one bank')
    rules = obj['pRules']
    if type(row) is not int or not 0 <= row < len(rules) or len(rules) != obj['numRules']:
        raise ValueError('invalid zero-based switch rule index')
    children = {c['id']: c['kind'] for c in obj['children']}
    for r in rules:
        if (r['uNumSrc'] != 1 or r['uNumDst'] != 1 or
                any(v not in children and v not in (-1, 0) for v in r['srcID'] + r['dstID'])):
            raise ValueError('unresolved or non-direct switch selectors')
    rule = rules[row]
    src, dst = rule['srcID'][0], rule['dstID'][0]
    if src == dst or any(children.get(i) != scope.PLAYLIST for i in (src, dst)):
        raise ValueError('choose a named transition between different direct playlists')
    matches = [i for i, r in enumerate(rules)
               if r['srcID'][0] in (src, -1) and r['dstID'][0] in (dst, -1)]
    # An isolated audition cannot implement an authored stop. Only the
    # neutral no-fade, pre-entry-enabled start is compatible with this start.
    for r in rules:
        a, b = r['srcID'][0], r['dstID'][0]
        if a in (dst, -1) and b == 0:
            raise ValueError('explicit switch stop unsupported')
        if a == 0 and b in (src, -1):
            start = r['AkMusicTransDstRule']
            prev = r['AkMusicTransSrcRule']
            if (r['AllocTransObjectFlag'] or prev['eSyncType'] != 7 or prev['uCueFilterHash']
                    or prev['transitionTime'] or prev['iFadeOffset'] or not start['bPlayPreEntry']
                    or any(start[k] for k in ('transitionTime', 'iFadeOffset', 'uCueFilterHash',
                                             'uJumpToID', 'eJumpToType', 'eEntryType',
                                             'bDestMatchSourceCueName'))):
                raise ValueError('non-neutral switch start unsupported')
    route = obj['switch']
    if (route['uMode'] != 0 or route['uTreeDepth'] != 1 or
            len(route['Arguments']['pArguments']) != 1):
        raise ValueError('requires a single best-match switch argument')
    argument, = route['Arguments']['pArguments']
    root, = route['AkDecisionTree']['pNodes']
    if (not scope._concrete(argument['ulGroup']) or argument['eGroupType'] not in (0, 1)
            or root['key'] != 0 or root['uProbability'] != 100):
        raise ValueError('unsupported decision tree root or group')
    leaves = root['pNodes']
    keys = []
    for pid in (src, dst):
        paths = [n for n in leaves if n.get('audioNodeId') == pid]
        if (len(paths) != 1 or not scope._concrete(paths[0]['key']) or paths[0]['uProbability'] != 100
                or sum(n['key'] == paths[0]['key'] for n in leaves) != 1):
            raise ValueError('ambiguous or conditional switch path')
        keys.append(paths[0]['key'])
    jump = obj['jumps'][row]
    out = rule['AkMusicTransSrcRule']
    inc = rule['AkMusicTransDstRule']
    if (jump['status'] != 'ok' or jump['path'] != [0] or not jump['single_leaf']
            or jump['bank'] != bank or jump['playlist'] != dst
            or rule['AllocTransObjectFlag'] or any('custom' in k for k in rule)
            or out['eSyncType'] != 3 or out['uCueFilterHash'] or not out['bPlayPostExit']
            or out['transitionTime'] <= 0 or out['eFadeCurve'] not in range(9)
            or not inc['bPlayPreEntry'] or inc['eEntryType'] or inc['uCueFilterHash']
            or inc['bDestMatchSourceCueName'] or inc['transitionTime'] or inc['iFadeOffset']):
        raise ValueError('requires direct NextBeat, one source fade and a single SpecificItem root ending')
    return src, dst, jump, out, matches, argument, keys


def _render(bank, src, dst):
    # Two independent playlist captures from the same parsed bank. No joins
    # across files or stale sidecars. Do not touch the user's normal outputs.
    with tempfile.TemporaryDirectory() as tmp:
        locator = wlocator.Locator()
        locator.register_banks([bank])
        locator.set_root_path(tmp)
        locator.set_txtp_path('out')
        locator.setup()
        generator = wgenerator.Generator([bank], locator)
        generator.set_filter([str(src), str(dst)])
        generator.set_music_overlap(True)
        generator.set_dupes(True)
        generator.generate()
        found = {}
        for path in (Path(tmp) / 'out').glob('*.txtp.overlap.json'):
            m = json.loads(path.read_text(encoding='utf-8'))
            w.check_manifest(m)
            root = m['tree']
            if len(root['children']) != 1:
                raise ValueError('ambiguous playlist capture')
            playlist = root['children'][0]
            pid = playlist['playlist']
            if (pid in found or pid not in (src, dst) or playlist['bank'] != bank.get_id()
                    or playlist['loop'] not in (None, 1) or playlist['delay']):
                raise ValueError('unexpected, duplicate or delayed playlist capture')
            found[pid] = m
        if set(found) != {src, dst}:
            raise ValueError('missing isolated playlist capture')
        return found[src], found[dst]


def _active(index, manifest, pid, item_id, destination=False):
    """Check the selected leaf and underlying track before resolving any media."""
    bank = manifest['tree']['children'][0]['bank']
    objects = {o['id']: o for o in manifest['music_scope']['objects'] if o['bank'] == bank}
    obj = objects[pid]
    if obj['status'] != 'ok' or obj['item_status'] != 'ok':
        raise ValueError('incomplete playlist scope')
    item = obj['playlist']['pPlayList'][0]
    if destination and item['playlistItemID'] != item_id:
        raise ValueError('destination root does not match the selected item')
    # Only the first leaf. Naming it never authorizes a jump into a suffix,
    # a step selection or a random choice.
    has_suffix = False
    while item['NumChildren']:
        if (item['eRSType'] or item['Loop'] != 1 or item['LoopMin'] or item['LoopMax']
                or (destination and item['NumChildren'] != 1)):
            raise ValueError('requires a fixed continuous sequence')
        has_suffix |= item['NumChildren'] > 1
        item = item['pPlayList'][0]
    sid = item['SegmentID']
    if ((not destination and item['playlistItemID'] != item_id) or item['LoopMin'] or item['LoopMax']
            or item['Loop'] not in (0, 1) or (destination and item['Loop'] != 1)):
        raise ValueError('requires the first active source item and a fixed ending')
    if has_suffix and item['Loop'] != 0:
        raise ValueError('finite source with a subsequent playlist entry is unsupported')
    seg = objects[sid]
    meter = seg['effective_meter']
    if (seg['status'] != 'ok' or meter['status'] != 'ok' or seg['DirectParentID'] != pid
            or len(seg['children']) != 1 or seg['children'][0]['status'] != 'ok'):
        raise ValueError('unresolved meter or unsupported segment tracks')
    rules, (selected,) = w.select(manifest, pid, [sid])
    if any(0 in r['src'] or 0 in r['dst'] for r in rules):
        raise ValueError('explicit playlist start/stop unsupported')
    if (selected.get('initial_delay_ms') or selected['bank'] != bank or 'clip' not in selected
            or selected['clip']['bank'] != bank or selected['clip']['automation']):
        raise ValueError('requires one simple same-bank clip without automation or action delay')
    track = index._unique((bank, seg['children'][0]['id']))
    if (track.find1(name='eTrackType').value() != 0 or track.find1(name='numSources').value() != 1
            or track.find1(name='numPlaylistItem').value() != 1
            or track.find1(name='sourceID').value() != selected['clip']['media']):
        raise ValueError('unsupported track or media reference')
    for node in (track, index._unique((bank, sid)), index._unique((bank, pid)),
                 index._unique((bank, obj['DirectParentID']))):
        for name in ('ulNumRTPC', 'ulNumStateGroups', 'NumStingers', 'uNumFx'):
            field = node.find1(name=name)
            if field is not None and field.value():
                raise ValueError('state, RTPC, stinger or effect processing unsupported')
    lookahead = track.find1(name='iLookAheadTime').value()
    if lookahead < 0:
        raise ValueError('invalid track look-ahead')
    if not destination and item['Loop'] == 0:
        selected['restarts'] = True
    return selected, meter, lookahead


def _repeat_rule(manifest, pid, source, row):
    """Resolve only the named playlist row, independently of the switch matrix."""
    if not source.get('restarts'):
        raise ValueError('repeat requires an infinite first source leaf')
    obj, = [o for o in manifest['music_scope']['objects']
            if (o['bank'], o['id']) == (source['bank'], pid)]
    rules = manifest['tree']['children'][0]['rules']
    raw = obj['pRules']
    if (type(row) is not int or not 0 <= row < len(rules)
            or len(raw) != len(rules) or len(raw) != obj['numRules']):
        raise ValueError('invalid zero-based playlist repeat rule index')
    sid = source['id']
    matches = []
    for i, (r, bank_row) in enumerate(zip(rules, raw)):
        if (bank_row['uNumSrc'] != 1 or bank_row['uNumDst'] != 1
                or r['src'] != bank_row['srcID'] or r['dst'] != bank_row['dstID']):
            raise ValueError('unsupported playlist repeat selectors')
        if r['src'][0] in (sid, -1) and r['dst'][0] in (sid, -1):
            matches.append(i)
    rule = rules[row]
    if (row not in matches or raw[row]['AllocTransObjectFlag'] or rule['bridge'] is not None
            or any(rule['selectors'].values()) or rule['sync'] != 7 or rule['entry'] != 0
            or not rule['pre'] or not rule['post']):
        raise ValueError('requires a matching direct exit-to-entry repeat with pre and post enabled')
    return rule, matches


def capture(path, switch_id, row, source_item, *, repeat_rule_index=None):
    parser = wparser.Parser()
    if not parser.parse_bank(str(path)):
        raise ValueError('expected an unwrapped Wwise bank')
    bank, = parser.get_banks()
    if bank.get_version() not in (134, 135) or bank.get_error_count() or bank.get_skip_count():
        raise ValueError('requires a completely parsed version 134 or 135 bank')
    index = scope.MusicScope()
    for node in bank.find(name='listLoadedItem').get_children():
        sid = node.find1(type='sid')
        if sid:
            index.register(bank.get_id(), sid.value(), node)
    src, dst, jump, fade, matches, argument, keys = _switch(index, bank.get_id(), switch_id, row)
    first, last = _render(bank, src, dst)
    source, meter, source_lookahead = _active(index, first, src, source_item)
    ending, dest_meter, lookahead = _active(index, last, dst, jump['item'], True)
    if ending['id'] != jump['single_leaf'] or ending['entry'] != 0 or ending['exit'] != ending['duration']:
        raise ValueError('requires a full-length destination with entry at zero')
    info = dict(bank=bank.get_id(), switch=switch_id, selected_rule=row, matching_rules=matches,
                source_fade_ms=fade['transitionTime'], source_offset_ms=fade['iFadeOffset'],
                source_curve=fade['eFadeCurve'],
                source_playlist=src, destination_playlist=dst, switch_group=argument, switch_keys=keys,
                source_item=source_item, destination_item=jump['item'],
                source_segment=source['id'], destination_segment=ending['id'],
                source_meter=meter, destination_meter=dest_meter,
                destination_lookahead_ms=lookahead)
    if repeat_rule_index is not None:
        repeat, matches = _repeat_rule(first, src, source, repeat_rule_index)
        source['repeat_rule'] = repeat
        info.update(repeat_rule_index=repeat_rule_index, matching_repeat_rules=matches,
                    repeat_rule=repeat, source_lookahead_ms=source_lookahead)
    return [source, ending], fade, info


def _repeat_spans(source, dest, rule, model, overlap, sync, start, duration, curve):
    """Finite prefix of the chosen self-loop, with a separate switch envelope."""
    if overlap not in ('tails', 'live', 'running') or model not in ('start', 'end'):
        raise ValueError('choose repeat fade placement and overlap hypotheses')
    period = source['x'] - source['e']
    if period <= 0:
        raise ValueError('source entry and exit cues coincide: no musical period')
    stop = start + duration
    # live/tails freeze the set of voices just before sync. running also
    # schedules repeats during the outgoing switch fade. Endpoints exclusive.
    horizon = stop if overlap == 'running' else sync
    count = (horizon - 1) // period + 1
    if count + 1 > wmusic_timeline.MAX_INSTANCES:
        raise ValueError('repeat instance budget exceeded')
    # Compile a single selected edge. The first copy gives its outgoing
    # envelope and the second its incoming envelope. No implicit row order.
    pair = [source, source]
    if any(rule['source_fade'][:2] + rule['dest_fade'][:2]):
        windows = wmusic_fades.schedule(pair, [rule], False, model, curve_model='interpolation')
    else:
        windows = w.schedule(pair, [rule])
    outgoing, incoming = (span[0] for span in windows[0])
    internal = outgoing.get('transition_fade')
    if internal and source['begin'] + internal[0] + internal[1] > MAX_FRAME:
        raise ValueError('repeat envelope outside decoder range')
    if internal and internal[0] < source['x']:
        raise ValueError('repeat fade before exit would need a cancellation model')
    spans, voices = [], []
    for i in range(count):
        origin = i * period
        entry = origin + source['e']
        exit_at = origin + source['x']
        # A pre-entry can already be sounding when its associated exit
        # transition is superseded. Keep its inbound envelope on its own clock.
        item = dict(incoming if i else source, occurrence=(i, 0), origin=origin)
        end = source['t']
        if exit_at < horizon and internal:
            item['transition_fade'] = internal
            end = outgoing['t']
        if origin + end <= sync:
            role = 'finished'
        elif exit_at < sync:
            role = 'previous'
        elif origin >= sync:
            role = 'future'
        elif entry >= sync:
            role = 'pre-entry'
        else:
            role = 'active'
        # Previous tails either ring out independently or receive both
        # envelopes. Never replace the repeat fade with the switch fade.
        if origin + end > start and not (role == 'previous' and overlap == 'tails'):
            item['switch_fade'] = (start - origin, duration, curve)
            end = min(end, stop - origin)
        if origin + end > MAX_FRAME:
            raise ValueError('repeat tail outside decoder range')
        spans.append((item, 0, end, origin))
        voices.append(dict(iteration=i, role=role, origin=origin, entry=entry, exit=exit_at,
                           end=origin + end, repeat_in='transition_fade_in' in item,
                           repeat_out='transition_fade' in item, switch_out='switch_fade' in item))
    if not any(v['end'] == stop and v['switch_out'] for v in voices):
        raise ValueError('no source voice covers the end of the switch fade')
    spans.append((dict(dest, occurrence=(count, 0), origin=sync), 0, dest['t'], sync))
    windows = [spans]
    w.compile_windows(windows)  # validate layer and group budgets in inspection mode too
    return windows, voices


def plan(segments, media, fade, meter, request, delay, clock, model, *,
         beat_phase=None, repeat_fade_model=None, overlap_model=None):
    source, dest = [w.prepare(s, media) for s in segments]
    if ('clips' in source or 'clips' in dest or dest['e'] or dest['x'] != dest['t']
            or model not in ('start', 'end')):
        raise ValueError('unsupported clip, ending or offset model')
    rate = source['rate']
    repeat = segments[0].get('repeat_rule')
    period = source['x'] - source['e']
    if period <= 0:
        # Coincident entry and exit cues: no musical period to count beats
        # or repeats in (iterations below divide by it).
        raise ValueError('source entry and exit cues coincide: no musical period')
    if repeat is None:
        if any(v is not None for v in (beat_phase, repeat_fade_model, overlap_model)):
            raise ValueError('repeat hypotheses require an explicit playlist repeat rule index')
        number, relative = next_beat(meter, rate, request, delay, clock)
        if segments[0].get('restarts') and source['e'] + relative >= period:
            raise ValueError('next occurrence may already be in pre-entry')
    else:
        if not segments[0].get('restarts'):
            raise ValueError('repeat requires an infinite source')
        if dest['rate'] != rate or dest['channels'] != 2:
            raise ValueError('requires stereo sources at a common rate')
        if beat_phase not in ('restart', 'continuous'):
            raise ValueError('choose an explicit repeat beat phase')
        number, relative = next_beat(meter, rate, request, delay, clock,
                                     restart_period=period if beat_phase == 'restart' else None)
    sync = source['e'] + relative
    duration = w.frames(fade['transitionTime'], rate)
    offset = w.frames(fade['iFadeOffset'], rate)
    start = sync + offset - (duration if model == 'end' else 0)
    if (duration <= 0 or start < sync or max(start + duration, source['begin'] + source['t'],
            dest['begin'] + dest['t'], sync + dest['t']) > MAX_FRAME):
        raise ValueError('beat or complete fade outside supported source window')
    timing = dict(rate=rate, clock=clock, request_frame=request, ready_delay_frames=delay,
                  ready_frame=request+delay, beat_number=number, beat_frame=relative,
                  entry_frame=source['e'], sync_frame=sync,
                  fade_offset_model=model, fade_start=start, fade_end=start+duration,
                  frames=max(sync+dest['t'], start+duration))
    if repeat is not None:
        windows, voices = _repeat_spans(source, dest, repeat, repeat_fade_model, overlap_model,
                                        sync, start, duration, fade['eFadeCurve'])
        timing.update(beat_phase=beat_phase, repeat_fade_offset_model=repeat_fade_model,
                      overlap_model=overlap_model, period_frames=period,
                      request_iteration=request // period, ready_iteration=(request+delay) // period,
                      beat_iteration=relative // period, beat_in_iteration=relative % period,
                      active_before_sync=(relative-1) // period, source_instances=voices,
                      frames=max(timing['frames'], max(v['end'] for v in voices)))
        return windows, timing
    if sync >= source['x'] or start + duration > source['t']:
        raise ValueError('beat or complete fade outside supported source window')
    # Only this copy gets a virtual exit. Scope, jump, entry and ready-time
    # checks are complete. Reuse the existing isolated finite fade compiler.
    edge = dict(src=[source['id']], dst=[dest['id']], sync=7, entry=0, pre=True, post=True,
                selectors={}, bridge=None, source_fade=[fade['transitionTime'], fade['iFadeOffset'],
                                                       fade['eFadeCurve']], dest_fade=[0, 0, 4])
    windows = wmusic_fades.schedule([dict(source, x=sync), dest], [edge], False, model,
                                    curve_model='interpolation')
    return windows, timing


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('bank', type=Path)
    p.add_argument('--switch', type=int, required=True)
    p.add_argument('--rule-index', type=int, required=True, help='Zero-based, explicitly named row')
    p.add_argument('--source-item', type=int, required=True, help='First playable playlist item ID')
    p.add_argument('--request-frame', type=int, required=True, help='Samples after the first source entry cue')
    p.add_argument('--ready-delay-frames', type=int, required=True, help='Assumed extra preparation time')
    p.add_argument('--clock', choices=('entry-bpm', 'entry-quarter'), required=True)
    p.add_argument('--fade-offset-model', choices=('end', 'start'), required=True)
    p.add_argument('--repeat-rule-index', type=int, help='Zero-based rule in the source playlist')
    p.add_argument('--beat-phase', choices=('restart', 'continuous'),
                   help='Restart on each entry or keep the first entry clock')
    p.add_argument('--repeat-fade-offset-model', choices=('end', 'start'),
                   help='Independent offset hypothesis for the playlist repeat')
    p.add_argument('--overlap-model', choices=('tails', 'live', 'running'),
                   help='Preserve previous tails, fade live voices, or keep repeating through fade')
    p.add_argument('--media-dir', type=Path, required=True)
    p.add_argument('--media-map', type=Path)
    p.add_argument('--cli', type=Path, required=True)
    p.add_argument('--output', type=Path, help='Optional new -nextbeat-candidate.txtp (otherwise inspect only)')
    args = p.parse_args(argv)
    try:
        if args.output and not args.output.name.endswith('-nextbeat-candidate.txtp'):
            raise ValueError('use a new -nextbeat-candidate.txtp filename')
        choices = (args.repeat_rule_index, args.beat_phase, args.repeat_fade_offset_model, args.overlap_model)
        if any(v is not None for v in choices) and None in choices:
            raise ValueError('supply repeat rule index, beat phase, repeat fade offset and overlap model together')
        segments, fade, info = capture(args.bank, args.switch, args.rule_index, args.source_item,
                                       repeat_rule_index=args.repeat_rule_index)
        resolver = AutoOverlap(args.media_dir, args.cli, media_map=args.media_map)
        windows, timing = plan(segments, resolver.resolve_media(segments), fade,
                               info['source_meter']['meter'], args.request_frame,
                               args.ready_delay_frames, args.clock, args.fade_offset_model,
                               beat_phase=args.beat_phase, repeat_fade_model=args.repeat_fade_offset_model,
                               overlap_model=args.overlap_model)
        report = dict(info, **timing)
        if args.output:
            recipe = w.txtp(windows, args.output)
            with args.output.open('x', encoding='utf-8') as f:
                f.write('# Manual NextBeat candidate with interpolation. Explicit row and timing hypotheses, unverified in game.\n')
                for name, value in report.items():
                    if name == 'source_instances':
                        for voice in value:
                            f.write('# source_instance = %s\n' % json.dumps(voice, allow_nan=False))
                        continue
                    f.write('# %s = %s\n' % (name, json.dumps(value, allow_nan=False)))
                f.write(recipe)
        print(json.dumps(report, indent=2, allow_nan=False))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, subprocess.SubprocessError) as exc:
        p.exit(2, 'Unsupported or failed: %s\n' % exc)


if __name__ == '__main__':
    main()
