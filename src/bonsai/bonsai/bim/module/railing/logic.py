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
"""Railing: from its design and its line to solid pieces, without Blender or IFC (fork, 2026-12-31).

A *design* belongs to the railing type and says how the railing looks: posts, any number of rails, what fills the bays,
and handrails. A *line* belongs to each railing: points in 3D, so that floors, stairs and ramps are the same thing.
Lengths are millimetres. Across the line, plus is to the left of the direction it is drawn in; a flipped railing has
the sign turned. Every height is measured straight up from the line (on a stair: from the front edges of the steps).

To add a new kind of filling: add it to FILLINGS, write a method _fill_<kind> and, if it has values of its own, put
their defaults in INFILL and their fields in form.py. Old files get the defaults of values they do not have."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass

VERSION = 1
CORNER = math.radians(20)  # a turn smaller than this is a curve, not a corner
MOST_PIECES = 6000

SHAPES = {
    "RECT": "Flat or Square",
    "ROUND": "Round",
    "OVAL": "Rounded Edges",
    "MOPSTICK": "Round, Flat Below",
    "U": "Channel, Open Below",
    "L": "Angle",
    "T": "T Profile",
}
FILLINGS = {
    "NONE": "Nothing",
    "BALUSTERS": "Upright Bars",
    "SCROLLS": "Scrolled Bars",
    "BARS": "Level Bars",
    "GLASS": "Glass",
    "PANEL": "Solid Panel",
    "MESH": "Mesh",
}
PANELS = ("GLASS", "PANEL", "MESH")
# steel channels: height, flange, web, thickness of the flange
UPE = {
    "UPE 80": (80, 50, 4, 7),
    "UPE 100": (100, 55, 4.5, 7.5),
    "UPE 120": (120, 60, 5, 8),
    "UPE 140": (140, 65, 5, 9),
    "UPE 160": (160, 70, 5.5, 9.5),
    "UPE 180": (180, 75, 5.5, 10.5),
    "UPE 200": (200, 80, 6, 11),
    "UPE 220": (220, 85, 6.5, 12),
    "UPE 240": (240, 90, 7, 12.5),
    "UPE 270": (270, 95, 7.5, 13.5),
    "UPE 300": (300, 100, 9.5, 15),
}

POSTS = {
    "on": True,
    "shape": "RECT",
    "width": 50.0,  # along the line
    "depth": 10.0,  # across it
    "twin": 0.0,  # above 0: two of them, with this distance between
    "spacing": 1200.0,  # at most
    "corner": "ONE",  # ONE, TWO (one on each side of it), NONE
    "corner_gap": 80.0,  # from the corner to each of the two
    "offset": 0.0,
    "above": 0.0,  # past the height of the railing, when no rail lies on top of it
    "foot": "NONE",  # NONE, PLATE, SIDE (fixed to the edge of the floor), ARM (turns in to a plate on the edge)
    "drop": 0.0,  # how far below the floor it goes
    "plate": 100.0,
    "plate_thickness": 10.0,
    "material": "Svart stål",
}
RAIL = {
    "top": 1100.0,  # height of its upper side
    "shape": "RECT",
    "width": 50.0,  # across
    "height": 10.0,
    "offset": 0.0,
    "run": "OVER",  # OVER the posts in one length, or BETWEEN them
    "bend": 0.0,  # radius at the corners
    "material": "Svart stål",
}
INFILL = {
    "kind": "BALUSTERS",
    "offset": 0.0,
    "material": "Svart stål",
    "up_to": "TOP",  # TOP rail, SECOND from the top, or FREE: `height`
    "height": 1000.0,
    "bottom": 50.0,  # above the floor when there is no lower rail; below 0: past the edge of the floor
    # bars
    "shape": "ROUND",
    "width": 12.0,  # along the line (upright), up (level)
    "depth": 12.0,  # across
    "gap": 98.0,  # clear opening, at most
    "group": 1,
    "group_gap": 30.0,
    # scrolled bars: a coil at both ends, and between them the bar leans sideways
    "coil": 100.0,  # height of a coil; never wider than the bars are apart
    "turns": 1.5,
    "lean": 1,  # how many openings its upper end stands to the side of its lower one
    "same": False,  # one and the same bar on the level and on stairs, moved up from step to step, never bent to the slope
    # panels
    "thickness": 17.0,
    "panel": 1200.0,  # at most
    "side_gap": 15.0,
    "fixing": "NONE",  # NONE, CLAMPS, DISCS, CHANNEL
    "fixing_size": 50.0,
    "fixing_material": "Rostfritt stål",
    "mesh": 50.0,
    "wire": 5.0,
    "frame": 0.0,
}
HANDRAIL = {
    "top": 900.0,
    "shape": "ROUND",
    "width": 42.0,
    "height": 42.0,
    "offset": 70.0,  # from the line to its middle
    "both": False,
    "extend": 0.0,
    "end": "NONE",  # NONE, WALL (turns in to the line), DOWN
    "bend": 0.0,
    "bracket": 12.0,  # diameter; 0: none
    "bracket_spacing": 1000.0,
    "bracket_material": "Rostfritt stål",
    "material": "Ek",
}
EDGE = {  # a steel profile along the edge of the floor
    "on": False,
    "shape": "CHANNEL",  # CHANNEL, ANGLE, FLAT, BOX
    "size": "UPE 200",  # of a channel, or OWN: the four below
    "height": 200.0,
    "width": 80.0,
    "web": 6.0,
    "flange": 11.0,
    "opens": "OUT",  # the flanges point OUT from the floor, or IN
    "gap": 0.0,  # from the edge of the floor
    "below": 0.0,  # its upper side, under the floor
    "longer": 0.0,  # at both ends
    "material": "Galvaniserat stål",
}
DESIGN = {"version": VERSION, "height": 1100.0, "offset": 0.0, "children": True}
LINE = {
    "path": [],
    "closed": False,
    "flip": False,
    "offset": 0.0,  # of this railing, added to that of the design
    "start_post": True,
    "end_post": True,
    "steps": [],  # for each side None, or [riser, going, sink, phase]: the feet stand on the steps. `sink`: how far
    # the step at its start is below the line, `phase`: how far into the step it starts
    "start": 0.0,  # longer than its path (level, straight on), or shorter when below 0
    "end": 0.0,
    "bare": [],  # ends of handrails that an extension of its own goes on from: see tips()
}


class RailingError(Exception):
    """Something the user can correct. The text is shown as it is."""


def complete(design: dict | None) -> dict:
    """The design with every value it should have. Unknown values are kept: they may come from a newer version."""
    design = copy.deepcopy(design or {})
    out = {**DESIGN, **design}
    out["posts"] = {**POSTS, **(design.get("posts") or {})}
    out["infill"] = {**INFILL, **(design.get("infill") or {})}
    out["edge"] = {**EDGE, **(design.get("edge") or {})}
    out["rails"] = [{**RAIL, **r} for r in design.get("rails") or []]
    out["handrails"] = [{**HANDRAIL, **h} for h in design.get("handrails") or []]
    return out


def complete_line(line: dict) -> dict:
    return {**copy.deepcopy(LINE), **copy.deepcopy(line)}


def drawn_path(line: dict) -> dict:
    """The line as it is after its ends were made longer or shorter. The path itself stays, so that a railing that was
    shortened on a stair can go on along the stair again."""
    if line["closed"] or not (line["start"] or line["end"]):
        return line
    points = [tuple(float(c) for c in (*p, 0.0)[:3]) for p in line["path"]]
    steps = [(line["steps"] or [])[i] if i < len(line["steps"] or []) else None for i in range(len(points) - 1)]
    total = sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:]))
    if total + line["start"] + line["end"] < 50:
        raise RailingError("Nothing would be left of the railing.")

    def further(more, tip, after, step):
        """The end moved on, level. (point, does it replace the old end)"""
        far = math.dist(tip[:2], after[:2])
        level = not step and abs(tip[2] - after[2]) < 0.01
        return tuple(t + (t - a) / far * more for t, a in zip(tip[:2], after[:2])) + (tip[2],), level

    for end in ("end", "start"):
        first, more = end == "start", line[end]
        if more > 0:
            tip, after, step = (points[0], points[1], steps[0]) if first else (points[-1], points[-2], steps[-1])
            point, instead = further(more, tip, after, step)
            if instead:
                points[0 if first else -1] = point
            else:
                points.insert(0 if first else len(points), point)
                steps.insert(0 if first else len(steps), None)
        left = -more
        while left > 0:
            a, b = (points[0], points[1]) if first else (points[-1], points[-2])
            far = math.dist(a[:2], b[:2])
            if far <= left + 0.5 and len(points) > 2:
                points.pop(0 if first else -1)
                steps.pop(0 if first else -1)
                left -= far
                continue
            points[0 if first else -1] = _mix(a, b, min(left / far, 1.0))
            if first and steps[0]:
                riser, going, sink, phase = (*steps[0], 0.0, 0.0)[:4]
                steps[0] = [riser, going, sink, phase + left]
            break
    return dict(line, path=points, steps=steps, start=0.0, end=0.0)


def materials(design: dict) -> list[str]:
    """Names of the materials that are used, in the order they matter."""
    d, out = complete(design), []
    if d["posts"]["on"]:
        out.append(d["posts"]["material"])
    out += [r["material"] for r in d["rails"]]
    if d["infill"]["kind"] != "NONE":
        out.append(d["infill"]["material"])
        if d["infill"]["kind"] in PANELS and d["infill"]["fixing"] != "NONE":
            out.append(d["infill"]["fixing_material"])
    if d["edge"]["on"]:
        out.append(d["edge"]["material"])
    for h in d["handrails"]:
        out.append(h["material"])
        if h["bracket"] > 0:
            out.append(h["bracket_material"])
    return list(dict.fromkeys(m.strip() or "Stål" for m in out))


# ---------------------------------------------------------------- small vectors


def _add(a, b, k=1.0):
    return (a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    length = math.sqrt(_dot(a, a))
    return (a[0] / length, a[1] / length, a[2] / length) if length > 1e-9 else (0.0, 0.0, 0.0)


def _mix(a, b, t):
    return tuple(p + (q - p) * t for p, q in zip(a, b))


UP = (0.0, 0.0, 1.0)


def _left(along):
    return _unit(_cross(UP, along))


# ---------------------------------------------------------------- outlines


def outline(shape: str, width, height: float = 0.0, web=0.0, flange=0.0) -> list[tuple[float, float]]:
    """The section of a bar, x across and y up, round its middle, counter-clockwise."""
    if shape == "OUTLINE":  # any flat shape, as it is
        return list(width)
    w, h = width / 2, height / 2
    if shape in ("CHANNEL+", "CHANNEL-", "ANGLE+", "ANGLE-"):  # the web on the plus or the minus side
        if shape.startswith("CHANNEL"):
            ring = [(-w, -h), (w, -h), (w, h), (-w, h), (-w, h - flange), (w - web, h - flange)]
            ring += [(w - web, flange - h), (-w, flange - h)]
        else:
            ring = [(-w, -h), (w, -h), (w, h), (w - web, h), (w - web, flange - h), (-w, flange - h)]
        return ring if shape.endswith("+") else [(-x, y) for x, y in reversed(ring)]
    if shape == "ROUND":
        return [(w * math.cos(math.tau * i / 20), w * math.sin(math.tau * i / 20)) for i in range(20)]
    if shape == "OVAL":
        r, out = min(w, h), []
        for cx, cy, start in ((w - r, h - r, 0), (r - w, h - r, 90), (r - w, r - h, 180), (w - r, r - h, 270)):
            for i in range(5):
                a = math.radians(start + 22.5 * i)
                p = (cx + r * math.cos(a), cy + r * math.sin(a))
                if not out or math.dist(p, out[-1]) > 1e-6:
                    out.append(p)
        return out[:-1] if math.dist(out[0], out[-1]) < 1e-6 else out
    if shape == "MOPSTICK":
        cy, r = h - w, w
        low = max(-1.0, min(1.0, (-h - cy) / r))
        a0 = math.asin(low) if low > -1 else -math.pi / 2 + 0.05
        span = math.pi - 2 * a0
        return [(r * math.cos(a0 + span * i / 18), cy + r * math.sin(a0 + span * i / 18)) for i in range(19)]
    t = max(2.0, min(width, height) * 0.12)
    if shape == "U":
        return [(-w, -h), (-w + t, -h), (-w + t, h - t), (w - t, h - t), (w - t, -h), (w, -h), (w, h), (-w, h)]
    if shape == "L":
        return [(-w, h - t), (w - t, h - t), (w - t, -h), (w, -h), (w, h), (-w, h)]
    if shape == "T":
        return [(-t / 2, -h), (t / 2, -h), (t / 2, h - t), (w, h - t), (w, h), (-w, h), (-w, h - t), (-t / 2, h - t)]
    return [(-w, -h), (w, -h), (w, h), (-w, h)]


@dataclass
class Piece:
    """One solid. With `depth`: the section pushed along `along`, its x axis `across`. Else a closed mesh."""

    role: str  # POST, FOOT, RAIL, INFILL, FIXING, HANDRAIL, BRACKET, EDGE
    material: str
    section: tuple = ()  # what outline() takes: (shape, width, height, ...)
    origin: tuple = ()
    along: tuple = ()
    across: tuple = ()
    depth: float = 0.0
    points: list = None
    faces: list = None

    def mesh(self) -> tuple[list, list]:
        """(points, faces), whatever it is made of. For pictures and tests."""
        if self.points is not None:
            return self.points, self.faces
        ring, up = outline(*self.section), _cross(self.along, self.across)
        near = [_add(_add(self.origin, self.across, x), up, y) for x, y in ring]
        n = len(near)
        faces = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
        faces += [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
        return near + [_add(p, self.along, self.depth) for p in near], faces


def fillet(points: list, radius: float, closed: bool = False) -> list:
    """The line with rounded corners, as short sides."""
    if radius <= 0 or len(points) < 3:
        return points
    n, out = len(points), []
    for i, p in enumerate(points):
        if not closed and i in (0, n - 1):
            out.append(p)
            continue
        a, b = points[i - 1], points[(i + 1) % n]
        u, v = _unit(_sub(a, p)), _unit(_sub(b, p))
        angle = math.acos(max(-1.0, min(1.0, _dot(u, v))))
        if angle < 0.05 or angle > math.pi - 0.05:
            out.append(p)
            continue
        cut = min(radius / math.tan(angle / 2), math.dist(a, p) * 0.45, math.dist(b, p) * 0.45)
        r = cut * math.tan(angle / 2)
        middle = _add(p, _unit(_add(u, v)), r / math.sin(angle / 2))
        x, y = _unit(_sub(_add(p, u, cut), middle)), _unit(_sub(_add(p, v, cut), middle))
        whole = math.acos(max(-1.0, min(1.0, _dot(x, y))))
        steps = max(3, math.ceil(whole / math.radians(12)))
        for k in range(steps + 1):
            t = whole * k / steps
            s0, s1 = math.sin(whole - t) / math.sin(whole), math.sin(t) / math.sin(whole)
            out.append(_add(middle, tuple(x[j] * s0 + y[j] * s1 for j in range(3)), r))
    return out


def sweep(role: str, material: str, section: tuple, points: list, closed: bool = False) -> list[Piece]:
    """A bar along a line, mitred where it turns. Straight ones stay simple solids."""
    points = [p for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 0.01]
    if closed and math.dist(points[0], points[-1]) < 0.01:
        points = points[:-1]
    straight = [points[0]]  # points on a straight side say nothing
    for i in range(1, len(points) - 1):
        u, v = _unit(_sub(points[i], straight[-1])), _unit(_sub(points[i + 1], points[i]))
        if _dot(u, v) < 1 - 1e-9:
            straight.append(points[i])
    points = straight + points[-1:] if len(points) > 1 else points
    if len(points) < 2:
        return []
    if len(points) == 2:
        along = _unit(_sub(points[1], points[0]))
        across = _left(along)
        if across == (0.0, 0.0, 0.0):
            across = (1.0, 0.0, 0.0)
        return [Piece(role, material, section, points[0], along, across, math.dist(*points))]
    n, ring = len(points), outline(*section)
    sides = [_unit(_sub(points[(i + 1) % n], points[i])) for i in range(n if closed else n - 1)]
    lefts = []
    for side in sides:
        left = _left(side)
        lefts.append(left if left != (0.0, 0.0, 0.0) else (lefts[-1] if lefts else (1.0, 0.0, 0.0)))
    out, m = [], len(ring)
    for i, p in enumerate(points):
        after = i if closed or i < n - 1 else n - 2
        before = (i - 1) % n if closed or i > 0 else 0
        side, left = sides[after], lefts[after]
        up = _cross(side, left)
        normal = _unit(_add(sides[before], side))
        lean = _dot(side, normal)
        for x, y in ring:
            q = _add(_add((0.0, 0.0, 0.0), left, x), up, y)
            if lean > 0.05:  # along the side until it meets the mitre
                q = _add(q, side, -_dot(q, normal) / lean)
            out.append(_add(p, q))
    faces = []
    for i in range(n if closed else n - 1):
        a, b = i * m, (i + 1) % n * m
        faces += [(a + k, a + (k + 1) % m, b + (k + 1) % m, b + k) for k in range(m)]
    if not closed:
        faces += [tuple(reversed(range(m))), tuple(range((n - 1) * m, n * m))]
    return [Piece(role, material, points=out, faces=faces)]


def sheet(role: str, material: str, spots: list, thickness: float) -> list[Piece]:
    """An upright sheet. `spots`: (x, y, lower z, upper z) along it."""
    if len(spots) < 2 or thickness <= 0 or any(s[3] - s[2] < 0.5 for s in spots):
        return []
    (x0, y0, a0, b0), (x1, y1, a1, b1) = spots[0], spots[-1]
    if len(spots) == 2 and abs(a0 - a1) < 0.01 and abs(b0 - b1) < 0.01:
        length = math.dist((x0, y0), (x1, y1))
        if length < 0.5:
            return []
        along = ((x1 - x0) / length, (y1 - y0) / length, 0.0)
        origin = ((x0 + x1) / 2, (y0 + y1) / 2, a0)
        return [Piece(role, material, ("RECT", length, thickness), origin, UP, along, b0 - a0)]
    points, n = [], len(spots)
    for i, (x, y, low, high) in enumerate(spots):
        a, b = spots[max(i - 1, 0)], spots[min(i + 1, n - 1)]
        left = _left(_unit((b[0] - a[0], b[1] - a[1], 0.0)))
        for side, z in ((1, low), (-1, low), (-1, high), (1, high)):
            points.append((x + left[0] * side * thickness / 2, y + left[1] * side * thickness / 2, z))
    faces = [(0, 1, 2, 3), tuple(range(4 * n - 1, 4 * n - 5, -1))]
    for i in range(n - 1):
        faces += [(4 * i + k, 4 * i + 4 + k, 4 * i + 4 + (k + 1) % 4, 4 * i + (k + 1) % 4) for k in range(4)]
    return [Piece(role, material, points=points, faces=faces)]


# ---------------------------------------------------------------- the line


class Line:
    """The drawn line, measured in plan, and the lines beside it."""

    def __init__(self, data: dict):
        self.closed, steps = bool(data["closed"]), data.get("steps") or []
        raw = [tuple(float(c) for c in (*p, 0.0)[:3]) for p in data["path"]]
        points, self.steps = [], []
        for i, p in enumerate(raw):
            if not points or math.dist(p[:2], points[-1][:2]) > 1.0:
                if points:
                    self.steps.append(steps[i - 1] if i - 1 < len(steps) else None)
                points.append(p)
        if self.closed and len(points) > 2 and math.dist(points[0][:2], points[-1][:2]) < 1.0:
            points.pop()
        elif self.closed:
            self.steps.append(None)
        if len(points) < 2 or (self.closed and len(points) < 3):
            raise RailingError("The line is too short for a railing.")
        self.points, n = points, len(points)
        self.n = n if self.closed else n - 1
        ends = [(points[i], points[(i + 1) % n]) for i in range(self.n)]
        self.lengths = [math.dist(a[:2], b[:2]) for a, b in ends]
        self.at = [0.0]
        for length in self.lengths:
            self.at.append(self.at[-1] + length)
        self.length = self.at[-1]
        self.sides = [_unit((b[0] - a[0], b[1] - a[1], 0.0)) for a, b in ends]
        self.slopes = [(b[2] - a[2]) / length for (a, b), length in zip(ends, self.lengths)]
        self._beside: dict = {}

    def corners(self) -> list[int]:
        """Numbers of the points where it turns, or its slope changes."""
        out = []
        for i in range(0 if self.closed else 1, self.n):
            turn = math.acos(max(-1.0, min(1.0, _dot(self.sides[i - 1], self.sides[i]))))
            slope = abs(math.atan(self.slopes[i - 1]) - math.atan(self.slopes[i]))
            if turn > CORNER or slope > math.radians(8):
                out.append(i)
        return out

    def beside(self, off: float) -> list:
        """Its points moved `off` to the left, mitred."""
        key = round(off, 3)
        if key not in self._beside:
            out = []
            for i, p in enumerate(self.points):
                after = self.sides[i % self.n] if self.closed or i < self.n else self.sides[-1]
                before = self.sides[i - 1] if self.closed or i > 0 else after
                a, b = _left(before), _left(after)
                middle = _unit(_add(a, b))
                k = min(1 / max(_dot(middle, b), 0.2), 5.0) if middle != (0.0, 0.0, 0.0) else 1.0
                out.append(_add(p, middle if middle != (0.0, 0.0, 0.0) else b, off * k))
            self._beside[key] = out
        return self._beside[key]

    def side(self, s: float, before: bool = False) -> int:
        """Which side the distance s lies on."""
        for i in range(self.n):
            if s < self.at[i + 1] - 1e-6 or (before and s <= self.at[i + 1] + 1e-6):
                return i
        return self.n - 1

    def spot(self, s: float, off: float = 0.0, before: bool = False) -> tuple:
        i, line = self.side(s, before), self.beside(off)
        t = (s - self.at[i]) / self.lengths[i]
        return _mix(line[i], line[(i + 1) % len(line)], t)

    def part(self, s0: float, s1: float, off: float) -> list:
        """The line from s0 to s1, with its corners."""
        line = self.beside(off)
        middle = [line[i % len(line)] for i in range(1, self.n + 1) if s0 + 1e-6 < self.at[i] < s1 - 1e-6]
        return [self.spot(s0, off), *middle, self.spot(s1, off, before=True)]

    def ground(self, s: float) -> float:
        """Height of what one stands on: the line, or the step under it."""
        i = self.side(s)
        z = self.points[i][2]
        step = self.steps[i] if i < len(self.steps) else None
        if not step:
            return z + self.slopes[i] * (s - self.at[i])
        riser, going, sink, phase = (*step, 0.0, 0.0)[:4]
        z -= self.slopes[i] * phase + sink
        far = (s - self.at[i] + phase) / going
        if self.slopes[i] < 0:  # down: the step's front edge comes after it
            return z - math.ceil(far - 1e-6) * riser
        return z + math.floor(far + 1e-6) * riser


# ---------------------------------------------------------------- the railing


class Railing:
    def __init__(self, design: dict, line: dict):
        self.d, self.l = complete(design), drawn_path(complete_line(line))
        self.line = Line(self.l)
        self.sign = -1.0 if self.l["flip"] else 1.0
        self.base = self.sign * self.d["offset"] + self.l["offset"]
        self._check()
        self.rails = sorted(self.d["rails"], key=lambda r: -r["top"])
        self.pieces: list[Piece] = []
        self._stations()
        self._posts()
        self._rails()
        getattr(self, f"_fill_{self.d['infill']['kind'].lower()}")()
        self._handrails()
        self._edge()
        if not self.pieces:
            raise RailingError("This railing has no posts, rails, filling or handrail.")

    def _check(self) -> None:
        d, posts, infill = self.d, self.d["posts"], self.d["infill"]
        if d["height"] < 50:
            raise RailingError("The height has to be at least 50 mm.")
        if infill["kind"] not in FILLINGS:
            raise RailingError("This railing was made with a newer version: its filling is not known here.")
        sizes = [(posts["width"], "posts"), (posts["depth"], "posts")] if posts["on"] else []
        sizes += [(r[k], "rails") for r in d["rails"] for k in ("width", "height")]
        sizes += [(h["width"], "handrails") for h in d["handrails"]]
        if infill["kind"] in ("BALUSTERS", "BARS", "SCROLLS"):
            sizes += [
                (infill["width"], "bars"),
                (infill["depth"], "bars"),
                (infill["gap"], "openings between the bars"),
            ]
        if d["edge"]["on"]:
            height, width, web, flange = self.profile()
            sizes += [(v, "profile on the edge") for v in (height, width, web, flange)]
            if d["edge"]["shape"] == "CHANNEL" and flange * 2 >= height or web >= width:
                raise RailingError("The profile on the edge is thicker than it is large.")
        for size, what in sizes:
            if size < 1:
                raise RailingError(f"The {what} have a size below 1 mm.")
        if posts["on"] and posts["spacing"] < max(100, posts["width"] * 1.5):
            raise RailingError("The posts stand too close.")
        if infill["kind"] in PANELS and infill["panel"] < 100:
            raise RailingError("The panels have to be at least 100 mm wide.")
        if infill["kind"] == "MESH" and infill["mesh"] < infill["wire"] + 5:
            raise RailingError("The mesh is too fine for its wire.")

    def _off(self, own: float) -> float:
        return self.base + self.sign * own

    def _z(self, point: tuple, height: float) -> tuple:
        return (point[0], point[1], point[2] + height)

    def _room(self, count: float) -> None:
        if len(self.pieces) + count > MOST_PIECES:
            raise RailingError("That would be too many pieces. Take larger openings, or draw several railings.")

    # ------------------------------------------------------------ where the posts stand

    def _stations(self) -> None:
        """self.stations: (s, which side it follows). self.bays: (from, to, post at start, post at end)."""
        line, posts, end = self.line, self.d["posts"], self.line.length
        corners = [line.at[i] for i in line.corners()]
        self.corners = corners
        if not posts["on"]:
            self.stations, self.bays = [], [(0.0, end, False, False)]
            return
        half, mode = posts["width"] / 2, posts["corner"]
        fixed = []  # posts that have to stand where they are
        if line.closed:
            fixed += [] if 0.0 in corners else [0.0]
        else:
            fixed += [half] if self.l["start_post"] else []
            fixed += [end - half] if self.l["end_post"] else []
        near = max(posts["corner_gap"], half)
        for s in corners:
            if mode == "ONE":
                fixed.append(s)
            elif mode == "TWO":
                fixed += [(s - near) % end if line.closed else s - near, s + near]
        fixed = sorted(s for s in set(fixed) if -1e-6 <= s <= end + 1e-6)
        found = [s for i, s in enumerate(fixed) if i == 0 or s - fixed[i - 1] > posts["width"] * 0.9]
        marks = list(found)
        if line.closed and marks:
            marks.append(marks[0] + end)
        elif not line.closed:
            marks = ([] if self.l["start_post"] else [0.0]) + marks + ([] if self.l["end_post"] else [end])
        for a, b in zip(marks, marks[1:]):
            n = math.ceil((b - a) / posts["spacing"] - 1e-6)
            found += [(a + (b - a) * k / n) % (end if line.closed else math.inf) for k in range(1, n)]
        self.stations = sorted(found)
        self._room(len(self.stations))
        edges = [(s - half, s + half) for s in self.stations]
        bays, at, post = [], 0.0, False
        for a, b in edges:
            if a - at > 1:
                bays.append((at, a, post, True))
            at, post = max(at, b), True
        if end - at > 1:
            bays.append((at, end, post, line.closed and bool(edges) and edges[0][0] <= 0))
        self.bays = bays

    def _tops(self, s: float, across: float) -> float:
        """Where a post ends: under the rail that lies on it, or at the height."""
        reach = self.d["posts"]["depth"] / 2
        for rail in self.rails:
            if rail["run"] == "OVER" and abs(self._off(rail["offset"]) - across) < rail["width"] / 2 + reach:
                slope = abs(self.line.slopes[self.line.side(s)])
                return rail["top"] - rail["height"] + min(slope * self.d["posts"]["width"] / 2, rail["height"] * 0.8)
        return self.d["height"] + self.d["posts"]["above"]

    def _posts(self) -> None:
        p, line = self.d["posts"], self.line
        for s in self.stations:
            i = next((i for i, c in zip(line.corners(), self.corners) if abs(c - s) < 1e-6), None)
            along = line.sides[line.side(s)]
            if i is not None and p["corner"] == "ONE":
                a, b = line.sides[i - 1], line.sides[i % line.n]
                if abs(_dot(a, b)) > 0.05:  # not square: it faces both ways
                    along = _unit(_add(a, b))
            left = _left(along)
            middle = self._off(p["offset"])
            offs = [middle + k * (p["twin"] + p["depth"]) / 2 for k in (-1, 1)] if p["twin"] > 0 else [middle]
            top = line.spot(s, 0.0)[2] + self._tops(s, middle)
            on_profile = self.d["edge"]["on"] and p["foot"] in ("SIDE", "ARM")  # which follows the line, not the steps
            foot = (line.spot(s, 0.0)[2] if on_profile else line.ground(s)) - p["drop"]
            for off in offs:
                x, y, _z = line.spot(s, off)
                section = (p["shape"], p["width"], p["width"] if p["shape"] == "ROUND" else p["depth"])
                self.pieces.append(Piece("POST", p["material"], section, (x, y, foot), UP, along, top - foot))
            x, y, _z = line.spot(s, middle)
            size, thick = p["plate"], p["plate_thickness"]
            if p["foot"] == "PLATE" and size > 0 and thick > 0:
                wide = max(size, p["depth"] * (2 if p["twin"] > 0 else 1) + p["twin"])
                self.pieces.append(Piece("FOOT", p["material"], ("RECT", size, wide), (x, y, foot), UP, along, thick))
            elif p["foot"] in ("SIDE", "ARM") and size > 0:
                face = self._face()  # what it is fixed to: the edge of the floor, or the profile there
                toward = -1.0 if middle > face else 1.0
                reach = max(abs(middle - face) - p["depth"] / 2, 0.0)
                inward, across = tuple(toward * c for c in left), tuple(-toward * c for c in along)
                start = line.spot(s, middle + toward * p["depth"] / 2)
                if p["foot"] == "SIDE":
                    z = foot + p["drop"] / 2
                    height = min(size, max(p["drop"] - 20, 20))
                    section, deep = ("RECT", size, height), max(reach, thick, 1.0)
                    self.pieces.append(Piece("FOOT", p["material"], section, (*start[:2], z), inward, across, deep))
                    continue
                # the post itself turns in, to a plate
                section = (p["shape"], p["width"], p["width"] if p["shape"] == "ROUND" else p["depth"])
                z, thick = foot + section[2] / 2, min(thick, max(reach, 1.0))
                begin = line.spot(s, middle) if p["shape"] == "ROUND" else start
                far = reach + (p["depth"] / 2 if p["shape"] == "ROUND" else 0.0) - thick / 2
                if far > 1:
                    self.pieces.append(Piece("FOOT", p["material"], section, (*begin[:2], z), inward, across, far))
                end = line.spot(s, face - toward * thick)
                self.pieces.append(
                    Piece("FOOT", p["material"], ("RECT", size, size), (*end[:2], z), inward, across, thick)
                )

    # ------------------------------------------------------------ the profile on the edge of the floor

    def profile(self) -> tuple[float, float, float, float]:
        """(height, width, web, flange) of the profile on the edge."""
        e = self.d["edge"]
        if e["shape"] == "CHANNEL" and e["size"] in UPE:
            return tuple(float(v) for v in UPE[e["size"]])
        return e["height"], e["width"], e["web"], e["flange"]

    def _face(self) -> float:
        """Across the line: where feet at the side are fixed. The floor's edge is the path itself."""
        e = self.d["edge"]
        if not e["on"]:
            return 0.0
        _height, width, web, _flange = self.profile()
        open_outwards = e["shape"] in ("CHANNEL", "ANGLE") and e["opens"] == "OUT"
        return -self.sign * (e["gap"] + (web if open_outwards else width))

    def _edge(self) -> None:
        e = self.d["edge"]
        if not e["on"]:
            return
        height, width, web, flange = self.profile()
        if e["shape"] in ("CHANNEL", "ANGLE"):
            plus = (e["opens"] == "OUT") == (self.sign > 0)
            section = (e["shape"] + ("+" if plus else "-"), width, height, web, flange)
        else:
            section = ("RECT", width, height)
        points = self._long(-self.sign * (e["gap"] + width / 2), -e["below"] - height / 2)
        if e["longer"] > 0 and not self.line.closed:
            for end, after in ((0, 1), (-1, -2)):
                points[end] = _add(points[end], _unit(_sub(points[end], points[after])), e["longer"])
        self.pieces += sweep("EDGE", e["material"], section, points, self.line.closed)

    # ------------------------------------------------------------ rails

    def _long(self, off: float, height: float) -> list:
        line = self.line
        points = list(line.beside(off)) if line.closed else line.part(0.0, line.length, off)
        return [self._z(p, height) for p in points]

    def _bar(self, role, material, section, off, height, run, bend=0.0) -> None:
        """A bar at this height (its middle), in one length or between the posts."""
        if run == "OVER" or not self.stations:
            points = fillet(self._long(off, height), bend, self.line.closed)
            self.pieces += sweep(role, material, section, points, self.line.closed)
            return
        self._room(len(self.bays))
        for a, b, *posts in self.bays:
            # on a slope its square ends would leave a wedge open at the posts
            into = [
                min(section[2] / 2 * abs(self.line.slopes[self.line.side(s)]), self.d["posts"]["width"] * 0.45)
                for s in (a, b)
            ]
            a, b = a - into[0] * posts[0], b + into[1] * posts[1]
            points = [self._z(p, height) for p in self.line.part(max(a, 0.0), min(b, self.line.length), off)]
            self.pieces += sweep(role, material, section, fillet(points, bend))

    def _rails(self) -> None:
        for r in self.rails:
            height = r["width"] if r["shape"] == "ROUND" else r["height"]
            section = (r["shape"], r["width"], height)
            middle = r["top"] - height / 2
            if r is self._lower_rail():  # the bars are what they are: this rail goes to where they end
                for a, b, *posts in self.bays:
                    self._between_posts(r["material"], section, self._off(r["offset"]), middle, (a, b, *posts))
                continue
            self._bar("RAIL", r["material"], section, self._off(r["offset"]), middle, r["run"], r["bend"])

    def _lower_rail(self) -> dict | None:
        """The rail that equal bars stand on, when there is a slope somewhere."""
        f = self.d["infill"]
        if f["kind"] != "SCROLLS" or not f["same"] or max(map(abs, self.line.slopes)) < 0.02:
            return None
        if not self.stations:
            raise RailingError("The same bar on a stair needs posts: the lower rail changes its height there.")
        low = [r for r in self.rails if r["top"] < self.d["height"] * 0.5]
        return low[-1] if low else None

    def _between_posts(self, material, section, off, middle, bay) -> None:
        a, b, *posts = bay
        slope, thick = self._true_side(a, b)[1], section[2] / 2
        stretch = math.hypot(1, slope) - 1
        middle += self._equal_bar(slope)[3] - (self._span()[0] + thick * stretch)
        self._room(1)
        into = min(thick * abs(slope), self.d["posts"]["width"] * 0.45)
        part = self.line.part(max(a - into * posts[0], 0.0), min(b + into * posts[1], self.line.length), off)
        self.pieces += sweep("RAIL", material, section, [self._z(p, middle) for p in part])

    def _true_side(self, a: float, b: float) -> tuple[float, float]:
        """(how much longer this part is where the filling stands, its slope there): beside the line a side is longer
        or shorter than the line itself."""
        off = self._off(self.d["infill"]["offset"])
        p, q = self.line.spot(a, off), self.line.spot(b, off, before=True)
        flat = math.dist(p[:2], q[:2])
        return (flat / (b - a), (q[2] - p[2]) / flat) if flat > 1 else (1.0, 0.0)

    def _equal_bar(self, slope: float) -> tuple[float, float, float, float]:
        """(coil, how far its head stands to the side, height of its foot, height of the rail under it) of a bar that
        is the same everywhere. Heights are above the line, below the middle of its upper coil. It leans up the slope."""
        f, (bottom, top) = self.d["infill"], self._span()
        module = f["gap"] + f["width"]
        coil, aside = min(f["coil"], module - 2), f["lean"] * module
        if abs(slope) > 0.02:
            aside = math.copysign(aside, slope)
        q, r = math.hypot(1, slope), coil / 2
        rail = next((x for x in self.rails if x["top"] - self._size(x) == top), None)
        under = top - (self._size(rail) / 2 * (q - 1) if rail else 0.0)  # lower side of the upper rail
        foot = under - r * q + r - (top - bottom)
        return coil, aside, foot, foot + r + slope * aside - r * q

    @staticmethod
    def _size(rail: dict) -> float:
        return rail["width"] if rail["shape"] == "ROUND" else rail["height"]

    # ------------------------------------------------------------ filling

    def _span(self) -> tuple[float, float]:
        """Lower and upper end of the filling, above the line."""
        f, height = self.d["infill"], self.d["height"]
        size = lambda r: r["width"] if r["shape"] == "ROUND" else r["height"]
        beside = lambda r: abs(r["offset"] - f["offset"]) >= (r["width"] + f["depth"]) / 2 - 1  # it passes the rail
        low = [r for r in self.rails if r["top"] < height * 0.5]
        if f["kind"] == "BALUSTERS":
            low = [r for r in low if not beside(r)]
        high = [r for r in self.rails if r["top"] >= height * 0.5]
        bottom = low[-1]["top"] if low else f["bottom"]
        if f["fixing"] == "CHANNEL" and f["kind"] in PANELS and low:
            bottom = low[-1]["top"] - size(low[-1]) + 3  # it stands in the lower rail
        if f["up_to"] == "FREE":
            top = f["height"]
        elif high:
            rail = high[1] if f["up_to"] == "SECOND" and len(high) > 1 else high[0]
            top = rail["top"] - size(rail)
            if rail["shape"] == "U":
                top += size(rail) * 0.8
        else:
            top = height
        if top - bottom < 20:
            raise RailingError("There is no room for the filling between its lower and upper end.")
        return bottom, top

    def _fill_none(self) -> None:
        pass

    def _fill_balusters(self) -> None:
        f, line = self.d["infill"], self.line
        bottom, top = self._span()
        off, group = self._off(f["offset"]), max(1, int(f["group"]))
        width = f["width"]
        whole = group * width + (group - 1) * f["group_gap"]
        section = (f["shape"], width, width if f["shape"] == "ROUND" else f["depth"])
        on_floor = bottom == f["bottom"]
        for a, b, start, end in self.bays:
            room = b - a
            n = max(0, math.ceil((room - f["gap"]) / (f["gap"] + whole) - 1e-6))
            if not start and not end and not self.stations and not line.closed:
                n = max(
                    math.ceil((room + f["gap"]) / (f["gap"] + whole) - 1e-6), 2
                )  # nothing else holds it: the first and the last stand at the ends
                gap, first = (room - n * whole) / (n - 1), 0.0
            else:
                gap = (room - n * whole) / (n + 1)
                first = gap
            if n and gap < 0:
                continue
            self._room(n * group)
            for k in range(n):
                for g in range(group):
                    s = a + first + k * (whole + gap) + g * (width + f["group_gap"]) + width / 2
                    x, y, z = line.spot(s, off)
                    i = line.side(s)
                    low = line.ground(s) + bottom if on_floor else z + bottom
                    lean = abs(line.slopes[i]) * width / 2  # into the rails where they slope
                    high = z + top + lean
                    low -= 0.0 if on_floor else lean
                    self.pieces.append(
                        Piece("INFILL", f["material"], section, (x, y, low), UP, line.sides[i], high - low)
                    )

    def _fill_scrolls(self) -> None:
        """Bars with a coil at both ends. A bar fills one opening at its foot and another one, `lean` further on, at its
        head; those that would pass the end of a bay are cut there and fixed to the post."""
        f, line = self.d["infill"], self.line
        bottom, top = self._span()
        thick, lean = f["width"], int(f["lean"])
        deep = thick if f["shape"] == "ROUND" else f["depth"]
        off, ring = self._off(f["offset"]), outline(f["shape"], thick, deep)
        if f["shape"] == "ROUND":
            ring = ring[::2]  # many turns: ten sides are enough
        for a, b, *_posts in self.bays:
            marks = [a, *[c for c in self.corners if a + 1 < c < b - 1], b]
            for c, d in zip(marks, marks[1:]):
                n = max(1, math.ceil((d - c) / (f["gap"] + thick) - 1e-6))
                apart = (d - c) / n
                coil, first, slope, k_side = min(f["coil"], apart - 2), c, 0.0, 1.0
                if f["same"]:  # always as far apart; what is left over is shared between the ends
                    k_side, slope = self._true_side(c, d)
                    coil, aside, foot, _rail = self._equal_bar(slope)
                    apart = (f["gap"] + thick) / k_side
                    n = max(1, math.floor((d - c) / apart + 1e-6))
                    first, lean = (c + d - n * apart) / 2, int(math.copysign(f["lean"], aside)) if f["lean"] else 0
                if coil < thick * 3 or top - bottom < 2.2 * coil:
                    raise RailingError("There is no room for the coils: make them smaller, or the openings larger.")
                if (coil / 2 - thick) / max(f["turns"] - 0.5, 0.2) < thick * 1.5:
                    raise RailingError("The coils are too tight: fewer turns, thinner bars or larger coils.")
                shape = _scroll(coil, thick, f["turns"], aside if f["same"] else lean * apart, top - bottom)
                self._room(n + abs(lean))
                for k in range(-max(lean, 0), n - min(lean, 0)):
                    at, rigid = first + k * apart + (apart - coil / k_side) / 2, None
                    if f["same"]:
                        head = coil / 2 + aside
                        path = [(at + x / k_side, foot + z + slope * (head - x)) for x, z in shape]
                        path = _between(path, c, d)
                        left = min((p[0] for p in path), default=at)
                        rigid = foot + slope * (head - (left - at) * k_side), k_side, slope
                    else:
                        path = _between([(at + x, bottom + z) for x, z in shape], c, d)
                    if len(path) > 1 and f["shape"] == "RECT":
                        self.pieces.append(self._flat_bar(f["material"], path, thick, deep, off, line, rigid))
                    elif len(path) > 1:
                        self.pieces.append(self._ribbon(f["material"], path, ring, off, line, rigid))

    @staticmethod
    def _flat_bar(material, path: list, thick: float, deep: float, off: float, line, rigid=None) -> Piece:
        """A flat bar along (distance, height) points: its outline from the side, as thick as the bar is deep. Bars that
        are alike get equal outlines, so they share one profile in IFC. `rigid`: of a bar that
        keeps its shape on a slope the height of its foot, how much longer the side is there, and its slope."""
        s0, s1 = (max(0.0, min(f(p[0] for p in path), line.length)) for f in (min, max))
        a, b = line.spot(s0, off + deep / 2), line.spot(s1, off + deep / 2, before=True)
        flat = math.dist(a[:2], b[:2])
        if flat < 1:
            s1 = min(s0 + 1, line.length)
            s0 = s1 - 1
            a, b = line.spot(s0, off + deep / 2), line.spot(s1, off + deep / 2, before=True)
            flat = math.dist(a[:2], b[:2])
        along, slope, fit = ((b[0] - a[0]) / flat, (b[1] - a[1]) / flat, 0.0), (b[2] - a[2]) / flat, flat / (s1 - s0)
        foot = 0.0
        if rigid is not None:
            foot, fit, slope = rigid
        left, right = [], []
        for i, (s, z) in enumerate(path):
            before, after = path[max(i - 1, 0)], path[min(i + 1, len(path) - 1)]
            ds, dz = after[0] - before[0], after[1] - before[1]
            if rigid is not None:
                ds, dz = ds * fit, dz + slope * ds * fit
            size = math.hypot(ds, dz) or 1.0
            for side, k in ((left, -0.5), (right, 0.5)):
                x = (s - s0) * fit + k * thick * dz / size * (fit if rigid is None else 1.0)
                up = slope * ((s - s0) * fit if rigid is not None else x)
                side.append((round(x, 1), round(z - k * thick * ds / size + up - foot, 1)))
        ring, a = tuple(right + left[::-1]), _add(a, (0.0, 0.0, 1.0), foot)
        return Piece("INFILL", material, ("OUTLINE", ring), a, tuple(-c for c in _left(along)), along, deep)

    def _ribbon(self, material, path: list, ring: list, off: float, line, rigid=None) -> Piece:
        """A bar along (distance, height) points in the face of the railing."""
        points, n, m = [], len(path), len(ring)
        for i, (s, z) in enumerate(path):
            before, after = path[max(i - 1, 0)], path[min(i + 1, n - 1)]
            ds, dz = after[0] - before[0], after[1] - before[1]
            slope = line.slopes[line.side(s)]
            dz += slope * ds if rigid is not None else 0.0
            size = math.hypot(ds, dz) or 1.0
            for x, y in ring:
                x0, y0, z0 = line.spot(min(max(s, 0.0), line.length), off - y)
                side = line.sides[line.side(s)]
                move = x * dz / size  # square to the bar, in the face
                rise = z0 + z - x * ds / size + (slope * move if rigid is None else 0.0)
                points.append((x0 + side[0] * move, y0 + side[1] * move, rise))
        faces = []
        for i in range(n - 1):
            a, b = i * m, (i + 1) * m
            faces += [(b + k, b + (k + 1) % m, a + (k + 1) % m, a + k) for k in range(m)]
        faces += [tuple(range(m)), tuple(reversed(range((n - 1) * m, n * m)))]
        return Piece("INFILL", material, points=points, faces=faces)

    def _fill_bars(self) -> None:
        f = self.d["infill"]
        bottom, top = self._span()
        size = f["width"]
        n = max(0, math.ceil((top - bottom - f["gap"]) / (f["gap"] + size) - 1e-6))
        self._room(n)
        gap = (top - bottom - n * size) / (n + 1)
        section = (f["shape"], f["depth"] if f["shape"] != "ROUND" else size, size)
        apart = abs(f["offset"] - self.d["posts"]["offset"]) >= (self.d["posts"]["depth"] + f["depth"]) / 2 - 0.5
        run = "OVER" if apart or f["shape"] == "ROUND" else "BETWEEN"  # beside the posts, or thin enough to go through
        for k in range(n):
            height = bottom + gap + size / 2 + k * (size + gap)
            self._bar("INFILL", f["material"], section, self._off(f["offset"]), height, run)

    def _panels(self) -> list[tuple[float, float]]:
        """(from, to) of each panel along the line."""
        f, out = self.d["infill"], []
        apart = abs(f["offset"] - self.d["posts"]["offset"]) >= (self.d["posts"]["depth"] + f["thickness"]) / 2 - 0.5
        bays = self.bays
        if self.stations and apart:  # it passes outside the posts: joints in front of them
            marks = [0.0, *[s for s in self.stations if 60 < s < self.line.length - 60], self.line.length]
            bays = [(a, b, False, False) for a, b in zip(marks, marks[1:])]
        for a, b, *_posts in bays:
            marks = [a, *[c for c in self.corners if a + 1 < c < b - 1], b]
            for c, d in zip(marks, marks[1:]):
                n = max(1, math.ceil((d - c) / f["panel"] - 1e-6))
                at_corner = [m in self.corners for m in (c, d)]
                for k in range(n):
                    left, right = c + (d - c) * k / n, c + (d - c) * (k + 1) / n
                    half = f["side_gap"] / 2
                    left += half if k or at_corner[0] or not self.stations else f["side_gap"]
                    right -= half if k < n - 1 or at_corner[1] or not self.stations else f["side_gap"]
                    if right - left > 40:
                        out.append((left, right))
        self._room(len(out) * 5)
        return out

    def _spots(self, a: float, b: float, off: float, low: float, high: float) -> list:
        points = self.line.part(a, b, off)
        return [(x, y, z + low, z + high) for x, y, z in points]

    def _frame(self, a, b, off, bottom, top, deep) -> tuple:
        """A frame round a panel. Returns what is left for the panel itself."""
        f = self.d["infill"]
        size = f["frame"]
        if size <= 0:
            return a, b, bottom, top
        for c, d, low, high in (
            (a, b, bottom, bottom + size),
            (a, b, top - size, top),
            (a, a + size, bottom + size, top - size),
            (b - size, b, bottom + size, top - size),
        ):
            self.pieces += sheet("INFILL", f["material"], self._spots(c, d, off, low, high), deep)
        return a + size, b - size, bottom + size, top - size

    def _fill_panel(self) -> None:
        f, off = self.d["infill"], self._off(self.d["infill"]["offset"])
        bottom, top = self._span()
        for a, b in self._panels():
            a0, b0, low, high = self._frame(a, b, off, bottom, top, f["thickness"] + 10)
            self.pieces += sheet("INFILL", f["material"], self._spots(a0, b0, off, low, high), f["thickness"])
            self._fix(a, b, off, bottom, top)
        self._channel(off, bottom)

    _fill_glass = _fill_panel

    def _fill_mesh(self) -> None:
        f, off, line = self.d["infill"], self._off(self.d["infill"]["offset"]), self.line
        bottom, top = self._span()
        for a, b in self._panels():
            a0, b0, low, high = self._frame(a, b, off, bottom, top, max(f["wire"] * 2, 10))
            across = max(1, round((b0 - a0) / f["mesh"]))
            up = max(1, round((high - low) / f["mesh"]))
            self._room(across + up)
            for k in range(across + 1):
                x, y, z = line.spot(a0 + (b0 - a0) * k / across, off - f["wire"] / 2, before=k == across)
                i = line.side((a0 + b0) / 2)
                section = ("RECT", f["wire"], f["wire"])
                self.pieces.append(
                    Piece("INFILL", f["material"], section, (x, y, z + low), UP, line.sides[i], high - low)
                )
            for k in range(up + 1):
                points = [self._z(p, low + (high - low) * k / up) for p in line.part(a0, b0, off + f["wire"] / 2)]
                self.pieces += sweep("INFILL", f["material"], ("RECT", f["wire"], f["wire"]), points)
            self._fix(a, b, off, bottom, top)
        self._channel(off, bottom)

    def _fix(self, a, b, off, bottom, top) -> None:
        """What holds one panel."""
        f, line = self.d["infill"], self.line
        size, name = f["fixing_size"], f["fixing_material"]
        if size <= 0:
            return
        if f["fixing"] == "CLAMPS":
            deep = f["thickness"] + 16
            for height in (bottom + (top - bottom) * 0.18, bottom + (top - bottom) * 0.82):
                for c, d in ((a - f["side_gap"], a + size * 0.6), (b - size * 0.6, b + f["side_gap"])):
                    c, d = max(c, 0.0), min(d, line.length)
                    spots = self._spots(c, d, off, height - size / 2, height + size / 2)
                    self.pieces += sheet("FIXING", name, spots, deep)
        elif f["fixing"] == "DISCS":
            inset = min(150.0, (b - a) * 0.25)
            deep = f["thickness"] + 50
            for s in (a + inset, b - inset):
                i = line.side(s)
                left = tuple(-self.sign * c for c in _left(line.sides[i]))
                x, y, z = line.spot(s, off + self.sign * (f["thickness"] / 2 + 8))
                for height in (bottom + size, bottom + size * 2.8):
                    across = _cross(left, UP)
                    origin = (x, y, z + height)
                    self.pieces.append(Piece("FIXING", name, ("ROUND", size, size), origin, left, across, deep))

    def _channel(self, off, bottom) -> None:
        f = self.d["infill"]
        low = any(r["top"] < self.d["height"] * 0.5 for r in self.rails)
        if f["fixing"] != "CHANNEL" or low or f["fixing_size"] <= 0:
            return
        section = ("RECT", f["thickness"] + 40, f["fixing_size"])
        self._bar("FIXING", f["fixing_material"], section, off, bottom + f["fixing_size"] / 2 - 5, "OVER")

    # ------------------------------------------------------------ handrails

    def _handrails(self) -> None:
        for number, h in enumerate(self.d["handrails"]):
            for side in (1.0, -1.0) if h["both"] else (1.0,):
                self._handrail(h, side, number)

    def tips(self) -> list[dict]:
        """The ends of what one holds: the handrails, or the highest rail when there are none. An extension goes on from
        such a tip: `key` names it, `out` points away from the railing, `slope` is how it rises that way, `wall` is
        how far to the left of `out` the middle of the railing is."""
        line, out = self.line, []
        if line.closed:
            return out
        bars = [
            (f"{i}:{side:+.0f}", self._off(side * h["offset"]), h)
            for i, h in enumerate(self.d["handrails"])
            for side in ((1.0, -1.0) if h["both"] else (1.0,))
        ]
        if not bars and self.rails:
            bars = [("R", self._off(self.rails[0]["offset"]), self.rails[0])]
        for name, off, bar in bars:
            height = bar["width"] if bar["shape"] == "ROUND" else bar["height"]
            for end, s, way in (("START", 0.0, -1.0), ("END", line.length, 1.0)):
                i = 0 if way < 0 else line.n - 1
                out.append({
                    "key": f"{end}:{name}",
                    "point": self._z(line.spot(s, off, before=way > 0), bar["top"] - height / 2),
                    "out": tuple(way * c for c in line.sides[i]),
                    "slope": way * line.slopes[i],
                    "wall": way * (self._off(0.0) - off),
                    "section": [bar["shape"], bar["width"], height],
                    "material": bar["material"],
                })  # fmt: skip
        return out

    def _handrail(self, h: dict, side: float, number: int) -> None:
        line, off = self.line, self._off(side * h["offset"])
        height = h["width"] if h["shape"] == "ROUND" else h["height"]
        middle = h["top"] - height / 2
        points = self._long(off, middle)
        if not line.closed:
            toward = self._off(0.0)
            for end, name in ((0, "START"), (-1, "END")):
                if f"{name}:{number}:{side:+.0f}" in self.l["bare"]:
                    continue  # an extension of its own goes on from here
                along = line.sides[end]
                out = tuple(c * (-1 if end == 0 else 1) for c in along)
                tip = _add(points[end], out, h["extend"])
                more = [tip] if h["extend"] > 0 else []
                if h["end"] == "WALL" and abs(toward - off) > 1:
                    more.append(_add(tip, _left(along), toward - off))
                elif h["end"] == "DOWN":
                    more.append(_add(tip, UP, -max(100.0, 3 * h["width"])))
                points = [*reversed(more), *points] if end == 0 else [*points, *more]
        points = fillet(points, h["bend"], line.closed)
        self.pieces += sweep("HANDRAIL", h["material"], (h["shape"], h["width"], height), points, line.closed)
        if h["bracket"] <= 0 or abs(h["offset"]) < 1:
            return
        spots = self.stations
        if not spots:
            n = max(1, math.ceil((line.length - 300) / max(h["bracket_spacing"], 100)))
            first = min(150.0, line.length / 4)
            spots = [first + (line.length - 2 * first) * k / n for k in range(n + 1)]
        self._room(len(spots) * 2)
        size, below = h["bracket"], min(60.0, h["offset"])
        reach = self.d["posts"]["depth"] / 2 if self.stations else 0.0
        start = self._off(self.d["posts"]["offset"]) if self.stations else self._off(0.0)
        start += self.sign * side * reach
        for s in spots:
            a, b = line.spot(s, start), line.spot(s, off)
            z = h["top"] - height
            points = [self._z(a, z - below), self._z(b, z - below), self._z(b, z + 2)]
            points = fillet(points, below * 0.7)
            self.pieces += sweep("BRACKET", h["bracket_material"], ("ROUND", size, size), points)

    # ------------------------------------------------------------ about it

    def facts(self) -> str:
        """In one line, for the user."""
        length = self.length()
        out = [f"{length:.0f} mm long", f"{self.d['height']:.0f} high"]
        if self.stations:
            out.append(f"{len(self.stations)} posts")
        return ", ".join(out)

    def length(self) -> float:
        points = self._long(0.0, 0.0)
        return sum(math.dist(a, b) for a, b in zip(points, points[1:] + (points[:1] if self.line.closed else [])))


