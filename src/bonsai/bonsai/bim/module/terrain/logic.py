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
"""Terrain (fork, 2026-12-24): the ground worked out from what the user has drawn.

Pure numpy and shapely, millimetres. A terrain is a dict:
  size      [x, y] of the rectangle, its corner at 0, 0
  level     height where nothing is drawn
  lines     [{"points": [[x, y, z], ...]}]            the ground passes through these
  areas     [{"points": [[x, y], ...], "level", "material"}]   level ground: a drive, a lawn
  streams   [{"points": [[x, y, z], ...], "width", "width_end", "depth"}]   z is the water's surface
  cuts      [{"points": [[x, y], ...], "level"}]      under a building, never higher than this
  cell, ledges, roughness, steep, base, seed, contours, and the material names
"""

from __future__ import annotations

import math

import numpy as np
import shapely

DEFAULTS = {
    "size": [40000.0, 40000.0],
    "level": 0.0,
    "lines": [],
    "areas": [],
    "streams": [],
    "cuts": [],
    "cell": 1000.0,
    "ledges": 0.0,
    "roughness": 0.0,
    "steep": 40.0,
    "base": 2000.0,
    "contours": 500.0,
    "seed": 1,
    "ground": "Mossa",
    "cover": "Lövtäcke",
    "patches": 0.0,
    "rock": "Berg",
    "bed": "Grus",
    "water": "Vatten",
    "white_water": "Fors",
}
MOST_POINTS = 60000  # corners in the ground: more is slow to draw and to save
MOST_KNOWN = 900  # known heights the surface is stretched between
LIP = 15.0  # half the width of the upright edge round a building, mm
WHITE = 35.0  # degrees: steeper water is white


class TerrainError(ValueError):
    """What is wrong, in words for the user."""


def check(data: dict) -> dict:
    data = dict(DEFAULTS, **data)
    w, d = data["size"]
    if w < 1000 or d < 1000:
        raise TerrainError("The terrain is too small: at least 1000 x 1000 mm.")
    if data["cell"] < 50:
        raise TerrainError("The cell size must be at least 50 mm.")
    if (w / data["cell"] + 1) * (d / data["cell"] + 1) > MOST_POINTS:
        least = math.ceil(math.sqrt(w * d / MOST_POINTS) / 50) * 50 + 50
        raise TerrainError(f"Too fine for a terrain this large. Use a cell of {least} mm or more.")
    return data


# ---------------------------------------------------------------- heights


def _spread(points: np.ndarray, step: float) -> np.ndarray:
    """Points along a line (N,2 or 3), its corners included, at most a step apart."""
    out = [points[:1]]
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(np.linalg.norm(b[:2] - a[:2]) / step))
        out.append(a + (b - a) * (np.arange(1, n + 1) / n)[:, None])
    return np.concatenate(out)


def known_heights(data: dict) -> np.ndarray:
    """(N,3) heights the ground must have, at most MOST_KNOWN and never two at the same place."""
    shapes = [np.array(line["points"], float) for line in data["lines"] if line["points"]]
    for area in data["areas"]:
        ring = np.array([*area["points"], area["points"][0]], float)
        shapes.append(np.column_stack((ring, np.full(len(ring), float(area["level"])))))
    if not shapes:
        return np.empty((0, 3))
    step = data["cell"] * 1.5
    while True:
        found = np.concatenate([_spread(s, step) for s in shapes])
        _, first = np.unique(np.round(found[:, :2] / 20), axis=0, return_index=True)
        found = found[np.sort(first)]
        if len(found) <= MOST_KNOWN:
            return found
        step *= 1.3
        if step > 1e7:
            raise TerrainError(f"Too many points in the height lines: at most {MOST_KNOWN} corners in all.")


