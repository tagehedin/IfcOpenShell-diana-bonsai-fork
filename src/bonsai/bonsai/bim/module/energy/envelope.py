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
"""What encloses the warm part of a building, measured inside. No Blender here (fork, 2026-12-31).

The warm floor of each storey is found first (what its outer walls enclose). Its edge, from floor to floor or up to the roof, is
the outer wall; what of it has no warm storey above or below is roof and floor. So the envelope is closed by itself, and every piece
of it is given to the wall, window, roof or floor that lies there. Where nothing lies there, it says so. Metres, in the 3D view's
coordinates."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

LOOK = 1.5  # m above the floor: what reaches this high encloses. A parapet or a railing does not
STEP = 0.5  # m along the edge that is looked at in one go
OUT, IN = 0.8, 0.15  # m outside and inside the edge where its wall is looked for
HEADROOM = 1.8  # m: storeys closer than this are levels of the same storey
VOID = (
    5.0  # m²: a larger hole in a floor is open air above the room below, not floor. Smaller ones are stairs and shafts
)
BALCONY = 2.0  # m²: the least that is asked about when a storey has rooms, but not everywhere
GRID = 1e-4  # m: shapes are snapped to this, or a turned building trips the geometry library
MOST = 40000  # triangles that are looked at one by one


@dataclass
class Solid:
    key: str
    kind: str  # WALL, CURTAIN, WINDOW, DOOR, DECK, ROOM
    points: np.ndarray
    faces: np.ndarray
    ground: bool = False  # a slab that is said to lie on the ground
    size: tuple | None = None  # (width, height) of a window or door
    way: tuple = (1.0, 0.0)  # along the width of a window or door
    shape: Polygon = None
    low: float = 0.0
    high: float = 0.0

    def __post_init__(self):
        self.low, self.high = float(self.points[:, 2].min()), float(self.points[:, 2].max())
        self.shape = self._seen_from_above()

    def _seen_from_above(self):
        flat = self.points[:, :2]
        around = shapely.oriented_envelope(shapely.multipoints(flat))
        if len(self.faces) > MOST or self.kind in ("WINDOW", "DOOR"):
            return around
        if len(self.faces) > 200 and self.kind in ("WALL", "CURTAIN") and around.geom_type == "Polygon":
            c = np.array(around.exterior.coords)
            if (
                min(np.hypot(*(c[1] - c[0])), np.hypot(*(c[2] - c[1]))) < 0.6
            ):  # a straight one: glass blocks have thousands
                return around
        polys = shapely.polygons(flat[self.faces])
        polys = polys[shapely.area(polys) > 1e-6]
        if not len(polys):
            return around
        whole = shapely.union_all(shapely.buffer(polys, 0.001, join_style="mitre"), grid_size=GRID)
        return shapely.set_precision(whole.buffer(-0.001, join_style="mitre").simplify(0.0005), GRID)

    @property
    def middle(self) -> np.ndarray:
        return (self.points.min(0) + self.points.max(0)) / 2

    # -------------------------------------------------- roofs and floors

    def _sides(self):
        t = self.points[self.faces]
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        long = np.linalg.norm(n, axis=1)
        good = long > 1e-9
        return t[good], n[good] / long[good, None], long[good] / 2

    def slope(self) -> tuple[float, float, float]:
        """(m² of its underside for each m² of plan, tilt in degrees, direction it falls towards in radians)."""
        _t, n, area = self._sides()
        flat = np.abs(n[:, 2]) * area
        top = n[:, 2] > 0.2
        if not top.any():
            top = n[:, 2] < -0.2
        if not top.any():
            return 1.0, 0.0, 0.0
        mean = (n[top] * area[top, None]).sum(0)
        tilt = math.degrees(np.average(np.arccos(np.clip(np.abs(n[top, 2]), 0, 1)), weights=area[top]))
        return float(area[top].sum() / flat[top].sum()), tilt, math.atan2(mean[1], mean[0])

    def underside(self, x: float, y: float) -> float | None:
        """Its lowest point straight above a spot."""
        if self.high - self.low < 0.02:
            return self.low
        t, n, _a = self._sides()
        t, n = t[np.abs(n[:, 2]) > 0.05], n[np.abs(n[:, 2]) > 0.05]
        a, b, c = t[:, 0], t[:, 1], t[:, 2]

        def side(p, q):
            return (q[:, 0] - p[:, 0]) * (y - p[:, 1]) - (q[:, 1] - p[:, 1]) * (x - p[:, 0])

        s = np.stack((side(a, b), side(b, c), side(c, a)))
        hit = (s >= -1e-6).all(0) | (s <= 1e-6).all(0)
        if not hit.any():
            return None
        z = a[hit, 2] - (n[hit, 0] * (x - a[hit, 0]) + n[hit, 1] * (y - a[hit, 1])) / n[hit, 2]
        return float(z.min())


@dataclass
class Storey:
    key: str
    name: str
    z: float
    heated: bool = True
    below_ground: bool = False
    warm: object = None  # what is enclosed
    floor: float = 0.0  # m² of floor


@dataclass
class Part:
    """All of one element that belongs to the envelope."""

    key: str
    kind: str  # WALL, CURTAIN, WINDOW, DOOR, ROOF, FLOOR, GROUND
    area: float = 0.0
    azimuth: float = 0.0  # radians in the 3D view, the way it faces
    tilt: float = 90.0
    cold_room: float = 0.0  # m² of it towards a storey that is not heated
    others: dict = field(default_factory=lambda: defaultdict(float))  # {element that lies against it: m² of it}
    buried: float = 0.0  # m² of it on a storey under the ground
    _faces: np.ndarray = field(default_factory=lambda: np.zeros(2))


@dataclass
class Envelope:
    storeys: list[Storey] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)
    gaps: dict[str, float] = field(default_factory=dict)
    """m² where nothing was found: "wall on Plan 11" """
    lengths: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    """m of GROUND_EDGE, STOREY, ROOF_EDGE, CORNER, WINDOW"""
    ground: tuple = (0.0, 0.0)
    """m² on the ground, and m of its edge"""
    voids: float = 0.0
    roomless: dict[str, float] = field(default_factory=dict)
    lost: list[str] = field(default_factory=list)
    """windows and doors that lie in no outer wall"""
    inner_leaf: set = field(default_factory=set)
    """walls that stand along the inside of an outer wall"""
    guessed_height: list[str] = field(default_factory=list)
    leaking: list[str] = field(default_factory=list)
    """storeys whose outer walls do not meet all the way round"""

    @property
    def floor(self) -> float:
        return sum(s.floor for s in self.storeys if s.heated)

    @property
    def area(self) -> float:
        return sum(p.area for p in self.parts) + sum(self.gaps.values())


def pieces(shape, least=0.0) -> list[Polygon]:
    if shape is None or shape.is_empty:
        return []
    return [p for p in getattr(shape, "geoms", [shape]) if p.geom_type == "Polygon" and p.area > least]


def _open(shape, r: float):
    """Without slivers narrower than 2 r."""
    return shape.buffer(-r, join_style="mitre").buffer(r, join_style="mitre").intersection(shape)


def _close(shape, r: float):
    return shape.buffer(r, join_style="mitre", mitre_limit=2).buffer(-r, join_style="mitre", mitre_limit=2)


class _Builder:
    def __init__(self, storeys: list[Storey], solids: list[Solid], storey_areas):
        self.out = Envelope(sorted(storeys, key=lambda s: s.z))
        self.areas = storey_areas
        self.walls = [s for s in solids if s.kind in ("WALL", "CURTAIN")]
        self.openings = [s for s in solids if s.kind in ("WINDOW", "DOOR")]
        self.decks = [s for s in solids if s.kind == "DECK"]
        self.rooms = [s for s in solids if s.kind == "ROOM"]
        self.tree = shapely.STRtree([w.shape for w in self.walls])
        self.parts: dict[tuple, Part] = {}
        self.found: set[str] = set()
        self.slopes = {id(d): d.slope() for d in self.decks}

    def part(self, solid: Solid, kind: str, area: float, storey: Storey, facing=None, cold=False) -> Part:
        p = self.parts.setdefault((solid.key, kind), Part(solid.key, kind))
        p.area += area
        if facing is not None:
            p._faces = p._faces + np.asarray(facing) * area
        if cold:
            p.cold_room += area
        if storey.below_ground and kind in ("WALL", "CURTAIN", "WINDOW", "DOOR"):
            p.buried += area
        return p

    # ------------------------------------------------------------ the warm floors

    def enclose(self) -> None:
        for i, s in enumerate(self.out.storeys):
            level = s.z + LOOK
            around = [w.shape for w in self.walls if w.low <= level <= w.high]
            around += [d.shape for d in self.openings if d.low <= s.z + 1.0 <= d.high]
            rooms = [r.shape for r in self.rooms if abs(r.low - s.z) < 0.6 or (r.low < level < r.high)]
            here = unary_union(self.areas(around, [], rooms, [], [])["BRA"] or [Polygon()])
            if around and not rooms:
                here = self.mend(s, here, around)
            for lower in self.out.storeys[:i]:
                if s.z - lower.z < HEADROOM and lower.warm is not None:
                    here = here.difference(lower.warm.buffer(0.3, join_style="mitre"))
            if rooms and not here.is_empty:
                roomed = _close(unary_union(rooms), 0.3).buffer(0.05, join_style="mitre")
                bare = [p for p in pieces(_open(here.difference(roomed), 0.3)) if p.area > BALCONY and self.outdoors(p, here) and not self.open_air(p, s, i)]  # fmt: skip
                if bare:
                    self.out.roomless[s.name] = sum(p.area for p in bare)
                    here = here.difference(unary_union(bare).buffer(0.01, join_style="mitre"))
            here = unary_union(pieces(_open(here, 0.2), 1.0) or [Polygon()])
            s.warm = here.simplify(0.01)

    def mend(self, s: Storey, here, around: list):
        """Where an outer wall is missing nothing is enclosed. What the floor covers there, with full walls along at least
        half of its free edge, belongs to the storey all the same. A terrace has railings, not walls."""
        floors = [d.shape for d in self.decks if s.z - 0.5 < d.high < s.z + 0.15]
        walls = unary_union(around)
        for piece in pieces(_open(unary_union([Polygon(), *floors]).difference(walls).difference(here.buffer(0.05)), 0.3), 5.0):  # fmt: skip
            free = piece.boundary.difference(here.buffer(0.6))
            if free.length and free.intersection(walls.buffer(0.1)).length > 0.5 * free.length:
                here = _close(unary_union([here, piece]), 0.3)
                if s.name not in self.out.leaking:
                    self.out.leaking.append(s.name)
        return here

    def open_air(self, piece, s: Storey, i: int) -> bool:
        """The upper part of a high room: rooms end where their floor ends, but it is as warm as the room below. A terrace
        over that room has a floor or a roof under it."""
        below = next((o for o in self.out.storeys[:i][::-1] if o.warm is not None and s.z - o.z >= HEADROOM and piece.intersection(o.warm).area > 0.7 * piece.area), None)  # fmt: skip
        if below is None:
            return False
        between = [d.shape for d in self.decks if below.z + 1.0 < d.high < s.z + LOOK and d.shape.intersects(piece)]
        return unary_union([Polygon(), *between]).intersection(piece).area < 0.3 * piece.area

    @staticmethod
    def outdoors(piece, whole) -> bool:
        """A part without a room is a balcony when most of its edge is the building's. A corridor or a stair is not."""
        return piece.boundary.intersection(whole.boundary.buffer(0.05)).length > 0.55 * piece.length

    # ------------------------------------------------------------ what lies over and under

    def split(self, region, storey: Storey, above: bool) -> tuple[list, object]:
        """([(the other storey, the part under or over it)], what has no storey there)."""
        out = []
        every = self.out.storeys if above else self.out.storeys[::-1]
        for o in every:
            if o is storey or (o.z - storey.z < HEADROOM if above else storey.z - o.z < HEADROOM) or region.is_empty:
                continue
            shared = region.intersection(o.warm.buffer(0.35, join_style="mitre"))
            left = _open(region.difference(shared), 0.3)
            shared = region.difference(left)
            if shared.area > 0.3 and region.intersection(o.warm).area > 0.3:
                out.append((o, shared))
                region = left
        return out, region

    def lay(self, region, storey: Storey, kind: str, cold: bool, wanted, sure=True) -> list[tuple[Solid, object]]:
        """Give a region to the roofs or floors that lie there: the nearest first.
        sure: what is left over is missing in the model."""
        up = kind == "ROOF"
        near = [d for d in self.decks if wanted(d) and d.shape.intersects(region)]
        near.sort(key=lambda d: d.low if up else -d.high)
        got, left = [], region
        for d in near:
            piece = left.intersection(d.shape)
            if piece.area < 0.05:
                continue
            stack = [o for o in near if o is not d and (o.low < d.high + 0.5 if up else o.high > d.low - 0.3) and o.shape.intersection(piece).area > 0.6 * piece.area]  # fmt: skip
            factor, tilt, _way = self.slopes[id(d)]
            p = self.part(d, kind, piece.area * factor, storey, cold=cold)
            p.tilt = tilt if tilt > 3 else 0.0
            for o in stack:
                p.others[o.key] += piece.area * factor
            got.append((d, piece))
            left = left.difference(d.shape.buffer(0.02, join_style="mitre"))
        missing = _open(left, 0.15).area if not left.is_empty else 0.0
        if sure and missing > 0.5:
            self.gap(f"{'roof' if up else 'floor'} of {storey.name}", missing)
        return got

    def gap(self, name: str, area: float) -> None:
        self.out.gaps[name] = self.out.gaps.get(name, 0.0) + area

    # ------------------------------------------------------------ the outer walls

    def go_round(self, s: Storey, over: list, roofs: list, grounded) -> None:
        for shape in pieces(s.warm):
            ring = np.array(shapely.geometry.polygon.orient(shape).exterior.coords)[:-1]  # outside to the right
            count = len(ring)
            for i in range(count):
                a, b, c = ring[i], ring[(i + 1) % count], ring[(i + 2) % count]
                length = float(np.hypot(*(b - a)))
                if length < 0.02:
                    continue
                way = (b - a) / length
                out = np.array((way[1], -way[0]))
                then = (c - b) / max(float(np.hypot(*(c - b))), 1e-9)
                n = max(int(math.ceil(length / STEP)), 1)
                heights = [self.slice(s, a, way, out, length * k / n, length * (k + 1) / n, over, roofs, grounded) for k in range(n)]  # fmt: skip
                if way[0] * then[1] - way[1] * then[0] > 0.7 and length > 0.4:
                    self.out.lengths["CORNER"] += heights[-1]

    def ceiling(self, s: Storey, spot, over: list, roofs: list) -> tuple[float, str]:
        p = Point(spot)
        for o, region in over:
            if region.buffer(0.02).contains(p):
                return o.z, "STOREY"
        for d, region in roofs:
            if region.buffer(0.05).contains(p):
                z = d.underside(*spot)
                return (z if z is not None else d.low), "ROOF"
        return s.z + 2.4, ""

    def slice(self, s: Storey, a, way, out, u0: float, u1: float, over, roofs, grounded) -> float:
        middle = a + way * (u0 + u1) / 2
        top, what = self.ceiling(s, middle - out * 0.06, over, roofs)
        if not what and s.name not in self.out.guessed_height:
            self.out.guessed_height.append(s.name)
        wide = u1 - u0
        self.out.lengths[{"STOREY": "STOREY", "ROOF": "ROOF_EDGE"}.get(what, "OTHER")] += wide
        if grounded is not None and grounded.buffer(0.1).contains(Point(middle - out * 0.05)):
            self.out.ground = (self.out.ground[0], self.out.ground[1] + wide)
            self.out.lengths["GROUND_EDGE"] += wide
        if top - s.z < 0.05:
            return 0.0
        strip = Polygon([a + way * u0 - out * IN, a + way * u1 - out * IN, a + way * u1 + out * OUT, a + way * u0 + out * OUT])  # fmt: skip
        walls = []
        for j in self.tree.query(strip):
            w = self.walls[j]
            if w.high < s.z + 0.02 or w.low > top - 0.02:
                continue
            piece = w.shape.intersection(strip)
            if piece.is_empty or piece.area < 1e-5:
                continue
            at = shapely.get_coordinates(piece) - a
            along, away = at @ way, at @ out
            if away.max() < 0.03:
                if along.max() - along.min() > 0.6 * wide and away.min() < -IN + 0.02 and w.low <= s.z + LOOK <= w.high:
                    self.out.lengths["INNER"] += wide
                    self.leaves[w.key] += wide
                continue
            walls.append((float(max(away.min(), 0.0)), float(along.min()), float(along.max()), w))
        walls.sort(key=lambda w: w[0])
        holes = []
        for x0, x1, z0, z1, away, o in self.placed.get(self._line(a, way), ()):
            if x1 > u0 and x0 < u1 and z1 > s.z and z0 < top:
                holes.append((x0, x1, z0, z1, o))
        us = sorted({u0, u1, *(u for _d, p, q, _w in walls for u in (p, q) if u0 < u < u1), *(u for h in holes for u in h[:2] if u0 < u < u1)})  # fmt: skip
        zs = sorted({s.z, top, *(z for *_x, w in walls for z in (w.low, w.high) if s.z < z < top), *(z for h in holes for z in h[2:4] if s.z < z < top)})  # fmt: skip
        for p, q in zip(us, us[1:]):
            u = (p + q) / 2
            column = []
            for z0, z1 in zip(zs, zs[1:]):
                z = (z0 + z1) / 2
                hole = next((h[4] for h in holes if h[0] < u < h[1] and h[2] < z < h[3]), None)
                here = [w for _d, x0, x1, w in walls if x0 - 1e-6 < u < x1 + 1e-6 and w.low < z < w.high]
                column.append(((q - p) * (z1 - z0), hole, here))
            for k, (area, hole, here) in enumerate(column):
                if hole is not None:
                    self.part(hole, hole.kind, area, s, out)
                    self.found.add(hole.key)
                    continue
                if not here:  # the edge of a floor between two walls: goes with the wall below, or else above
                    here = next((h for _a, o, h in column[:k][::-1] if h), None) or next((h for _a, o, h in column[k:] if h), None)  # fmt: skip
                if here:
                    part = self.part(here[0], here[0].kind, area, s, out)
                    for w in here[1:]:
                        part.others[w.key] += area
                else:
                    self.gap(f"outer wall of {s.name}", area)
        return top - s.z

    @staticmethod
    def _line(a, way) -> tuple:
        return round(float(a[0]), 4), round(float(a[1]), 4), round(float(way[0]), 5), round(float(way[1]), 5)

    def place_openings(self) -> None:
        """Every window and door on the edge it lies in: (from, to, low, high) along that edge."""
        self.placed: dict[tuple, list] = defaultdict(list)
        edges = []
        for s in self.out.storeys:
            if not s.heated:
                continue
            for shape in pieces(s.warm):
                ring = np.array(shapely.geometry.polygon.orient(shape).exterior.coords)[:-1]
                for i in range(len(ring)):
                    a, b = ring[i], ring[(i + 1) % len(ring)]
                    length = float(np.hypot(*(b - a)))
                    if length > 0.05:
                        edges.append((s, a, (b - a) / length, length))
        for o in self.openings:
            wide, high = o.size or (0, 0)
            low, top = o.low, o.high
            extent = shapely.get_coordinates(o.shape) @ np.array(o.way)
            wide = wide or float(extent.max() - extent.min())
            middle = o.middle[:2] if not o.size else shapely.get_coordinates(o.shape.centroid)[0]
            if high:
                z = (low + top) / 2
                low, top = (z - high / 2, z + high / 2) if o.kind == "WINDOW" else (max(low, top - high - 0.1), top)
                if o.kind == "DOOR":
                    top = min(top, low + high)
            for s, a, way, length in edges:
                if not (s.z - 0.6 < (low + top) / 2 < s.z + 12) or abs(float(way @ np.array(o.way))) < 0.7:
                    continue
                u, away = float((middle - a) @ way), float((middle - a) @ np.array((way[1], -way[0])))
                if -wide / 2 < u < length + wide / 2 and -0.35 < away < OUT:
                    self.placed[self._line(a, way)].append((u - wide / 2, u + wide / 2, low, top, away, o))

    # ------------------------------------------------------------ all of it

    def build(self) -> Envelope:
        out = self.out
        self.enclose()
        self.place_openings()
        self.leaves: dict[str, float] = defaultdict(float)
        warm = [s for s in out.storeys if not s.warm.is_empty]
        lowest = warm[0] if warm else None
        for s in warm:
            if not s.heated:
                continue
            over, bare = self.split(s.warm, s, True)
            roofs = []
            for o, region in over:
                if not o.heated:
                    roofs += self.lay(region, s, "ROOF", True, lambda d: s.z + HEADROOM < d.low < o.z + 0.3)
            if bare.area > 0.3:
                roofs += self.lay(bare, s, "ROOF", False, lambda d: d.high > s.z + HEADROOM + 0.2 and d.low > s.z + 1.0)
            under, low = self.split(s.warm, s, False)
            ground = []
            for o, region in under:
                if not o.heated:
                    self.lay(region, s, "FLOOR", True, lambda d: s.z - 0.8 < d.high < s.z + 0.15)
            if low.area > 0.3:
                fits = lambda d: s.z - 0.6 < d.high < s.z + 0.15
                if s is lowest:
                    ground = self.lay(low, s, "GROUND", False, fits)
                    grounded = low
                else:
                    ground = self.lay(low, s, "GROUND", False, lambda d: fits(d) and d.ground, sure=False)
                    grounded = unary_union([g for _d, g in ground]) if ground else None
                    rest = low if grounded is None else _open(low.difference(grounded.buffer(0.02)), 0.15)
                    if rest.area > 0.3:
                        self.lay(rest, s, "FLOOR", False, lambda d: fits(d) and not d.ground)
                if grounded is not None:
                    out.ground = (out.ground[0] + grounded.area, out.ground[1])
            else:
                grounded = None
            warm_over = [(o, r) for o, r in over if o.heated]
            self.go_round(s, warm_over, roofs, grounded)
            s.floor = self.floor_of(s, under)
        self.roof_windows(warm)
        out.parts = list(self.parts.values())
        for p in out.parts:
            if p._faces.any():
                p.azimuth = math.atan2(p._faces[1], p._faces[0])
            if p.kind in ("WINDOW", "DOOR"):
                w, h = next((o.size for o in self.openings if o.key == p.key), None) or (0, 0)
                out.lengths["WINDOW"] += 2 * (w + h) if w else 4 * math.sqrt(p.area)
        out.lost = [o.key for o in self.openings if o.key not in self.found]
        out.inner_leaf = {k for k, m in self.leaves.items() if m > 1.0}
        return out

    def floor_of(self, s: Storey, under: list) -> float:
        area = s.warm.area
        if not under:
            return area
        decks = [d.shape for d in self.decks if s.z - 0.5 < d.high < s.z + 0.15]
        if not decks:
            return area
        over_rooms = unary_union([r for _o, r in under])
        holes = pieces(_open(over_rooms.difference(unary_union(decks).buffer(0.3, join_style="mitre")), 0.1))
        # the decks were grown by 0.3 m to reach the walls: a hole is measured again without that
        real = [p.buffer(0.3, join_style="mitre").intersection(over_rooms).area for p in holes]
        void = sum(a for a in real if a > VOID)
        if void > 0.75 * over_rooms.area:  # the floor is in another file, or not drawn
            return area
        self.out.voids += void
        return area - void

    def roof_windows(self, warm: list) -> None:
        roofs = [(d, p) for d in self.decks if (p := self.parts.get((d.key, "ROOF"))) is not None]
        for o in self.openings:
            if o.key in self.found:
                continue
            x, y = o.middle[:2]
            for d, p in roofs:
                if d.shape.contains(Point(x, y)) and d.low - 0.3 < o.middle[2] < d.high + 0.5:
                    _factor, tilt, way = self.slopes[id(d)]
                    area = min((o.size[0] * o.size[1]) if o.size else o.shape.area, p.area)
                    p.area -= area
                    q = Part(o.key, o.kind, area, way, tilt if tilt > 3 else 0.0)
                    self.parts[(o.key, o.kind)] = q
                    self.found.add(o.key)
                    break


def build(storeys: list[Storey], solids: list[Solid], storey_areas) -> Envelope:
    """storey_areas: bim/module/areor/logic.py, which knows how the area inside the outer walls is measured."""
    return _Builder(storeys, solids, storey_areas).build()
