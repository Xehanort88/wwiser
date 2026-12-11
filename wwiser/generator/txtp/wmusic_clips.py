"""Clip coordinates inside a scheduled segment; no runtime selection or repetition."""


def prepare(segment, media, frames):
    clips = segment['clips']
    formats = {(media[c['media']]['rate'], media[c['media']]['channels']) for c in clips}
    if len(formats) != 1:
        raise ValueError('mixed clip sample rates or channel counts')
    rate, channels = next(iter(formats))
    if rate <= 0 or channels != 2:
        raise ValueError('invalid or unsupported clip format')
    t, e, x = [frames(segment[k], rate) for k in ('duration', 'entry', 'exit')]
    if not 0 <= e < x <= t:
        raise ValueError('invalid segment cues')
    prepared = []
    for c in clips:
        m = media[c['media']]
        source_start = frames(c['begin'], rate)
        source_end = min(m['samples'], frames(c['duration'] + c['end'], rate))
        start = frames(c['play'] + c['begin'], rate)
        if (source_start < 0 or frames(c['end'], rate) > 0 or start < 0
                or abs(frames(c['duration'], rate) - m['samples']) > 1
                or not 0 <= source_start < source_end):
            raise ValueError('unsupported clip trim, duration or repetition')
        env = c.get('envelopes', [])
        if c.get('automation') and 'envelopes' not in c:
            raise ValueError('missing automation data')
        if env and source_start:
            raise ValueError('automated source begin trim not validated')
        stop = start + source_end - source_start
        prepared.append(dict(start=start, stop=stop, begin=source_start,
                             envelopes=env, **m))
    return dict(id=segment['id'], t=t, e=e, x=x, rate=rate,
                channels=channels, clips=prepared)


def expand(spans):
    """Intersect each authored clip with the scheduled segment window.

    Return flattened audible source spans and trailing silence in samples.
    A completely silent window is rejected instead of inventing a source.
    """
    length = max(end - begin + pad for _, begin, end, pad in spans)
    out = []
    for s, begin, end, pad in spans:
        if 'clips' not in s:
            out.append((s, begin, end, pad))
            continue
        for c in s['clips']:
            lo, hi = max(begin, c['start']), min(end, c['stop'])
            if lo < hi:
                out.append((c, lo-c['start'], hi-c['start'], pad+lo-begin))
    if not out:
        raise ValueError('completely silent scheduled window unsupported')
    trailing = length - max(end-begin+pad for _,begin,end,pad in out)
    return out, trailing
