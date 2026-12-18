"""Pen strokes: turns a few points from Claude into a smooth mouse path with human-like timing.

Claude gives 2–30 points per stroke. The path goes through every point as a smooth curve
(centripetal Catmull-Rom, which never loops or overshoots), and a point given twice in a row
becomes a sharp corner. The pen slows down where the path turns: drawing programs only read
the mouse about 60 times per second, so a small circle drawn too fast would become a triangle.
"""

from __future__ import annotations

import math

Point = tuple[float, float]

SPEED = 1800.0       # px/s on straight parts
TURN = 650.0         # degrees/s at most: a full circle takes at least about 0.55 s
TICK = 0.008         # seconds between two mouse positions
SPACING = 2.0        # px between the points on the dense curve


def _curve(pts: list[Point]) -> list[Point]:
    """A dense centripetal Catmull-Rom curve through pts (no two neighbors are equal)."""
    if len(pts) < 3:
        return _line(pts)
    if math.dist(pts[0], pts[-1]) < 1.5:  # closed shape: let the ends meet smoothly
        before, after = pts[-2], pts[1]
    else:
        before = (2 * pts[0][0] - pts[1][0], 2 * pts[0][1] - pts[1][1])
        after = (2 * pts[-1][0] - pts[-2][0], 2 * pts[-1][1] - pts[-2][1])
    p = [before, *pts, after]
    out = [pts[0]]
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1:i + 3]
        d1, d2, d3 = (max(math.dist(a, b), 1e-6) ** 0.5 for a, b in ((p0, p1), (p1, p2), (p2, p3)))
        t1, t2, t3 = d1, d1 + d2, d1 + d2 + d3
        n = max(2, math.ceil(math.dist(p1, p2) / SPACING))
        for k in range(1, n + 1):
            t = t1 + (t2 - t1) * k / n

            def mix(a, b, ta, tb):
                w = (t - ta) / (tb - ta)
                return a[0] + (b[0] - a[0]) * w, a[1] + (b[1] - a[1]) * w

            a1, a2, a3 = mix(p0, p1, 0, t1), mix(p1, p2, t1, t2), mix(p2, p3, t2, t3)
            out.append(mix(mix(a1, a2, 0, t2), mix(a2, a3, t1, t3), t1, t2))
    return out


def _line(pts: list[Point]) -> list[Point]:
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        n = max(1, math.ceil(math.dist(a, b) / SPACING))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return out


def dense(points: list[Point], smooth: bool = True) -> list[Point]:
    """The whole path as closely spaced points."""
    parts, part = [], [points[0]]
    for p in points[1:]:
        if math.dist(p, part[-1]) < 0.01:  # the same point twice: a sharp corner
            if len(part) > 1:
                parts.append(part)
                part = [p]
        else:
            part.append(p)
    if len(part) > 1 or not parts:
        parts.append(part)
    out: list[Point] = []
    for part in parts:
        seg = _curve(part) if smooth else _line(part)
        out += seg[1:] if out else seg
    return out


def path(points: list[Point], smooth: bool = True,
         seconds: float | None = None) -> list[tuple[float, float, float]]:
    """(seconds from the start, x, y) for every mouse position, ending exactly on the last point.
    seconds: take this long instead, e.g. a slow sweep in a game (never faster than normal)."""
    pts = dense(points, smooth)
    times = [0.0]
    for i in range(1, len(pts)):
        dt = math.dist(pts[i - 1], pts[i]) / SPEED
        if i + 1 < len(pts):
            a = math.atan2(pts[i][1] - pts[i - 1][1], pts[i][0] - pts[i - 1][0])
            b = math.atan2(pts[i + 1][1] - pts[i][1], pts[i + 1][0] - pts[i][0])
            turn = abs(math.degrees((b - a + math.pi) % (2 * math.pi) - math.pi))
            dt = max(dt, turn / TURN)
        times.append(times[-1] + dt)
    if seconds and times[-1] and seconds > times[-1]:
        times = [t * seconds / times[-1] for t in times]
    out, i, t = [], 0, TICK
    while t < times[-1]:
        while times[i + 1] < t:
            i += 1
        w = (t - times[i]) / max(times[i + 1] - times[i], 1e-9)
        out.append((t, pts[i][0] + (pts[i + 1][0] - pts[i][0]) * w,
                    pts[i][1] + (pts[i + 1][1] - pts[i][1]) * w))
        t += TICK
    out.append((max(times[-1], TICK), *pts[-1]))
    return out
