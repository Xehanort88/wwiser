"""Clip-relative automation on finite whole-source repeats."""
import math
from .hnode_envelope import NodeEnvelope


def capture(sound):
    """Retain graph boundaries lost when unity holds are omitted by wwiser.

    The flattened envelope values and shapes stay authoritative. Record which
    envelopes belong to each graph, including its original start and end.
    """
    version = sound.source.version
    if version < 112:
        return None
    tracks = []
    for auto in sound.automations:
        if auto.type in (1, 2):
            continue  # filter automation, ignored as in legacy TXTP
        points = auto.points
        kind = {0: 'volume', 3: 'in', 4: 'out'}.get(auto.type)
        if not kind or len(points) < 2:
            return None
        count = 0
        for a, b in zip(points, points[1:]):
            if (not all(math.isfinite(v) for v in (a.time, b.time, a.value, b.value))
                    or a.time >= b.time or (a.interp == 9 and a.value != b.value)):
                return None
            if NodeEnvelope(auto, a, b, version).usable:
                count += 1
        tracks.append(dict(kind=kind, count=count, first=points[0].time, last=points[-1].time))
    return tracks


def prepare(clip, length, rate, frames):
    """Only accept evidence for an authored clip clock, never guess a wrap phase."""
    tracks = clip.get('repeat_tracks')
    env = clip.get('envelopes')
    if not clip.get('automation') or not tracks or not env:
        raise ValueError('repeat automation needs a fresh capture with clip graph boundaries')
    if not 0 < length <= 0x7fffffff:
        raise ValueError('repeat automation exceeds decoder sample range')
    if not isinstance(tracks, list) or len(tracks) > 3 or not isinstance(env, list):
        raise ValueError('invalid repeated automation tracks')

    def sample(seconds):
        return frames(seconds*1000, rate)

    seen = set()
    groups = []
    pos = 0
    for track in tracks:
        kind, count = track['kind'], track['count']
        if (kind not in ('in', 'out', 'volume') or kind in seen or type(count) is not int
                or count < 0 or pos+count > len(env)):
            raise ValueError('ambiguous repeated automation track')
        seen.add(kind)
        first, last = sample(track['first']), sample(track['last'])
        # Bank graph points are float32 seconds, trims are double milliseconds.
        # Allow one frame for endpoint rounding, without rescaling the curve.
        if (first != 0 or not 0 < last <= min(length+1, 0x7fffffff)
                or (kind != 'in' and abs(last-length) > 1)):
            raise ValueError('unverified repeat automation clock')
        group = []
        previous = 0
        for e in env[pos:pos+count]:
            start = sample(e['time1'])
            end = sample(e['time1'] + e['time2'])
            if not previous <= start < end <= last or e['time1'] < 0:
                raise ValueError('invalid repeated automation interval')
            if not all(0 <= e[k] <= (2 if kind == 'volume' else 1) for k in ('vol1', 'vol2')):
                raise ValueError('invalid repeated automation gain')
            # A gap can only be a unity hold omitted by NodeEnvelope.
            if start > previous and (e['vol1'] != 1 or (group and group[-1]['vol2'] != 1)):
                raise ValueError('ambiguous repeated automation gap')
            if group and start == previous and group[-1]['vol2'] != e['vol1']:
                raise ValueError('discontinuous repeated automation graph')
            group.append(dict(e, time1=start, time2=end-start))
            previous = end
        if group:
            if previous < last and group[-1]['vol2'] != 1:
                raise ValueError('unverified repeated automation endpoint')
            groups.append(group)
        pos += count
    if pos != len(env):
        raise ValueError('repeat automation graph count mismatch')
    return groups
