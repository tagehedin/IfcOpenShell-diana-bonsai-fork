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
"""How big a part is, from its triangles (fork, 2026-12-31). No Blender here. Metres. Holes are already cut out of the shape.

The same for the open file and for linked ones, which is why it does not use frame/read.py: that one needs Blender's objects."""

from __future__ import annotations

import numpy as np
import shapely


def normals(verts: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(unit normal, area) of each triangle."""
    a, b, c = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    cross = np.cross(b - a, c - a)
    size = np.linalg.norm(cross, axis=1)
    return cross / np.maximum(size, 1e-12)[:, None], size / 2


def volume(verts: np.ndarray, faces: np.ndarray) -> float:
    a, b, c = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    a, b, c = a - verts[0], b - verts[0], c - verts[0]  # far from zero the products lose their last digits
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6)


def wall_area(verts, faces, thick: float = 0.0) -> tuple[float, bool]:
    """(m2 of one side, is it sure). A straight wall: the mean of its two sides. A bent one: its volume by its thickness."""
    n, size = normals(verts, faces)
    upright = np.abs(n[:, 2]) < 0.2
    if not upright.any():
        return 0.0, False
    flat, much = n[upright][:, :2], size[upright]
    turns = np.round(np.degrees(np.arctan2(flat[:, 1], flat[:, 0])) % 180.0) % 180
    main = max(np.unique(turns), key=lambda t: much[turns == t].sum())
    way = np.radians(main)
    along = np.abs(flat @ np.array((np.cos(way), np.sin(way)))) > 0.999
    sides = float(much[along].sum())
    if sides > 0.6 * float(much.sum()):
        return sides / 2, True
    if thick > 0:
        return volume(verts, faces) / thick, True
    return float(much.sum()) / 2, False


def top_area(verts, faces) -> float:
    """m2 of all that looks up: a floor, or a roof along its slope."""
    n, size = normals(verts, faces)
    return float(size[n[:, 2] > 0.2].sum())


def plan(verts, faces) -> shapely.Geometry:
    """Its shadow on the ground."""
    n, size = normals(verts, faces)
    look = faces[(np.abs(n[:, 2]) > 1e-3) & (size > 1e-7)]
    shapes = shapely.polygons(verts[look][:, :, :2]) if len(look) else []
    return shapely.union_all(shapely.buffer(shapes, 1e-4)) if len(shapes) else shapely.Polygon()


def box(verts) -> tuple[float, float, float]:
    """(length, width, height) of the smallest upright box around it, turned as it stands."""
    hull = shapely.MultiPoint(verts[:, :2]).minimum_rotated_rectangle
    high = float(np.ptp(verts[:, 2]))
    if hull.geom_type != "Polygon":
        return float(hull.length), 0.0, high
    p = np.array(hull.exterior.coords)
    a, b = np.linalg.norm(p[1] - p[0]), np.linalg.norm(p[2] - p[1])
    return float(max(a, b)), float(min(a, b)), high


def run(verts, faces) -> float:
    """m of a railing in plan, also around corners: half the way around its shadow."""
    up = faces[normals(verts, faces)[0][:, 2] > 0.05]  # the undersides give the same shadow again
    shadow = plan(verts, up).buffer(0.03, join_style="mitre").buffer(-0.03, join_style="mitre")
    parts = getattr(shadow, "geoms", [shadow])
    around = sum(p.length / 2 - 2 * p.area / max(p.length, 1e-9) for p in parts if p.geom_type == "Polygon")
    return max(around, box(verts)[0])


class Overlaps:
    """Is the same part already counted from another file? An architect's and an engineer's model both hold the walls."""

    def __init__(self):
        self.known: dict[str, list] = {}

    def add(self, part: str, file: str, shape, low: float, high: float) -> None:
        self.known.setdefault(part, []).append((file, shape, low, high))

    def twin(self, part: str, file: str, shape, low: float, high: float) -> str | None:
        """The file that has most of it already."""
        if shape.is_empty or high <= low:
            return None
        shared: dict[str, float] = {}
        for other, its, its_low, its_high in self.known.get(part, ()):
            tall = min(high, its_high) - max(low, its_low)
            if other != file and tall > 0 and shape.intersects(its):
                shared[other] = shared.get(other, 0.0) + shape.intersection(its).area * tall
        best = max(shared, key=shared.get, default=None)
        return best if best is not None and shared[best] > 0.5 * shape.area * (high - low) else None
