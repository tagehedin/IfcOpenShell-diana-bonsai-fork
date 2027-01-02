# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
#
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Bonsai is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

"""The WC and the wash basin with their real, rounded shapes (fork, 2027-01-02).

Each part is a stack of rings, one above the other, closed at both ends: the same way for any size. `plan` gives the
symbol a drawing shows from above: the outline and the line between cistern and seat; the basin with its bowl, tap and
drain. Pieces placed before this keep the simple shape their type was made with (no "shape" in its settings)."""

from __future__ import annotations

import math

KINDS = ("WC", "BASIN")
SHAPE = "2701"
SIDES = 40  # points round a ring; divisible by four
GAP = 14.0  # mm between the wall and the cistern

Point = tuple[float, float]


def _even(points: list[Point], n: int = SIDES) -> list[Point]:
    """The closed outline with n points at the same distance from each other, from the first."""
    ring = [*points, points[0]]
    at = [0.0]
    for a, b in zip(ring, ring[1:]):
        at.append(at[-1] + math.dist(a, b))
    out, i = [], 0
    for k in range(n):
        want = at[-1] * k / n
        while at[i + 1] < want:
            i += 1
        t = (want - at[i]) / ((at[i + 1] - at[i]) or 1.0)
        out.append(tuple(a + (b - a) * t for a, b in zip(ring[i], ring[i + 1])))
    return out


def egg(
    front: float,
    back: float,
    wide: float,
    half: float,
    half_back: float,
    round_: float,
    power: float = 2.0,
    sides: int = SIDES,
) -> list[Point]:
    """Half an ellipse in front, widest (half) at y = wide, narrower (half_back) to rounded corners at the back. From the
    middle of the back; y is negative into the room."""
    side = [
        (half_back - round_ + round_ * math.sin(a), back - round_ + round_ * math.cos(a)) for a in _angles(0, 90, 5)
    ]
    for a in _angles(0, 90, 16):
        c, s = math.cos(a) ** (2 / power), math.sin(a) ** (2 / power)
        side.append((half * c, wide - (wide - front) * s))
    side[-1] = (0.0, front)
    ring = _even([(0.0, back), *side, *((-x, y) for x, y in side[-2::-1])], sides)
    size = max(half, half_back) / max(x for x, _ in ring)  # no point may fall just where it is widest
    return [(x * size, y) for x, y in ring]


def _angles(a: float, b: float, steps: int) -> list[float]:
    return [min(math.radians(a + (b - a) * i / steps), math.pi / 2) for i in range(steps + 1)]


def box(front: float, back: float, half: float, half_back: float, round_: float, bulge: float):
    """Four sides, wider in front, where it is a little curved."""
    side = [
        (half_back - round_ + round_ * math.sin(a), back - round_ + round_ * math.cos(a)) for a in _angles(0, 90, 5)
    ]
    edge = [(half * (1 - i / 10), front + bulge * (1 - i / 10) ** 2) for i in range(11)]
    side += edge
    return _even([(0.0, back), *side, *((-x, y) for x, y in side[-2::-1])])


def oval(x: float, y: float, rx: float, ry: float, n: int = SIDES) -> list[Point]:
    """From its back, the same way round as the others."""
    return [(x + rx * math.sin(2 * math.pi * i / n), y + ry * math.cos(2 * math.pi * i / n)) for i in range(n)]


def loft(part: str, rings: list[tuple[float, list[Point]]]) -> tuple:
    """(part, points, triangles, None): one closed shape through rings of equally many points. The first and the last
    are closed; the faces look outwards when the rings go upwards on the outside."""
    n = len(rings[0][1])
    points = [(x, y, z) for z, ring in rings for x, y in ring]
    triangles = []
    for k in range(len(rings) - 1):
        for i in range(n):
            a, b = k * n + i, k * n + (i + 1) % n
            triangles += [(a, a + n, b), (b, a + n, b + n)]
    for k, turned in ((0, False), (len(rings) - 1, True)):
        ring = rings[k][1]
        middle = len(points)
        points.append((sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n, rings[k][0]))
        for i in range(n):
            a, b = k * n + i, k * n + (i + 1) % n
            triangles.append((middle, b, a) if turned else (middle, a, b))
    return part, points, triangles, None


