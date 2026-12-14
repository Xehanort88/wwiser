"""Conservative automatic listening arrangements; never replace legacy TXTP."""
import json
import logging
import os
from pathlib import Path
import re
import subprocess
from . import wmusic_overlap as overlap, wmusic_output as output, wmusic_bridges as bridges
from . import wmusic_resample as resample, wmusic_fades as fades

LIMIT = 128


RULE_TIE = 'no unique direct transition rule'


def discover(manifest, ordered_random=False, *, body=None, report=None):
    """One isolated playlist, explicit finite repetitions, terminal infinite loop.

    Continuous random groups may be auditioned in authored list order only
    with explicit permission. This is not a simulation of Wwise randomisation.
    Manual body='loop' keeps the intro and one repeating region. A positive
    count expands that region before the remaining same-playlist entries.
    A given report dict gets step=True when a step group chose among children.
    """
    if body is not None and body != 'loop' and (type(body) is not int or not 1 <= body <= LIMIT):
        raise ValueError('body must be loop or a positive count within the entry budget')
    overlap.check_manifest(manifest)
    objects = overlap.scope_objects(manifest)
    p = manifest['tree']
    while p['playlist'] is None:
        # Empty sibling branches (no playlist, segment or clip anywhere
        # below them) play nothing and cannot affect the arrangement.
        live = overlap.content_children(p)
        if (p['segment'] is not None or 'clip' in p
                or (p['switch'] and not overlap.resolved_switch(p, objects))
                or p['gain'] or (p['delay'] and not overlap.valid_action_delay(p)) or p['dynamic'] or p['event']
                or p['loop'] not in (None, 1) or len(live) != 1
                or p['type'] not in ('.', 'N', 'L', 'SC')):
            raise ValueError('not an isolated deterministic playlist path')
        p = live[0]
    candidate = False
    # Step groups play one child per play of the group (each loop is a
    # play) and remember their position: sequence step walks the authored
    # order; random step is auditioned the same way only when allowed.
    steps = {}

    def play(n):
        """One play of n: its entries and an optional infinite region."""
        if n['segment'] is not None:
            return [n['segment']], None
        children = n['children']
        if n['type'] in ('SS', 'RS'):
            if len(children) > 1 and report is not None:
                report['step'] = True
            at = steps.get(id(n), 0)
            steps[id(n)] = (at + 1) % len(children)
            children = [children[at]]
        seq, start = [], None
        for child in children:
            if start is not None and body is None:
                # A playlist never leaves an infinite loop on its own, so
                # later entries are unreachable within this playlist.
                break
            part, loop_at = visit(child)
            if loop_at is not None:
                if start is not None:
                    raise ValueError('multiple infinite regions require a runtime trigger')
                start = (len(seq) + loop_at[0], len(seq) + loop_at[1])
            seq.extend(part)
            if len(seq) > LIMIT:
                raise ValueError('arrangement entry budget exceeded')
        return seq, start

    def visit(n):
        nonlocal candidate
        if (n is not p and n['playlist'] is not None or n['switch']
                or n['gain'] or n['delay'] or n['event']
                or (n['dynamic'] and not overlap.segment_state_only(n))
                or any(n.get('loop_range', ()))):
            raise ValueError('unsupported playlist scope, property or loop variation')
        if (n['segment'] is None and not n['children'] and n['type'] == 'N'
                and n.get('playlist_item') is not None):
            # A playlist item without a segment (ID 0) plays nothing.
            return [], None
        if n['segment'] is None:
            kind = n['type']
            if kind in ('RC', 'RS') and ordered_random:
                candidate = True
            elif kind not in ('N', 'SC', '.', 'L', 'SS'):
                raise ValueError('random or step playlist is not deterministic')
            if kind in ('N', '.', 'L') and len(n['children']) != 1 or not n['children']:
                raise ValueError('parallel, empty or ambiguous wrapper')
        count = n['loop']
        if count is None:
            count = 1
        if not isinstance(count, int) or not 0 <= count <= LIMIT:
            raise ValueError('invalid or excessive loop count')
        seq, start, seen = [], None, {}
        for _ in range(count or LIMIT + 1):
            if count == 0:
                # Infinite: repeat plays until every step position (and so
                # every later play) repeats the start of an earlier play.
                state = tuple(sorted(i for i in steps.items() if i[1]))
                if state in seen:
                    start = (seen[state], len(seq))
                    break
                seen[state] = len(seq)
            part, loop_at = play(n)
            if loop_at is not None:
                if count != 1:
                    if body is not None:
                        raise ValueError('nested repetition around an infinite loop')
                    # The inner infinite loop never returns, so later plays
                    # of this repetition are unreachable (as with entries
                    # after an infinite loop).
                    start = (len(seq) + loop_at[0], len(seq) + loop_at[1])
                    seq.extend(part)
                    break
                start = loop_at
            seq.extend(part)
            if len(seq) > LIMIT:
                raise ValueError('arrangement entry budget exceeded')
        if not seq and n is p:
            raise ValueError('empty arrangement')
        if start is not None and start[0] == start[1]:
            raise ValueError('infinite loop of empty playlist items')
        return seq, start

    ids, region = visit(p)
    if region is None:
        if body is not None:
            raise ValueError('playlist has no infinite body')
        return p['playlist'], ids, None, candidate
    first, end = region
    if body is None or body == 'loop':
        return p['playlist'], ids[:end], first, candidate or body is not None
    if len(ids) + (body-1)*(end-first) > LIMIT:
        raise ValueError('expanded body exceeds arrangement entry budget')
    return p['playlist'], ids[:first] + ids[first:end]*body + ids[end:], None, True


