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
"""The upper edges of floors, stairs and ramps as lines for a railing (fork, 2026-12-31). No IFC: it reads meshes, so
linked models and imported objects work too."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

SAME = 0.02  # metres: ends this close are one point
REACH = 20  # pixels from the pointer


@dataclass
class Side:
    """One side of the line, in metres, with what one stands on to the left."""

    a: tuple
    b: tuple
    step: list | None = None  # [riser, going] in mm on a stair
    key: tuple = field(default=())

    def __post_init__(self):
        self.key = tuple(round(c, 2) for c in (*self.a, *self.b))


class Edges:
    """The edges round the upward faces of an object."""

    def __init__(self, obj, depsgraph):
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            self._read(mesh, np.array(obj.matrix_world))
        finally:
            evaluated.to_mesh_clear()

    def _read(self, mesh, matrix) -> None:
        self.a = self.b = np.zeros((0, 3))
        count, faces, corners = len(mesh.vertices), len(mesh.polygons), len(mesh.loops)
        if not count or not faces:
            return
        points = np.empty(count * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        points = points.reshape(-1, 3).astype(float) @ matrix[:3, :3].T + matrix[:3, 3]
        normals, centres = np.empty(faces * 3, dtype=np.float32), np.empty(faces * 3, dtype=np.float32)
        mesh.polygons.foreach_get("normal", normals)
        mesh.polygons.foreach_get("center", centres)
        turned = normals.reshape(-1, 3) @ np.linalg.inv(matrix[:3, :3])
        turned /= np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-9)
        up = turned[:, 2] > 0.7
        total = np.empty(faces, dtype=np.int32)
        mesh.polygons.foreach_get("loop_total", total)
        edge_of, corner = np.empty(corners, dtype=np.int32), np.empty(corners, dtype=np.int32)
        mesh.loops.foreach_get("edge_index", edge_of)
        mesh.loops.foreach_get("vertex_index", corner)
        face_of = np.repeat(np.arange(faces), total)
        mine = up[face_of]
        # equal places are one point: some meshes have loose faces
        spots, one = np.unique(np.round(points, 4), axis=0, return_inverse=True)
        one = one.reshape(-1)
        start = np.cumsum(total) - total
        after = np.arange(corners) + 1
        after[start + total - 1] = start
        v0, v1 = one[corner[mine]], one[corner[after[mine]]]
        low, high = np.minimum(v0, v1), np.maximum(v0, v1)
        _keys, first, times = np.unique(low * len(spots) + high, return_index=True, return_counts=True)
        rim = first[times == 1]
        # a face seen from above goes round against the clock, so it lies to the left of its edges
        self.a, self.b = spots[v0[rim]], spots[v1[rim]]
        flat = np.linalg.norm((self.b - self.a)[:, :2], axis=1)
        keep = flat > 0.02
        self.a, self.b = self.a[keep], self.b[keep]
        self._drop_hidden()

    def _drop_hidden(self) -> None:
        """Layers of a floor have edges too, just below the ones that are wanted."""
        best: dict = {}
        for i in np.argsort(-(self.a[:, 2] + self.b[:, 2])):
            key = tuple(np.round((*self.a[i, :2], *self.b[i, :2]), 2))
            best.setdefault(key, []).append(i)
        keep = []
        for same in best.values():
            top = None
            for i in same:
                z = self.a[i, 2]
                if top is None or top - z > 1.0:
                    keep.append(i)
                    top = z
        self.a, self.b = self.a[keep], self.b[keep]

    def near(self, x: float, y: float, matrix, width: int, height: int) -> tuple[float, int] | None:
        """(pixels away, number) of the edge nearest the pointer on the screen."""
        if not len(self.a):
            return None
        matrix = np.array(matrix)

        def on_screen(p):
            q = np.column_stack((p, np.ones(len(p)))) @ matrix.T
            w = np.where(np.abs(q[:, 3]) < 1e-9, 1e-9, q[:, 3])
            return (q[:, :2] / w[:, None] * 0.5 + 0.5) * (width, height), q[:, 2] / w, q[:, 3] > 0

        a, za, ina = on_screen(self.a)
        b, zb, inb = on_screen(self.b)
        side, mouse = b - a, np.array((x, y))
        t = np.clip(np.einsum("ij,ij->i", mouse - a, side) / np.maximum((side**2).sum(axis=1), 1e-9), 0, 1)
        far = np.linalg.norm(a + side * t[:, None] - mouse, axis=1)
        far[~(ina & inb)] = np.inf
        if far.min() > REACH:
            return None
        close = np.flatnonzero(far < far.min() + 4)
        depth = za + (zb - za) * t
        found = int(close[np.argmin(depth[close])])
        beside = self._sides_of_step(found)  # nobody wants a railing across a step
        return float(far[found]), min(beside, key=lambda i: far[i]) if beside else found

    def _sides_of_step(self, i: int) -> list[int]:
        """The edges at both ends of the front or back of a step, when they belong to a flight of stairs."""
        if self._flight(i):
            return []
        ends = np.concatenate((self.a[i][None], self.b[i][None]))
        touching = [np.linalg.norm(p[:, None] - ends[None], axis=2).min(axis=1) < SAME for p in (self.a, self.b)]
        near = [int(n) for n in np.flatnonzero(touching[0] | touching[1]) if n != i]
        return [n for n in near[:8] if self._flight(n)]

    def side(self, i: int) -> Side:
        """The whole straight side this edge belongs to; on a stair, the line along the front edges of its steps."""
        return self._flight(i) or self._straight(i)

    def _along(self, i: int):
        """(direction, edges on the same line in plan: number, start, end, height at both)."""
        a, b = self.a[i], self.b[i]
        way = (b - a)[:2] / np.linalg.norm((b - a)[:2])
        off_a = (self.a[:, :2] - a[:2]) @ (-way[1], way[0])
        off_b = (self.b[:, :2] - a[:2]) @ (-way[1], way[0])
        same = np.flatnonzero((np.abs(off_a) < 0.006) & (np.abs(off_b) < 0.006))
        s0, s1 = (self.a[same, :2] - a[:2]) @ way, (self.b[same, :2] - a[:2]) @ way
        found = [(int(n), p, q, self.a[n, 2], self.b[n, 2]) for n, p, q in zip(same, s0, s1) if q > p]
        return way, sorted(found, key=lambda f: f[1])

    def _straight(self, i: int) -> Side:
        way, found = self._along(i)
        slope = (self.b[i, 2] - self.a[i, 2]) / np.linalg.norm((self.b[i] - self.a[i])[:2])
        line = [f for f in found if abs(f[3] - self.a[i, 2] - slope * f[1]) < 0.003]
        line = [f for f in line if abs(f[4] - self.a[i, 2] - slope * f[2]) < 0.003]
        at = next(k for k, f in enumerate(line) if f[0] == i)
        first = last = at
        while first and abs(line[first - 1][2] - line[first][1]) < SAME:
            first -= 1
        while last < len(line) - 1 and abs(line[last + 1][1] - line[last][2]) < SAME:
            last += 1
        return Side(tuple(self.a[line[first][0]]), tuple(self.b[line[last][0]]))

    def _flight(self, i: int) -> Side | None:
        way, found = self._along(i)
        level = [f for f in found if abs(f[3] - f[4]) < 0.003]
        at = next((k for k, f in enumerate(level) if f[0] == i), None)
        if at is None or level[at][2] - level[at][1] > 0.6:  # a landing is a side of its own
            return None

        def follows(p, q) -> float:
            """How much q is higher than p, when it is the next step."""
            rise = q[3] - p[3]
            fits = 0.08 < abs(rise) < 0.26 and -0.08 < q[1] - p[2] < 0.05
            return rise if fits else 0.0

        run = [at]
        for step in (1, -1):
            while 0 <= (k := run[-1 if step > 0 else 0] + step) < len(level):
                pair = (level[run[-1]], level[k]) if step > 0 else (level[k], level[run[0]])
                rise = follows(*pair)
                if not rise or (len(run) > 1 and abs(rise - follows(level[run[0]], level[run[1]])) > 0.01):
                    break
                run.insert(len(run) if step > 0 else 0, k)
        if len(run) < 3:
            return None
        steps = [level[k] for k in run]
        rise = follows(steps[0], steps[1])
        fronts = [s[1] if rise > 0 else s[2] for s in steps]
        if rise < 0:
            steps, fronts = steps[::-1], fronts[::-1]
        going = abs(fronts[2] - fronts[1])
        long = steps[-1][2] - steps[-1][1] > going * 1.5  # the last one is the landing
        n = len(steps) - 1 if long else len(steps)
        riser = abs(rise)
        bottom, top = fronts[0], fronts[0] + math.copysign(n * going, rise)
        low = (*(self.a[i, :2] + way * bottom), steps[0][3])
        high = (*(self.a[i, :2] + way * top), steps[0][3] + n * riser)
        step = [riser * 1000, going * 1000]
        return Side(low, high, step) if rise > 0 else Side(high, low, step)

    def around(self, i: int) -> list[Side]:
        """Every side of the outline this edge belongs to."""
        first = self.side(i)
        out, seen = [first], {first.key}
        while math.dist(out[-1].b, first.a) > SAME and len(out) < 500:
            gaps = np.linalg.norm(self.a - out[-1].b, axis=1)
            after = self.side(int(np.argmin(gaps))) if gaps.min() < SAME else None
            if after is None or after.key in seen or math.dist(after.a, out[-1].b) > SAME:
                break
            out.append(after)
            seen.add(after.key)
        return out


def _on(side: Side, point) -> bool:
    """Is the point on the side, between its ends?"""
    a, b, p = np.array(side.a), np.array(side.b), np.array(point)
    along = b - a
    t = float((p - a) @ along) / max(float(along @ along), 1e-9)
    ends = SAME / max(float(np.linalg.norm(along)), 1e-9)
    return ends < t < 1 - ends and float(np.linalg.norm(a + along * t - p)) < SAME * 1.5


def open_for_stairs(sides: list[Side]) -> list[Side]:
    """Where a flight comes up in the middle of an edge, the edge has no railing across the stair."""
    out = []
    for side in sides:
        # with the steps to the left of a flight that goes up, the edge goes on from its top; and the other way round
        up = [s.b for s in sides if s.step and s.b[2] > s.a[2] and not side.step and _on(side, s.b)]
        down = [s.a for s in sides if s.step and s.a[2] > s.b[2] and not side.step and _on(side, s.a)]
        if down:
            out.append(Side(side.a, down[0]))
        if up:
            out.append(Side(up[0], side.b))
        if not up and not down:
            out.append(side)
    return out


def chains(sides: list[Side]) -> list[tuple[list, bool, list]]:
    """The sides joined where they meet: (points, closed, steps) for each railing."""
    left, out = open_for_stairs(sides), []
    while left:
        chain = [left.pop(0)]
        going = True
        while going:
            going = False
            for side in list(left):
                if math.dist(chain[-1].b, side.a) < SAME:
                    chain.append(side)
                elif math.dist(chain[0].a, side.b) < SAME:
                    chain.insert(0, side)
                else:
                    continue
                left.remove(side)
                going = True
        closed = len(chain) > 2 and math.dist(chain[-1].b, chain[0].a) < SAME
        points = [chain[0].a, *[s.b for s in chain]]
        out.append((points[:-1] if closed else points, closed, [s.step for s in chain]))
    return out
