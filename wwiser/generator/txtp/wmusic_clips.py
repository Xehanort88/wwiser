"""Clip coordinates inside a scheduled segment; finite source-wrap candidates."""

from . import wmusic_automation

MAX_PIECES = 512

# Banks store the authored source length, which can differ slightly from the
# decoded media (for example after resampling and codec block alignment).
# A non-repeating clip whose played region (after any end trim) ends inside
# the decoded media never reaches the differing tail, so a small difference
# is tolerated there: at most 10 ms and at most 0.1% of the media. Larger
# differences still suggest the wrong media.
TRIMMED_LENGTH_TOLERANCE_SECONDS = 0.01
TRIMMED_LENGTH_TOLERANCE_RATIO = 0.001


def length_matches(clip, samples, rate, frames):
    mismatch = abs(frames(clip['duration'], rate) - samples)
    if mismatch <= 1:
        return True
    limit = min(rate * TRIMMED_LENGTH_TOLERANCE_SECONDS,
                samples * TRIMMED_LENGTH_TOLERANCE_RATIO)
    return (clip['end'] <= 0 and mismatch <= limit
            and frames(clip['duration'] + clip['end'], rate) <= samples)


def prepare(segment, media, frames, media_key=lambda c: c['media']):
    clips = segment['clips']
    formats = {(media[media_key(c)]['rate'], media[media_key(c)]['channels']) for c in clips}
    if len(formats) != 1:
        raise ValueError('mixed clip sample rates or channel counts')
    rate, channels = next(iter(formats))
    if rate <= 0 or not 1 <= channels <= 8:
        raise ValueError('invalid or unsupported clip format')
    t, e, x = [frames(segment[k], rate) for k in ('duration', 'entry', 'exit')]
    if not 0 <= e <= x <= t or t <= 0:
        raise ValueError('invalid segment cues')
    prepared = []
    for c in clips:
        m = media[media_key(c)]
        source_start = frames(c['begin'], rate)
        declared_end = frames(c['duration'] + c['end'], rate)
        start = frames(c['play'] + c['begin'], rate)
        samples = m['samples']
        repeated = source_start < 0 or frames(c['end'], rate) > 0
        source_end = declared_end if repeated else min(samples, declared_end)
        if repeated:
            length_ok = frames(c['duration'], rate) == samples
        else:
            length_ok = length_matches(c, samples, rate, frames)
        if (samples <= 0 or start < 0 or not length_ok
                or source_start >= source_end):
            raise ValueError('unsupported clip trim, duration or repetition')
        env = c.get('envelopes', [])
        if c.get('automation') and 'envelopes' not in c:
            raise ValueError('missing automation data')
        length = source_end - source_start
        item = dict(start=start, stop=start+length, begin=source_start,
                    repeated=repeated, envelopes=env, gain_db=c.get('gain_db', 0), **m)
        if c.get('silent'):
            item['silent'] = True
        if repeated and (c.get('automation') or env):
            item['clip_groups'] = wmusic_automation.prepare(c, length, rate, frames)
        # A positive source begin trim with automation is written with the
        # curve anchored at the first played sample (see wmusic_overlap.txtp).
        prepared.append(item)
    return dict(id=segment['id'], t=t, e=e, x=x, rate=rate,
                channels=channels, clips=prepared)


def expand(spans, allow_silent=False):
    """Intersect each authored clip with the scheduled segment window.

    Return flattened audible source spans and trailing silence in samples.
    A completely silent window is rejected instead of inventing a source.
    """
    length = max(end - begin + pad for _, begin, end, pad in spans)
    out = []
    for s, begin, end, pad in spans:
        if 'clips' not in s:
            if not s.get('timing_only'):
                out.append((s, begin, end, pad))
            continue
        fades = {k:s[k] for k in ('transition_fade','transition_fade_in') if k in s}
        for c in s['clips']:
            if c.get('timing_only'):
                # Silenced clip of another sample rate: timing only.
                continue
            if fades:
                c = dict(c, transition_clip_start=c['start'], **fades)
            lo, hi = max(begin, c['start']), min(end, c['stop'])
            if lo < hi:
                if not c.get('repeated'):
                    out.append((c, lo-c['start'], hi-c['start'], pad+lo-begin))
                else:
                    # Source coordinates may be negative or beyond the decoded
                    # file. Split at exact raw source boundaries; never ask the
                    # decoder to repeat an embedded loop instead of the file.
                    pos = c['begin'] + lo-c['start']
                    remaining = hi-lo
                    delay = pad+lo-begin
                    raw = dict(c, begin=0)
                    while remaining:
                        offset = pos % c['samples']
                        count = min(remaining, c['samples']-offset)
                        piece = raw
                        if fades or c.get('clip_groups'):
                            # Two independent clocks: the raw read position
                            # wraps, the segment's fade coordinate never does.
                            # Store immutable anchors for later partitioning.
                            piece = dict(raw, transition_clip_start=c['start']+pos-c['begin'],
                                         transition_source_start=offset)
                            if c.get('clip_groups'):
                                # Elapsed time from the trimmed clip's first
                                # sample. Partitioning cannot move this anchor.
                                piece['clip_elapsed'] = pos - c['begin']
                        out.append((piece, offset, offset+count, delay))
                        if len(out) > MAX_PIECES:
                            raise ValueError('source repetition piece budget exceeded')
                        pos += count; remaining -= count; delay += count
        if len(out) > MAX_PIECES:
            raise ValueError('expanded clip piece budget exceeded')
    if not out and not allow_silent:
        raise ValueError('completely silent scheduled window unsupported')
    trailing = length - max((end-begin+pad for _,begin,end,pad in out), default=0)
    return out, trailing


def partition(spans, length, max_layers):
    """Bound simultaneous layers, not total sequential source instances."""
    if len(spans) <= max_layers:
        return [(spans, length - max((hi-lo+pad for _,lo,hi,pad in spans), default=0))]
    points = {0, length}
    for _, lo, hi, pad in spans:
        points.update((pad, pad+hi-lo))
    points = sorted(points)
    chunks = []
    for left, right in zip(points, points[1:]):
        active = []
        for s, lo, hi, pad in spans:
            a, b = max(left,pad), min(right,pad+hi-lo)
            if a < b:
                active.append((s,lo+a-pad,lo+b-pad,a-left))
        if len(active) > max_layers:
            raise ValueError('simultaneous clip layer budget exceeded')
        chunks.append((active, right-left if not active else 0))
    return chunks
