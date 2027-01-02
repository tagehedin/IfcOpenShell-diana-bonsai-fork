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
from mathutils import Vector
from mathutils.bvhtree import BVHTree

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
    """The edges round the upward faces of an object, or of several that are one stair. `rests`: the heights of its
    landings and of the floor it leads to, in metres, where they are known: a flight has arrived there."""

    def __init__(self, obj, depsgraph, more=(), rests=()):
        self.rests, found = rests, []
        every = [obj, *(m for m in more if m != obj)]
        self.parts = len(every)
        trees = {o: BVHTree.FromObject(o, depsgraph) for o in every} if len(every) > 1 else {}
        for one in every:
            self.others = [(o.matrix_world.inverted(), tree) for o, tree in trees.items() if o != one]
            evaluated = one.evaluated_get(depsgraph)
            mesh = evaluated.to_mesh()
            try:
                self._read(mesh, np.array(one.matrix_world))
            finally:
                evaluated.to_mesh_clear()
            found.append((self.a, self.b))
        if len(found) > 1:
            self.a, self.b = (np.concatenate([f[k] for f in found]) for k in (0, 1))
            self._join()
        self._drop_hidden()

    def _join(self, near: float = 0.015) -> None:
        """Where a flight meets a landing at the same height, one walks on: the edges between them go. `near`: as wide
        as the joint between them can be, in metres. Sides are also cut where the next flight begins."""
        a, b = [], []
        ends = np.concatenate((self.a, self.b))
        for p, q in zip(self.a, self.b):
            way = q - p
            long = float(np.linalg.norm(way))
            along = (ends - p) @ way / long
            aside = np.linalg.norm((ends - p - np.outer(along / long, way))[:, :2], axis=1)
            high = np.abs(ends[:, 2] - p[2] - way[2] * along / long)
            meets = (aside < near) & ((high < near) | ((high > 0.08) & (high < 0.26)))
            cuts = np.sort(along[meets & (along > near) & (along < long - near)])
            cuts = cuts[np.append(True, np.diff(cuts) > near)] if len(cuts) else cuts
            points = [p, *(p + way * c / long for c in cuts), q]
            a += points[:-1]
            b += points[1:]
        a, b = np.array(a).reshape(-1, 3), np.array(b).reshape(-1, 3)
        keep = np.ones(len(a), dtype=bool)
        for i in range(len(a)):
            if keep[i]:
                back = (np.abs(a - b[i]).max(axis=1) < near) & (np.abs(b - a[i]).max(axis=1) < near) & keep
                if back.any():
                    keep[[i, int(np.argmax(back))]] = False
        self.a, self.b = a[keep], b[keep]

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
        if self.others:
            places = centres.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
            for n in np.flatnonzero(up):
                up[n] = not self._is_covered(places[n])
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
        mine &= ~self._strips(spots, one[corner], face_of, up, faces)[face_of]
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
        keep = flat > 0.005
        self.a, self.b = self.a[keep], self.b[keep]

    def _is_covered(self, place) -> bool:
        """Does another part rest on it, as a flight does on the edge of a landing?"""
        for back, tree in self.others:
            way = back.to_3x3() @ Vector((0, 0, 1))
            if tree.ray_cast(back @ Vector(place) - way * 0.002, way, 0.04)[0] is not None:
                return True
        return False

    @staticmethod
    def _strips(spots, corner, face_of, up, faces) -> np.ndarray:
        """Faces that nobody stands on: the upper sides of thin plates, such as those that close the front of a step."""
        mine = up[face_of]
        faces_of, corners = face_of[mine], corner[mine]
        label = np.arange(len(spots))
        for _ in range(60):  # faces that touch are one surface
            low = np.full(faces, len(spots))
            np.minimum.at(low, faces_of, label[corners])
            after = label.copy()
            np.minimum.at(after, corners, low[faces_of])
            if (after == label).all():
                break
            label = after
        surface = np.full(faces, len(spots))
        np.minimum.at(surface, faces_of, label[corners])
        start = np.flatnonzero(np.append(True, face_of[1:] != face_of[:-1]))
        after = np.arange(len(face_of)) + 1
        after[np.append(start[1:], len(face_of)) - 1] = start
        p, q = spots[corner], spots[corner[after]]
        area = np.abs(np.bincount(face_of, p[:, 0] * q[:, 1] - q[:, 0] * p[:, 1], minlength=faces)) / 2
        whole = np.bincount(surface, area * up, minlength=len(spots) + 1)
        least, most = np.full((len(spots) + 1, 2), np.inf), np.full((len(spots) + 1, 2), -np.inf)
        np.minimum.at(least, surface[faces_of], spots[corners][:, :2])
        np.maximum.at(most, surface[faces_of], spots[corners][:, :2])
        long = np.linalg.norm(np.where(np.isfinite(most), most - least, 1.0), axis=1)
        return (whole / np.maximum(long, 1e-9) < 0.05)[surface] & up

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

    def _is_rest(self, z: float) -> bool:
        return any(abs(z - r) < 0.02 for r in self.rests)

    def flight(self, i: int) -> list[Side]:
        """Only the flight this edge belongs to, from its first step to the landing or floor. Empty when it is none."""
        found = self._flight(i)
        return [found] if found else []

    def _flight(self, i: int) -> Side | None:
        way, found = self._along(i)
        level: list = []
        for n, start, end, za, zb in found:
            if abs(za - zb) > 0.003:
                continue
            if self.parts > 1 and level and abs(level[-1][3] - za) < 0.003 and abs(start - level[-1][2]) < SAME:
                level[-1] = (level[-1][0] + (n,), level[-1][1], end, level[-1][3], zb)  # a step and the landing
            else:
                level.append(((n,), start, end, za, zb))
        at = next((k for k, f in enumerate(level) if i in f[0]), None)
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
        if self._is_rest(steps[0][3]):  # it begins at a landing
            steps, fronts = steps[1:], fronts[1:]
            if len(steps) < 3:
                return None
        going = abs(fronts[-1] - fronts[1]) / (len(fronts) - 2)
        long = steps[-1][2] - steps[-1][1] > going * 1.5 or self._is_rest(steps[-1][3])  # the last one is the landing
        n = len(steps) - 1 if long else len(steps)
        riser = abs(steps[-1][3] - steps[0][3]) / (len(steps) - 1)
        bottom, top = fronts[0], fronts[0] + math.copysign(n * going, rise)
        low = (*(self.a[i, :2] + way * bottom), steps[0][3])
        high = (*(self.a[i, :2] + way * top), steps[0][3] + n * riser)
        step = [riser * 1000, going * 1000]
        return Side(low, high, step) if rise > 0 else Side(high, low, step)

    # ------------------------------------------------------------ a stair, all the way

    def stair(self, i: int) -> list[Side]:
        """The front edges of the steps, all the way: through landings and turns, on the side of the stair where this
        edge is. Empty when it is no stair."""
        if not (ways := [w for w in (self._climb(i, up) for up in (True, False)) if len(w) > 2]):
            return []
        treads = max(ways, key=len)
        rising = treads[0][0][2] < treads[-1][0][2]
        if not rising:  # always from the lowest step, and turned back at the end
            treads = [t[::-1] for t in treads[::-1]]
        # each tread: its outer edge from its front corner to its back
        sides: list[Side] = []
        lift = 0.0  # where two flights meet in a point the line climbs one riser more on the next step
        for k, tread in enumerate(treads):
            z = tread[0][2]
            if k + 1 < len(treads):
                after = treads[k + 1][0]
                riser = after[2] - z
                if _length(tread) < 0.001:
                    lift += riser
                    continue
                points = self._up_to(tread, after)
            elif self._is_rest(z):  # the last one is level with the floor: one has arrived
                continue
            elif len(treads) > 1:  # to the floor above, as deep as the step before
                riser = z - treads[k - 1][0][2]
                deep = float(np.linalg.norm(np.array(sides[-1].b[:2]) - sides[-1].a[:2])) if len(sides) else 0.25
                going = min(deep, _length(tread))
                points = _part(tread, going) if _length(tread) <= going * 1.5 else [tuple(tread[0])]
            if len(points) < 2:
                continue
            whole = _length(points)
            slopes = min(whole, self._going(treads, k))  # a landing: level, until one step before the next one
            level, rest = _part(points, whole - slopes), _part(points, whole - slopes, True)
            if whole - slopes > 0.1:
                sides += [Side((*p[:2], z), (*q[:2], z)) for p, q in zip(level, level[1:])]
            else:
                rest, slopes = points, whole
            at = 0.0
            for p, q in zip(rest, rest[1:]):
                more = math.dist(p[:2], q[:2])
                low, high = (z - lift + (riser + lift) * along / slopes for along in (at, at + more))
                step = [(riser + lift) * 1000, slopes * 1000, (low - z) * 1000, 0.0]
                sides.append(Side((*p[:2], low), (*q[:2], high), step))
                at += more
            lift = 0.0
        sides = _straightened(sides)
        return sides if rising else [turned(s) for s in sides[::-1]]

    def _going(self, treads: list, k: int) -> float:
        lengths = sorted(_length(t) for t in treads)
        usual = lengths[len(lengths) // 2]
        long = 1.3 if self.parts > 1 else 1.8  # landings of their own: then there are no winders
        return usual if _length(treads[k]) > usual * long else math.inf

    @staticmethod
    def _up_to(tread: list, after) -> list:
        """The tread's edge as far as the front of the next step, which stands a little over it."""
        best, at, far = math.inf, 0.0, 0.0
        for p, q in zip(tread, tread[1:]):
            way, long = np.array(q[:2]) - p[:2], math.dist(p[:2], q[:2])
            t = float(np.clip((np.array(after[:2]) - p[:2]) @ way / max(long * long, 1e-9), 0, 1))
            off = float(np.linalg.norm(np.array(p[:2]) + way * t - after[:2]))
            if off < best - 1e-4:
                best, far = off, at + long * t
            at += long
        return [*_part(tread, far)[:-1], tuple(after)]

    def _climb(self, i: int, up: bool) -> list[list]:
        """Outer edges of the treads one comes to from this edge, each as a list of points in the direction of the
        edges (what one stands on to the left)."""
        first = self._tread(i, up)
        if first is None:
            return []
        out, seen = [first], {i}
        for ahead in (True, False):
            while len(out) < 200:
                found = self._next(out[-1] if ahead else out[0], up == ahead, ahead)
                if found is None:
                    break
                out.insert(len(out) if ahead else 0, found)
        del seen
        return out

    def _tread(self, i: int, up: bool) -> list | None:
        return self._edge_chain(i, up)

    def _edge_chain(self, i: int, up: bool) -> list:
        """The points of this edge and those before and after it, until another step begins. `up`: do the steps rise in
        the direction of the edges?"""
        back = [tuple(self.a[i]), tuple(self.b[i])]
        for forward in (True, False):  # both ways round the tread, but never across the stair
            for _ in range(24):
                tip = back[-1] if forward else back[0]
                if self._step_at(tip, back, forward, up == forward) is not None:
                    break
                ends = self.a if forward else self.b
                gaps = np.linalg.norm(ends - tip, axis=1)
                n = int(np.argmin(gaps))
                if gaps[n] > SAME:
                    break
                point = tuple(self.b[n] if forward else self.a[n])
                if point in back or self._crosses(back, point, forward, up == forward):
                    break
                back.insert(len(back) if forward else 0, point)
        return back

    def _crosses(self, chain, point, forward, higher) -> bool:
        """Does the tread turn across the stair here? Its next edge then leads to no further step."""
        a, b = (chain[-2], chain[-1]) if forward else (chain[1], chain[0])
        u, v = np.array(b[:2]) - a[:2], np.array(point[:2]) - b[:2]
        turn = math.acos(float(np.clip(u @ v / max(np.linalg.norm(u) * np.linalg.norm(v), 1e-9), -1, 1)))
        if turn < math.radians(50):
            return False
        # a landing turns too: it goes on when there is a step along the new side
        trial = [b, point] if forward else [point, b]
        if self._step_at(point, trial, forward, higher) is not None or self._step_near_side(b, point) is not None:
            return False
        return not self._comes_round(trial, u, forward, higher)

    def _comes_round(self, side: list, before, forward, higher) -> bool:
        """A landing that one walks round: does a step begin where its outline has turned back?"""
        ends, others = (self.a, self.b) if forward else (self.b, self.a)
        for _ in range(4):
            tip = side[-1] if forward else side[0]
            gaps = np.linalg.norm(ends - tip, axis=1)
            n = int(np.argmin(gaps))
            if gaps[n] > SAME:
                return False
            point = tuple(others[n])
            side = [tip, point] if forward else [point, tip]
            way = np.array(side[1][:2]) - side[0][:2]
            if (way @ before) > 0.5 * np.linalg.norm(way) * np.linalg.norm(before):
                return False  # it is on its way out again
            if self._step_at(point, side, forward, higher) is not None:
                return True
        return False

    def _step_near_side(self, b, point):
        """A step that begins somewhere along this side of a landing."""
        way = np.array(point[:2]) - b[:2]
        long = float(np.linalg.norm(way))
        if long < 0.05:
            return None
        way = way / long
        for ends, others in ((self.a, self.b), (self.b, self.a)):
            rel = ends[:, :2] - b[:2]
            off, along = np.abs(rel @ (-way[1], way[0])), rel @ way
            rise = np.abs(ends[:, 2] - b[2])
            same_way = np.abs((others - ends)[:, :2] @ (-way[1], way[0])) < 0.02
            hit = np.flatnonzero(
                (off < 0.03) & (along > 0.05) & (along < long + 0.09) & (rise > 0.08) & (rise < 0.26) & same_way
            )
            if len(hit):
                return int(hit[0])
        return None

    def _step_at(self, tip, chain, forward, higher=None):
        """The edge of the next step, one riser up or down, that begins (or ends) at this point."""
        ends = self.a if forward else self.b
        rise = np.abs(ends[:, 2] - tip[2])
        near = np.linalg.norm(ends[:, :2] - tip[:2], axis=1)
        fits = (near < 0.09) & (rise > 0.08) & (rise < 0.26)
        if higher is not None:
            fits &= (ends[:, 2] > tip[2]) == higher
        hit = np.flatnonzero(fits)
        if not len(hit):
            return None
        a, b = (chain[-2], chain[-1]) if forward else (chain[1], chain[0])
        u = np.array(b[:2]) - a[:2]
        u = u / max(float(np.linalg.norm(u)), 1e-9)
        others = self.b if forward else self.a
        ways = (others[hit] - ends[hit])[:, :2]
        ways = ways / np.maximum(np.linalg.norm(ways, axis=1, keepdims=True), 1e-9)
        good = hit[(ways @ u) > math.cos(math.radians(100))]
        if not len(good):
            return None
        # the plate of a riser lies just under its tread: the higher one is what one steps on
        return int(min(good, key=lambda n: (-round(float(self.a[n, 2]), 2), near[n])))

    def _next(self, tread: list, higher: bool, ahead: bool):
        """The tread after this one, higher or lower."""
        tip = tread[-1] if ahead else tread[0]
        n = self._step_at(tip, tread, ahead, higher)
        if n is None:
            return None
        found = self._edge_chain(n, higher == ahead)
        if _length(found) > 0.5:  # a landing: on the inner side of a turn the next flight begins where this one ends
            corner = found[0] if ahead else found[-1]
            if self._step_at(corner, tread, ahead, higher) is not None:
                return [corner, corner]
        return found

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


def _length(points) -> float:
    return sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:]))


