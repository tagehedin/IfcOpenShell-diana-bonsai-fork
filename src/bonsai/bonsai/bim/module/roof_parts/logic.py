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

"""The shapes of what stands on a roof, and where two slopes meet (fork). Millimetres. No Blender, no IFC.

A shape is a list of (points, faces, material): closed bodies with their faces turned outwards. A surface is a plane as
(a, b, c): z = a * x + b * y + c.

The sizes that are suggested are ordinary ones for a start, not taken from a standard or a product: all can be typed."""

from __future__ import annotations

import math

import numpy as np

Z = np.array((0.0, 0.0, 1.0))
METAL, GLASS, FRAME = "metal", "glass", "frame"
STEEPEST = math.radians(85)


class RoofError(Exception):
    pass


# ---------------------------------------------------------------- planes


def plane_at(place, normal) -> tuple[float, float, float]:
    """The plane through a place with this normal, which points upwards."""
    nx, ny, nz = (float(v) for v in normal)
    if nz < 0.01:
        raise RoofError("That face is upright: point at the roof from above")
    a, b = -nx / nz, -ny / nz
    return a, b, float(place[2]) - a * float(place[0]) - b * float(place[1])


def height(plane, x: float, y: float) -> float:
    return plane[0] * x + plane[1] * y + plane[2]


def normal_of(plane) -> np.ndarray:
    n = np.array((-plane[0], -plane[1], 1.0))
    return n / np.linalg.norm(n)


def slope_of(plane) -> float:
    """Radians"""
    return math.atan(math.hypot(plane[0], plane[1]))


