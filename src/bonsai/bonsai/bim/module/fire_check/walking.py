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
"""Walking distance to an escape door, measured as the rules measure it. No Blender and no IFC here.

Every change of direction is at a right angle, so that furniture has room (in Sweden BFS 2024:7 7 kap. 19-20 §§). The way is therefore made of steps
along two directions at right angles (the building's own), on a grid laid over the rooms. Rooms join only through doors and openings, or where they
touch. Stairs: some times the height, nothing for the run; how many times is the rule set's (4 in Sweden, 7 kap. 22 §).

The part with only one way to go (sammanfallande väg): two ways to two doors may run together until they must part. On a grid of right angles the
longest such common part of the shortest ways from p to A and B is (pA + pB - AB) / 2."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely import affinity

STEP = 0.1  # m
MOST_CELLS = 1_500_000  # per storey of one compartment: a bigger one gets a coarser grid
FAR = np.iinfo(np.int32).max // 4


@dataclass
class Area:
    """A room."""

    key: object
    outline: shapely.Polygon
    level: int = 0


@dataclass
class Passage:
    """A door or an opening between two rooms of the same storey: the hole through the wall."""

    a: object
    b: object
    shape: shapely.Polygon


@dataclass
class Flight:
    """A stair: from a point on one storey to a point on another."""

    low: tuple[float, float]
    high: tuple[float, float]
    low_level: int
    high_level: int
    height: float


@dataclass
class Exit:
    """A door that leads out, seen from the room inside."""

    key: object
    room: object
    shape: shapely.Polygon
    group: object = None
    """Doors with the same group are not independent: they lead to the same stairwell. None: straight to the open."""


@dataclass
class Way:
    total: float = math.inf
    shared: float = math.inf
    """The part with only one way to go. The whole way when there is only one door."""
    exit: object = None
    points: dict[int, list[tuple[float, float]]] = field(default_factory=dict)
    """level -> the corners of the longest way on that storey, from the room towards the exit."""

    @property
    def found(self) -> bool:
        return math.isfinite(self.total)


def main_direction(outlines) -> float:
    """The angle (radians, 0 to 90°) most of the walls run along."""
    sums: dict[int, list[float]] = {}
    for outline in outlines:
        p = np.asarray(outline.exterior.coords)[:, :2]
        d = np.diff(p, axis=0)
        length = np.hypot(d[:, 0], d[:, 1])
        angle = np.degrees(np.arctan2(d[:, 1], d[:, 0])) % 90.0
        for a, size in zip(angle, length):
            for bin_ in (int(a) % 90, int(a + 0.5) % 90):
                found = sums.setdefault(bin_, [0.0, 0.0])
                found[0] += size
                found[1] += size * ((a - bin_ + 45) % 90 - 45)
    if not sums:
        return 0.0
    bin_, (size, off) = max(sums.items(), key=lambda s: (round(s[1][0], 6), -s[0]))
    return math.radians((bin_ + (off / size if size else 0.0)) % 90.0)


class Plan:
    """The rooms of one compartment, ready to walk in."""

    def __init__(self, rooms: list[Area], passages=(), flights=(), angle: float | None = None, step: float = STEP, stairs: float = 4.0):  # fmt: skip
        rooms = [r for r in rooms if r.outline is not None and not r.outline.is_empty]
        if not rooms:
            raise ValueError("No rooms to walk in")
        self.angle = main_direction([r.outline for r in rooms]) if angle is None else angle
        self.rooms = {r.key: i + 1 for i, r in enumerate(rooms)}
        self.keys = [None] + [r.key for r in rooms]
        self.levels = [None] + [r.level for r in rooms]
        turned = [self._turn(r.outline) for r in rooms]
        self._outlines = [None, *turned]
        bounds = np.array([o.bounds for o in turned])
        self.x0, self.y0 = bounds[:, 0].min() - 0.5, bounds[:, 1].min() - 0.5
        size = bounds[:, 2].max() + 0.5 - self.x0, bounds[:, 3].max() + 0.5 - self.y0
        self.step = max(step, math.sqrt(size[0] * size[1] / MOST_CELLS))
        self.width, self.height = (int(math.ceil(s / self.step)) + 1 for s in size)
        self.level_no = {level: i for i, level in enumerate(sorted({r.level for r in rooms}))}
        self.label = np.zeros((len(self.level_no), self.height, self.width), np.int32)
        for i, outline in enumerate(turned, 1):
            self._paint(self.level_no[rooms[i - 1].level], outline, i)
        self._joined: dict[int, set] = {}
        self._passages(passages, len(rooms) + 1)
        self._doors_open()
        self.stairs = stairs
        self.links = self._stairs(flights)

    # --- the grid

    def _turn(self, shape):
        return affinity.rotate(shape, -self.angle, origin=(0, 0), use_radians=True)

    def _back(self, x, y) -> tuple[float, float]:
        c, s = math.cos(self.angle), math.sin(self.angle)
        return float(x * c - y * s), float(x * s + y * c)

    def _paint(self, level: int, shape, value: int, over: bool = True) -> None:
        x0, y0, x1, y1 = shape.bounds
        i0, i1 = max(int((x0 - self.x0) / self.step) - 1, 0), min(int((x1 - self.x0) / self.step) + 2, self.width)
        j0, j1 = max(int((y0 - self.y0) / self.step) - 1, 0), min(int((y1 - self.y0) / self.step) + 2, self.height)
        if i1 <= i0 or j1 <= j0:
            return
        xs, ys = np.meshgrid(self.x0 + (np.arange(i0, i1) + 0.5) * self.step, self.y0 + (np.arange(j0, j1) + 0.5) * self.step)  # fmt: skip
        inside = shapely.contains_xy(shape, xs, ys)
        part = self.label[level, j0:j1, i0:i1]
        part[inside if over else inside & (part == 0)] = value

    def _passages(self, passages, value: int) -> None:
        for p in passages:
            a, b = self.rooms.get(p.a), self.rooms.get(p.b)
            if a is None or b is None or a == b or self.levels[a] != self.levels[b]:
                continue
            # wide enough for the grid also in a turned wall, and a little into the rooms on both sides
            self._paint(self.level_no[self.levels[a]], self._turn(p.shape).buffer(self.step * 0.75), value, over=False)
            self._joined[value] = {a, b}
            value += 1

    def _doors_open(self) -> None:
        """Between which neighbouring cells one can step: right[...] to x + 1, up[...] to y + 1."""
        self.right = self._steps(self.label[:, :, :-1], self.label[:, :, 1:], 0)
        self.up = self._steps(self.label[:, :-1, :], self.label[:, 1:, :], 1)

    def _steps(self, here, there, axis: int):
        free = (here == there) & (here > 0)
        ask = np.argwhere((here != there) & (here > 0) & (there > 0))
        if not len(ask):
            return free
        first, second = here[tuple(ask.T)], there[tuple(ask.T)]
        pairs, which = np.unique(np.column_stack((np.minimum(first, second), np.maximum(first, second))), axis=0, return_inverse=True)  # fmt: skip
        which = which.ravel()
        for k, (a, b) in enumerate(pairs.tolist()):
            mine = ask[which == k]
            if a in self._joined or b in self._joined:
                ok = b in self._joined.get(a, ()) or a in self._joined.get(b, ())
            elif self._outlines[a].distance(self._outlines[b]) >= 0.03:
                ok = False
            else:  # two rooms without a wall between: the step must lie in them all the way
                both = self._outlines[a].buffer(0.02).union(self._outlines[b].buffer(0.02))
                shapely.prepare(both)
                start = np.column_stack((self.x0 + (mine[:, 2] + 0.5) * self.step, self.y0 + (mine[:, 1] + 0.5) * self.step))  # fmt: skip
                end = start + ((self.step, 0.0) if axis == 0 else (0.0, self.step))
                ok = shapely.covers(both, shapely.linestrings(np.stack([start, end], axis=1)))
            free[tuple(mine.T)] = ok
        return free

    def _near(self, level: int, x: float, y: float, most: float = 1.5):
        """The walkable cell nearest to a point given in the model's directions."""
        p = self._turn(shapely.Point(x, y))
        i, j = (p.x - self.x0) / self.step - 0.5, (p.y - self.y0) / self.step - 0.5
        k = self.level_no[level]
        r = int(most / self.step) + 1
        i0, j0 = max(int(i) - r, 0), max(int(j) - r, 0)
        cells = np.argwhere(self.label[k, j0 : int(j) + r + 2, i0 : int(i) + r + 2] > 0)
        if not len(cells):
            return None
        far = np.hypot(cells[:, 0] + j0 - j, cells[:, 1] + i0 - i)
        best = int(far.argmin())
        if far[best] * self.step > most:
            return None
        return k, int(cells[best][0]) + j0, int(cells[best][1]) + i0

    def _stairs(self, flights) -> list:
        out = []
        for f in flights:
            if f.low_level not in self.level_no or f.high_level not in self.level_no:
                continue
            low, high = self._near(f.low_level, *f.low), self._near(f.high_level, *f.high)
            if low and high:
                out.append((low, high, max(int(round(self.stairs * f.height / self.step)), 1)))
        return out

    # --- walking

    def _cells_of(self, exit: Exit):
        """The cells inside the room at an exit door."""
        room = self.rooms.get(exit.room)
        if room is None:
            return np.empty((0, 3), int)
        level = self.level_no[self.levels[room]]
        shape = self._turn(exit.shape)
        for reach in (1.1, 2.1, 4.1):
            zone = shape.buffer(reach * self.step)
            j, i = np.nonzero(self.label[level] == room)
            near = shapely.contains_xy(zone, self.x0 + (i + 0.5) * self.step, self.y0 + (j + 0.5) * self.step)
            if near.any():
                return np.column_stack((np.full(near.sum(), level), j[near], i[near]))
        return np.empty((0, 3), int)

    def distances(self, seeds) -> np.ndarray:
        """Steps from the nearest seed to every cell."""
        shape = self.label.shape
        dist = np.full(self.label.size, FAR, np.int32)
        if not hasattr(self, "_flat"):  # may one step from here in each of the four directions
            right, up = np.zeros(shape, bool), np.zeros(shape, bool)
            left, down = np.zeros(shape, bool), np.zeros(shape, bool)
            right[:, :, :-1] = left[:, :, 1:] = self.right
            up[:, :-1, :] = down[:, 1:, :] = self.up
            self._flat = ((1, right.ravel()), (-1, left.ravel()), (self.width, up.ravel()), (-self.width, down.ravel()))
        links: dict[int, list] = {}
        for low, high, cost in self.links:
            a, b = (int(np.ravel_multi_index(c, shape)) for c in (low, high))
            links.setdefault(a, []).append((b, cost))
            links.setdefault(b, []).append((a, cost))
        waiting: dict[int, list[int]] = {}
        front = np.ravel_multi_index(np.asarray(seeds).T, shape) if len(seeds) else np.empty(0, np.int64)
        t = 0
        while True:
            if t in waiting:
                front = np.concatenate([front, np.array(waiting.pop(t), np.int64)])
            front = np.unique(front[dist[front] > t])
            if len(front):
                dist[front] = t
                for cell in links:
                    if dist[cell] == t:
                        for other, cost in links[cell]:
                            waiting.setdefault(t + cost, []).append(other)
                front = np.concatenate([front[free[front]] + step for step, free in self._flat])
                t += 1
            elif waiting:
                t = min(waiting)
            else:
                return dist.reshape(shape)

    def fields(self, exits: list[Exit], far_enough: float = 5.0):
        """(the exits that can be reached with their cells, steps from each, steps to the nearest, steps with only one way to go), the last two for
        every cell of the grid. None when there is no exit. far_enough: doors closer than this are not independent."""
        cells = [(e, self._cells_of(e)) for e in exits]
        cells = [(e, c) for e, c in cells if len(c)]
        if not cells:
            return None
        each = [self.distances(c) for _e, c in cells]
        nearest = np.min(each, axis=0)
        shared = np.full(self.label.shape, FAR, float)
        for a in range(len(cells)):
            for b in range(a + 1, len(cells)):
                first, second = cells[a][0], cells[b][0]
                if first.group is not None and first.group == second.group:
                    continue
                # doors on different storeys are always far enough apart
                same_storey = self.levels[self.rooms[first.room]] == self.levels[self.rooms[second.room]]
                if same_storey and first.shape.centroid.distance(second.shape.centroid) < far_enough:
                    continue
                between = int(each[a][tuple(cells[b][1].T)].min())
                if between >= FAR:
                    continue
                both = (each[a] < FAR) & (each[b] < FAR)
                part = np.where(both, (each[a].astype(float) + each[b] - between) / 2.0, FAR)
                shared = np.minimum(shared, np.maximum(part, 0.0))
        shared = np.where(shared < FAR, shared, nearest.astype(float))
        return cells, each, nearest, shared

    def ways(self, exits: list[Exit], far_enough: float = 5.0) -> dict[object, Way]:
        """For every room the way from its worst point: longest to the nearest door, and longest with only one way to go
        (the two worst points need not be the same)."""
        out = {key: Way() for key in self.keys[1:]}
        found = self.fields(exits, far_enough)
        if found is None:
            return out
        cells, each, nearest, shared = found
        for key, no in self.rooms.items():
            mine = (self.label == no) & (nearest < FAR)
            if not mine.any():
                continue
            at = np.unravel_index(int(np.where(mine, nearest, -1).argmax()), nearest.shape)
            way = out[key]
            # half a cell at each end: from the corner of the room to the door
            way.total = round((int(nearest[at]) + 1) * self.step, 2)
            way.shared = round(min(float(shared[mine].max()) + 1, nearest[at] + 1) * self.step, 2)
            best = min(range(len(cells)), key=lambda k: each[k][at])
            way.exit = cells[best][0].key
            way.points = self._line(each[best], at)
        return out

    def _line(self, dist, at) -> dict[int, list[tuple[float, float]]]:
        """The way down to the door from a cell, with as few corners as it can."""
        jumps: dict = {}
        for low, high, cost in self.links:
            jumps.setdefault(low, []).append((high, cost))
            jumps.setdefault(high, []).append((low, cost))
        here, last, cells = tuple(int(c) for c in at), None, [tuple(int(c) for c in at)]
        names = {no: level for level, no in self.level_no.items()}
        while dist[here] > 0:
            k, j, i = here
            now, nexts = dist[here], []
            if i + 1 < self.width and self.right[k, j, i] and dist[k, j, i + 1] == now - 1:
                nexts.append(((k, j, i + 1), "x"))
            if i > 0 and self.right[k, j, i - 1] and dist[k, j, i - 1] == now - 1:
                nexts.append(((k, j, i - 1), "-x"))
            if j + 1 < self.height and self.up[k, j, i] and dist[k, j + 1, i] == now - 1:
                nexts.append(((k, j + 1, i), "y"))
            if j > 0 and self.up[k, j - 1, i] and dist[k, j - 1, i] == now - 1:
                nexts.append(((k, j - 1, i), "-y"))
            for other, cost in jumps.get(here, ()):
                if dist[other] == now - cost:
                    nexts.insert(0, (other, "stair"))
            if not nexts:
                break
            here, last = next((s for s in nexts if s[1] == last), nexts[0])
            cells.append(here)
        out: dict[int, list] = {}
        for k, j, i in cells:
            out.setdefault(names[k], []).append((self.x0 + (i + 0.5) * self.step, self.y0 + (j + 0.5) * self.step))
        return {level: [self._back(*p) for p in _corners(line)] for level, line in out.items()}


def _corners(line: list) -> list:
    out = line[:1]
    for before, p, after in zip(line, line[1:], line[2:]):
        if abs((p[0] - before[0]) * (after[1] - p[1]) - (p[1] - before[1]) * (after[0] - p[0])) > 1e-9:
            out.append(p)
    return out + line[-1:] if len(line) > 1 else out


def length_of(points: dict[int, list[tuple[float, float]]]) -> float:
    return sum(math.dist(a, b) for line in points.values() for a, b in zip(line, line[1:]))
