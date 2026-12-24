# This file was generated with the assistance of an AI coding tool.

"""The line a bent rod follows (fork, 2026-12-24). Millimetres, x along the rail, z up. No Blender or IFC here."""

from __future__ import annotations

import math

FORMS = {
    "ARCH": ("Arch", "Two legs and a bend over them, like a hoop"),
    "LOOP": ("Loop", "Out along the top, round the end and back lower down. Both ends meet the wall at the start"),
}


class RailError(ValueError):
    """Sizes no rod can be bent to. The text is shown to the user."""


def path(form: str, length: float, height: float, bend: float, start_low: float, end_low: float, diameter: float):
    """(points, segments): a segment is (i, j), straight, or (i, middle, j), an arc.

    start_low, end_low: an arch's legs end this far above (below: negative) the clicked level; of a loop only start_low
    counts, the height of its lower rod."""
    if length < 2 * diameter or height <= 0:
        raise RailError("The rail is too short.")
    if form == "ARCH":
        radius = min(bend, length / 2, height - max(start_low, end_low))
        corners = [(0.0, height), (length, height)]
        first, last = (0.0, start_low), (length, end_low)
    else:
        radius = min(bend, (height - start_low) / 2, length)
        corners = [(length, height), (length, start_low)]
        first, last = (0.0, height), (0.0, start_low)
    if radius < diameter:
        raise RailError(f"There is no room for the bends: the radius must be at least {diameter:.0f} mm.")
    points, segments = [first], []

    def go(*new):
        """Straight on (one point) or round a bend (its middle and its end)."""
        if len(new) == 1 and math.dist(points[-1], new[0]) < 0.01:  # nothing between two bends
            return
        start = len(points) - 1
        points.extend(new)
        segments.append(tuple(range(start, len(points))))

    for i, corner in enumerate(corners):
        before = first if i == 0 else corners[0]
        after = last if i == 1 else corners[1]
        into, out = (_towards(corner, p, radius) for p in (before, after))
        centre = (into[0] + out[0] - corner[0], into[1] + out[1] - corner[1])
        reach = math.dist(corner, centre)
        middle = tuple(c + (k - c) * radius / reach for c, k in zip(centre, corner))
        go(into)
        go(middle, out)
    go(last)
    return points, segments


def _towards(a, b, distance: float) -> tuple[float, float]:
    whole = math.dist(a, b)
    return a[0] + (b[0] - a[0]) * distance / whole, a[1] + (b[1] - a[1]) * distance / whole


def flat(points, segments, steps: int = 12) -> list[tuple[float, float]]:
    """The same line in short straight pieces, for IFC2X3."""
    out = [points[0]]
    for segment in segments:
        if len(segment) == 2:
            out.append(points[segment[1]])
            continue
        a, m, b = (points[i] for i in segment)
        # quarter circles only: the centre is opposite the corner, seen from the middle
        half = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        radius = math.dist(a, b) / math.sqrt(2)
        away = math.dist(m, half)
        centre = tuple(p + (h - p) * radius / away for p, h in zip(m, half))
        t0 = math.atan2(a[1] - centre[1], a[0] - centre[0])
        turn = math.remainder(math.atan2(b[1] - centre[1], b[0] - centre[0]) - t0, math.tau)
        out += [
            (centre[0] + radius * math.cos(t0 + turn * i / steps), centre[1] + radius * math.sin(t0 + turn * i / steps))
            for i in range(1, steps + 1)
        ]
    return out
