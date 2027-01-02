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
"""Rooms under a sloping roof: there the walls end below the height where rooms are read (fork, 2027-01-02).

Rooms are read one metre above the floor. Where the roof comes down to a low wall nothing closes the room at that height.
A low wall then counts as the edge of the room, but only there: a low wall inside a room that taller walls close, such as the
half wall beside a stair, divides nothing."""

from __future__ import annotations

import numpy as np
import shapely

from . import rooms_core as rc

LEAST = 0.3  # m above the floor, lower things are kerbs and plinths
AT = 0.25  # where the low walls are cut
NARROW = 0.3  # the space between an outer wall and its lining is no room


def _low(ifc_file, shapes: dict, floor_z: float, cut_z: float) -> dict:
    """{id: outline} of the walls that stand on the floor and end below the cut."""
    out = {}
    for element_id, data in shapes.items():
        if data["bottom_z"] > floor_z + AT - 0.05 or not floor_z + LEAST <= data["top_z"] <= cut_z:
            continue
        if not rc.element_of(ifc_file, element_id, data).is_a("IfcWall"):
            continue
        if cut := rc._cut(data, floor_z + AT):
            out[element_id] = np.array([[a[:2], b[:2]] for a, b in cut], dtype=float)
    return out


def add(ifc_file, regions, shapes: dict, floor_z: float, cut_z: float, openings=None) -> None:
    """Adds the areas that only low walls close. regions.low: those areas"""
    low = _low(ifc_file, shapes, floor_z, cut_z)
    if not low:
        return
    closed = regions.rooms()
    for element_id, lines in list(low.items()):
        middle = shapely.MultiPoint(lines.reshape(-1, 2)).convex_hull.representative_point()
        if any(room.contains(middle) for room in closed):
            del low[element_id]
    if not low:
        return
    both = rc.wall_regions(ifc_file, shapes, cut_z, openings, low=dict.fromkeys(low, floor_z + AT))
    new = []
    for area in both.rooms():
        if area.buffer(-NARROW / 2).is_empty:
            continue
        if sum(area.intersection(p).area for p in regions.touching(area)) < 0.5 * area.area:
            new.append(area)
    regions.low = new
    regions.sections += [
        (points.reshape(-1, 2).min(0), points.reshape(-1, 2).max(0), points) for points in low.values()
    ]
    regions.replace(None, new)


def is_covered(geometry, area) -> bool:
    """Whether there is a roof over an area that low walls close; else it is a yard or a terrace, and no room by itself."""
    base = rc.storey_z(geometry.ifc_file, geometry.storey)
    heights = rc.free_heights(area, base, rc.ceiling_triangles(geometry.ifc_file, geometry.ceiling_shapes, area, base))
    return sum(h is not None for h in heights) > len(heights) / 2