class Surface:
    """A sheet stretched between the known heights, like cloth: it never rises above the highest neighbour much, and
    it passes through every known height."""

    def __init__(self, known: np.ndarray, level: float):
        self.known, self.level = known, level
        if len(known) < 2:
            self.level = float(known[0, 2]) if len(known) else level
            return
        n = len(known)
        matrix = np.zeros((n + 1, n + 1))
        matrix[:n, :n] = -np.linalg.norm(known[:, None, :2] - known[None, :, :2], axis=2)
        matrix[:n, n] = matrix[n, :n] = 1.0
        self.weights = np.linalg.solve(matrix, np.append(known[:, 2], 0.0))

    def __call__(self, xy: np.ndarray) -> np.ndarray:
        if len(self.known) < 2:
            return np.full(len(xy), self.level)
        out = np.empty(len(xy))
        for i in range(0, len(xy), 4000):
            far = np.linalg.norm(xy[i : i + 4000, None] - self.known[None, :, :2], axis=2)
            out[i : i + 4000] = self.weights[-1] - far @ self.weights[:-1]
        return out


def _noise(xy: np.ndarray, size: float, seed: int) -> np.ndarray:
    """Smooth random numbers from -1 to 1, about `size` between the tops. The same place always gives the same."""
    at = xy / size
    low = np.floor(at).astype(np.int64)
    f = at - low
    f = f * f * (3 - 2 * f)

    def corner(dx, dy):
        n = (low[:, 0] + dx) * 374761393 + (low[:, 1] + dy) * 668265263 + seed * 974711
        n = (n ^ (n >> 13)) * 1274126177 & 0xFFFFFFFF
        return ((n ^ (n >> 16)) & 0xFFFF) / 32767.5 - 1.0

    a = corner(0, 0) * (1 - f[:, 0]) + corner(1, 0) * f[:, 0]
    b = corner(0, 1) * (1 - f[:, 0]) + corner(1, 1) * f[:, 0]
    return a * (1 - f[:, 1]) + b * f[:, 1]


def _ledges(z: np.ndarray, xy: np.ndarray, slope: np.ndarray, data: dict) -> np.ndarray:
    """Slopes in steps, like layered rock. Gentle ground is left alone."""
    step = data["ledges"]
    wobble = _noise(xy, step * 9 + 2000, data["seed"] + 7) * step * 0.35
    t = (z + wobble) / step
    low = np.floor(t)
    f = np.clip((t - low - 0.72) / 0.28, 0.0, 1.0)  # flat most of the way, then a steep riser
    stepped = (low + f * f * (3 - 2 * f)) * step - wobble
    how_much = np.clip((slope - 0.18) / 0.35, 0.0, 1.0)
    return z + (stepped - z) * how_much


