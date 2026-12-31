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
"""Rays against triangles, many at a time, with numpy alone.

The triangles are kept in a box tree where every box is halved into two equal ones, so that all boxes of one level lie
in one array. All rays go down the levels together."""

from __future__ import annotations

import numpy as np

LEAF = 4  # triangles in the smallest box
AT_ONCE = 60_000  # rays that go down together: keeps the memory under some 200 MB


class Tree:
    def __init__(self, triangles: np.ndarray):
        """triangles: (n, 3, 3) in metres."""
        tris = np.asarray(triangles, float).reshape(-1, 3, 3)
        self.count = len(tris)
        if not self.count:
            return
        self.depth = max(0, int(np.ceil(np.log2(max(1, len(tris) / LEAF)))))
        slots = LEAF << self.depth
        order = np.arange(slots) % len(tris)  # the last boxes are filled up with triangles that are there already
        low, high = tris.min(1), tris.max(1)
        middle = (low + high) / 2
        self.low, self.high = [], []
        for level in range(self.depth + 1):
            order = order.reshape(1 << level, -1)
            self.low.append(low[order].min(1) - 1e-6)
            self.high.append(high[order].max(1) + 1e-6)
            if level < self.depth:
                centre = middle[order]
                axis = np.argmax(centre.max(1) - centre.min(1), axis=1)
                along = np.take_along_axis(centre, axis[:, None, None], 2)[:, :, 0]
                order = np.take_along_axis(order, np.argsort(along, axis=1, kind="stable"), 1)
        self.order = order.reshape(-1, LEAF)
        self.a = tris[:, 0]
        self.ab, self.ac = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
        normal = np.cross(self.ab, self.ac)
        size = np.linalg.norm(normal, axis=1, keepdims=True)
        self.normal = normal / np.where(size > 0, size, 1)

    def first_hit(self, start: np.ndarray, way: np.ndarray, far=np.inf) -> tuple[np.ndarray, np.ndarray]:
        """(distance, triangle) of the nearest triangle on each ray; inf and -1 where nothing is hit before `far`.
        way: in lengths of one metre."""
        n = len(start)
        best, which = np.full(n, np.inf), np.full(n, -1)
        if not self.count:
            return best, which
        far = np.broadcast_to(np.asarray(far, float), (n,))
        for i in range(0, n, AT_ONCE):
            part = slice(i, i + AT_ONCE)
            best[part], which[part] = self._first(start[part], way[part], far[part])
        return best, which

    def _first(self, start, way, far):
        with np.errstate(divide="ignore"):
            turned = 1.0 / np.where(np.abs(way) < 1e-12, 1e-12, way)
        ray, box = np.arange(len(start)), np.zeros(len(start), np.int64)
        for level in range(self.depth + 1):
            if level:
                ray, box = np.repeat(ray, 2), np.repeat(box * 2, 2)
                box[1::2] += 1
            origin, inverse = start[ray], turned[ray]
            one = (self.low[level][box] - origin) * inverse
            two = (self.high[level][box] - origin) * inverse
            enter = np.minimum(one, two).max(1)
            leave = np.minimum(np.maximum(one, two).min(1), far[ray])
            hit = leave >= np.maximum(enter, 0.0)
            ray, box = ray[hit], box[hit]
        best, which = np.full(len(start), np.inf), np.full(len(start), -1)
        if not len(ray):
            return best, which
        ray, tri = np.repeat(ray, LEAF), self.order[box].reshape(-1)
        ab, ac, d = self.ab[tri], self.ac[tri], way[ray]
        p = _cross(d, ac)
        det = _dot(ab, p)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / det
            s = start[ray] - self.a[tri]
            u = _dot(s, p) * inv
            q = _cross(s, ab)
            v = _dot(d, q) * inv
            t = _dot(ac, q) * inv
            hit = (
                (np.abs(det) > 1e-14) & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > 1e-6) & (t < far[ray])
            )
        ray, tri, t = ray[hit], tri[hit], t[hit]
        order = np.argsort(-t, kind="stable")  # the nearest is written last
        best[ray[order]], which[ray[order]] = t[order], tri[order]
        return best, which

    def is_free(self, start: np.ndarray, way: np.ndarray, far=np.inf) -> np.ndarray:
        return self.first_hit(start, way, far)[1] < 0

    def crossed(
        self, start: np.ndarray, way: np.ndarray, owner: np.ndarray, far=np.inf, times: int = 4
    ) -> list[np.ndarray]:
        """The owners of what each ray goes through, one after the other: [owner or -1 for every ray]. Panes lying close
        behind each other are one owner, and count once."""
        found: list[np.ndarray] = []
        if not self.count:
            return found
        at, on = np.zeros(len(start)), np.arange(len(start))
        far = np.broadcast_to(np.asarray(far, float), (len(start),))
        for _ in range(times * 6):  # three panes have six faces
            if not len(on) or len(found) >= times:
                break
            t, tri = self.first_hit(start[on] + way[on] * at[on, None], way[on], far[on] - at[on])
            hit = tri >= 0
            on, t, tri = on[hit], t[hit], tri[hit]
            at[on] += t + 1e-4
            fresh = np.ones(len(on), bool)
            for before in found:
                fresh &= before[on] != owner[tri]
            if fresh.any():
                now = np.full(len(start), -1)
                now[on[fresh]] = owner[tri[fresh]]
                found.append(now)
        return found


def _cross(a, b):
    return np.stack(
        (a[:, 1] * b[:, 2] - a[:, 2] * b[:, 1], a[:, 2] * b[:, 0] - a[:, 0] * b[:, 2], a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]),
        1,
    )  # fmt: skip


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)
