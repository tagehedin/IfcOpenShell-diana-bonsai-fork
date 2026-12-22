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
"""Måttkedja: automatic dimension chains along walls (fork, larger items, 2026-12-22). No bpy.

For each wall, in metres and world plan coordinates: its axis is its placement's X direction; the chain's points
are the wall's two ends, both edges of every opening in it, and both faces of every wall that meets or crosses it,
all projected onto the axis and merged within 5 mm. The chain is drawn parallel to the wall, outside it: on the
side away from the centre of all the walls considered (exterior walls get their dimensions outside the building),
at ``offset`` from the wall face.
"""

from __future__ import annotations

import numpy as np
import shapely

MERGE_M = 0.005


def footprint_all(shape: dict):
    """Union of an element's lowest faces, all parts kept (a door cut to the floor splits a wall's bottom)."""
    verts, faces = shape["verts"], shape["faces"]
    tris = verts[faces]
    low = np.all(np.abs(tris[:, :, 2] - shape["bottom_z"]) < 1e-4, axis=1)
    polys = [shapely.Polygon(t[:, :2]) for t in tris[low]]
    polys = [p for p in polys if p.is_valid and p.area > 1e-9]
    return shapely.union_all(polys).buffer(0) if polys else None


def axis_of(matrix_m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(origin xy, unit x direction xy) of a wall placement (4x4, metres)."""
    o = matrix_m[:2, 3].copy()
    d = matrix_m[:2, 0].copy()
    n = np.linalg.norm(d)
    return o, (d / n if n > 1e-9 else np.array([1.0, 0.0]))


def _extent(poly, o, d) -> tuple[float, float] | None:
    if poly is None or poly.is_empty:
        return None
    coords = []
    for g in getattr(poly, "geoms", [poly]):
        if hasattr(g, "exterior"):
            coords += list(g.exterior.coords)
        else:
            coords += list(g.coords)
    if not coords:
        return None
    t = (np.array(coords)[:, :2] - o) @ d
    return float(t.min()), float(t.max())


def chain(wall_poly, o, d, openings: list, others: list) -> list[float]:
    """Sorted positions along the axis (metres from the placement origin)."""
    ext = _extent(wall_poly, o, d)
    if ext is None:
        return []
    ts = [ext[0], ext[1]]
    grown = wall_poly.buffer(MERGE_M)
    for poly in openings:
        e = _extent(poly.intersection(grown) if poly is not None else None, o, d)
        if e:
            ts += [max(e[0], ext[0]), min(e[1], ext[1])]
    for poly in others:
        if poly is None or not poly.intersects(grown):
            continue
        e = _extent(poly.intersection(wall_poly.buffer(0.02)), o, d)
        if e and e[1] - e[0] > MERGE_M:  # a meeting wall's two faces
            ts += [max(e[0], ext[0]), min(e[1], ext[1])]
    ts.sort()
    merged = []
    for t in ts:
        if not merged or t - merged[-1] > MERGE_M:
            merged.append(t)
    return merged


def line_points(wall_poly, o, d, ts: list[float], centre, offset: float) -> list[tuple[float, float]]:
    """World xy of the chain points, on the outer side of the wall at offset from its face."""
    n = np.array([-d[1], d[0]])
    coords = []
    for g in getattr(wall_poly, "geoms", [wall_poly]):
        if hasattr(g, "exterior"):
            coords += list(g.exterior.coords)
    s = (np.array(coords)[:, :2] - o) @ n
    mid = o + d * (ts[0] + ts[-1]) / 2
    outward = -1.0 if (np.asarray(centre) - mid) @ n > 0 else 1.0
    face = s.max() if outward > 0 else s.min()
    base = face + outward * offset
    return [tuple(o + d * t + n * base) for t in ts]