class Stream:
    def __init__(self, data: dict):
        points = np.array(data["points"], float)
        far = np.append(0.0, np.cumsum(np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1)))
        keep = np.append(True, np.diff(far) > 1.0)
        self.points, self.far = points[keep], far[keep]
        self.comes_from = self.goes_on = None  # directions of the pieces before and after, see Ground
        self.foams = False  # it begins at the foot of a fall
        if len(self.points) < 2:
            raise TerrainError("A stream needs two points or more.")
        self.long = float(self.far[-1])
        self.widths = float(data["width"]), float(data.get("width_end") or data["width"])
        self.depth = float(data["depth"])
        self.path = shapely.LineString(self.points[:, :2])

    def width(self, along):
        return self.widths[0] + (self.widths[1] - self.widths[0]) * np.clip(along / self.long, 0.0, 1.0)

    def level(self, along):
        return np.interp(along, self.far, self.points[:, 2])

    def place(self, xy: np.ndarray):
        """How far along the stream each point is, and how far from its middle."""
        points = shapely.points(xy)
        return shapely.line_locate_point(self.path, points), shapely.distance(self.path, points)

    def is_fall(self) -> bool:
        return abs(self.points[0, 2] - self.points[-1, 2]) > self.long * math.tan(math.radians(WHITE))

    def direction(self, i: int) -> np.ndarray:
        """Of its first (0) or last (-1) piece, in plan."""
        way = np.diff(self.points[:, :2], axis=0)[i]
        return way / np.linalg.norm(way)

    def outline(self, extra: float = 0.0):
        left, right = self.sides(extra)
        ring = shapely.Polygon(np.concatenate((left, right[::-1]))[:, :2])
        return ring if ring.is_valid else shapely.make_valid(ring).buffer(0)

    def sides(self, extra: float = 0.0, along: np.ndarray | None = None):
        """The two banks (N,3), mitred where it bends. Between two bends they run straight from corner to corner, so
        that no row across a short piece can cross its slanting ends."""
        steps = np.diff(self.points[:, :2], axis=0)
        steps /= np.linalg.norm(steps, axis=1)[:, None]
        # a piece that goes on where another ends shares its joint, or there would be a gap on one side
        first = np.vstack((steps[:1] if self.comes_from is None else self.comes_from[None], steps))
        second = np.vstack((steps, steps[-1:] if self.goes_on is None else self.goes_on[None]))
        way = first + second
        way /= np.maximum(np.linalg.norm(way, axis=1), 1e-9)[:, None]
        longer = 1 / np.clip((way * second).sum(1), 0.5, 1.0)
        out = np.column_stack((-way[:, 1], way[:, 0])) * ((self.width(self.far) / 2 + extra) * longer)[:, None]
        z, at = self.points[:, 2:], self.points[:, :2]
        banks = np.hstack((at + out, z)), np.hstack((at - out, z))
        if along is None:
            return banks
        return tuple(np.column_stack([np.interp(along, self.far, bank[:, i]) for i in range(3)]) for bank in banks)


