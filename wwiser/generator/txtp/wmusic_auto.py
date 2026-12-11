"""Conservative automatic listening arrangements; never replace legacy TXTP."""
import json
import logging
from pathlib import Path
import subprocess
from . import wmusic_overlap as overlap

LIMIT = 128


def discover(manifest, ordered_random=False):
    """One isolated playlist, explicit finite repetitions, terminal infinite loop.

    Continuous random groups may be auditioned in authored list order only
    with explicit permission. This is not a simulation of Wwise randomisation.
    """
    overlap.check_manifest(manifest)
    p = manifest['tree']
    while p['playlist'] is None:
        if (p['segment'] is not None or 'clip' in p or p['switch']
                or p['gain'] or p['delay'] or p['dynamic'] or p['event']
                or p['loop'] not in (None, 1) or len(p['children']) != 1
                or p['type'] not in ('.', 'N', 'L', 'SC')):
            raise ValueError('not an isolated deterministic playlist path')
        p = p['children'][0]
    candidate = False

    def visit(n):
        nonlocal candidate
        if (n is not p and n['playlist'] is not None or n['switch']
                or n['gain'] or n['delay'] or n['dynamic'] or n['event']
                or any(n.get('loop_range', ()))):
            raise ValueError('unsupported playlist scope, property or loop variation')
        if n['segment'] is not None:
            seq, start = [n['segment']], None
        else:
            kind = n['type']
            children = n['children']
            if kind == 'RC' and ordered_random:
                candidate = True
            elif kind not in ('N', 'SC', '.', 'L'):
                raise ValueError('random or step playlist is not deterministic')
            if kind in ('N', '.', 'L') and len(children) != 1:
                raise ValueError('parallel, empty or ambiguous wrapper')
            seq, start = [], None
            for child in children:
                if start is not None:
                    raise ValueError('entries after infinite loop require a runtime trigger')
                part, loop_at = visit(child)
                if loop_at is not None:
                    start = len(seq) + loop_at
                seq.extend(part)
                if len(seq) > LIMIT:
                    raise ValueError('arrangement entry budget exceeded')
        count = n['loop']
        if count is None:
            count = 1
        if not isinstance(count, int) or not 0 <= count <= LIMIT:
            raise ValueError('invalid or excessive loop count')
        if count != 1 and start is not None:
            raise ValueError('nested repetition around an infinite loop')
        if count == 0:
            start = 0
        elif len(seq) * count > LIMIT:
            raise ValueError('arrangement entry budget exceeded')
        else:
            seq *= count
        if not seq:
            raise ValueError('empty arrangement')
        return seq, start

    ids, loop_from = visit(p)
    return p['playlist'], ids, loop_from, candidate


class AutoOverlap:
    def __init__(self, media_dir, cli, ordered_random=False, media_map=None):
        if not media_dir or not cli:
            raise ValueError('select a local media directory and vgmstream CLI executable')
        self.root = Path(media_dir).resolve()
        self.cli = Path(cli).resolve()
        if not self.root.is_dir() or not self.cli.is_file():
            raise ValueError('select a local media directory and vgmstream CLI executable')
        self.ordered_random = ordered_random
        self.mapping = json.loads(Path(media_map).read_text(encoding='utf-8')) if media_map else {}
        if not isinstance(self.mapping, dict) or any(not isinstance(v, str) for v in self.mapping.values()):
            raise ValueError('media map must be an object of ID to relative filename')
        self.index = {}
        self.probes = {}
        for path in sorted(self.root.rglob('*')):
            if path.is_file() and path.stem.isdigit():
                self.index.setdefault(path.name.lower(), []).append(path)

    def media(self, clip):
        mid = clip['media']
        if str(mid) in self.mapping:
            path = (self.root / self.mapping[str(mid)]).resolve()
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

    def generate(self, legacy, manifest):
        legacy = Path(legacy)
        try:
            pid, ids, loop_from, candidate = discover(manifest, self.ordered_random)
            if len(ids) == 1 and loop_from is None:
                raise ValueError("single finite segment has no transition")
            rules, segments = overlap.select(manifest, pid, ids)
            media = {c['media']: self.media(c) for s in segments for c in overlap.segment_clips(s)}
            looping = loop_from is not None
            prepared = [overlap.prepare(s, media) for s in segments]
            windows = overlap.schedule(prepared, rules, looping, loop_from or 0)
            suffix = '.overlap-ordered-audition' if candidate else '.overlap'
            if any('clips' in s for s in prepared):
                suffix += '-multiclip-candidate'
                candidate = True
            if any(c.get('repeated') for s in prepared for c in s.get('clips', [])):
                suffix += '-repeat-candidate'
                candidate = True
            if any(c.get('envelopes') for s in prepared for c in s.get('clips', [s])):
                suffix += '-automation-candidate'
                candidate = True
            chunks, _ = overlap.compile_windows(windows)
            if len(chunks) != len(windows) or any(not spans for spans,_ in chunks):
                suffix += '-timeline-candidate'
                candidate = True
            target = legacy.with_name(legacy.stem + suffix + '.txtp')
            text = overlap.txtp(windows, target, looping)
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
            existing = sorted(p.name for p in legacy.parent.iterdir()
                              if p.name.startswith(legacy.stem + '.overlap') and p.suffix == '.txtp') if legacy.parent.is_dir() else []
            return dict(status='skipped', reason=str(exc), existing_recipes=existing)

    def write(self, legacy, manifest):
        result = self.generate(legacy, manifest)
        logging.info('music overlap: %s: %s', Path(legacy).name, result)
        with open(str(legacy) + '.overlap-result.json', 'w', encoding='utf-8') as f:
            json.dump(result, f, indent=2)
        return result
