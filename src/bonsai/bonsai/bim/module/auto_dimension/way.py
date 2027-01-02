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

"""What is seen of a plan along one direction: the rooms that a line crosses, and the walls at their ends."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely
import shapely.affinity

SAME = 0.004  # m: two places that are one
TOUCH = 0.03  # m: a wall's studs stand this close to those of the wall it meets
WINDOW = 2.5  # m: a fixed face goes on behind an opening in it
CLEAR = 0.3  # m from a chain to a wall that runs along it, at least
CLOSED = 0.97  # of a room's outline that has walls: it is a room of its own, and no part of a larger one


@dataclass(eq=False)
class Body:
    key: object  # what it is, for the one who asked
    fixed: bool  # or else it has studs
    outline: np.ndarray  # (N, 2, 2) pieces of what is cut
    faces: np.ndarray  # (N, 2, 2) pieces that are measured: a partition's studs
    lining: bool = False  # boards or tiles on something else: what it stands on is measured


@dataclass(eq=False)
class Room:
    key: object
    shape: object  # shapely polygon
    name: str = ""


@dataclass(eq=False)
class Stop:
    """A point of a chain: how far along it, and the piece of a face that is measured there."""

    at: float
    body: Body | None
    beside: float = 0.0  # where the face is, across the chain


def ring_of(shape) -> np.ndarray:
    ring = np.array(shape.exterior.coords)[:, :2]
    return np.stack((ring[:-1], ring[1:]), axis=1)


def in_order(stops: list[Stop]) -> list[Stop]:
    out: list[Stop] = []
    for stop in sorted(stops, key=lambda s: s.at):
        if not out or stop.at - out[-1].at >= SAME:
            out.append(stop)
    return out


def _joined(pieces: np.ndarray) -> list[tuple[float, float, float]]:
    """(s, low c, high c): a cut wall comes in triangles, and its end in as many bits."""
    out: list[list[float]] = []
    for s, a, b in sorted(pieces.tolist(), key=lambda p: (round(p[0], 3), p[1])):
        if out and abs(out[-1][0] - s) < 0.0015 and a <= out[-1][2] + 0.002:
            out[-1][2] = max(out[-1][2], b)
        else:
            out.append([s, a, b])
    return [tuple(o) for o in out]


class Way:
    """Everything seen along one direction: s along it, c across it."""

    def __init__(
        self,
        way: np.ndarray,
        bodies: list[Body],
        rooms: list[Room],
        filled: list[np.ndarray] = (),
        own: set | None = None,
        mine: set | None = None,
        shut: list[bool] = (),
        fittings: list[np.ndarray] = (),
    ):
        """filled: pieces of the doors and windows. own: the rooms, and mine: the partitions, that lie along this way or
        at right angles to it; the others are set out by another. shut: which of the rooms have walls all round.
        fittings: outlines that a line should rather not lie on"""
        self.own = set(range(len(rooms))) if own is None else own
        self.mine = set(range(len(bodies))) if mine is None else mine
        self.closed = shut
        self.way, self.side = way, np.array((-way[1], way[0]))
        self.bodies, self.rooms = bodies, rooms
        self.outline = self._square([b.outline for b in bodies])
        self.faces = self._square([b.faces for b in bodies])
        turn = (way[0], way[1], self.side[0], self.side[1], 0, 0)
        self.shapes = [shapely.affinity.affine_transform(r.shape, turn) for r in rooms]
        self.boxes = []
        for b in bodies:
            p = b.outline.reshape(-1, 2)
            self.boxes.append((*(p @ self.way).min(keepdims=True), (p @ self.way).max(), (p @ self.side).min(), (p @ self.side).max()))  # fmt: skip
        self.boxes = np.array(self.boxes, float).reshape(-1, 4)
        self.outline = self.outline[np.argsort(self.outline[:, 0])]
        self.turn = np.column_stack((self.way, self.side))  # from the paper to (s, c)
        self.walls = self._turned([b.outline for b in bodies])
        self.owner = np.repeat(np.arange(len(bodies)), [len(b.outline) for b in bodies])
        self.fills = self._turned(filled)
        self.rings = self._turned([ring_of(r.shape) for r in rooms])
        self.ringed = np.repeat(np.arange(len(rooms)), [len(r.shape.exterior.coords) - 1 for r in rooms])
        self.fitted = self._turned(fittings)
        self._spans: dict[float, list] = {}

    def _turned(self, pieces) -> np.ndarray:
        some = [p for p in pieces if len(p)]
        return np.concatenate(some) @ self.turn if some else np.zeros((0, 2, 2))

    @staticmethod
    def _crossings(edges: np.ndarray, c: float) -> tuple[np.ndarray, np.ndarray]:
        """(which edges the line at c goes through, and where)"""
        low, high = edges[:, 0, 1], edges[:, 1, 1]
        hit = np.flatnonzero((low <= c) != (high <= c))
        t = (c - low[hit]) / (high[hit] - low[hit])
        return hit, edges[hit, 0, 0] + t * (edges[hit, 1, 0] - edges[hit, 0, 0])

    def _square(self, pieces: list[np.ndarray]) -> np.ndarray:
        """(s, low c, high c, body) of the pieces at right angles to the way."""
        out = []
        for n, those in enumerate(pieces):
            if not len(those):
                continue
            step = those[:, 1] - those[:, 0]
            long = np.linalg.norm(step, axis=1)
            ok = (long > 1e-4) & (np.abs(step @ self.way) < 0.02 * long)
            s, c = those[ok].mean(axis=1) @ self.way, those[ok] @ self.side
            out += [(*one, n) for one in _joined(np.column_stack((s, c.min(axis=1), c.max(axis=1))))]
        return np.array(out, float).reshape(-1, 4)

    def spans(self, c: float) -> list[tuple[float, float, int]]:
        """Where the line at c lies inside the rooms: (from, to, room)."""
        key = round(c, 5)
        if (known := self._spans.get(key)) is None:
            hit, at = self._crossings(self.rings, c)
            order = np.lexsort((at, self.ringed[hit]))
            at, rooms = at[order], self.ringed[hit][order]
            pairs = [(float(at[i]), float(at[i + 1]), int(rooms[i])) for i in range(0, len(at) - 1, 2)]
            known = self._spans[key] = sorted(p for p in pairs if p[1] - p[0] > 0.05)
        return known

    def at_end(self, s: float, c: float, out: int) -> list[Stop] | None:
        """What stands at the end of a room: the faces that are measured there, from the room and outwards. None where
        the room is open to the next one. out: 1 or -1"""
        i, j = np.searchsorted(self.outline[:, 0], (s - 0.007, s + 0.007))
        near = self.outline[i:j]
        aside = np.maximum(np.maximum(near[:, 1] - c, c - near[:, 2]), 0.0)
        order = np.argsort(aside)
        for i in order:
            n = int(near[i, 3])
            body = self.bodies[n]
            if aside[i] > 0.02 and (body.lining or not body.fixed or aside[i] > WINDOW or not self.is_filled(s, c)):
                continue
            if body.lining:
                behind = self.boxes[n][1] if out > 0 else self.boxes[n][0]
                if abs(behind - s) > 1e-4 and (found := self.at_end(float(behind), c, out)) is not None:
                    return found
            if body.fixed:
                return [Stop(float(near[i, 0]), body, float(np.clip(c, near[i, 1], near[i, 2])))]
            return self.through(n, s, c, out)
        return None

    def room_at(self, s: float, c: float) -> int | None:
        return next((n for a, b, n in self.spans(c) if a < s < b), None)

    def is_filled(self, s: float, c: float) -> bool:
        """The line goes through a door or a window there."""
        _hit, at = self._crossings(self.fills, c)
        return bool((np.abs(at - s) < 0.5).any())

    def is_free(self, c: float, a: float, b: float) -> bool:
        """The line lies inside the rooms from a to b, and no wall is across it."""
        _hit, at = self._crossings(self.walls, c)
        if ((at > a) & (at < b)).any():
            return False
        reach = a
        for low, high, _n in self.spans(c):
            if low <= reach + 0.12:
                reach = max(reach, high)
        return reach >= b - 0.12

    def over(self, c: float, a: float, b: float) -> float:
        """Metres of the line at c from a to b that lie on kitchen cabinets, a washing machine or a shower."""
        if not len(self.fitted):
            return 0.0
        boxes = self.fitted.reshape(-1, 4, 2, 2)  # four sides each
        low, high = boxes[:, :, 0, 1], boxes[:, :, 1, 1]
        hit = (low <= c) != (high <= c)
        t = np.where(hit, (c - low) / np.where(hit, high - low, 1.0), 0.0)
        at = boxes[:, :, 0, 0] + t * (boxes[:, :, 1, 0] - boxes[:, :, 0, 0])
        first, last = np.where(hit, at, np.inf).min(axis=1), np.where(hit, at, -np.inf).max(axis=1)
        covered = np.minimum(last, b) - np.maximum(first, a)
        return float(covered[covered > 0].sum())

    def stands(self, n: int, s: float, low: float, high: float) -> bool:
        """Another wall is at the end of this one."""
        others = self.walls[self.owner != n]
        near = (others[:, :, 0].min(axis=1) < s + TOUCH) & (others[:, :, 0].max(axis=1) > s - TOUCH)
        near &= (others[:, :, 1].min(axis=1) < high + TOUCH) & (others[:, :, 1].max(axis=1) > low - TOUCH)
        if not near.any():
            return False
        edge = shapely.LineString(((s, low), (s, high)))
        return bool(shapely.dwithin(edge, shapely.multilinestrings(others[near]), TOUCH))

    def through(self, n: int, s: float, c: float, out: int) -> list[Stop]:
        """The faces of a partition's studs from s and outwards."""
        mine = self.faces[self.faces[:, 3] == n]
        far = (mine[:, 0] - s) * out
        low, high = (self.boxes[n][0] - s) * out, (self.boxes[n][1] - s) * out
        mine = mine[(far > -0.01) & (far < max(low, high) + 0.01) & (mine[:, 1] - 0.05 <= c) & (mine[:, 2] + 0.05 >= c)]
        found: dict[float, Stop] = {}
        for at, a, b, _n in mine:
            found.setdefault(round(float(at), 3), Stop(float(at), self.bodies[n], float(np.clip(c, a, b))))
        return [found[k] for k in sorted(found, reverse=out < 0)]

    def line(self, c: float, on: bool = False) -> list[tuple[list[Stop], list[int]]]:
        """The chains that a line at c would make, each with the rooms that it gives the length of: those with something
        standing at both ends. on: it goes on where one room is open to the next"""
        spans = self.spans(c)
        found, stops, rooms, open_at = [], [], [], None
        for a, b, n in spans:
            _a, low, _b, high = self.shapes[n].bounds
            clear = min(CLEAR, (high - low) / 4) - 1e-6
            left, right = self.at_end(a, c, -1), self.at_end(b, c, 1)
            goes_on = bool(stops) and left is not None and self._same(stops, left)
            if on and left is None and open_at is not None and abs(open_at - a) < 0.05 and not self.is_filled(a, c):
                goes_on = True
            if not goes_on:
                if len(stops) > 1:
                    found.append((in_order(stops), rooms))
                stops, rooms = list(left or []), []
            stops = stops + (right or [])
            if left and right and low + clear <= c <= high - clear:
                rooms.append((n, left[0].at, right[0].at))
            open_at = b if right is None else None
            if right is None and not on:
                if len(stops) > 1:
                    found.append((in_order(stops), rooms))
                stops, rooms = [], []
        if len(stops) > 1:
            found.append((in_order(stops), rooms))
        return found

    @staticmethod
    def _same(stops: list[Stop], left: list[Stop]) -> bool:
        """One room ends where the next one begins: at the same wall."""
        last = stops[-1]
        return any(abs(last.at - s.at) < SAME or last.body is s.body and not s.body.fixed for s in left)

    def clear(self, c: float, a: float, b: float) -> float:
        """Metres from a line to the nearest wall that runs along it, between two places on it."""
        if not hasattr(self, "_along"):
            out = []
            for body in self.bodies:
                step = body.outline[:, 1] - body.outline[:, 0]
                long = np.linalg.norm(step, axis=1)
                ok = (long > 0.05) & (np.abs(step @ self.side) < 0.02 * long)
                s, t = body.outline[ok] @ self.way, body.outline[ok].mean(axis=1) @ self.side
                out.append(np.column_stack((s.min(axis=1), s.max(axis=1), t)))
            self._along = np.concatenate(out) if out else np.zeros((0, 3))
        near = self._along[(self._along[:, 0] < b) & (self._along[:, 1] > a)]
        return float(np.abs(near[:, 2] - c).min()) if len(near) else np.inf