class Ground:
    """The finished ground: ask heights(xy)."""

    def __init__(self, data: dict):
        self.data = data = check(data)
        self.surface = Surface(known_heights(data), data["level"])
        self.streams = [Stream(s) for s in data["streams"]]
        for one in self.streams:
            for other in self.streams:
                if one is not other and np.linalg.norm(one.points[-1, :2] - other.points[0, :2]) < 50:
                    one.goes_on, other.comes_from = other.direction(0), one.direction(-1)
                    other.foams = one.is_fall()
        self.areas = [(shapely.Polygon(a["points"]).buffer(0), a["level"], a.get("material")) for a in data["areas"]]
        self.cuts = [(shapely.Polygon(c["points"], c.get("holes")).buffer(0), c["level"]) for c in data["cuts"]]
        for shape, _ in self.cuts:
            shapely.prepare(shape)
        self.bank = max(data["cell"] * 1.5, 600.0)

    def heights(self, xy: np.ndarray) -> np.ndarray:
        data, z = self.data, self.surface(xy)
        points = shapely.points(xy)
        if data["ledges"] > 0:
            e = data["cell"] / 2
            gx = (self.surface(xy + (e, 0)) - self.surface(xy - (e, 0))) / (2 * e)
            gy = (self.surface(xy + (0, e)) - self.surface(xy - (0, e))) / (2 * e)
            slope = np.hypot(gx, gy)
        if data["roughness"] > 0:
            size = max(data["cell"] * 2.2, 1200.0)
            z = z + data["roughness"] * (
                0.6 * _noise(xy, size * 3.1, data["seed"]) + 0.4 * _noise(xy, size, data["seed"] + 1)
            )
        if data["ledges"] > 0:
            z = _ledges(z, xy, slope, data)
        for shape, level, _ in self.areas:  # level right up to the edge, the unevenness fades in outside it
            near = np.clip(shapely.distance(shape, points) / self.bank, 0.0, 1.0)
            plain = self.surface(xy[near < 1.0])
            z[near < 1.0] = plain + (z[near < 1.0] - plain) * near[near < 1.0]
            z[near <= 0.0] = level
        for stream in self.streams:
            along, off = stream.place(xy)
            beside = off - stream.width(along) / 2
            close = beside < self.bank
            along, beside = along[close], beside[close]
            level = np.minimum(stream.level(along), stream.level(along + data["cell"] * 1.2))  # deep behind a fall
            bed = level - stream.depth * (1 + 0.25 * _noise(xy[close], 1500.0, data["seed"] + 3))
            f = np.clip(beside / self.bank, 0.0, 1.0)
            dry = np.maximum(z[close], stream.level(along) + 60.0)  # the banks are never lower than the water
            z[close] = np.where(beside <= 0, np.minimum(bed, level - 30), bed + (dry - bed) * np.sqrt(f))
        for shape, level in self.cuts:
            z = np.where(shapely.intersects(shape, points), np.minimum(z, level), z)
        return z

    # ------------------------------------------------------------ mesh

    def _rings(self) -> list[np.ndarray]:
        """Lines the mesh must have edges along: areas, stream banks, and both sides of the edge round a building."""
        frame = shapely.box(0, 0, *self.data["size"])
        shapes = [(a[0], 1.0) for a in self.areas] + [(s.outline(), 1.0) for s in self.streams]
        shapes += [(shapely.union_all([c[0] for c in self.cuts]).buffer(d, join_style="mitre"), 1.0)
                   for d in (-LIP, LIP)] if self.cuts else []  # fmt: skip
        if len({level for _, level in self.cuts}) > 1:  # a paving beside a wall: an upright edge between them too
            shapes += [(c[0].buffer(-LIP, join_style="mitre"), 1.0) for c in self.cuts]
        out = []
        for shape, tolerance in shapes:
            inside = shape.simplify(tolerance).intersection(frame.buffer(-LIP * 2))
            for polygon in shapely.get_parts(inside):
                if polygon.geom_type == "Polygon" and polygon.area > 1e4:
                    out += [np.array(r.coords)[:-1] for r in (polygon.exterior, *polygon.interiors)]
        return out

    def mesh(self):
        """(corners (N,3), triangles (T,3), material name per triangle). The top only."""
        from mathutils import Vector
        from mathutils.geometry import delaunay_2d_cdt

        (w, d), cell = self.data["size"], self.data["cell"]
        nx, ny = max(1, round(w / cell)), max(1, round(d / cell))
        gx, gy = np.meshgrid(np.linspace(0, w, nx + 1), np.linspace(0, d, ny + 1))
        inner = (gx > 0) & (gx < w) & (gy > 0) & (gy < d)
        off = _noise(np.column_stack((gx.ravel(), gy.ravel())) + 0.5, 1.0, self.data["seed"]).reshape(gx.shape)
        gx = gx + inner * off * cell * 0.22  # not in straight rows: ground, not a net
        gy = gy + inner * np.roll(off, 1, axis=0) * cell * 0.22
        grid = np.column_stack((gx.ravel(), gy.ravel()))
        rings = [_spread(np.vstack((r, r[:1])), cell)[:-1] for r in self._rings()]
        if rings:
            lines = shapely.union_all([shapely.LinearRing(r) for r in rings])
            shapely.prepare(lines)
            near = shapely.dwithin(lines, shapely.points(grid), cell * 0.35)
            grid = grid[~near | ~inner.ravel()]
        corners, edges, first = [grid], [], len(grid)
        for ring in rings:
            n = len(ring)
            corners.append(ring)
            edges += [(first + i, first + (i + 1) % n) for i in range(n)]
            first += n
        flat = np.concatenate(corners)
        verts, _, faces, *_ = delaunay_2d_cdt([Vector(p) for p in flat], edges, [], 0, 1e-3)
        xy = np.array([tuple(v) for v in verts])
        tris = np.array([f for f in faces if len(f) == 3], np.int64)
        a, b, c = (xy[tris[:, i]] for i in range(3))
        area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        tris = np.where((area < 0)[:, None], tris[:, ::-1], tris)[np.abs(area) > 1.0]
        points = np.column_stack((xy, self.heights(xy)))
        return points, tris, self._materials(points, tris)

    def standing(self, xy: np.ndarray) -> np.ndarray:
        """Heights on the finished mesh, where things stand: between its corners it is flatter than heights()."""
        from mathutils.bvhtree import BVHTree

        if not hasattr(self, "tree"):
            points, tris, _ = self.mesh()
            self.sky = float(points[:, 2].max()) + 1000
            self.tree = BVHTree.FromPolygons(points.tolist(), tris.tolist())
        hits = [self.tree.ray_cast((x, y, self.sky), (0, 0, -1))[0] for x, y in xy]
        return np.array([z if hit is None else hit.z for hit, z in zip(hits, self.heights(xy))])

    def _materials(self, points, tris) -> np.ndarray:
        data, corners = self.data, points[tris]
        normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        steep = normal[:, 2] < np.linalg.norm(normal, axis=1) * math.cos(math.radians(data["steep"]))
        xy = corners[:, :, :2].mean(1)
        out = np.where(steep, data["rock"], data["ground"]).astype(object)
        if data["patches"] > 0 and data["cover"]:
            # fallen leaves in drifts: large patches with a ragged edge
            drift = 0.7 * _noise(xy, 5200.0, data["seed"] + 21) + 0.3 * _noise(xy, 1500.0, data["seed"] + 22)
            out[~steep & (drift > np.quantile(drift, 1 - min(1.0, data["patches"])))] = data["cover"]
        middle = shapely.points(xy)
        for stream in self.streams:
            under = shapely.intersects(stream.outline(), middle)
            out[under] = np.where(steep[under], data["rock"], data["bed"])
        for shape, _, material in self.areas:
            out[shapely.intersects(shape, middle)] = material or data["ground"]
        return out

    def body(self):
        """The ground as a closed block: {material: (corners, triangles)}. Sides and underside are rock."""
        points, tris, materials = self.mesh()
        self.top = points, tris
        used = {}
        for name in dict.fromkeys(materials):
            used[name] = _part(points, tris[materials == name])
        edges = np.sort(np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]])), axis=1)
        way = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
        _, first, count = np.unique(edges, axis=0, return_index=True, return_counts=True)
        border = way[first[count == 1]]
        low = float(points[:, 2].min()) - self.data["base"]
        n = len(points)
        under = points.copy()
        under[:, 2] = low
        a, b = border[:, 0], border[:, 1]
        sides = np.concatenate((np.column_stack((a, a + n, b)), np.column_stack((b, a + n, b + n))))
        # the underside: a fan from the middle to the border is enough, the terrain is a rectangle
        middle = np.array([[*(np.array(self.data["size"]) / 2), low]])
        floor = np.column_stack((b + n, a + n, np.full(len(a), 2 * n)))
        block = _part(np.vstack((points, under, middle)), np.concatenate((sides, floor)))
        rock = self.data["rock"]
        if rock in used:
            old, new = used[rock], block
            block = np.vstack((old[0], new[0])), np.vstack((old[1], new[1] + len(old[0])))
        used[rock] = block
        return used

    def water(self):
        """{material: (corners, triangles)}: a sheet per stream. A fall leaps out from the rock in white strands with
        darker water between them, and foams where it lands."""
        out: dict = {}
        for stream in self.streams:
            step, fall = min(self.data["cell"], 500.0), stream.is_fall()
            rows = np.linspace(0, stream.long, 11) if fall else np.arange(0, stream.long, step)
            if stream.foams:
                rows = np.append(rows, np.arange(0, min(stream.long, 1400.0), 200.0))
            along = np.unique(np.round(np.concatenate((stream.far, rows)), 3))
            left, right = stream.sides(0.0, along)
            fine = fall or stream.foams
            across = max(2, min(40 if fine else 12, round(max(stream.widths) / (220 if fine else 700))))
            f = np.linspace(0, 1, across + 1)[None, :, None]
            sheet = (left[:, None] * (1 - f) + right[:, None] * f).reshape(-1, 3)
            if fall:
                t = along / stream.long
                out_from_rock = np.repeat(t * (1 - t), across + 1) * abs(stream.points[0, 2] - stream.points[-1, 2])
                strand = _noise(np.column_stack((np.tile(f.ravel(), len(along)) * across * 130.0,
                                                 np.repeat(t, across + 1) * 260.0)), 240.0, self.data["seed"] + 9)  # fmt: skip
                sheet[:, 2] += out_from_rock * (1.1 + 0.35 * strand)
            else:
                slope = np.abs(np.gradient(stream.level(along), along))
                ripple = np.where(slope > 0.5, 70.0, 12.0)
                ripple[[0, -1]] = 0.0  # the next piece of the stream meets it there
                sheet[:, 2] += _noise(sheet[:, :2], 500.0, self.data["seed"] + 5) * np.repeat(ripple, across + 1)
            i, j = np.meshgrid(np.arange(len(along) - 1), np.arange(across), indexing="ij")
            a = (i * (across + 1) + j).ravel()
            tris = np.concatenate(
                (np.column_stack((a, a + across + 1, a + 1)), np.column_stack((a + 1, a + across + 1, a + across + 2)))
            )
            c = sheet[tris]
            normal = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
            tris[normal[:, 2] < 0] = tris[normal[:, 2] < 0][:, ::-1]
            white = np.abs(normal[:, 2]) < np.linalg.norm(normal, axis=1) * math.cos(math.radians(WHITE))
            if fall:
                white &= strand[tris].mean(axis=1) > -0.28
            elif stream.foams:
                far = np.repeat(along, across + 1)[tris].mean(axis=1)
                white |= far < 750 + 600 * _noise(sheet[tris].mean(axis=1)[:, :2], 420.0, self.data["seed"] + 6)
            for name, chosen in ((self.data["water"], ~white), (self.data["white_water"], white)):
                if chosen.any():
                    part = _part(sheet, tris[chosen])
                    if name in out:
                        old = out[name]
                        part = np.vstack((old[0], part[0])), np.vstack((old[1], part[1] + len(old[0])))
                    out[name] = part
        return out