def axes(plane, along=None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(along the eave, up the slope, out of the roof), right-handed. On a flat roof the first is `along`, or X."""
    n = normal_of(plane)
    up = Z - Z.dot(n) * n
    if np.linalg.norm(up) < 1e-4:
        x = np.array((1.0, 0.0, 0.0)) if along is None else np.array((along[0], along[1], 0.0), float)
        x -= x.dot(n) * n
        x /= np.linalg.norm(x)
        return x, np.cross(n, x), n
    up /= np.linalg.norm(up)
    return np.cross(up, n), up, n


# ---------------------------------------------------------------- two slopes that meet


def _cross_lines(p, d, q, e):
    """Where p + t d meets q + s e, or None when they are parallel."""
    size = d[0] * e[1] - d[1] * e[0]
    if abs(size) < 1e-6 * math.hypot(*d) * math.hypot(*e):
        return None
    t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / size
    return p[0] + t * d[0], p[1] + t * d[1]


def hip(plane, other) -> tuple[tuple[float, float], tuple[float, float]]:
    """(a point, the direction) in plan of the line where two planes have the same height."""
    a, b, c = (p - q for p, q in zip(plane, other))
    size = math.hypot(a, b)
    if size < 1e-6:
        raise RoofError("These two slopes are parallel: they never meet")
    return (-a * c / size**2, -b * c / size**2), (-b / size, a / size)


def moved_to(outline, line) -> list[tuple[float, float]]:
    """The outline with its nearest side moved to the line. The sides next to it keep their directions."""
    (px, py), (dx, dy) = line
    count = len(outline)

    def off(p) -> float:
        return abs((p[0] - px) * dy - (p[1] - py) * dx)

    def angle_off(i) -> float:
        a, b = outline[i], outline[(i + 1) % count]
        return abs((b[0] - a[0]) * dy - (b[1] - a[1]) * dx) / max(math.dist(a, b), 1e-9)

    sides = [i for i in range(count) if angle_off(i) < math.sin(math.radians(60))]
    if not sides:
        raise RoofError("No side of the slope runs along the hip")
    at = min(sides, key=lambda i: off(outline[i]) + off(outline[(i + 1) % count]))
    after = (at + 1) % count
    out = list(outline)
    for corner, neighbour in ((at, (at - 1) % count), (after, (after + 1) % count)):
        a, b = outline[neighbour], outline[corner]
        found = _cross_lines(a, (b[0] - a[0], b[1] - a[1]), (px, py), (dx, dy))
        if found is None:
            raise RoofError("The side next to the hip runs along it: draw the slope a little differently")
        out[corner] = found
    return out


# ---------------------------------------------------------------- bodies


def _volume(points, faces) -> float:
    total = 0.0
    for face in faces:
        a = points[face[0]]
        for i, j in zip(face[1:], face[2:]):
            total += float(np.dot(a, np.cross(points[i], points[j]))) / 6
    return total


def _outwards(points, faces) -> tuple[np.ndarray, list[list[int]]]:
    points = np.asarray(points, float)
    middle = points - points.mean(axis=0)
    return points, [list(f) for f in faces] if _volume(middle, faces) > 0 else [list(f)[::-1] for f in faces]


def _skin(rings, closed: bool = False) -> tuple[np.ndarray, list[list[int]]]:
    """A body through rings with the same number of points."""
    n, count = len(rings[0]), len(rings)
    faces = []
    for i in range(count if closed else count - 1):
        a, b = i * n, (i + 1) % count * n
        faces += [[a + j, a + (j + 1) % n, b + (j + 1) % n, b + j] for j in range(n)]
    if not closed:
        faces += [list(range(n))[::-1], [(count - 1) * n + j for j in range(n)]]
    return _outwards(np.concatenate(rings), faces)


def prism(outline, origin, x, y, way) -> tuple[np.ndarray, list[list[int]]]:
    """An outline in the plane of x and y from the origin, drawn out along `way` (with its length)."""
    origin, x, y, way = (np.asarray(v, float) for v in (origin, x, y, way))
    ring = np.array([origin + a * x + b * y for a, b in outline])
    return _skin([ring, ring + way])


def box(origin, x, y, z, x0, x1, y0, y1, z0, z1):
    """A box in a frame, by its sides."""
    origin, x, y, z = (np.asarray(v, float) for v in (origin, x, y, z))
    return prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], origin + z0 * z, x, y, (z1 - z0) * z)


def _clean(path) -> list[np.ndarray]:
    out = []
    for p in path:
        p = np.asarray(p, float)
        if not out or np.linalg.norm(p - out[-1]) > 0.5:
            out.append(p)
    if len(out) < 2:
        raise RoofError("The line is too short")
    return out


def sweep(profile, path) -> tuple[np.ndarray, list[list[int]]]:
    """A section along a line, mitred in plan at its corners. The section's first number is to the right of the way
    one draws, the second is straight up, also where the line slopes."""
    path = _clean(path)
    ways = []
    for a, b in zip(path, path[1:]):
        flat = np.array((b[0] - a[0], b[1] - a[1]))
        if np.linalg.norm(flat) < 0.5:
            raise RoofError("The line goes straight up")
        ways.append(flat / np.linalg.norm(flat))
    rights = [np.array((w[1], -w[0])) for w in ways]
    rings = []
    for i, p in enumerate(path):
        before, after = rights[max(i - 1, 0)], rights[min(i, len(rights) - 1)]
        share = 1 + float(before.dot(after))
        if share < 0.1:
            raise RoofError("The line turns back on itself")
        out = (before + after) / share
        rings.append(np.array([(p[0] + a * out[0], p[1] + a * out[1], p[2] + b) for a, b in profile]))
    return _skin(rings)


def tube(path, diameter: float, sides: int = 12, closed: bool = False) -> tuple[np.ndarray, list[list[int]]]:
    """A round bar or pipe (drawn solid) along a line in space, mitred at the corners."""
    path = _clean(path)
    ways = [(b - a) / np.linalg.norm(b - a) for a, b in zip(path, path[1:])]
    if closed:
        ways.append((path[0] - path[-1]) / np.linalg.norm(path[0] - path[-1]))
    first = ways[0]
    side = np.cross(first, Z if abs(first[2]) < 0.9 else np.array((1.0, 0.0, 0.0)))
    side /= np.linalg.norm(side)
    up = np.cross(side, first)
    r = diameter / 2
    turns = [2 * math.pi * k / sides for k in range(sides)]
    ring = np.array([path[0] + r * (math.cos(t) * side + math.sin(t) * up) for t in turns])

    def along_to(ring, way, place, normal):
        reach = way.dot(normal)
        if abs(reach) < 0.05:
            raise RoofError("The line turns back on itself")
        return np.array([p + way * (place - p).dot(normal) / reach for p in ring])

    if closed:
        ring = along_to(ring, ways[0], path[0], ways[-1] + ways[0])
    rings = [ring]
    for i in range(1, len(path)):
        after = ways[i] if i < len(ways) else ways[i - 1]
        ring = along_to(ring, ways[i - 1], path[i], ways[i - 1] + after)
        rings.append(ring)
    return _skin(rings, closed)


# ---------------------------------------------------------------- along a line


def on_surface(line, planes) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """[(from, to, normal)] of each part of a line in plan, on the plane under it."""
    out = []
    for (a, b), plane in zip(zip(line, line[1:]), planes):
        out.append(
            (
                np.array((a[0], a[1], height(plane, *a[:2]))),
                np.array((b[0], b[1], height(plane, *b[:2]))),
                normal_of(plane),
            )
        )
    return out


def joined(parts) -> list[np.ndarray]:
    """One line through the parts, at the higher of the two where they meet."""
    out = [parts[0][0]]
    for (_a, end, _n), (start, _b, _m) in zip(parts, parts[1:]):
        out.append(end if end[2] >= start[2] else start)
    return [*out, parts[-1][1]]


def gutter(line, side: float, s: dict) -> list:
    """line: the eave's edge with its heights. side: 1 when the air is on the right of the line, -1 on the left."""
    wide, sheet, drop = s["width"], 2.0, s["drop"]
    r = wide / 2
    if s["form"] == "SQUARE":
        deep = s["depth"]
        outer = [(0, 0), (0, -deep), (wide, -deep), (wide, 0)]
        inner = [(wide - sheet, 0), (wide - sheet, sheet - deep), (sheet, sheet - deep), (sheet, 0)]
    else:
        turns = [math.pi * k / 16 for k in range(17)]
        outer = [(r - r * math.cos(t), -r * math.sin(t)) for t in turns]
        inner = [(r + (r - sheet) * math.cos(t), -(r - sheet) * math.sin(t)) for t in turns]
    path = [np.array((x, y, z - drop), float) for x, y, z in line]
    parts = [(*sweep([(side * a, b) for a, b in outer + inner], path), METAL)]
    for end, other in ((path[0], path[1]), (path[-1], path[-2])):  # its two ends are shut
        flat = (other - end) * (1, 1, 0)
        flat /= np.linalg.norm(flat)
        ahead = side if end is path[0] else -side
        ring = [(ahead * a, b) for a, b in outer]
        # inside the sheet, so that the bodies touch and never share room
        shrunk = [(ahead * r + (a - ahead * r) * (1 - sheet / r), b * (1 - sheet / r)) for a, b in ring]
        parts.append((*sweep(shrunk, [end, end + flat * sheet]), METAL))
    return parts


def gutter_depth(s: dict) -> float:
    return s["depth"] if s["form"] == "SQUARE" else s["width"] / 2


def down_pipe(start, end, top: float, bottom: float, s: dict) -> list:
    """From the gutter at `start` to the wall at `end` (in plan)."""
    a, b = np.array((*start[:2], top)), np.array((*end[:2], bottom))
    across = math.dist(start[:2], end[:2])
    if top - bottom < 20:
        raise RoofError("The pipe's foot is above its top")
    if across < 1:
        return [(*tube([a, (a[0], a[1], bottom)], s["diameter"]), METAL)]
    neck, short = across * math.tan(math.radians(s["neck_angle"])), min(60.0, (top - bottom) / 8)
    if neck + 2 * short > top - bottom:
        raise RoofError("The pipe is too short for its bend: make the Neck Angle smaller")
    if s["neck"] == "TOP":
        path = [a, a - (0, 0, short), (b[0], b[1], top - short - neck), b]
    else:
        path = [a, (a[0], a[1], bottom + short + neck), b + (0, 0, short), b]
    return [(*tube(path, s["diameter"]), METAL)]


def _places(length: float, every: float, end: float) -> list[float]:
    """Places of posts along a length, the first and last a little in from the ends."""
    end = min(end, length / 4)
    count = max(1, math.ceil((length - 2 * end) / max(every, 50.0) - 1e-6))
    return [end + (length - 2 * end) * i / count for i in range(count + 1)]


def rails(parts, s: dict) -> list:
    """Bars above each other on posts: a snow guard, or a safety rail. They stand out from the roof, or straight up."""
    out, count, d = [], int(s["bars"]), s["bar"]
    for a, b, normal in parts:
        way = b - a
        length = np.linalg.norm(way)
        way = way / length
        stand = normal if s["stands"] == "OUT" else Z
        stand = stand - stand.dot(way) * way  # square to the bars
        stand /= np.linalg.norm(stand)
        beside = np.cross(stand, way)
        heights = [s["first"] + i * s["spacing"] for i in range(count)]
        for h in heights:
            out.append((*tube([a + h * stand, b + h * stand], d), METAL))
        for at in _places(length, s["posts"], 100.0):  # a flat bar behind the bars
            foot = a + at * way
            out.append((*box(foot, way, beside, stand, -4, 4, d / 2, d / 2 + 40, 0, heights[-1] + d / 2), METAL))
    return out


def walkway(line, s: dict, planes) -> list:
    """A level grating on feet. line: on the roof, with its heights."""
    wide, thick, above = s["walk_width"], s["walk_thickness"], s["walk_above"]
    half = wide / 2
    top = [p + (0, 0, above) for p in line]
    out = [(*sweep([(-half, 0), (half, 0), (half, thick), (-half, thick)], top), METAL)]
    for a, b, plane in zip(line, line[1:], planes):
        flat = (b - a) * (1, 1, 0)
        length = np.linalg.norm(flat)
        way = flat / length
        right = np.array((way[1], -way[0], 0.0))
        for at in _places(length, s["posts"], 200.0):
            middle = a + (b - a) * at / length
            for side in (-1, 1):
                foot = middle + right * side * (half - 30)
                low = height(plane, *foot[:2])
                high = middle[2] + above
                if high - low > 1:
                    out.append((*box((*foot[:2], 0), way, right, Z, -20, 20, -4, 4, low, high), METAL))
    return out


def beam(line, s: dict) -> list:
    """A beam under the roof, also over a ridge. line: on the roof, with its heights. Its sides are upright, and its
    height is measured square to it."""
    half, steepest = s["beam_width"] / 2, 0.0
    for a, b in zip(line, line[1:]):
        steepest = max(steepest, abs(b[2] - a[2]) / max(math.dist(a[:2], b[:2]), 1.0))
    high, top = s["beam_height"] * math.hypot(1, steepest), -s["beam_below"]
    return [(*sweep([(-half, top - high), (half, top - high), (half, top), (-half, top)], line), FRAME)]


def ladder(start, end, plane, s: dict) -> list:
    """Upright: it stands in front of the wall at `start` and is climbed from the side of `end`. On the roof: from
    `start` up to `end`."""
    wide, rung = s["ladder_width"], 30.0
    thick, deep = 30.0, 60.0
    a, b = (np.array((p[0], p[1], height(plane, p[0], p[1]))) for p in (start, end))
    flat = (b - a) * (1, 1, 0)
    if np.linalg.norm(flat) < 1:
        raise RoofError("The two points are the same")
    if s["ladder_form"] == "ROOF":
        n = normal_of(plane)
        length = np.linalg.norm(b - a)
        way = (b - a) / length
        out_of, foot, last = n, a + n * s["ladder_out"], length - 100
    else:
        out_of, way, length = flat / np.linalg.norm(flat), Z, s["ladder_height"]
        foot = a + out_of * s["ladder_out"] + Z * s["ladder_foot"]
        last = length - 1000  # its sides go on up, to hold on to
    across = np.cross(way, out_of)
    out = []
    for side in (-1, 1):
        edge = side * (wide / 2 - thick / 2)
        out.append((*box(foot, across, out_of, way, edge - thick / 2, edge + thick / 2, 0, deep, 0, length), METAL))
    at, step = 300.0, 300.0
    while at <= last + 1:
        middle = foot + way * at + out_of * deep / 2
        reach = across * (wide / 2 - thick)
        out.append((*tube([middle - reach, middle + reach], rung), METAL))
        at += step
    return out


# ---------------------------------------------------------------- at a point. X along, Y across, Z up, from the roof


def _stadium(long: float, wide: float) -> list[tuple[float, float]]:
    r, out = wide / 2, []
    straight = max(long / 2 - r, 0.0)
    for start, x in ((-90, straight), (90, -straight)):
        for k in range(13):
            t = math.radians(start + 15 * k)
            out.append((x + r * math.cos(t), r * math.sin(t)))
    return out if straight > 0.01 else out[:12] + out[13:25]


def vent(s: dict) -> list:
    """A pipe with a cap, or a hood on its neck. It goes down through the roof."""
    o, x, y = (0, 0, 0), (1, 0, 0), (0, 1, 0)
    long, wide, high, cap, below = s["vent_length"], s["vent_width"], s["vent_height"], s["cap_height"], s["vent_below"]
    if cap >= high:
        raise RoofError("The hood is higher than the whole vent")
    if s["vent_form"] == "PIPE":
        pipe, outline = _stadium(wide, wide), _stadium(wide + 30, wide + 30)
    else:
        inset = min(s["neck_inset"], min(long, wide) / 3)
        if s["vent_form"] == "OVAL":
            pipe, outline = _stadium(long - 2 * inset, wide - 2 * inset), _stadium(long, wide)
        else:
            a, b = long / 2, wide / 2
            outline = [(-a, -b), (a, -b), (a, b), (-a, b)]
            a, b = a - inset, b - inset
            pipe = [(-a, -b), (a, -b), (a, b), (-a, b)]
    return [
        (*prism(pipe, (0, 0, -below), x, y, (0, 0, below + high - cap)), METAL),
        (*prism(outline, np.add(o, (0, 0, high - cap)), x, y, (0, 0, cap)), METAL),
    ]


def anchor(s: dict) -> list:
    """An eye to hook a line to, on a post."""
    o, x, y, z, high, r = (0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), s["anchor_height"], 30.0
    ring = [(0, r * math.cos(math.radians(t)), high - r - 6 + r * math.sin(math.radians(t))) for t in range(0, 360, 20)]
    return [
        (*box(o, x, y, z, -40, 40, -60, 60, 0, 6), METAL),
        (*tube([(0, 0, 6), (0, 0, high - 2 * r - 12)], 16), METAL),
        (*tube(ring, 12, 8, closed=True), METAL),
    ]


# ---------------------------------------------------------------- in a hole. X along the eave, Y into the roof, Z up the
# slope, from the hole's lower left corner in the roof's surface, seen from outside


def _ring(w, h, side: float, end: float, y0: float, y1: float, x0=0.0, z0=0.0) -> list:
    """Four bars round a rectangle of w x h, whose corner is at x0, z0."""
    o, x, y, z = (x0, 0, z0), (1, 0, 0), (0, 1, 0), (0, 0, 1)
    return [
        box(o, x, y, z, 0, side, y0, y1, 0, h),
        box(o, x, y, z, w - side, w, y0, y1, 0, h),
        box(o, x, y, z, side, w - side, y0, y1, 0, end),
        box(o, x, y, z, side, w - side, y0, y1, h - end, h),
    ]


def roof_window(s: dict) -> list:
    w, h, side, end = s["window_width"], s["window_height"], s["frame_side"], s["frame_end"]
    above, below, sash = s["frame_above"], s["frame_below"], s["sash"]
    if 2 * (side + sash) >= w or 2 * (end + sash) >= h:
        raise RoofError("The frame is wider than the window")
    out = [(*b, FRAME) for b in _ring(w, h, side, end, -above, below)]
    sw, sh = w - 2 * side, h - 2 * end
    deep = min(100.0, above + below)
    out += [(*b, FRAME) for b in _ring(sw, sh, sash, sash, -above, deep - above, side, end)]
    glass = ((side, 0, end), (1, 0, 0), (0, 1, 0), (0, 0, 1))
    out.append((*box(*glass, sash, sw - sash, -above, 20 - above, sash, sh - sash), GLASS))
    return out


def hatch(s: dict) -> list:
    w, h, curb, high = s["hatch_width"], s["hatch_height"], s["curb"], s["curb_height"]
    lid, skirt = curb, min(150.0, high / 2)
    out = [(*b, FRAME) for b in _ring(w + 2 * curb, h + 2 * curb, curb, curb, -high, 0, -curb, -curb)]
    wide, tall, at = w + 2 * curb + 2 * lid, h + 2 * curb + 2 * lid, -curb - lid
    out += [(*b, METAL) for b in _ring(wide, tall, lid, lid, -high, skirt - high, at, at)]
    o = (at, 0, at)
    out.append((*box(o, (1, 0, 0), (0, 1, 0), (0, 0, 1), 0, wide, -high - lid, -high, 0, tall), METAL))
    return out


def hole(w: float, h: float, slope: float, thick: float, deep: float, inset: float, level: bool) -> list:
    """[(x0, x1, [(y, z)])]: the prisms of a hole through a roof `thick` measured square to it, each drawn out along X.

    Square to the roof, or from `deep` down `inset` smaller and with a level top and an upright foot, which lets in
    more light and is what one wants inside a steep roof."""
    over, past = 50.0, 50.0
    if not level or slope < math.radians(20) or deep >= thick:
        return [(0.0, w, [(-over, 0.0), (thick + past, 0.0), (thick + past, h), (-over, h)])]
    rest = thick + past - deep
    low = inset - rest * math.tan(slope)  # straight down goes towards the eave
    high = h - inset + rest / math.tan(slope)  # level goes towards the ridge
    return [
        (0.0, w, [(-over, 0.0), (deep, 0.0), (deep, h), (-over, h)]),
        (inset, w - inset, [(deep, inset), (thick + past, low), (thick + past, high), (deep, h - inset)]),
    ]


SHAPES_AT_POINT = {"VENT": vent, "ANCHOR": anchor, "WINDOW": roof_window, "HATCH": hatch}