def _scroll(coil: float, thick: float, turns: float, aside: float, height: float) -> list:
    """The middle of a scrolled bar as (x, z) from the lower left of its lower coil: out of that coil, up its left side,
    in a long bend to the right side of the upper coil, and into that one. The upper half is the lower one turned
    half a turn round the middle."""
    r, small, half = (coil - thick) / 2, max(thick * 0.6, coil * 0.08), []
    whole = max(turns, 0.5) * math.tau
    steps = math.ceil(whole / math.radians(30))
    for k in range(steps + 1):
        left = whole * (1 - k / steps)  # angle that is left until the bar goes straight up
        inward = max(0.0, left - math.pi) / max(whole - math.pi, 1e-9)  # the outer half turn is round
        radius = r + (small - r) * inward
        half.append((coil / 2 + radius * math.cos(math.pi + left), coil / 2 + radius * math.sin(math.pi + left)))
    if aside < 0:  # it leans the other way: seen from behind
        return [(coil - x, z) for x, z in _scroll(coil, thick, turns, -aside, height)]
    turned = [(aside + coil - x, height - z) for x, z in reversed(half)]
    (x0, z0), (x1, z1) = half[-1], turned[0]
    grip = (z1 - z0) * 0.5
    middle = []
    for k in range(1, 10):
        t = k / 10
        a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3
        middle.append((a * x0 + b * x0 + c * x1 + d * x1, a * z0 + b * (z0 + grip) + c * (z1 - grip) + d * z1))
    return half + middle + turned