def contour_lines(points: np.ndarray, tris: np.ndarray, step: float) -> list[np.ndarray]:
    """Height curves (each N,3) of a mesh seen from above, in the mesh's own unit. step: from one height to the next."""
    if step <= 0:
        return []
    c = points[tris]
    normal = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
    c = c[normal[:, 2] > 1e-6 * np.linalg.norm(normal, axis=1)]
    if not len(c):
        return []
    out = []
    low, high = c[:, :, 2].min(), c[:, :, 2].max()
    for i in range(math.ceil(low / step), math.floor(high / step) + 1):
        level = (i + 1e-5) * step  # never exactly through a corner of level ground
        over = c[:, :, 2] > level
        hit = c[over.any(1) & ~over.all(1)]
        if not len(hit):
            continue
        up = hit[:, :, 2] > level
        alone = np.where(up.sum(1) == 1, up.argmax(1), (~up).argmax(1))
        k = np.arange(len(hit))
        p, q, r = hit[k, alone], hit[k, (alone + 1) % 3], hit[k, (alone + 2) % 3]
        ends = [(p + (o - p) * ((level - p[:, 2]) / (o[:, 2] - p[:, 2]))[:, None])[:, :2] for o in (q, r)]
        merged = shapely.line_merge(
            shapely.union_all(shapely.linestrings(np.stack(ends, axis=1)), grid_size=step * 1e-4)
        )
        for part in shapely.get_parts(merged):
            if part.geom_type == "LineString" and part.length > step * 2:  # not round every bump
                xy = np.array(part.simplify(step * 0.02).coords)
                out.append(np.column_stack((xy, np.full(len(xy), level))))
    return out