def _part(points: list, far: float, rest: bool = False) -> list:
    """The line up to a distance along it, or what comes after."""
    out, at = [tuple(points[0])], 0.0
    for k, (p, q) in enumerate(zip(points, points[1:])):
        long = math.dist(p[:2], q[:2])
        if at + long >= far - 1e-6:
            t = min(max((far - at) / max(long, 1e-9), 0.0), 1.0)
            cut = tuple(a + (b - a) * t for a, b in zip(p, q))
            after = [cut, *(tuple(x) for x in points[k + 1 :])]
            if rest:
                return after[1:] if len(after) > 2 and math.dist(after[0][:2], after[1][:2]) < 1e-3 else after
            return [*out, cut] if math.dist(cut[:2], out[-1][:2]) > 1e-3 else out
        out.append(tuple(q))
        at += long
    return [out[-1]] if rest else out


def turned(side: Side) -> Side:
    """The same side walked the other way."""
    step = side.step
    if step:
        riser, going, sink, _phase = (*step, 0.0, 0.0)[:4]
        long = math.dist(side.a[:2], side.b[:2]) * 1000
        n = round(long / going)
        step = (
            [riser, going, 0.0, 0.0]
            if n >= 1 and abs(long - n * going) < 5 and abs(sink) < 1
            else [riser, going, sink + riser * long / going - riser, 0.0]
        )
    return Side(side.b, side.a, step)


def _straightened(sides: list[Side]) -> list[Side]:
    """Equal steps in a row on one straight line are one side."""
    out: list[Side] = []
    for side in sides:
        if out:
            a, b = np.array(out[-1].b) - out[-1].a, np.array(side.b) - side.a
            straight = float(a @ b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-9) > 1 - 2e-6
            s, t = out[-1].step, side.step
            alike = (s is None and t is None) or (
                s and t and abs(s[0] - t[0]) < 2 and abs(s[1] - t[1]) < 2 and max(s[2], t[2]) < 1
            )
            if straight and alike:
                out[-1] = Side(out[-1].a, side.b, s)
                continue
        out.append(side)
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