def closed(shape, walls: np.ndarray, fills: np.ndarray) -> bool:
    """Walls and doors all round a room. A kitchen that is open to the living room isn't shut."""
    ring = shape.exterior
    points = shapely.get_coordinates(shapely.line_interpolate_point(ring, np.arange(0.05, ring.length, 0.1)))
    there = (distances(points, walls) < 0.03) | (distances(points, fills) < 0.5)
    return float(there.mean()) >= CLOSED


def distances(points: np.ndarray, pieces: np.ndarray) -> np.ndarray:
    """Metres from each point to the nearest piece, where one is nearer than half a metre."""
    low, high = points.min(axis=0) - 0.5, points.max(axis=0) + 0.5
    pieces = pieces[((pieces.max(axis=1) > low) & (pieces.min(axis=1) < high)).all(axis=1)]
    if not len(pieces):
        return np.full(len(points), np.inf)
    start, step = pieces[:, 0], pieces[:, 1] - pieces[:, 0]
    along = np.einsum("pij,ij->pi", points[:, None] - start, step) / np.maximum((step**2).sum(axis=1), 1e-12)
    nearest = start + np.clip(along, 0, 1)[:, :, None] * step
    return np.sqrt(((points[:, None] - nearest) ** 2).sum(axis=2)).min(axis=1)
