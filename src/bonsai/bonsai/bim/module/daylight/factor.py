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
"""The daylight factor of a room: how much of the light outdoors, under an evenly overcast sky, reaches a point indoors.

- The sky is the CIE overcast sky: L(height) = Lz (1 + 2 sin height) / 3.
- Straight in: a ray from the point through every small piece of glass and on out. What stops it before the glass takes
  the light away. What stops it after the glass shines with the light that falls on it itself, shaded as it stands.
- Thrown back inside: floor, ceiling and walls are cut in patches. Each gets its light straight in, in the same way, and
  they light each other (radiosity). The split flux formula (BRE) was tried first and left: it gives one value for the
  whole room, and lets deep and shaded rooms pass that do not (notes/daylight.md; 26 % too much in a room 8 m deep).

Everything is in metres and in parts of one (0.01 = 1 %). It knows no country and no Blender."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np
import shapely

from .rays import Tree

CELL = 2.0  # m
RAYS_OUT = 64  # from each square of what stands outside, for the light on it
SECOND = 0.7  # light that comes the third time round is weakened by this much: a guess, checked against Radiance (x01)
SKY = 7.0 * np.pi / 9.0  # light on open flat ground from the CIE overcast sky with Lz = 1


@dataclass
class Setup:
    """What is assumed. The rule set may bring its own numbers."""

    glass: float = 0.70  # light let through straight on, where the model does not say
    dirt: float = 1.0  # 1 = clean
    floor: float = 0.30
    walls: float = 0.70
    ceiling: float = 0.80
    pane: float = 0.10  # what the inside of a window throws back
    facades: float = 0.30  # what stands outside
    ground: float = 0.20
    times: int = 5  # light is thrown back inside: as the settings published for Radiance here (-ab 6, SBUF 13209)
    height: float = 0.80  # of the points above the floor
    spacing: float = 0.50
    margin: float = 0.50  # from the walls to the first points
    most_points: int = 80


@dataclass
class Glass:
    """Pieces of glass in one plane."""

    points: np.ndarray  # (n, 3) the middle of every piece
    sizes: np.ndarray  # (n,) m2
    out: np.ndarray  # (3,) towards the outdoors
    through: float | None = None  # light let through; None: Setup.glass
    owner: int = -1  # the window
    share: float = 1.0  # less than 1 where only the hole is known

    @property
    def area(self) -> float:
        return float(self.sizes.sum()) * self.share

    def coarse(self) -> Glass:
        """In a dozen pieces: enough for the patches of a room, which are large themselves."""
        if len(self.points) <= 16:
            return self
        cell = np.floor(self.points / np.sqrt(self.sizes.sum() / 12) + 1e-6).astype(int)
        _kinds, back = np.unique(cell, axis=0, return_inverse=True)
        back, n = back.ravel(), back.max() + 1
        sizes = np.bincount(back, self.sizes, n)
        points = np.stack([np.bincount(back, self.points[:, i] * self.sizes, n) for i in range(3)], 1) / sizes[:, None]
        return replace(self, points=points, sizes=sizes)


@dataclass
class Room:
    outline: shapely.Polygon
    floor: float
    height: float
    glass: list[Glass] = field(default_factory=list)
    beside: list[Glass] = field(default_factory=list)  # glass of rooms next to it, that may be seen through an opening


@dataclass
class Result:
    points: np.ndarray
    sky: np.ndarray
    outside: np.ndarray
    inside: np.ndarray
    measured: float = 0.0  # m2 that the points stand for

    @property
    def total(self) -> np.ndarray:
        return self.sky + self.outside + self.inside

    @property
    def median(self) -> float:
        return float(np.median(self.total)) if len(self.points) else 0.0

    def share_over(self, limit: float) -> float:
        return float((self.total >= limit).mean()) if len(self.points) else 0.0


class Surroundings:
    """All that light can meet: the building itself, its neighbours, and glass farther away."""

    def __init__(self, solid, shine=None, glass=None, glass_owner=None, through: dict | None = None, setup: Setup | None = None, level: float = -3.0):  # fmt: skip
        """solid: (n, 3, 3). shine: what each triangle throws back; nan: Setup.facades. through: owner -> light let through."""
        self.setup = setup or Setup()
        self.triangles = np.asarray(solid, float).reshape(-1, 3, 3)
        self.low, self.high = self.triangles.min(1), self.triangles.max(1)
        self.solid = Tree(self.triangles)
        shine = np.full(self.solid.count, np.nan) if shine is None else np.asarray(shine, float)
        self.shine = np.where(np.isnan(shine), self.setup.facades, shine)
        self.panes = Tree(np.zeros((0, 3, 3)) if glass is None else glass)
        self.pane_owner = np.zeros(0, int) if glass_owner is None else np.asarray(glass_owner)
        self.through = through or {}
        self.level = level
        self._kept: dict[bytes, float] = {}

    def seen(self, start: np.ndarray, way: np.ndarray, own: np.ndarray | int = -1) -> tuple[np.ndarray, np.ndarray]:
        """What one sees from outside a window: (light from the sky, light thrown back), in parts of the zenith."""
        sky, met, at, normal, shine = self._meet(start, way)
        other = np.zeros(len(start))
        other[met] = shine * self._light_at(at, normal) * SKY / np.pi
        let = self.let_through(start, way, own)
        return sky * let, other * let

    def _meet(self, start, way):
        """(sky seen by each ray, which rays meet something, where, its normal towards the ray, what it throws back).
        Below the horizon there is always ground: flat, at self.level, where the model has none."""
        height = way[:, 2]
        far, hit = self.solid.first_hit(start, way)
        free = hit < 0
        sky = np.where(free & (height > 0), (1.0 + 2.0 * height) / 3.0, 0.0)
        down = free & (height < -1e-6)
        if self.solid.count:
            normal = self.solid.normal[hit].copy()
            shine = self.shine[hit].copy()
        else:
            normal, shine = np.zeros((len(way), 3)), np.zeros(len(way))
        normal[np.einsum("ij,ij->i", normal, way) > 0] *= -1.0
        normal[down], shine[down] = (0.0, 0.0, 1.0), self.setup.ground
        far = np.where(down, np.maximum(self.level - start[:, 2], -1e4) / np.where(down, height, -1.0), far)
        met = np.nonzero(~free | down)[0]
        at = start[met] + way[met] * np.maximum(far[met], 0.0)[:, None]
        return sky, met, at, normal[met], shine[met]

    def _light_at(self, at: np.ndarray, normal: np.ndarray) -> np.ndarray:
        """The light on outside surfaces, in parts of that on open flat ground. A house across a street stands in the
        shade of the one we are in, and so does the street. Worked out once for each square of CELL metres and kept."""
        cell = np.column_stack((np.floor(at / CELL), np.round(normal * 3))).astype(np.int64)
        kinds, first, back = np.unique(cell, axis=0, return_index=True, return_inverse=True)
        keys = [k.tobytes() for k in kinds]
        new = [i for i, k in enumerate(keys) if k not in self._kept]
        for some in np.array_split(np.array(new, int), max(1, len(new) // 500)) if new else ():
            middle, up = at[first[some]], normal[first[some]]
            ways, start = _half_sphere(up), np.repeat(middle + up * 0.02, RAYS_OUT, 0)
            sky, met, where, its, shine = self._meet(start, ways)
            sky[met] += shine * light_on(its[:, 2], self.setup.ground) * SKY / np.pi * SECOND
            for i, value in zip(some, sky.reshape(-1, RAYS_OUT).mean(1) * np.pi / SKY):
                self._kept[keys[i]] = float(value)
        return np.array([self._kept[k] for k in keys])[back.ravel()]

    def between(self, points: np.ndarray, others: np.ndarray) -> Tree:
        """Only what may stand between two sets of points: a room and its window. Much quicker than the whole house."""
        low = np.minimum(points.min(0), others.min(0)) - 0.01
        high = np.maximum(points.max(0), others.max(0)) + 0.01
        return Tree(self.triangles[((self.low <= high) & (self.high >= low)).all(1)])

    def let_through(self, start, way, own: np.ndarray | int = -1, far=np.inf) -> np.ndarray:
        """What the other panes on the way let through."""
        let = np.ones(len(start))
        own = np.broadcast_to(own, (len(start),))
        for owner in self.panes.crossed(start, way, self.pane_owner, far):
            met = np.nonzero((owner >= 0) & (owner != own))[0]
            if len(met):
                kinds, back = np.unique(owner[met], return_inverse=True)
                each = np.array([self.through.get(int(k), self.setup.glass) for k in kinds])
                let[met] *= each[back] * self.setup.dirt
        return let


def _half_sphere(up: np.ndarray) -> np.ndarray:
    """RAYS_OUT ways from each surface, spread so that each carries as much light to it."""
    i = np.arange(RAYS_OUT) + 0.5
    cos, turn = np.sqrt(1 - i / RAYS_OUT), i * np.pi * (3.0 - np.sqrt(5.0))
    sin = np.sqrt(1 - cos * cos)
    side = np.where(np.abs(up[:, 2:]) < 0.9, np.cross(up, (0.0, 0.0, 1.0)), np.cross(up, (1.0, 0.0, 0.0)))
    side = side / np.linalg.norm(side, axis=1, keepdims=True)
    other = np.cross(up, side)
    ways = (sin * np.cos(turn))[None, :, None] * side[:, None] + (sin * np.sin(turn))[None, :, None] * other[:, None]
    return (ways + cos[None, :, None] * up[:, None]).reshape(-1, 3)


def _light_table() -> tuple[np.ndarray, np.ndarray]:
    """Light from the whole sky on a plane that leans, by the upward part of its normal; 1 = lying flat."""
    ups = np.linspace(-1, 1, 41)
    heights = (np.arange(60) + 0.5) / 60 * np.pi / 2
    around = (np.arange(120) + 0.5) / 120 * 2 * np.pi
    h, a = np.meshgrid(heights, around)
    way = np.stack((np.cos(h) * np.cos(a), np.cos(h) * np.sin(a), np.sin(h)))
    weight = (1 + 2 * np.sin(h)) / 3 * np.cos(h) * (np.pi / 2 / 60) * (2 * np.pi / 120)
    out = [float((np.maximum(np.sqrt(max(0, 1 - u * u)) * way[0] + u * way[2], 0) * weight).sum()) / SKY for u in ups]
    return ups, np.array(out)


_TABLE = _light_table()


def light_on(up: np.ndarray, ground: float) -> np.ndarray:
    """Light on an outside surface that nothing shades, in parts of that on open flat ground. up: of its normal."""
    return np.interp(up, *_TABLE) + ground * (1 - np.asarray(up)) / 2


def let_in(cos: np.ndarray, straight: float) -> np.ndarray:
    """What glass lets through at a slant, of the light that falls on it; straight: what it lets through straight on.
    The glass of Radiance, refraction 1.52 (https://floyd.lbl.gov/radiance/refer/ray.html)."""
    if straight >= 1.0:  # an open hole
        return np.ones_like(cos)
    n, one = 1.52, np.clip(cos, 1e-4, 1)
    inner = (np.sqrt(0.8402528435 + 0.0072522239 * straight**2) - 0.9166530661) / 0.0036261119 / straight
    two = np.sqrt(1 - (1 - one**2) / n**2)
    through = inner ** (1 / two)
    out = 0.0
    for r in (((one - n * two) / (one + n * two)) ** 2, ((n * one - two) / (n * one + two)) ** 2):
        out = out + (1 - r) ** 2 * through / (1 - (r * through) ** 2) / 2
    return out


def pieces(polygon, size: float) -> tuple[np.ndarray, np.ndarray]:
    """(middles, sizes) of small pieces of a polygon in its own plane."""
    points, sizes = [], []
    for part in shapely.get_parts(polygon):
        x0, z0, x1, z1 = part.bounds
        nx, nz = (max(1, int(np.ceil((b - a) / size - 1e-9))) for a, b in ((x0, x1), (z0, z1)))
        for again in range(4):  # a thin leaning piece may slip between the points
            x, z = np.meshgrid(x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx, z0 + (np.arange(nz) + 0.5) * (z1 - z0) / nz)
            inside = shapely.contains_xy(part, x.ravel(), z.ravel())
            if inside.any():
                break
            nx, nz = nx * 2, nz * 2
        found = np.stack((x.ravel(), z.ravel()), 1)[inside]
        if not len(found):
            found = np.array(part.representative_point().coords)
        points.append(found)
        sizes.append(np.full(len(found), part.area / len(found)))
    if not points:
        return np.zeros((0, 2)), np.zeros(0)
    return np.concatenate(points), np.concatenate(sizes)


def rectangle(corner, along, up, out, size: float = 0.15, **more) -> Glass:
    """Glass from its lower corner and its two sides."""
    corner, along, up = (np.asarray(v, float) for v in (corner, along, up))
    wide, high = np.linalg.norm(along), np.linalg.norm(up)
    at, sizes = pieces(shapely.box(0, 0, wide, high), size)
    return Glass(corner + at[:, :1] * along / wide + at[:, 1:] * up / high, sizes, np.asarray(out, float), **more)


def _inner(room: Room, margin: float):
    """The part of the floor that is measured: a strip along the walls is left out, narrower in a narrow room."""
    while margin > 0.05:
        inner = room.outline.buffer(-margin, join_style="mitre")
        if not inner.is_empty:
            return inner
        margin /= 2
    return room.outline


def grid(room: Room, setup: Setup) -> tuple[np.ndarray, float]:
    """(the points of a room, the m2 they stand for): a net turned as the longest wall. Each stands for as much floor."""
    inner = _inner(room, setup.margin)
    ring = np.asarray(room.outline.exterior.coords)[:, :2]
    sides = np.diff(ring, axis=0)
    long = sides[np.argmax(np.linalg.norm(sides, axis=1))]
    along = long / np.linalg.norm(long)
    turn = np.array((along, (-along[1], along[0])))
    flat = shapely.transform(inner, lambda c: c @ turn.T)
    x0, y0, x1, y1 = flat.bounds
    step = max(setup.spacing, np.sqrt(inner.area / setup.most_points))
    nx, ny = max(1, int(np.ceil((x1 - x0) / step - 1e-6))), max(1, int(np.ceil((y1 - y0) / step - 1e-6)))
    x, y = np.meshgrid(x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx, y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny)
    x, y = x.ravel(), y.ravel()
    at = np.stack((x, y), 1)[shapely.intersects_xy(flat, x, y)]
    if not len(at):
        at = np.array(flat.representative_point().coords)
    at = at @ turn
    return np.column_stack((at, np.full(len(at), room.floor + setup.height))), float(inner.area)


def direct(
    points: np.ndarray, glass: list[Glass], around: Surroundings, up=(0.0, 0.0, 1.0)
) -> tuple[np.ndarray, np.ndarray]:
    """(sky, outside) at each point, on a plane facing `up`: one way for all, or one for each."""
    setup, up = around.setup, np.broadcast_to(np.asarray(up, float), points.shape)
    sky, outside = np.zeros(len(points)), np.zeros(len(points))
    for pane in glass:
        near = around.between(points, pane.points)
        n, straight = len(pane.points), setup.glass if pane.through is None else pane.through
        for part in np.array_split(np.arange(len(points)), max(1, len(points) * n // 200_000)):
            way = pane.points[None] - points[part][:, None]
            far = np.linalg.norm(way, axis=2)
            way = way / np.maximum(far, 1e-9)[..., None]
            on_plane, on_glass = np.einsum("ijk,ik->ij", way, up[part]), way @ pane.out
            who, piece = np.nonzero((on_plane > 0) & (on_glass > 1e-6) & (far > 1e-3))
            if not len(who):
                continue
            d, r, cos = way[who, piece], far[who, piece], on_glass[who, piece]
            start = points[part][who]
            free = near.is_free(start, d, r - 1e-3)
            who, piece, d, r, cos = who[free], piece[free], d[free], r[free], cos[free]
            weight = pane.sizes[piece] * cos * on_plane[who, piece] / (r * r) / SKY
            weight *= let_in(cos, straight) * setup.dirt * pane.share
            weight *= around.let_through(points[part][who], d, pane.owner, r - 0.05)
            a, b = around.seen(pane.points[piece] + d * 1e-3, d, pane.owner)
            np.add.at(sky, part[who], a * weight)
            np.add.at(outside, part[who], b * weight)
    return sky, outside


@dataclass
class Patches:
    """The inside of a room, piece by piece."""

    points: np.ndarray
    faces: np.ndarray  # which way they face, into the room
    sizes: np.ndarray
    shine: np.ndarray


def patches(room: Room, setup: Setup) -> Patches:
    points, faces, sizes, shine = [], [], [], []
    flat, areas = pieces(room.outline, max(0.4, float(np.sqrt(room.outline.area / 36))))
    for height, way, back in ((room.floor, 1.0, setup.floor), (room.floor + room.height, -1.0, setup.ceiling)):
        points.append(np.column_stack((flat, np.full(len(flat), height + way * 0.01))))
        faces.append(np.tile((0.0, 0.0, way), (len(flat), 1)))
        sizes.append(areas)
        shine.append(np.full(len(flat), back))
    size = max(0.5, room.outline.length / 32)
    levels = max(2, int(np.ceil(room.height / 0.8)))
    outline = shapely.geometry.polygon.orient(room.outline)
    for ring in (outline.exterior, *outline.interiors):
        corners = np.asarray(ring.coords)[:, :2]
        for a, b in zip(corners[:-1], corners[1:]):
            long = float(np.linalg.norm(b - a))
            if long < 0.02:
                continue
            into = np.array((-(b - a)[1], (b - a)[0], 0.0)) / long
            n = max(1, int(np.ceil(long / size)))
            at, up = np.meshgrid((np.arange(n) + 0.5) / n, (np.arange(levels) + 0.5) / levels * room.height)
            on = a + at.reshape(-1, 1) * (b - a)
            points.append(np.column_stack((on, room.floor + up.ravel())) + into * 0.01)
            faces.append(np.tile(into, (len(on), 1)))
            sizes.append(np.full(len(on), long * room.height / len(on)))
            # the window's own wall throws back less: its glass is counted evenly over it
            glass = sum(g.area for g in room.glass if g.out @ into < -0.9 and _is_behind(g, a, into))
            part = min(1.0, glass / (long * room.height))
            shine.append(np.full(len(on), setup.walls * (1 - part) + setup.pane * part))
    return Patches(*(np.concatenate(x) for x in (points, faces, sizes, shine)))


def _is_behind(pane: Glass, corner: np.ndarray, into: np.ndarray) -> bool:
    return -1.5 < float((pane.points.mean(0)[:2] - corner) @ into[:2]) < 0.1


def _seen(points: np.ndarray, faces: np.ndarray, p: Patches, outline) -> np.ndarray:
    """What part of all that each point sees is taken up by each patch. The parts add up to one: a room is closed."""
    way = p.points[None] - points[:, None]
    square = np.maximum(np.einsum("ijk,ijk->ij", way, way), 1e-4)
    here = np.einsum("ijk,ik->ij", way, faces)
    there = -np.einsum("ijk,jk->ij", way, p.faces)
    part = np.where((here > 0) & (there > 0), here * there * p.sizes / (square * square), 0.0)
    if outline.area < 0.98 * outline.convex_hull.area:  # not round a corner
        i, j = np.nonzero(part)
        lines = shapely.linestrings(np.stack((points[i, :2], p.points[j, :2]), 1))
        wide = outline.buffer(0.02, join_style="mitre")
        shapely.prepare(wide)
        part[i, j] *= shapely.covers(wide, lines)
    return part / np.maximum(part.sum(1, keepdims=True), 1e-12)


def inside(room: Room, around: Surroundings, points: np.ndarray) -> np.ndarray:
    """The light at each point that floor, walls and ceiling throw back."""
    glass = room.glass + room.beside
    if not glass:
        return np.zeros(len(points))
    p = patches(room, around.setup)
    first = sum(direct(p.points, [g.coarse() for g in glass], around, p.faces))
    seen = _seen(p.points, p.faces, p, room.outline)
    light = first
    for _ in range(around.setup.times - 1):
        light = first + seen @ (light * p.shine)
    up = np.tile((0.0, 0.0, 1.0), (len(points), 1))
    return _seen(points, up, p, room.outline) @ (light * p.shine)


def work_out(room: Room, around: Surroundings, points: np.ndarray | None = None) -> Result:
    measured = 0.0
    if points is None:
        points, measured = grid(room, around.setup)
    sky, outside = direct(points, room.glass + room.beside, around)
    return Result(points, sky, outside, inside(room, around, points), measured)


def main_wall(room: Room) -> np.ndarray | None:
    """Which way most of the glass faces, in plan."""
    ways: list[list] = []
    for pane in room.glass:
        flat = pane.out[:2]
        if (size := np.linalg.norm(flat)) < 0.3:
            continue
        flat = flat / size
        for known in ways:
            if known[0] @ flat > 0.95:
                known[1] += pane.area
                break
        else:
            ways.append([flat, pane.area])
    return max(ways, key=lambda w: w[1])[0] if ways else None


def deep_points(room: Room, height: float, from_wall: float = 1.0) -> np.ndarray:
    """The points halfway into the room, seen from the wall with most glass, `from_wall` from either side wall. One, in
    the middle, when the room is too narrow for two. None without windows in walls."""
    out = main_wall(room)
    if out is None:
        return np.zeros((0, 3))
    turn = np.array(((-out[1], out[0]), -out))  # along the wall, into the room
    flat = shapely.transform(room.outline, lambda c: c @ turn.T)
    x0, y0, x1, y1 = flat.bounds
    half = (y0 + y1) / 2
    cut = flat.intersection(shapely.LineString([(x0 - 1, half), (x1 + 1, half)]))
    parts = [p for p in shapely.get_parts(cut) if p.length > 0.05]
    if not parts:
        return np.zeros((0, 3))
    a, _y, b, _y = max(parts, key=lambda p: p.length).bounds
    xs = [(a + b) / 2] if b - a <= 2 * from_wall else [a + from_wall, b - from_wall]
    at = np.array([(x, half) for x in xs]) @ turn
    return np.column_stack((at, np.full(len(at), room.floor + height)))