def _between(path: list, low: float, high: float) -> list:
    """The part of a scrolled bar that lies between two ends, from its middle outwards."""
    inside = [low - 1e-6 <= x <= high + 1e-6 for x, _z in path]
    if all(inside):
        return path
    runs, run = [], []
    for i, (p, ok) in enumerate(zip(path, inside)):
        if ok:
            if not run and i:
                run.append(_cut(path[i - 1], p, low, high))
            run.append(p)
        elif run:
            run.append(_cut(p, path[i - 1], low, high))
            runs.append(run)
            run = []
    runs += [run] if run else []
    tall = lambda r: max(z for _x, z in r) - min(z for _x, z in r)
    best = max(runs, key=tall, default=[])
    return (
        [p for i, p in enumerate(best) if i == 0 or math.dist(p, best[i - 1]) > 0.05] if best and tall(best) > 5 else []
    )


def _cut(outside, inside, low, high) -> tuple:
    edge = low if outside[0] < low else high
    t = (edge - outside[0]) / ((inside[0] - outside[0]) or 1.0)
    return edge, outside[1] + (inside[1] - outside[1]) * t


# ---------------------------------------------------------------- a handrail that goes on

EXTENSION = {
    "shape": "STRAIGHT",  # STRAIGHT, CORNER, WALL, DOWN, SCROLL, FREE
    "on": 0.0,  # so far it goes on in the slope of the stair first
    "length": 300.0,
    "turn": "LEFT",
    "second": 300.0,  # after the corner, or down
    "bend": 60.0,
    "path": [],  # FREE
    "tall": 310.0,  # SCROLL: from the end of the slope down to the lowest point
    "slim": 14.0,  # SCROLL: thickness of the bar that is rolled up
    "slope": 0.0,
    "wall": 0.0,
    "section": ["ROUND", 42.0, 42.0],
    "material": "Ek",
}


