"""Stereo TXTP commands for the optional transition interpolation model.

Use the ideal functions suggested by bnode_rtpc, without assuming the music
engine evaluates RTPCs and fades identically. Each returned command runs in
one mixer stage, separate from gain, clip automation and the other transition.
"""


def command(fade, incoming, clock):
    """A legacy shape is a TXTP letter. An interpolation ID is an integer."""
    offset, length, curve, *level = fade
    start = clock + offset
    a, b = (0, 1) if incoming else (1, 0)
    if level:
        # A linear fade-in whose start was clipped: resume at the level the
        # authored ramp reaches there. Only exact for a linear curve.
        if not incoming or curve not in ('T', 4) or not 0 < level[0] < 1:
            raise ValueError('unsupported clipped transition fade')
        a = level[0]

    def number(v):
        return '%.1f' % v if round(v, 1) == v else repr(float(v))

    def ramp(channel, lo, hi, shape='T', at=start, span=length):
        return '%d^%s~%s=%s@-1~%d+%d~-1' % (channel, number(lo), number(hi), shape, at, span)

    if isinstance(curve, str):
        return ' #m' + ramp(0, a, b, curve)
    if type(curve) is not int or curve not in range(9) or length <= 0:
        raise ValueError('unsupported transition interpolation')
    if start < 0 or start + length > 0x7fffffff:
        raise ValueError('transition exceeds decoder sample range')

    # The mixer reverses the time index on decreasing ramps. Q down is
    # cos(pi*t/2), whereas Q up is sin(pi*t/2). H is symmetric about 1/2.
    if curve in (4, 5) or curve == (1 if incoming else 7):
        shape = {4: 'T', 5: 'H'}.get(curve, 'Q')
        return ' #m' + ramp(0, a, b, shape)

    if curve in (2, 6):  # Log1 / Exp1: factor the quadratic into two ramps.
        if curve == 2:
            lo, hi = (1.5, 1.0) if incoming else (1.0, 0.5)
        else:
            lo, hi = (0.5, 1.0) if incoming else (1.0, 1.5)
        return ' #m' + ramp(0, a, b) + ',' + ramp(0, lo, hi)

    if curve == (8 if incoming else 0):  # Exp3 up / Log3 down
        return ' #m' + ','.join([ramp(0, a, b)] * 3)

    # Keep a copy of L/R inside the float mixer. Subtraction implements a
    # complement without a second file read or extra timeline layers.
    ops = ['3u', '4u', '3+1', '4+2']
    if curve == 3:  # InvSCurve: sin(pi*t)/2 then 1 - sin(pi*t)/2.
        # Q up * Q down gives the half-sine. Change sign and add the
        # unit step on the same integer sample, even for odd durations.
        switch = start + (length - 1) // 2
        sign = b - a
        for ch in (1, 2):
            ops.append(ramp(ch, a, b, at=switch, span=1))
            ops.extend([ramp(ch+2, 0, 1, 'Q'), ramp(ch+2, 1, 0, 'Q'),
                        ramp(ch+2, sign, -sign, at=switch, span=1)])
        ops.extend(['1+3', '2+4'])
    else:  # Log3 up / Exp3 down, SineRecip up / Sine down
        for ch in (3, 4):
            if curve in (0, 8):
                ops.extend([ramp(ch, b, a)] * 3)
            else:
                ops.append(ramp(ch, b, a, 'Q'))
        ops.extend(['1+3*-1', '2+4*-1'])
    ops.append('3D')
    return ' #m' + ','.join(ops)
