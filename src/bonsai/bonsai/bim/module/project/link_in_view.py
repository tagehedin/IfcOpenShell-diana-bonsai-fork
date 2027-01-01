# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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
"""A linked model can lie far from where one looks: the view goes there when nothing of it is to be seen."""

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector


def _box(collection, matrix) -> tuple[Vector, Vector] | None:
    low, high = Vector((1e18,) * 3), Vector((-1e18,) * 3)
    for obj in collection.all_objects:
        if obj.type != "MESH" or not obj.data.vertices:
            continue
        for corner in obj.bound_box:
            at = matrix @ obj.matrix_world @ Vector(corner)
            low = Vector(map(min, low, at))
            high = Vector(map(max, high, at))
    return (low, high) if high.x >= low.x else None


def _seen(region, view, low: Vector, high: Vector) -> bool:
    at = location_3d_to_region_2d(region, view, (low + high) / 2)
    return at is not None and 0 <= at.x <= region.width and 0 <= at.y <= region.height


def look_at(context, handle: bpy.types.Object | None) -> bool:
    """Every 3D view that does not show the middle of the link is moved there. Views through a camera stay."""
    collection = getattr(handle, "instance_collection", None)
    if collection is None or not (box := _box(collection, handle.matrix_world)):
        return False
    low, high = box
    moved = False
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            view = area.spaces.active.region_3d
            if region is None or view is None or view.view_perspective == "CAMERA" or _seen(region, view, low, high):
                continue
            view.view_location = (low + high) / 2
            view.view_distance = max((high - low).length, 1.0) * 1.1
            area.tag_redraw()
            moved = True
    return moved