def _seat(w: float, d: float):
    x = w / 2
    return egg(-d, -0.313 * d, -0.633 * d, x, 0.92 * x, 0.1 * w)


def _cistern(w: float, d: float):
    x = w / 2
    return box(-0.307 * d, -GAP, 0.93 * x, 0.83 * x, 0.06 * w, 0.04 * d)


def _basin(w: float, d: float):
    return egg(-d, 0.0, -d / 2, w / 2 * 0.985, w / 2, 0.02 * w, 2.4)


def _bowl(w: float, d: float, size: float = 1.0) -> list[Point]:
    return oval(0.0, -0.62 * d, 0.43 * w * size, 0.325 * d * size)


def meshes(kind: str, w: float, d: float, h: float) -> list[tuple]:
    x = w / 2
    if kind == "WC":
        rim, low = 0.487 * h, 0.92 * h
        foot = [
            (0.0, egg(-0.785 * d, -0.03 * d, -0.42 * d, 0.65 * x, 0.55 * x, 0.1 * w)),
            (0.24 * h, egg(-0.815 * d, -0.03 * d, -0.45 * d, 0.52 * x, 0.5 * x, 0.1 * w)),
            (0.365 * h, egg(-0.97 * d, -0.03 * d, -0.6 * d, 0.91 * x, 0.42 * x, 0.1 * w)),
            (rim, egg(-0.985 * d, -0.03 * d, -0.62 * d, 0.955 * x, 0.8 * x, 0.1 * w)),
        ]
        seat, tank = _seat(w, d), _cistern(w, d)
        top = box(-0.268 * d, -GAP - 0.03 * d, 0.79 * x, 0.66 * x, 0.06 * w, 0.03 * d)
        inner = _smaller(seat, 0.95)
        return [
            loft("main", foot),
            loft("main", [(rim, seat), (rim + 0.022 * h, seat), (rim + 0.03 * h, inner)]),
            loft("main", [(rim, tank), (low, top)]),
            loft("main", [(low, _smaller(top, 0.97)), (0.97 * h, _smaller(top, 0.9)), (h, _smaller(top, 0.72))]),
        ]
    outer = _basin(w, d)
    porcelain = [
        (h - 146, oval(0.0, -0.6 * d, 0.36 * x, 0.15 * d)),
        (h - 90, oval(0.0, -0.6 * d, 0.68 * x, 0.27 * d)),
        (h - 50, outer),
        (h, outer),
        (h, _bowl(w, d)),
        (h - 60, _bowl(w, d, 0.84)),
        (h - 105, _bowl(w, d, 0.42)),
    ]
    tap = -0.16 * d
    spout = [(13 * a, y) for a, y in ((0, tap + 13), (1, tap), (1, tap - 130), (0, tap - 143))]
    spout = _even([*spout, *((-a, y) for a, y in spout[2:0:-1])], 12)
    return [
        loft("main", porcelain),
        loft("legs", [(h, oval(0, tap, 25, 25, 12)), (h + 65, oval(0, tap, 22, 22, 12))]),
        loft("legs", [(h + 65, spout), (h + 92, spout)]),
    ]


def _smaller(ring: list[Point], size: float) -> list[Point]:
    """Towards its middle."""
    cx, cy = sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
    return [(cx + (x - cx) * size, cy + (y - cy) * size) for x, y in ring]


def plan(kind: str, w: float, d: float) -> list[list[Point]]:
    """What a drawing shows from above, as lines."""
    closed = lambda ring: [*ring, ring[0]]
    if kind == "BASIN":
        tap = -0.16 * d
        holes = [oval(0, tap, 18, 18, 16), oval(0, -d / 2, 32, 32, 20)]
        return [closed(_basin(w, d)), closed(_bowl(w, d)), *map(closed, holes)]
    x, front = w / 2, -0.307 * d
    whole = egg(-d, -GAP, -0.633 * d, x, 0.83 * x, 0.06 * w, sides=96)
    side = 0.83 * x + 0.17 * x * (-GAP - front - 0.04 * d) / (0.633 * d - GAP)  # how wide it is at the cistern
    return [closed(whole), [(side * i / 10, front + 0.04 * d * (i / 10) ** 2) for i in range(-10, 11)]]