def _part(points: np.ndarray, tris: np.ndarray):
    """Only the corners these triangles use."""
    used, again = np.unique(tris, return_inverse=True)
    return points[used], again.reshape(-1, 3)


# ---------------------------------------------------------------- nature


def sight(house, views: list[dict], height: float):
    """The ground to keep free, so that plants `height` tall do not stand between the building and these views.

    views: at (x, y), towards (x, y), and half: the half angle in radians, None for a drawing that sees straight ahead.
    A photo keeps the outer fifth on each side, where trees frame it. Low plants only stay off the camera itself."""
    if house is None or house.is_empty:
        return None
    middle = np.array(house.centroid.coords[0])
    out = []
    for view in views:
        at = np.array(view["at"], float)
        ahead = np.array(view["towards"], float)
        size = np.hypot(*ahead)
        if size < 0.1:  # looks down
            continue
        ahead /= size
        side = np.array((-ahead[1], ahead[0]))
        if shapely.distance(house, shapely.points(at)) < 500:  # indoors, on a terrace, or a section
            continue
        far = float((middle - at) @ ahead)
        if far <= 0:
            continue
        if height < 2500:
            if view["half"] is not None:
                out.append(shapely.points(at).buffer(max(3000.0, height * 2)))
            continue
        if view["half"] is None:
            corners = shapely.get_coordinates(house.convex_hull) - at
            across = corners @ side
            low, high = float(across.min()) - 500, float(across.max()) + 500
            quad = [at + side * low, at + side * high, at + side * high + ahead * far, at + side * low + ahead * far]
        else:
            reach = far * np.tan(min(view["half"], 1.2)) * 0.8
            quad = [
                at + side * 2500,
                at - side * 2500,
                at + ahead * far - side * reach,
                at + ahead * far + side * reach,
            ]
            out.append(shapely.points(at).buffer(5000))
        out.append(shapely.Polygon(quad))
    return shapely.union_all(out, grid_size=0.1) if out else None