# A regular TXTP media line: indent, media path, then modifiers or comments.
LEGACY_MEDIA = re.compile(r'^(\s*)(?![#?]|\w+\s*=)(\S.*?)((?:\s+#.*)?)$')
# Time modifiers (trims, body, padding, loop points): seconds have a '.' or
# ':', a bare integer counts samples.
LEGACY_TIME = re.compile(r'#[bBrRpPI]((?:\s+-?[0-9.:]+)+)')
LEGACY_SUBSONG = re.compile(r'#s\s*(\d+)')


class AutoOverlap:
    def __init__(self, media_dir, cli, ordered_random=False, media_map=None, resampler=None):
        if not media_dir or not cli:
            raise ValueError('select a local media directory and vgmstream CLI executable')
        self.root = Path(media_dir).resolve()
        self.cli = Path(cli).resolve()
        if not self.root.is_dir() or not self.cli.is_file():
            raise ValueError('select a local media directory and vgmstream CLI executable')
        self.ordered_random = ordered_random
        # Opt-in: local resampled WAV copies of audible media (ffmpeg path).
        self.resampler = resample.Resampler(resampler, self.cli) if resampler else None
        self.mapping = json.loads(Path(media_map).read_text(encoding='utf-8')) if media_map else {}
        if not isinstance(self.mapping, dict) or any(not isinstance(v, str) for v in self.mapping.values()):
            raise ValueError('media map must be an object of ID to relative filename')
        self.index = {}
        self.probes = {}
        self.results = []
        self.duplicate_attempts = set()
        self.bridge_records = {}
        self.deferred = []
        self.finishing = False
        self.titles = {}            # legacy path: full (long) name for tags
        self.short_duplicates = 0
        for path in sorted(self.root.rglob('*')):
            if path.is_file() and path.stem.isdigit():
                self.index.setdefault(path.name.lower(), []).append(path)

    def media(self, clip):
        mid = clip['media']
        qualified = '%s:%s' % (clip.get('bank'), mid)
        key = qualified if qualified in self.mapping else str(mid)
        if key in self.mapping:
            path = (self.root / self.mapping[key]).resolve()
            if self.root not in path.parents or not path.is_file():
                raise ValueError('mapped media missing or outside media directory')
        else:
            paths = self.index.get(('%d.%s' % (mid, clip['extension'])).lower(), [])
            if len(paths) != 1:
                raise ValueError('missing or ambiguous media ID %s' % mid)
            path = paths[0].resolve()
            if self.root not in path.parents:
                raise ValueError('media resolves outside selected directory')
        if path not in self.probes:
            self.probes[path] = overlap.probe(self.cli, path)
        return self.probes[path]

    def resolve_media(self, segments):
        clips = [c for s in segments for c in overlap.segment_clips(s)]
        banks = {}
        for c in clips:
            banks.setdefault(c['media'], set()).add(c.get('bank'))
        for c in clips:
            if len(banks[c['media']]) > 1 and '%s:%s' % (c.get('bank'), c['media']) not in self.mapping:
                raise ValueError('media ID %s reused across banks; explicit bank:media mapping required' % c['media'])
        return {overlap.media_key(c): self.media(c) for c in clips}

    def register_bridge(self, manifest, sid):
        try:
            key, record = bridges.extract(manifest,sid)
        except (ValueError, KeyError, TypeError) as exc:
            logging.warning('music overlap bridge not eligible: %s',exc)
            # An unsafe render variant is not evidence of a safe unique bridge.
            # Mark every matching segment identity in this tree ambiguous.
            def visit(n):
                if n['segment']==sid and n['bank'] is not None:
                    self.bridge_records.setdefault((n['bank'],sid),[]).append(None)
                for ch in n['children']:
                    visit(ch)
            visit(manifest['tree'])
            return
        options=self.bridge_records.setdefault(key,[])
        if record not in options:
            options.append(record)

    def generate(self, legacy, manifest):
        legacy = Path(legacy)
        try:
            found = {}
            pid, ids, loop_from, candidate = discover(manifest, self.ordered_random, report=found)
            if len(ids) == 1 and loop_from is None:
                raise ValueError("single finite segment has no transition")
            rules, segments = overlap.select(manifest, pid, ids)
            looping = loop_from is not None
            expanded_loop = loop_from or 0
            bridged = faded = False
            if any(r.get('bridge') for r in rules):
                try:
                    segments,rules,expanded_loop,bridged = bridges.plan(
                        segments,rules,looping,expanded_loop,self.bridge_records)
                except ValueError as exc:
                    if str(exc) not in bridges.FADE_REFUSALS:
                        raise
                    # Fades on a bridged edge or on the transition segment:
                    # documented offsets, usual unique rule resolution.
                    segments,rules,expanded_loop,bridged = bridges.plan(
                        segments,rules,looping,expanded_loop,self.bridge_records,
                        fade_model=fades.DOCUMENTED_MODEL, unique=True)
                    faded = True
            media, resampled = self.resolve_media(segments), []
            if self.resampler:
                media, resampled = self.resampler.apply(segments, media, legacy.parent)
            media, retimed = overlap.retime_silent(segments, media)
            prepared = [bridges.prepare(s, media) for s in segments]
            # Equally specific matching rules with different effects: Wwise
            # searches the transition list bottom-to-top, so the last
            # serialized one wins if serialized order is the list order
            # (unproven, hence a candidate).
            rule_order = False
            if not faded:
                try:
                    windows = overlap.schedule(prepared, rules, looping, expanded_loop,
                                               allow_zero_bridge=bridged)
                except ValueError as exc:
                    if str(exc) == RULE_TIE:
                        faded = rule_order = True
                    elif str(exc) != 'unsupported sync, fade or bridge' or not overlap.has_fades(rules):
                        raise
                    faded = True
            if faded:
                # Transition fades on the selected edges: documented offsets
                # (split model) and curves, the usual unique rule resolution.
                def faded_windows(last_match):
                    return fades.schedule(prepared, rules, looping, fades.DOCUMENTED_MODEL,
                                          expanded_loop, allow_zero_bridge=bridged,
                                          curve_model=fades.DOCUMENTED_CURVES,
                                          last_match=last_match, allow_delay=True,
                                          clip_fade_in=True)
                try:
                    windows = faded_windows(rule_order)
                except ValueError as exc:
                    if rule_order or str(exc) != RULE_TIE:
                        raise
                    rule_order = True
                    windows = faded_windows(True)
            suffix = '.overlap-ordered-audition' if candidate else '.overlap'
            if found.get('step'):
                # Legacy TXTP always plays a step group's first child (">1").
                suffix += '-step-candidate'
                candidate = True
            if faded:
                suffix += '-fade-candidate'
                candidate = True
            if rule_order:
                suffix += '-rule-order-candidate'
                candidate = True
            if bridged:
                suffix += '-bridge-candidate'
                candidate = True
            if any('clips' in s for s in prepared):
                suffix += '-multiclip-candidate'
                candidate = True
            if any(c.get('repeated') for s in prepared for c in s.get('clips', [])):
                suffix += '-repeat-candidate'
                candidate = True
            if any(c.get('envelopes') for s in prepared for c in s.get('clips', [s])):
                suffix += '-automation-candidate'
                candidate = True
            if any(c.get('gain_db') for s in prepared for c in s.get('clips', [s])):
                suffix += '-gain-candidate'
                candidate = True
            if any(c.get('ignored_filter') for s in segments for c in s.get('clips', [])):
                # Low/high-pass automation is not rendered (as in legacy TXTP).
                suffix += '-filter-candidate'
                candidate = True
            if any(c.get('state') or c.get('silent') for s in segments for c in s.get('clips', [])):
                # Volume follows the default game state, as in the legacy
                # recipe; silenced tracks are written as "?" lines.
                suffix += '-state-candidate'
                candidate = True
            if prepared[0].get('initial_delay'):
                suffix += '-delay-candidate'
                candidate = True
            chunks, _ = overlap.compile_windows(windows)
            if len(chunks) != sum(1 for w in windows if w) or any(not spans for spans,_ in chunks):
                suffix += '-timeline-candidate'
                candidate = True
            if resampled:
                suffix += '-resampled-candidate'
                candidate = True
            if retimed:
                suffix += '-rate-candidate'
                candidate = True
            target = output.sidecar(legacy, suffix + '.txtp')
            text = overlap.txtp(windows, target, looping, manifest.get('master_gain_db', 0.0))
            if retimed:
                # vgmstream cannot resample; these silenced clips are timing.
                text = ''.join('# silenced %s media %s (%d Hz, %d ch) written as silence: '
                               'vgmstream cannot resample it\n' % ('clip', mid, r, ch)
                               for mid, r, ch in sorted(set(retimed))) + text
            if resampled:
                # vgmstream cannot resample; audible media uses local copies.
                text = ''.join('# resampled media %s (%d Hz -> %d Hz): local copy %s/%s\n'
                               % (Path(src['path']).name, src['rate'], copy['rate'],
                                  resample.FOLDER, Path(copy['path']).name)
                               for src, copy in resampled) + text
            # Never overwrite an existing listening recipe, including user edits.
            if target.exists():
                if target.read_text(encoding='utf-8') == text:
                    return dict(status='unchanged', output=target.name, playlist=pid,
                                segments=ids, loop_from=loop_from, candidate=candidate)
                raise ValueError('existing overlap recipe differs; move it before regenerating')
            with target.open('x', encoding='utf-8') as f:
                f.write(text)
            return dict(status='generated', output=target.name, playlist=pid,
                        segments=ids, loop_from=loop_from, candidate=candidate)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
            return dict(status='skipped', reason=str(exc), existing_recipes=output.existing_recipes(legacy))

    def resample_legacy(self, legacy):
        """Point a regular TXTP that mixes sample rates at resampled copies.

        vgmstream plays every part of a TXTP at one output rate, so media of
        another rate plays too fast or too slow. With a resampler selected,
        media lines whose rate differs from the highest one are pointed at
        the same local WAV copies the overlap files use. The copies keep the
        source timeline, and the regular writer gives times in seconds, so
        nothing else in the recipe changes. Returns the resampled names."""
        if not self.resampler:
            return []
        legacy = Path(legacy)
        lines = legacy.read_text(encoding='utf-8').split('\n')
        media = {}
        for n, line in enumerate(lines):
            m = LEGACY_MEDIA.match(line)
            if not m:
                continue
            path = (legacy.parent / m.group(2)).resolve()
            if not path.is_file():
                return []  # media not found here: leave the recipe as written
            times = [v for g in LEGACY_TIME.findall(m.group(3)) for v in g.split()]
            if any('.' not in v and ':' not in v and v.strip('-0') for v in times):
                return []  # a time in samples would change with the rate
            sub = LEGACY_SUBSONG.search(m.group(3))
            media[n] = self.legacy_probe(path, int(sub.group(1)) if sub else None)
        rates = {i['rate'] for i in media.values()}
        if len(rates) < 2 or len({i['channels'] for i in media.values()}) != 1:
            return []
        target, names = max(rates), []
        if any(i['rate'] != target and i.get('subsong') for i in media.values()):
            return []  # media inside a bank (subsong) has no resampled copy
        for n, info in media.items():
            if info['rate'] == target:
                continue
            copy = self.resampler.copy(info, target, legacy.parent)
            m = LEGACY_MEDIA.match(lines[n])
            rel = os.path.relpath(copy['path'], legacy.parent).replace(os.sep, '/')
            lines[n] = m.group(1) + rel + m.group(3)
            names.append(Path(info['path']).name)
        names = sorted(set(names))
        note = '# - resampled to %d Hz for vgmstream (%s/): %s' % (target, resample.FOLDER, ', '.join(names))
        text = '\n'.join(lines)
        text = text + ('' if text.endswith('\n') else '\n') + note + '\n'
        part = legacy.with_name(legacy.name + '.part')
        part.write_text(text, encoding='utf-8')
        os.replace(part, legacy)
        return names

    def legacy_probe(self, path, subsong=None):
        """Format of a regular TXTP media line (a bank's media by subsong)."""
        key = (path, subsong)
        if key not in self.probes:
            if subsong:
                out = subprocess.run([str(self.cli), '-m', '-s', str(subsong), str(path)], check=True,
                                     capture_output=True, text=True, timeout=60).stdout
                rate = re.search(r'^sample rate:\s*(\d+)', out, re.M)
                channels = re.search(r'^channels:\s*(\d+)', out, re.M)
                if not rate or not channels:
                    raise ValueError('decoder metadata missing for subsong')
                self.probes[key] = dict(path=str(path), subsong=subsong,
                                        rate=int(rate.group(1)), channels=int(channels.group(1)))
            else:
                self.probes[key] = overlap.probe(self.cli, path)
        return self.probes[key]

    def write(self, legacy, manifest, reason=None, title=None):
        legacy = Path(legacy)
        if title:
            self.titles[str(legacy)] = title
        if not reason and not self.finishing and bridges.referenced(manifest):
            self.deferred.append((legacy,manifest))
            return dict(status='deferred')
        result = (dict(status='skipped', reason=reason,
                       existing_recipes=output.existing_recipes(legacy)) if reason
                  else self.generate(legacy, manifest))
        self.results.append(dict(legacy=str(legacy), **result))
        logging.info('music overlap: %s: %s', legacy.name, result)
        try:
            output.report(output.sidecar(legacy, '.txtp.overlap-result.json'), result)
        except (OSError, ValueError) as exc:
            logging.warning('music overlap result not written: %s', exc)
        return result

    def write_duplicate(self, directory, name, manifest, reason=None, short_prefix=None):
        # Do not touch the legacy writer's counters, tags or output names.
        base = output.duplicate_base(directory, name, manifest)
        key = (str(base.parent.resolve()), base.name)
        if key in self.duplicate_attempts:
            return
        self.duplicate_attempts.add(key)
        if short_prefix:
            # Shorter names (full names in !tags.m3u): an own counter.
            self.short_duplicates += 1
            short = '%s-dupe%04i' % (short_prefix, self.short_duplicates)
            base = output.duplicate_base(directory, short, manifest)
        base.parent.mkdir(parents=True, exist_ok=True)
        overlap.write_manifest(base, manifest)
        return self.write(base, manifest, reason, title=name)

    def tag_entries(self, root):
        """(path relative to root, title) of each written overlap file."""
        entries = []
        for r in self.results:
            if r['status'] not in ('generated', 'unchanged'):
                continue
            legacy = Path(r['legacy'])
            title = self.titles.get(str(legacy)) or legacy.stem
            path = os.path.relpath(legacy.parent / r['output'], root)
            entries.append((path, '%s [overlap]' % title))
        return entries

    def finish(self, directory):
        from collections import Counter
        self.finishing = True
        bridge_manifests = [manifest for _,manifest in self.deferred]
        for legacy,manifest in self.deferred:
            self.write(legacy,manifest)
        self.deferred.clear()
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        summary = dict(counts=dict(Counter(r['status'] for r in self.results)),
                       skipped_reasons=dict(Counter(r['reason'] for r in self.results if r['status']=='skipped')),
                       results=self.results)
        output.report(directory / '!music-overlap-summary.json', summary)
        registry = directory / '!music-overlap-bridges.json'
        if self.bridge_records or registry.exists():
            output.report(registry, bridges.registry_data(self.bridge_records,bridge_manifests))
        logging.info('music overlap summary: %s', summary['counts'])
        return summary
