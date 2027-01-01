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
"""A room ends where its floor ends: over a double-height room there is nothing to stand on (fork, 2026-12-31).

The walls alone say that the landing and the open air beside it are one room. The slab at the storey's level says where the floor
is. A large hole in it, above another floor, is open air: it belongs to the room below. Smaller holes are stairs and shafts."""

from __future__ import annotations

import numpy as np
import shapely

from bonsai.bim.module.areor.logic import VOID

from . import rooms_core as rc

LEVEL = 0.35  # m, a slab with its upper side this near the storey is its floor
LEAST_FLOOR = 0.25  # of the area between the walls has to have a floor, else the floor is in another file, or not drawn
SLIVER = 0.1  # half of what a slab may end before the wall


def _slabs(ifc_file, shapes: dict, low: float, high: float) -> shapely.Geometry:
    """The slabs with their upper side between two heights, seen from above."""
    parts = []
    for element_id, data in shapes.items():
        if not low <= data["top_z"] <= high or not rc.element_of(ifc_file, element_id, data).is_a("IfcSlab"):
            continue
        points = np.asarray(data["verts"], dtype=float)[np.asarray(data["faces"], dtype=int)][:, :, :2]
        size = np.abs(np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]))
        parts.append(shapely.buffer(shapely.union_all(shapely.polygons(points[size > 1e-7])), 1e-4))
    return shapely.union_all(parts) if parts else shapely.Polygon()


def divide(ifc_file, regions, shapes: dict, floor_z: float) -> None:
    """Takes the open air out of the areas between the walls. regions.voids: [(the hole, the whole area it was in)]"""
    rooms = [p for p in regions.rooms() if p.area > VOID]
    if not rooms:
        return
    floor = _slabs(ifc_file, shapes, floor_z - LEVEL, floor_z + LEVEL)
    if floor.is_empty:
        return
    below = _slabs(ifc_file, shapes, -np.inf, floor_z - 1.5)
    if below.is_empty:
        return
    shapely.prepare(floor)
    for whole in rooms:
        if floor.contains(whole):
            continue
        bare = whole.difference(floor)
        if whole.area - bare.area < LEAST_FLOOR * whole.area:
            continue
        opened = bare.buffer(-SLIVER, join_style="mitre").buffer(SLIVER, join_style="mitre").intersection(whole)
        holes = [h for h in shapely.get_parts(opened) if h.area > VOID and h.intersection(below).area > 0.5 * h.area]
        if not holes:
            continue
        rest = [p for p in shapely.get_parts(whole.difference(shapely.union_all(holes))) if p.area > 1e-3]
        regions.voids += [(h, whole) for h in holes]
        regions.replace(whole, rest)
