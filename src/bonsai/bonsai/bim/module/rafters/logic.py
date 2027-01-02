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
"""Where the timbers of a roof slope lie, and how they are cut (fork). Millimetres. No Blender, no IFC.

A slope is a plane and its outline in plan, with upright sides. Its timbers are laid out in the slope's own plane: `s`
across them, `t` along them, `d` down into the roof, square to it. Every end is cut by the upright plane over the side it
meets, so that two slopes meet in a mitre without being told about each other."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np
import shapely

from bonsai.bim.module.roof_parts.logic import RoofError, axes, height, slope_of

SHORTEST = 150.0  # a piece of timber shorter than this is not made
NEAR = 3.0  # two sides this close are the same line
LEVEL_CUT_FROM = math.radians(15)  # on a flatter roof a level cut would be metres long
LEAST_LAYER = 90.0  # a thinner layer is battens or insulation between them, not rafters
MOST = 3000  # timbers in one slope: more is a spacing typed wrong

WOOD = re.compile(r"regel|\bregl|\bstud|bjälk|\bjoist|\brafter|\btimber|spar|takstol|\bträ|\bwood|virke", re.I)
OTHER = re.compile(r"stål|steel|plåt|metal|gips|plaster|betong|concrete|luft|\bair\b|papp|glas\b", re.I)


@dataclass(frozen=True)
class Settings:
    width: float = 45.0
    height: float = 220.0
    spacing: float = 900.0
    rows: int = 1
    place: str = "EVEN"  # EVEN, EAVES, MIDDLE or POINT
    edge: float = 0.0  # from a side of the slope to the first and the last timber
    inside: bool = True  # in the roof's layer of rafters; otherwise under the roof
    across: bool = False  # along the eaves instead of down the fall
    level: bool = False  # the ends at the eaves are cut level, otherwise upright
    trimmers: bool = True
    doubled: bool = True
    hips: bool = False

    def checked(self) -> Settings:
        if not (15 <= self.width <= 1000 and 30 <= self.height <= 3000):
            raise RoofError("The size has to be width x height in millimetres, as 45 x 220")
        if self.spacing < self.width + 5:
            raise RoofError("The timbers would lie side by side: type a wider spacing")
        return self


def size_of(text: str) -> tuple[float, float]:
    """(width, height) of "45 x 220"."""
    found = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*[x×*]\s*(\d+(?:[.,]\d+)?)\s*(?:mm)?\s*", text, re.I)
    if not found:
        raise RoofError("Type the size as width x height, as 45 x 220")
    width, high = (float(v.replace(",", ".")) for v in found.groups())
    return width, high


def size_words(width: float, high: float) -> str:
    return f"{width:g}x{high:g}"


def rafter_layer(layers: list[tuple[float, str]]) -> tuple[float, float] | None:
    """(from the top, thickness) of the layer that is rafters: the thickest with a name of timber, otherwise the
    thickest that can be it. None when there is none."""
    at, found = 0.0, []
    for thick, name in layers:
        if thick >= LEAST_LAYER and not (OTHER.search(name) and not WOOD.search(name)):
            found.append((bool(WOOD.search(name)), thick, at))
        at += thick
    if not found:
        return None
    _wood, thick, at = max(found, key=lambda f: (f[0], f[1]))
    return at, thick


def proposal(layer: tuple[float, float] | None) -> dict:
    """Size and rows that fill the layer. Heights are ordinary ones of planed timber in Sweden; not from a standard."""
    if layer is None:
        return {"inside": False}
    thick = layer[1]
    usual = (95, 120, 145, 170, 195, 220)
    for rows in (1, 2):
        fits = [h for h in usual if h * rows <= thick + 1]
        if fits and (rows == 2 or thick - max(fits) < 40 or thick < 2 * usual[0]):
            return {"height": float(max(fits)), "rows": rows, "inside": True}
    return {"height": 220.0, "rows": 1, "inside": True}


# ---------------------------------------------------------------- what is known of a slope


@dataclass
class Part:
    """A piece of the slope, with its own thickness: an overhang is often thinner than the roof behind it."""

    outline: shapely.Polygon  # in plan
    thick: float  # square to the roof


@dataclass
class Slope:
    plane: tuple[float, float, float]
    parts: list[Part]
    top: float  # from the roof's upper side to the timbers
    holes: list[np.ndarray] = field(default_factory=list)  # each: (n, 2, 3) edges of a closed body in space
    others: list[tuple[shapely.Polygon, tuple]] = field(default_factory=list)  # other slopes: outline, plane
    area: shapely.Polygon | None = None  # only this part of it gets timbers
    point: tuple[float, float] | None = None  # one timber has its middle here
    along: tuple[float, float] | None = None  # which way is "along the eaves" on a flat roof


@dataclass
class Side:
    a: np.ndarray  # in plan, the roof on its left
    b: np.ndarray
    kind: str  # EAVE, RIDGE, HIP, VALLEY, BEND, SAME or EDGE
    other: tuple | None = None  # the plane of the slope it meets
    notch: bool = False  # the inner side of a notch, such as the one a dormer stands in

    @property
    def way(self) -> np.ndarray:
        return (self.b - self.a) / np.linalg.norm(self.b - self.a)

    @property
    def inwards(self) -> np.ndarray:
        x, y = self.way
        return np.array((-y, x))


@dataclass
class Timber:
    kind: str  # RAFTER, PURLIN, TRIMMER, HIP or VALLEY
    row: int
    s: float
    t: float  # its middle
    origin: np.ndarray  # where its own frame is: the middle of the section, at its first end
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray  # along it
    points: np.ndarray  # of the body, in its own frame
    faces: list
    length: float
    volume: float
    form: str  # STRAIGHT: both ends square. SIDE: a shape seen from the side. BODY: any other
    side: list | None = None  # that shape, as (along, depth)


def _sides_of(region, slope: Slope) -> list[Side]:
    out = []
    polygons = [g for g in getattr(region, "geoms", [region]) if g.geom_type == "Polygon" and g.area > 1]
    fall = np.array(slope.plane[:2])
    for polygon in polygons:
        polygon = shapely.geometry.polygon.orient(polygon)
        for ring in (polygon.exterior, *polygon.interiors):
            points = [np.array(p[:2]) for p in ring.coords[:-1]]
            points = [p for i, p in enumerate(points) if np.linalg.norm(p - points[i - 1]) > 0.5]
            count = len(points)

            def reflex(i):
                before, at, after = points[i - 1], points[i % count], points[(i + 1) % count]
                u, v = at - before, after - at
                return u[0] * v[1] - u[1] * v[0] < -1e-6 * np.linalg.norm(u) * np.linalg.norm(v)

            for i in range(count):
                side = Side(points[i], points[(i + 1) % count], "EDGE")
                _name(side, slope, fall)
                side.notch = side.other is None and reflex(i) and reflex((i + 1) % count)
                out.append(side)
    return out


def _name(side: Side, slope: Slope, fall: np.ndarray) -> None:
    """What kind of side it is, from the slopes beside it."""
    line, long = shapely.LineString([side.a, side.b]), float(np.linalg.norm(side.b - side.a))
    outwards, rise = -side.inwards, abs(float(fall @ side.way))
    for outline, plane in slope.others:
        if outline.distance(line) > NEAR:
            continue
        shared = outline.boundary.buffer(NEAR, cap_style="flat").intersection(line)
        if shared.length < min(50.0, long / 2):
            continue
        ends = np.array(shapely.get_coordinates(shared))
        if max(abs(height(plane, *p) - height(slope.plane, *p)) for p in ends) > 2 * NEAR:
            continue
        bend = float((np.array(plane[:2]) - fall) @ outwards)
        side.other = plane
        if abs(bend) < 2e-3:
            side.kind = "SAME"
        elif rise < 1e-3:
            side.kind = "RIDGE" if bend < 0 else "BEND"
        else:
            side.kind = "HIP" if bend < 0 else "VALLEY"
        return
    if rise < 1e-3 and float(fall @ outwards) < -1e-3:
        side.kind = "EAVE"


# ---------------------------------------------------------------- bodies


def _cut(faces: list, point, normal) -> list:
    """A convex body, as faces of points, without what is on the side its normal points away from."""
    out, rim = [], []
    for face in faces:
        off = [(p - point) @ normal for p in face]
        kept = []
        for i, p in enumerate(face):
            q, a, b = face[(i + 1) % len(face)], off[i], off[(i + 1) % len(face)]
            if a >= -1e-6:
                kept.append(p)
            if (a > 1e-6 and b < -1e-6) or (a < -1e-6 and b > 1e-6):
                kept.append(p + (q - p) * (a / (a - b)))
        if len(kept) > 2:
            out.append(kept)
            rim += [p for p in kept if abs((p - point) @ normal) < 1e-5]
    if len(out) == len(faces) and all(len(a) == len(b) for a, b in zip(out, faces)) and not rim:
        return faces
    unique = []
    for p in rim:
        if all(np.abs(p - q).max() > 1e-4 for q in unique):
            unique.append(p)
    if len(unique) > 2 and not any(all(abs((p - point) @ normal) < 1e-5 for p in f) for f in out):
        middle = np.mean(unique, axis=0)
        u = unique[0] - middle
        u /= np.linalg.norm(u)
        v = np.cross(-np.asarray(normal), u)
        out.append(sorted(unique, key=lambda p: math.atan2((p - middle) @ v, (p - middle) @ u)))
    return out


def _box(at, half: float, high: float, start: float, end: float) -> list:
    """Faces of a timber before its ends are cut. at(s, d, t) gives a place; s from -half to half, d from 0 to high."""
    c = [at(s, d, t) for t in (start, end) for s, d in ((-half, 0), (half, 0), (half, high), (-half, high))]
    faces = [(0, 1, 2, 3), (7, 6, 5, 4), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
    middle = np.mean(c, axis=0)
    out = []
    for f in faces:
        p = [c[i] for i in f]
        normal = np.cross(p[1] - p[0], p[2] - p[0])
        out.append(p if normal @ (np.mean(p, axis=0) - middle) > 0 else p[::-1])
    return out


def _timber(
    kind: str, row: int, s: float, t: float, faces: list, n, z, middle, half: float, high: float
) -> Timber | None:
    """From a body in space to one in its own frame. middle: a place on its middle line."""
    if len(faces) < 4:
        return None
    x = np.cross(n, z)
    turn = np.array((x, n, z))
    own = [[turn @ (p - middle) for p in f] for f in faces]
    every = np.array([p for f in own for p in f])
    start, length = every[:, 2].min(), float(np.ptp(every[:, 2]))
    if length < SHORTEST:
        return None
    points, index, out = [], {}, []
    for face in own:
        ids = []
        for p in face:
            p = p - (0, 0, start)
            key = tuple(np.round(p, 2) + 0.0)
            if key not in index:
                index[key] = len(points)
                points.append(key)
            if not ids or ids[-1] != index[key]:
                ids.append(index[key])
        if len(ids) > 1 and ids[0] == ids[-1]:
            ids.pop()
        if len(ids) > 2:
            out.append(ids)
    points = np.array(points)
    volume = 0.0
    for f in out:
        for i, j in zip(f[1:], f[2:]):
            volume += float(points[f[0]] @ np.cross(points[i], points[j])) / 6
    form, side = "BODY", None
    if all(abs(abs(p[0]) - half) < 0.02 for p in points):
        left = next((f for f in out if all(abs(points[i][0] - half) < 0.02 for i in f)), None)
        right = {tuple(points[i][1:]) for f in out if all(abs(points[i][0] + half) < 0.02 for i in f) for i in f}
        if left and {tuple(points[i][1:]) for i in left} == right:
            side = [(float(points[i][2]), float(points[i][1])) for i in left]
            square = len(side) == 4 and all(min(a, abs(a - length)) < 0.02 for a, _b in side)
            form = "STRAIGHT" if square else "SIDE"
    return Timber(kind, row, s, t, middle + z * start, x, n, z, points, out, length, abs(volume), form, side)


# ---------------------------------------------------------------- the layout


def _between(edges, low: float, high: float) -> np.ndarray:
    """The ends of what there is of some lines (n, 2, 3) between two depths."""
    found = []
    for a, b in edges:
        if a[2] > b[2]:
            a, b = b, a
        if b[2] < low or a[2] > high:
            continue
        deep = b[2] - a[2]
        found += [a + (b - a) * (d - a[2]) / deep for d in (low, high) if deep > 1e-6 and a[2] < d < b[2]]
        found += [p for p in (a, b) if low - 1e-6 <= p[2] <= high + 1e-6]
    return np.array(found).reshape(-1, 3)


class _Row:
    """One row of timbers: what of the slope it has room in, and its holes."""

    def __init__(self, slope: Slope, s: Settings, row: int):
        self.slope, self.set, self.row = slope, s, row
        self.x, self.up, self.n = axes(slope.plane, slope.along)
        self.sd, self.td = (self.up, self.x) if s.across else (self.x, self.up)
        self.d0 = slope.top + row * s.height
        self.d1 = self.d0 + s.height
        self.all = slope.top, slope.top + s.rows * s.height  # the rows lie right on top of each other
        first = np.array(slope.parts[0].outline.exterior.coords[0][:2])
        self.o = np.array((*first, height(slope.plane, *first)))
        steep = slope_of(slope.plane)
        # an overhang that is thinner than where this row begins has none of it
        room = [p.outline for p in slope.parts if p.thick > self.d0 + 1 or not s.inside]
        region = shapely.union_all([p.buffer(0.5, join_style="mitre") for p in room]).buffer(-0.5, join_style="mitre")
        region = region.simplify(0.2)
        if slope.area is not None:
            region = region.intersection(slope.area)
        self.region, self.steep = region, steep
        self.sides = _sides_of(region, slope) if not region.is_empty else []
        self.near = region.buffer(0.5, join_style="mitre")
        self.holes = [h for h in map(self._hole, slope.holes) if h] + self._notches()

    def at(self, s: float, d: float, t: float) -> np.ndarray:
        return self.o + s * self.sd + t * self.td - d * self.n

    def own(self, points) -> np.ndarray:
        rel = np.asarray(points, float) - self.o
        return np.stack((rel @ self.sd, rel @ self.td, -(rel @ self.n)), axis=-1)

    def _hole(self, edges):
        """(s0, s1, t0, t1) of a hole: as wide as in any row, and as long as it is at the depth of this one."""
        own = self.own(edges)
        here, wide = _between(own, self.d0, self.d1), _between(own, *self.all)
        if not len(here):
            return None
        s0, s1, t0, t1 = wide[:, 0].min(), wide[:, 0].max(), here[:, 1].min(), here[:, 1].max()
        return (s0, s1, t0, t1) if s1 - s0 > 20 and t1 - t0 > 20 and self._reaches(s0, s1, t0, t1) else None

    def _reaches(self, s0, s1, t0, t1) -> bool:
        ring = shapely.Polygon([self.at(s, self.d0, t)[:2] for s, t in ((s0, t0), (s1, t0), (s1, t1), (s0, t1))])
        return ring.intersection(self.region).area > 100

    def _notches(self) -> list:
        """The notch of a dormer at the eaves, or of something that stands up at the ridge: a hole that is open."""
        out = []
        for side in self.sides:
            if not side.notch:
                continue
            ends = self.own([self._under(p, d) for p in (side.a, side.b) for d in (self.d0, self.d1)])
            (s0, t0), (s1, t1) = ends[:, :2].min(0), ends[:, :2].max(0)
            if s1 - s0 < 20 or t1 - t0 > self.set.height * math.tan(self.steep) + 5:  # it runs along the timbers
                continue
            if self.td[:2] @ side.inwards > 0:  # the roof goes on above it
                out.append((s0, s1, -math.inf, t1))
            else:
                out.append((s0, s1, t0, math.inf))
        return out

    def _under(self, p, d: float) -> np.ndarray:
        """Straight down from the roof's upper side to this depth."""
        return np.array((*p, height(self.slope.plane, *p) - d / math.cos(self.steep)))

    def span(self) -> tuple[float, float]:
        """Where the slope begins and ends across the timbers, at every depth of the row."""
        points = shapely.get_coordinates(self.region)
        low, high = [], []
        for d in self.all:
            s = self.own([self._under(p, d) for p in points])[:, 0]
            low.append(s.min())
            high.append(s.max())
        return max(low), min(high)

    def lines(self) -> list[float]:
        """The middle of every timber, across them."""
        if not self.sides:
            return []
        s, b = self.set, self.set.width
        low, high = self.span()
        first, last = low + s.edge + b / 2, high - s.edge - b / 2
        if last < first - 0.5:
            return []
        if (last - first) / s.spacing > MOST:
            raise RoofError("That is far too many timbers: type a wider spacing")
        fixed: list[float] = []

        def free(at, apart=b - NEAR) -> bool:
            return first - s.edge - 1 <= at <= last + s.edge + 1 and all(abs(at - f) >= apart for f in fixed)

        beside = [(h[0] - b / 2, h[1] + b / 2) for h in self.holes]
        if s.trimmers or s.place == "EVEN":
            for pair in beside:
                for at in pair:
                    close = [i for i, f in enumerate(fixed) if abs(f - at) < NEAR]
                    if close:
                        fixed[close[0]] = (fixed[close[0]] + at) / 2
                    elif free(at):
                        fixed.append(at)
        stops, doubles = sorted(fixed), []
        if s.trimmers and s.doubled:
            for left, right in beside:
                for at in (left - b, right + b):
                    hits = any(h[0] - b / 2 + NEAR < at < h[1] + b / 2 - NEAR for h in self.holes)
                    if not hits and free(at):
                        fixed.append(at)
                        doubles.append(at)
        if s.place != "POINT":
            for at in (first, last):
                if free(at, b):
                    fixed.append(at)
                    stops.append(at)
        stops.sort()
        grid: list[float] = []
        if s.place == "EVEN":
            for a, c in zip(stops, stops[1:]):
                count = math.ceil((c - a) / s.spacing - 1e-3)
                grid += [a + (c - a) * i / count for i in range(1, count)]
        else:
            start = first
            if s.place == "MIDDLE":
                start = (low + high) / 2
            elif s.place == "POINT":
                if self.slope.point is None:
                    raise RoofError("Click where the first one lies")
                start = float(self.own(self._under(self.slope.point, self.d0))[0])
                if s.across:  # the point is in the upper side of the roof, as one sees it
                    start = float(self.own(self._under(self.slope.point, 0.0))[0])
            k0, k1 = math.ceil((first - s.edge - start) / s.spacing - 1e-6), math.floor((last + s.edge - start) / s.spacing + 1e-6)  # fmt: skip
            grid += [start + s.spacing * k for k in range(k0, k1 + 1)]
        return sorted(fixed + [g for g in grid if all(abs(g - f) >= b - NEAR for f in fixed)])

    def _runs(self, s: float, d: float) -> list[tuple[float, float]]:
        """From where to where a line along the timbers is in the slope."""
        start, way = self.at(s, d, 0.0)[:2], self.td[:2]
        x0, y0, x1, y1 = self.region.bounds
        far = (math.hypot(x1 - x0, y1 - y0) + math.dist(start, (x0, y0)) + 1000) / np.linalg.norm(way)
        found = self.near.intersection(shapely.LineString([start - way * far, start + way * far]))
        out = []
        for g in getattr(found, "geoms", [found]):
            if g.geom_type == "LineString" and not g.is_empty:
                t = (np.array(g.coords) - start) @ way / (way @ way)
                out.append((float(t.min()), float(t.max())))
        return sorted(out)

    def timbers(self) -> list[Timber]:
        out = [t for s in self.lines() for t in self._on_line(s)]
        return out + (self._trimmers([t.s for t in out]) if self.set.trimmers else [])

    def _on_line(self, s: float) -> list[Timber]:
        half = self.set.width / 2 - 0.05
        corners = [(s + e, d) for e in (-half, half) for d in (self.d0, self.d1)]
        runs = [self._runs(*c) for c in corners]
        core = [(-math.inf, math.inf)]
        for run in runs:
            core = [(max(a, c), min(b, d)) for a, b in core for c, d in run if min(b, d) - max(a, c) > 1]
        kind, out = "PURLIN" if self.set.across else "RAFTER", []
        header = self.set.width if self.set.trimmers else 0.0
        for start, end in core:
            pieces = [(start, end, False, False)]  # and whether each end is at a hole
            for s0, s1, t0, t1 in self.holes:
                if s + half <= s0 + NEAR or s - half >= s1 - NEAR:
                    continue
                rest = []
                for a, b, ha, hb in pieces:
                    if t1 <= a or t0 >= b:
                        rest.append((a, b, ha, hb))
                        continue
                    if t0 - header > a:
                        rest.append((a, t0 - header, ha, True))
                    if t1 + header < b:
                        rest.append((t1 + header, b, True, hb))
                pieces = rest
            for a, b, ha, hb in pieces:
                if b - a < SHORTEST:
                    continue
                cuts = []
                reach = [next(r for r in run if r[0] < b - 1 and r[1] > a + 1) for run in runs]
                if not ha:
                    cuts += self._end(corners, [r[0] for r in reach], a, False)
                if not hb:
                    cuts += self._end(corners, [r[1] for r in reach], b, True)
                low = a if ha else min(r[0] for r in reach) - 1
                high = b if hb else max(r[1] for r in reach) + 1
                faces = _box(lambda e, d, t: self.at(s + e, self.d0 + d, t), self.set.width / 2, self.set.height, low, high)  # fmt: skip
                for point, normal in cuts:
                    faces = _cut(faces, point, normal)
                made = _timber(kind, self.row, s, (a + b) / 2, faces, self.n, self.td, self.at(s, (self.d0 + self.d1) / 2, 0.0), self.set.width / 2, self.set.height)  # fmt: skip
                if made:
                    out.append(made)
        return out

    def _end(self, corners, ends, core: float, high: bool) -> list:
        """The planes (point, normal inwards) that cut one end."""
        found: list[Side] = []
        way = self.td[:2] / np.linalg.norm(self.td[:2])
        for (s, d), t in zip(corners, ends):
            at = shapely.Point(self.at(s, d, t)[:2])
            for side in self.sides:
                if abs(float(side.inwards @ way)) < 0.05 or (side.inwards @ way < 0) != high:
                    continue
                if shapely.LineString([side.a, side.b]).distance(at) < 1.5 / min(1.0, abs(float(side.inwards @ way))):
                    if side not in found:
                        found.append(side)
        if not found:
            return [(self.at(0, 0, core), -self.td if high else self.td)]
        out = []
        for side in found:
            inwards = np.array((*side.inwards, 0.0))
            place = np.array((*side.a, 0.0))
            if self.set.hips and side.kind in ("HIP", "VALLEY"):
                place = place + inwards * self.set.width / 2
            if side.kind == "EAVE" and self.set.level and not self.set.across and self.steep >= LEVEL_CUT_FROM:
                place, inwards = self._under(side.a, self.d0), np.array((0.0, 0.0, 1.0))
            out.append((place, inwards))
        return out

    def _trimmers(self, lines: list[float]) -> list[Timber]:
        """Across the ends of those that stop at a hole, between the two beside it."""
        out, b, h = [], self.set.width, self.set.height
        lines = sorted(set(lines))
        for hole in self.holes:
            s0, s1, t0, t1 = hole
            left = max((c + b / 2 for c in lines if c + b / 2 <= s0 + NEAR), default=s0)
            right = min((c - b / 2 for c in lines if c - b / 2 >= s1 - NEAR), default=s1)
            if right - left < SHORTEST:
                continue
            for start in (t0 - b, t1):
                if not math.isfinite(start):
                    continue
                clash = any(o is not hole and o[0] < right - NEAR and o[1] > left + NEAR and o[2] < start + b - NEAR and o[3] > start + NEAR for o in self.holes)  # fmt: skip
                corners = [self.at(s, d, t)[:2] for s in (left, right) for t in (start, start + b) for d in (self.d0, self.d1)]  # fmt: skip
                if clash or not self.near.buffer(NEAR).covers(shapely.MultiPoint(corners)):
                    continue
                middle = start + b / 2
                faces = _box(lambda e, d, t: self.at(t, self.d0 + d, middle + e), b / 2, h, left, right)
                made = _timber("TRIMMER", self.row, (left + right) / 2, middle, faces, self.n, self.sd, self.at(0.0, (self.d0 + self.d1) / 2, middle), b / 2, h)  # fmt: skip
                if made:
                    out.append(made)
        return out

    # -------------------------------------------------------- hips

    def hips(self) -> list[Timber]:
        """A rafter along every hip and valley, which the others end against."""
        out, b = [], self.set.width
        for i, side in enumerate(self.sides):
            if side.kind not in ("HIP", "VALLEY"):
                continue
            a, c = np.array((*side.a, height(self.slope.plane, *side.a))), np.array((*side.b, height(self.slope.plane, *side.b)))  # fmt: skip
            if a[2] > c[2]:
                a, c = c, a
            z = (c - a) / np.linalg.norm(c - a)
            across = np.array((*side.inwards, 0.0))
            n = np.cross(z, across)
            n = n if n[2] > 0 else -n
            steep = 1 / math.cos(self.steep)
            # its upper corners in the upper side of the other timbers
            drop = min(float(np.array(p[:2]) @ side.inwards) * sign for p, sign in ((self.slope.plane, 1), (side.other, -1))) * b / 2  # fmt: skip
            drop = min(drop, 0.0)
            top = a + (0, 0, drop - self.slope.top * steep) - n * self.row * self.set.height
            cuts = []
            for side2, plane in self._ends_of(side, (a, c)):
                cuts.append((np.array((*side2.a, 0.0)), np.array((*side2.inwards, 0.0))))
            length, reach = float(np.linalg.norm(c - a)), b + self.set.height * 2
            low = -reach if any((a - p) @ q < reach for p, q in cuts) else 0.0
            high = length + reach if any((c - p) @ q < reach for p, q in cuts) else length
            faces = _box(lambda e, d, t: top + e * across - d * n + t * z, b / 2, self.set.height, low, high)
            for point, normal in cuts:
                faces = _cut(faces, point, normal)
            made = _timber(side.kind, self.row, float(i), 0.0, faces, n, z, top - n * self.set.height / 2, b / 2, self.set.height)  # fmt: skip
            if made:
                made.s, made.t = 0.0, 0.0
                out.append(made)
        return out

    def _ends_of(self, side: Side, ends) -> list:
        """The sides of both slopes that meet a hip at its ends, but those that it goes on through."""
        out = []
        groups = [(self.sides, self.slope.plane)]
        for outline, plane in self.slope.others:
            if plane == side.other:
                groups.append((_sides_of(outline, Slope(plane, [Part(outline, 0)], 0)), plane))
        for sides, plane in groups:
            for other in sides:
                if other is side or abs(float(other.inwards @ side.inwards)) > 0.995:
                    continue
                for end in ends:
                    if min(math.dist(other.a, end[:2]), math.dist(other.b, end[:2])) < NEAR:
                        middle = (np.array(ends[0][:2]) + ends[1][:2]) / 2
                        if (middle - other.a) @ other.inwards > 1:
                            out.append((other, plane))
        return out


def lay(slope: Slope, settings: Settings, hips: bool = True) -> list[Timber]:
    """All timbers of a slope. hips: also those along its hips and valleys, when the settings ask for them."""
    s = settings.checked()
    out = []
    for row in range(s.rows):
        one = _Row(slope, s, row)
        if not one.sides:
            continue
        out += one.timbers()
        if s.hips and hips:
            out += one.hips()
    if len(out) > MOST:
        raise RoofError("That is far too many timbers: type a wider spacing")
    return out


def has_hip(slope: Slope, settings: Settings) -> bool:
    """Whether it has a hip or a valley at all."""
    return any(s.kind in ("HIP", "VALLEY") for s in _Row(slope, settings, 0).sides)
