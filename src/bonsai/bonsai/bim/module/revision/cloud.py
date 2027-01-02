# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2027 diana-bonsai-fork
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

# This file was generated with the assistance of an AI coding tool.
"""What a revision cloud looks like: small and large arcs in turn, a line to a small triangle, and the words after it in
the direction of the line.

Only geometry, in millimetres on the paper with y down, so that a drawing, a sheet, the screen, the PDF and the DXF all
get the same cloud in every scale. Nothing here knows of IFC or Blender."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from typing import NamedTuple

Point = tuple[float, float]

PERIOD = 20.0  # mm: a small and a large arc take at most this much of the outline
# In parts of the period: where the small and the large circle have their middle on the outline, and their radii.
SMALL, LARGE = (0.2, 0.2), (0.65, 0.35)
PEN = 0.13
TRIANGLE, HALF_BASE = 6.1, 2.7  # mm: from its tip to its base, and half its base
TIP = 1.9  # mm of the tip that is filled
GAP = 2.2  # mm between the base and the words
CAPITAL = 0.605  # height of a capital to the size of the letters, in the drawing font
STEEP = 45.0  # degrees: a line that leans more makes its words hard to read
SVG = "{http://www.w3.org/2000/svg}"


class Words(NamedTuple):
    text: str
    at: Point  # on the line the capitals stand on, where the words begin (or end, see anchor)
    turn: float  # degrees, clockwise as in SVG
    anchor: str  # "start" or "end"
    height: float  # of a capital


class Figure(NamedTuple):
    lines: list[tuple[list[Point], bool]]  # (points, closed?)
    filled: list[list[Point]]
    words: Words | None


def clean(text: str) -> str:
    """On one line, and without signs that can't be printed: pasted ones would make the SVG unreadable."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def clockwise(points: list[Point]) -> list[Point]:
    """As seen on the paper, whichever way they were clicked. Two points on the same place count once."""
    out: list[Point] = []
    for p in points:
        if not out or math.dist(p, out[-1]) > 1e-3:
            out.append((float(p[0]), float(p[1])))
    while len(out) > 1 and math.dist(out[0], out[-1]) <= 1e-3:
        out.pop()
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(out, out[1:] + out[:1]))
    return out if area >= 0 else out[::-1]


def _arc(middle: float, radius: float, start: float, end: float) -> list[Point]:
    """Along and out from an edge, from one angle to another, without its last point."""
    steps = max(4, math.ceil((start - end) / math.radians(6)))
    turns = [start + (end - start) * i / steps for i in range(steps)]
    return [(middle + radius * math.cos(a), radius * math.sin(a)) for a in turns]


def _pattern() -> list[Point]:
    (a, r), (b, s) = SMALL, LARGE
    x = (b * b - s * s - (a * a - r * r)) / (2 * (b - a))  # where the two circles cross
    y = math.sqrt(r * r - (x - a) ** 2)
    return _arc(a, r, math.pi, math.atan2(y, x - a)) + _arc(b, s, math.atan2(y, x - b), 0.0)


_PATTERN = _pattern()


def outline(points: list[Point]) -> list[Point]:
    """The cloud round these corners, as the points of one closed line."""
    ring, out = clockwise(points), []
    for a, b in zip(ring, ring[1:] + ring[:1]):
        long = math.dist(a, b)
        x, y = (b[0] - a[0]) / long, (b[1] - a[1]) / long
        count = max(1, math.ceil(long / PERIOD - 1e-9))
        period = long / count
        for i in range(count):
            for along, across in _PATTERN:
                d, e = (i + along) * period, across * period
                out.append((a[0] + x * d + y * e, a[1] + y * d - x * e))
    return out


def _crossings(a: Point, b: Point, ring: list[Point]) -> list[float]:
    """How far from a to b (0 to 1) the closed line is met."""
    dx, dy, found = b[0] - a[0], b[1] - a[1], []
    for p, q in zip(ring, ring[1:] + ring[:1]):
        ex, ey = q[0] - p[0], q[1] - p[1]
        cross = dx * ey - dy * ex
        if abs(cross) < 1e-12:
            continue
        t = ((p[0] - a[0]) * ey - (p[1] - a[1]) * ex) / cross
        u = ((p[0] - a[0]) * dy - (p[1] - a[1]) * dx) / cross
        if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
            found.append(t)
    return found


def inside(point: Point, ring: list[Point]) -> bool:
    x, y, odd = point[0], point[1], False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            odd = not odd
    return odd


def _from(point: Point, points: list[Point]) -> float:
    """How far a point is from the outline."""
    best, ring = math.inf, clockwise(points)
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        x, y = bx - ax, by - ay
        t = min(max(((point[0] - ax) * x + (point[1] - ay) * y) / (x * x + y * y), 0.0), 1.0)
        best = min(best, math.hypot(ax + x * t - point[0], ay + y * t - point[1]))
    return best