def extension(data: dict) -> tuple[list[Piece], float]:
    """(pieces, length) of a handrail extension. Its frame: the tip of the handrail, x away from the railing."""
    e = {**EXTENSION, **data}
    shape, width, height = e["section"]
    if e["shape"] == "SCROLL":
        return _scrolled_end(e)
    back = (-5.0, 0.0, -5.0 * e["slope"])  # into the handrail, so that the joint is closed when it changes slope
    points = [back, (0.0, 0.0, 0.0)]
    if e["on"] > 0:
        points.append((e["on"], 0.0, e["on"] * e["slope"]))
    x, _y, z = points[-1]
    if e["shape"] == "FREE":
        points += [tuple(float(c) for c in p) for p in e["path"]]
    elif e["length"] > 0:
        points.append((x + e["length"], 0.0, z))
    x, y, z = points[-1]
    if e["shape"] == "CORNER":
        points.append((x, y + e["second"] * (1 if e["turn"] == "LEFT" else -1), z))
    elif e["shape"] == "WALL" and abs(e["wall"]) > 1:
        points.append((x, y + e["wall"], z))
    elif e["shape"] == "DOWN":
        points.append((x, y, z - max(e["second"], 10.0)))
    if len(points) < 3:
        raise RailingError("The extension has no length.")
    length = sum(math.dist(a, b) for a, b in zip(points[1:], points[2:]))
    points = [points[0], *fillet(points[1:], e["bend"])]
    pieces = sweep("HANDRAIL", e["material"], (shape, width, height), points)
    if not pieces:
        raise RailingError("The extension has no length.")
    return pieces, length


