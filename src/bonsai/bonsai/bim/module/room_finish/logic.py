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
"""Ytskikt i rum: finishes per room side as IfcCovering (fork, larger items, 2026-12-22). No bpy.

Geometry in plan (metres, Blender coordinates): the room's outline edges; each edge that runs along a wall face
(a wall's footprint within ``WALL_GAP`` of the edge) becomes one wall covering, a thin box on the room side of the
edge from the room's floor to its top. Floors and ceilings are the room outline (with its holes) as a thin slab.
Net wall area = edge length x height minus the door/window openings of that wall that fall on the edge.
"""

from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

WALL_GAP = 0.03
MIN_EDGE = 0.05


def edges(poly) -> list[tuple]:
    out = []
    for ring in [poly.exterior, *poly.interiors]:
        c = list(ring.coords)
        out += [(np.array(c[i][:2]), np.array(c[i + 1][:2])) for i in range(len(c) - 1)]
    return [e for e in out if np.linalg.norm(e[1] - e[0]) >= MIN_EDGE]


def merge_collinear(segs: list[tuple]) -> list[tuple]:
    """Join consecutive edges that continue in the same direction (triangulated outlines split long walls)."""
    out = []
    for a, b in segs:
        if out:
            pa, pb = out[-1]
            d1 = (pb - pa) / np.linalg.norm(pb - pa)
            d2 = (b - a) / np.linalg.norm(b - a)
            if np.allclose(pb, a, atol=1e-4) and abs(d1 @ d2 - 1) < 1e-6:
                out[-1] = (pa, b)
                continue
        out.append((a, b))
    return out


def wall_parts(a, b, walls: dict) -> list[tuple]:
    """The parts of the room edge a-b that run along a wall/column face: [(a', b', key)], key of walls (id ->
    footprint). An edge partly against a wall (a partition that stops short, an open passage) gives only the part
    against it; one edge along two walls gives two parts. Each stretch belongs to one element."""
    line = LineString([a, b])
    d = (b - a) / np.linalg.norm(b - a)
    free = line
    out = []
    zones = {key: poly.buffer(WALL_GAP) for key, poly in walls.items() if poly is not None}
    # The wall running longest along the edge claims first: a door gap grown into a corner never takes the
    # perpendicular wall's stretch.
    order = sorted(zones, key=lambda k: -line.intersection(zones[k]).length)
    for key in order:
        zone = zones[key]
        if free.is_empty:
            break
        hit = free.intersection(zone)
        pieces = (
            [hit]
            if hit.geom_type == "LineString"
            else [g for g in getattr(hit, "geoms", []) if g.geom_type == "LineString"]
        )
        for piece in pieces:
            if piece.length < MIN_EDGE:
                continue
            ts = sorted((np.array(c) - a) @ d for c in piece.coords)
            out.append((a + d * ts[0], a + d * ts[-1], key))
            free = free.difference(piece.buffer(1e-6))
    return sorted(out, key=lambda p: (p[0] - a) @ d)


def wall_thickness(footprint) -> float:
    """Approximate thickness of a wall footprint (long thin shape: 2 x area / perimeter)."""
    return 2 * footprint.area / footprint.length if footprint.length else 0.0


def door_gap(local_box: tuple, matrix, thickness: float) -> Polygon:
    """A filling's plan box in its own frame (xmin, ymin, xmax, ymax; local y through the wall, as Bonsai places
    doors and windows), grown through the wall by its thickness on both sides, in world plan coordinates."""
    x0, y0, x1, y1 = local_box
    corners = [(x0, y0 - thickness), (x1, y0 - thickness), (x1, y1 + thickness), (x0, y1 + thickness)]
    m = np.array(matrix)
    return Polygon([tuple((m @ np.array([x, y, 0.0, 1.0]))[:2]) for x, y in corners])


def inward(a, b, room) -> np.ndarray:
    d = (b - a) / np.linalg.norm(b - a)
    n = np.array([-d[1], d[0]])
    mid = (a + b) / 2
    return n if room.contains(Point(mid + n * 0.01)) else -n


def strip(a, b, room, thickness: float) -> Polygon:
    n = inward(a, b, room)
    return Polygon([a, b, b + n * thickness, a + n * thickness])


def opening_area_on_edge(a, b, boxes: list, z0: float, z1: float) -> float:
    """Sum of fillings' width along the edge x their height within the room, for those lying on the edge.

    boxes: each filling's bound box as its 8 world corners ((8, 3), the box in the filling's own frame, so a door in
    a wall at an angle measures its own width); an axis-aligned (xmin, ymin, zmin, xmax, ymax, zmax) is accepted too.
    fork review 12-22: the world axis-aligned box made a door in a slanted wall too wide by its depth x sin(angle)."""
    d = (b - a) / np.linalg.norm(b - a)
    band = LineString([a, b]).buffer(0.6)
    length = np.linalg.norm(b - a)
    total = 0.0
    for box in boxes:
        corners = np.asarray(box, dtype=float)
        if corners.shape == (6,):
            x0, y0, bz0, x1, y1, bz1 = corners
            corners = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (bz0, bz1)])
        plan = shapely.MultiPoint([tuple(p) for p in corners[:, :2]]).convex_hull
        if not band.intersects(plan):
            continue
        ts = (corners[:, :2] - a) @ d
        w = max(0.0, min(ts.max(), length) - max(ts.min(), 0.0))
        h = max(0.0, min(corners[:, 2].max(), z1) - max(corners[:, 2].min(), z0))
        total += w * h
    return total