def start_of_line(points: list[Point], tip: Point) -> Point:
    """Where on the outline the line to the triangle begins: near it, but not so that the words stand on end."""
    ring = clockwise(points)
    best, found = math.inf, ring[0]
    for a, b in zip(ring, ring[1:] + ring[:1]):
        steps = max(1, math.ceil(math.dist(a, b)))
        for i in range(steps):
            p = (a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
            lean = math.degrees(math.atan2(abs(tip[1] - p[1]), abs(tip[0] - p[0])))
            far = math.dist(p, tip) * (1 + max(0.0, lean - STEEP) / 10)
            if far < best - 1e-9:
                best, found = far, p
    return found


def figure(
    points: list[Point], start: Point | None = None, tip: Point | None = None, text: str = "", height: float = 3.0
) -> Figure:
    """Everything that is drawn. Without a tip it is only the cloud."""
    if len(clockwise(points)) < 2:
        return Figure([], [], None)
    ring = outline(points)
    lines: list[tuple[list[Point], bool]] = [(ring, True)]
    if tip is None:
        return Figure(lines, [], None)
    if start is None or _from(start, points) > 1.0:  # the outline has been moved away from it
        start = start_of_line(points, tip)
    hits = _crossings(tip, start, ring)
    if hits and not inside(tip, ring):  # the line ends where it meets the cloud
        t = min(hits)
        start = (tip[0] + (start[0] - tip[0]) * t, tip[1] + (start[1] - tip[1]) * t)
    long = math.dist(start, tip)
    x, y = ((tip[0] - start[0]) / long, (tip[1] - start[1]) / long) if long > 1e-6 else (1.0, 0.0)
    if long > 1e-3:
        lines.append(([start, tip], False))

    def at(along: float, across: float = 0.0) -> Point:
        return tip[0] + x * along - y * across, tip[1] + y * along + x * across

    lines.append(([at(0), at(TRIANGLE, HALF_BASE), at(TRIANGLE, -HALF_BASE)], True))
    half = HALF_BASE * TIP / TRIANGLE
    filled = [[at(0), at(TIP, half), at(TIP, -half)]]
    text = clean(text)
    if not text:
        return Figure(lines, filled, None)
    turn = math.degrees(math.atan2(y, x))
    backwards = not -90 - 1e-6 <= turn < 90 - 1e-6  # the words would stand on their heads
    if backwards:
        turn += 180 if turn < 0 else -180
    # The line goes through the middle of the capitals.
    down = height / 2 * (-1 if backwards else 1)
    return Figure(lines, filled, Words(text, at(TRIANGLE + GAP, down), turn, "end" if backwards else "start", height))


def _path(points: list[Point], closed: bool) -> str:
    return "M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in points) + (" Z" if closed else "")


def svg(what: Figure, font: str = "", classes: str = "") -> list[ET.Element]:
    """As SVG elements, one after the other. Their look is written on each: a project keeps its own style sheet, and a
    sheet has none. font: needed on a sheet; in a drawing the style sheet says it."""
    common = {"class": classes} if classes else {}
    line = f"fill: none; stroke: #000000; stroke-width: {PEN}; stroke-linejoin: round; stroke-dasharray: none; "
    line += "marker-start: none; marker-end: none"
    out = [ET.Element(f"{SVG}path", {**common, "d": _path(p, closed), "style": line}) for p, closed in what.lines]
    for points in what.filled:
        look = line.replace("fill: none", "fill: #000000")
        out.append(
            ET.Element(f"{SVG}path", {**common, "d": _path(points, True), "data-fill": "#000000", "style": look})
        )
    if words := what.words:
        look = f"fill: #000000; stroke: none; font-size: {words.height / CAPITAL:.3f}px; text-anchor: {words.anchor}"
        if font:
            look += f"; font-family: {font}"
        element = ET.Element(
            f"{SVG}text",
            {
                **common,
                "transform": f"translate({words.at[0]:.3f} {words.at[1]:.3f}) rotate({words.turn:.3f})",
                "text-anchor": words.anchor,
                "data-height-mm": f"{words.height:g}",
                "style": look,
            },
        )
        element.text = words.text
        out.append(element)
    return out


def box(what: Figure, long_words: float = 0.0) -> tuple[float, float, float, float]:
    """Left, top, right, bottom of everything, with long_words as the length of the text."""
    points = [p for line, _closed in what.lines for p in line]
    if words := what.words:
        a = math.radians(words.turn)
        long = long_words if words.anchor == "start" else -long_words
        for along, up in ((0, 0), (long, 0), (0, -words.height), (long, -words.height)):
            points.append(
                (
                    words.at[0] + along * math.cos(a) - up * math.sin(a),
                    words.at[1] + along * math.sin(a) + up * math.cos(a),
                )
            )
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys)) if points else (0.0, 0.0, 0.0, 0.0)


# --- round something that is there ------------------------------------------------------------------------------


def around(groups: list[list[Point]], room: float = 5.0) -> list[Point]:
    """A simple outline round things, each given by the corners of what it covers: one box when they fill most of it,
    otherwise round each of them as far as they hang together. room: mm between them and the outline."""
    import shapely

    shapes = [shapely.MultiPoint(g).convex_hull.buffer(0.01, join_style="mitre") for g in groups if g]
    if not shapes:
        return []
    everything = shapely.union_all(shapes)
    x0, y0, x1, y1 = everything.bounds
    whole = [(x0 - room, y0 - room), (x1 + room, y0 - room), (x1 + room, y1 + room), (x0 - room, y1 + room)]
    near = shapely.union_all([s.buffer(room, join_style="mitre", mitre_limit=2.0) for s in shapes])
    if near.geom_type != "Polygon" or near.area > 0.6 * (x1 - x0 + 2 * room) * (y1 - y0 + 2 * room):
        return whole
    simple = shapely.Polygon(near.exterior).simplify(room * 0.6)
    return [(float(x), float(y)) for x, y in simple.exterior.coords[:-1]]