def _scrolled_end(e: dict) -> tuple[list[Piece], float]:
    """The handrail goes on in the slope of the stair, gets slender, turns down and back in a bend and ends in a coil
    under itself. All of it lies in the plane of the handrail."""
    long, slope, k = max(e["length"], 1.0), e["slope"], max(e["tall"], 60.0) / 310
    ring = outline(*e["section"])
    high = e["section"][1] if e["section"][0] == "ROUND" else e["section"][2]
    slim = min(1.0, max(e["slim"], 4.0) / high)  # flat steel is thin enough: it is rolled up as it is
    if high * slim > 45 * k:
        raise RailingError("The bar is too thick for a scroll of this height.")
    path = [(-5.0, -5.0 * slope, 1.0), (max(long - 130, 0.0), max(long - 130, 0.0) * slope, 1.0)]  # x, z, how thick
    for part in (0.25, 0.5, 0.75, 1.0):  # soft at both ends
        x = path[1][0] + (long - path[1][0]) * part
        path.append((x, x * slope, 1 + (slim - 1) * part * part * (3 - 2 * part)))
    heading, x, z = math.atan(slope), long, long * slope

    def bend(to: float, first: float, last: float, thin: float) -> None:
        nonlocal heading, x, z
        n = max(2, math.ceil(abs(to - heading) / math.radians(15)))
        turn, thick = (to - heading) / n, path[-1][2]
        for i in range(n):
            radius = first + (last - first) * (i + 0.5) / n
            side = 2 * radius * math.sin(abs(turn) / 2)
            x, z = x + side * math.cos(heading + turn / 2), z + side * math.sin(heading + turn / 2)
            heading += turn
            path.append((x, z, thick + (thin - thick) * (i + 1) / n))

    bend(-math.pi - math.radians(35), 125 * k, 125 * k, slim)  # down, back, and a little up again
    x, z = x + 20 * k * math.cos(heading), z + 20 * k * math.sin(heading)
    path.append((x, z, slim))
    bend(heading + math.radians(35) + math.pi, 62 * k, 58 * k, slim)  # over the top of the coil
    bend(heading + math.tau * 1.1, 56 * k, max(14 * k, high * slim * 0.9), slim * 0.75 if slim < 1 else 1.0)  # and in
    points, faces, m = [], [], len(ring)
    for i, (px, pz, thick) in enumerate(path):
        a, b = path[max(i - 1, 0)], path[min(i + 1, len(path) - 1)]
        size = math.hypot(b[0] - a[0], b[1] - a[1])
        tx, tz = (b[0] - a[0]) / size, (b[1] - a[1]) / size
        points += [(px - tz * v * thick, u * thick, pz + tx * v * thick) for u, v in ring]
        if i:
            at = (i - 1) * m
            faces += [(at + j, at + (j + 1) % m, at + m + (j + 1) % m, at + m + j) for j in range(m)]
    faces += [tuple(reversed(range(m))), tuple(range(len(points) - m, len(points)))]
    length = sum(math.dist(a[:2], b[:2]) for a, b in zip(path, path[1:])) - 5 * math.hypot(1, slope)
    return [Piece("HANDRAIL", e["material"], points=points, faces=faces)], length