def scatter(ground: Ground, count: int, radius: float, where: str, steepest: float, clear, clear_of: float, seed: int,
            taken=(), free=None):  # fmt: skip
    """Places (x, y) for up to `count` plants, each `radius` from the others' middles.

    where: ALL, WATER (within 5 m of a stream) or AWAY (further from it). clear: a shape to stay `clear_of` away from.
    free: a shape to stay out of."""
    w, d = ground.data["size"]
    dice = np.random.default_rng(seed)
    tries = dice.random((max(2000, count * 60), 2)) * (w - 2 * radius, d - 2 * radius) + radius
    e = 300.0
    points = shapely.points(tries)
    good = np.ones(len(tries), bool)
    away = np.full(len(tries), np.inf)
    for stream in ground.streams:
        along, off = stream.place(tries)
        away = np.minimum(away, off - stream.width(along) / 2)
    good &= away > min(radius, 400.0)
    if where == "WATER":
        good &= away < 5000
    elif where == "AWAY":
        good &= away > 5000
    if clear is not None and not clear.is_empty:
        good &= shapely.distance(clear, points) > clear_of
    if free is not None and not free.is_empty:
        good &= shapely.distance(free, points) > 0
    for shape, _, material in ground.areas:
        if material and material != ground.data["ground"]:  # a drive or a terrace, not a lawn
            good &= shapely.distance(shape, points) > min(radius, 600.0)
    tries = tries[good]
    gx = (ground.heights(tries + (e, 0)) - ground.heights(tries - (e, 0))) / (2 * e)
    gy = (ground.heights(tries + (0, e)) - ground.heights(tries - (0, e))) / (2 * e)
    tries = tries[np.degrees(np.arctan(np.hypot(gx, gy))) <= steepest]
    out = [tuple(p) for p in taken]
    before = len(out)
    kept = np.array(out).reshape(-1, 2)
    for p in tries:
        if len(kept) and (np.hypot(*(kept - p).T) < radius).any():
            continue
        kept = np.vstack((kept, p))
        if len(kept) - before >= count:
            break
    return kept[before:]