# ---------------------------------------------------------------- ready-made looks


def _flat(top: float, **more) -> dict:
    return dict({"top": top}, **more)


GLASS = {"kind": "GLASS", "material": "Glas"}
STEEL, STAINLESS, OAK = "Svart stål", "Rostfritt stål", "Ek"
GALVANISED, WHITE = "Galvaniserat stål", "Vitmålat trä"
# key: (name in the menu, name of the type in the project, design)
PRESETS = {
    "FLAT_STEEL": ("Flat Steel", "Pinnräcke stål", {
        "posts": {"width": 50, "depth": 12, "spacing": 1200},
        "rails": [_flat(1100, width=50, height=10), _flat(60, width=40, height=10, run="BETWEEN")],
        "infill": {"kind": "BALUSTERS", "shape": "ROUND", "width": 12, "depth": 12, "gap": 98},
    }),
    "SCROLLS": ("Scrolled Bars", "Smidesräcke med voluter, lika järn", {
        "offset": -95,
        "posts": {"width": 12, "depth": 40, "spacing": 1200, "foot": "ARM", "drop": 140, "plate": 100},
        "rails": [_flat(1100, width=40, height=10), _flat(-10, width=40, height=10, run="BETWEEN")],
        "infill": {"kind": "SCROLLS", "shape": "RECT", "width": 8, "depth": 20, "gap": 92, "coil": 100, "same": True},
        "edge": {"on": True, "size": "UPE 200", "below": 20},
    }),
    "SCROLLS_SLOPED": ("Scrolled Bars, Sloped", "Smidesräcke med voluter, lutande järn", {
        "offset": -95,
        "posts": {"width": 12, "depth": 40, "spacing": 1200, "foot": "ARM", "drop": 140, "plate": 100},
        "rails": [_flat(1100, width=40, height=10), _flat(15, width=40, height=10, run="BETWEEN")],
        "infill": {"kind": "SCROLLS", "shape": "RECT", "width": 8, "depth": 20, "gap": 92, "coil": 100},
        "edge": {"on": True, "size": "UPE 200", "below": 20},
    }),
    "FLAT_BARS": ("Flat Bars", "Plattjärnsräcke", {
        "posts": {"on": False},
        "rails": [_flat(1100, width=50, height=10), _flat(60, width=50, height=10)],
        "infill": {"kind": "BALUSTERS", "shape": "RECT", "width": 8, "depth": 40, "gap": 95},
    }),
    "OAK_TOP": ("Wooden Top", "Pinnräcke stål, handledare ek", {
        "posts": {"width": 40, "depth": 12, "spacing": 1200},
        "rails": [_flat(1100, shape="OVAL", width=60, height=40, material=OAK),
                  _flat(1050, width=40, height=8, run="BETWEEN"), _flat(58, width=40, height=8, run="BETWEEN")],
        "infill": {"kind": "BALUSTERS", "shape": "ROUND", "width": 12, "depth": 12, "gap": 98, "up_to": "SECOND"},
    }),
    "GLASS_CHANNEL": ("Glass, Channel", "Glasräcke i skena", {
        "posts": {"on": False}, "rails": [],
        "infill": {**GLASS, "thickness": 21.5, "panel": 1200, "bottom": 5, "fixing": "CHANNEL", "fixing_size": 100, "fixing_material": "Aluminium"},
    }),
    "GLASS_TOP": ("Glass, Top Rail", "Glasräcke med överliggare", {
        "posts": {"on": False}, "rails": [_flat(1100, shape="U", width=42, height=30, material=STAINLESS)],
        "infill": {**GLASS, "thickness": 17, "panel": 1200, "bottom": 5, "fixing": "CHANNEL", "fixing_size": 100, "fixing_material": "Aluminium"},
    }),
    "GLASS_POSTS": ("Glass, Posts", "Glasräcke med stolpar", {
        "posts": {"shape": "RECT", "width": 40, "depth": 40, "spacing": 1300, "foot": "PLATE", "material": STAINLESS},
        "rails": [_flat(1100, shape="RECT", width=50, height=20, material=STAINLESS)],
        "infill": {**GLASS, "thickness": 10, "bottom": 50, "side_gap": 20, "up_to": "FREE", "height": 1020, "fixing": "CLAMPS", "fixing_size": 45},
    }),
    "GLASS_SIDE": ("Glass, on Edge", "Glasräcke sidomonterat", {
        "offset": -35, "posts": {"on": False}, "rails": [],
        "infill": {**GLASS, "thickness": 21.5, "bottom": -220, "fixing": "DISCS", "fixing_size": 50},
    }),
    "SLATS": ("Wooden Slats", "Träräcke stående spjälor", {
        "posts": {"width": 70, "depth": 70, "spacing": 1500, "material": OAK},
        "rails": [_flat(1100, width=120, height=34, material=OAK), _flat(1000, width=34, height=70, offset=52, material=OAK),
                  _flat(160, width=34, height=70, offset=52, material=OAK)],
        "infill": {"kind": "BALUSTERS", "shape": "RECT", "width": 70, "depth": 22, "gap": 40, "offset": 80, "up_to": "FREE", "height": 1040, "bottom": 40, "material": OAK},
    }),
    "CLASSIC": ("White Wood", "Träräcke vitt", {
        "posts": {"width": 95, "depth": 95, "spacing": 2000, "above": 80, "material": WHITE},
        "rails": [_flat(1100, shape="OVAL", width=70, height=50, run="BETWEEN", material=WHITE),
                  _flat(95, width=70, height=45, run="BETWEEN", material=WHITE)],
        "infill": {"kind": "BALUSTERS", "shape": "RECT", "width": 32, "depth": 32, "gap": 90, "material": WHITE},
    }),
    "SHEET": ("Solid Sheet", "Plåträcke", {
        "posts": {"width": 50, "depth": 12, "spacing": 1200},
        "rails": [_flat(1100, width=60, height=10)],
        "infill": {"kind": "PANEL", "thickness": 4, "bottom": 40, "side_gap": 0, "panel": 3000, "offset": 8},
    }),
    "MESH": ("Steel Mesh", "Näträcke", {
        "posts": {"width": 50, "depth": 12, "spacing": 1200},
        "rails": [_flat(1100, width=50, height=10)],
        "infill": {"kind": "MESH", "mesh": 25, "wire": 3, "frame": 25, "bottom": 50, "side_gap": 10, "panel": 3000},
    }),
    "SIDE_STEEL": ("Steel, on Edge", "Pinnräcke sidomonterat", {
        "offset": -40,
        "posts": {"width": 50, "depth": 12, "spacing": 1200, "foot": "SIDE", "drop": 200, "plate": 90},
        "rails": [_flat(1100, width=50, height=10), _flat(20, width=40, height=10, run="BETWEEN")],
        "infill": {"kind": "BALUSTERS", "shape": "ROUND", "width": 12, "depth": 12, "gap": 98},
    }),
    "WALL_RAIL": ("On a Wall", "Ledstång på vägg", {
        "height": 900, "posts": {"on": False}, "rails": [], "infill": {"kind": "NONE"},
        "handrails": [{"top": 900, "offset": 70, "end": "WALL", "extend": 0}],
    }),
}  # fmt: skip


def preset(key: str) -> dict:
    return complete(PRESETS[key][2])
