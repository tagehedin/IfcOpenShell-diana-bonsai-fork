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
"""Pointing at a wall in an open plan drawing. One looks straight down into a wall that is cut, so a ray hits its
underside, the floor below it or nothing at all; what is pointed at is found from where the wall is cut instead. The
half of the wall one points at says which side the door or window stands on (fork)."""

import bpy
import numpy as np
from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
from mathutils import Vector

import bonsai.tool as tool

OPENING_AT_END = 5.0  # m: a door at the end of a wall leaves nothing of it that is cut there
NEAR_PX = 10.0  # a thin wall can be hit from this far beside it


def is_open_plan(context) -> bool:
    """Is the view a drawing that looks straight down?"""
    view = context.region_data
    if view is None or view.view_perspective != "CAMERA" or abs(view.window_matrix[3][3] - 1.0) > 1e-6:
        return False
    camera = context.scene.camera
    return camera is not None and camera.matrix_world.to_3x3().col[2].normalized().z > 0.999


def wall_at(context, event) -> tuple[bpy.types.Object, Vector] | None:
    """The wall that is pointed at in a plan, and the place in the wall's own axes."""
    from bonsai.bim.module.drawing import fork_cut_near
    from bonsai.bim.module.drawing.data import DecoratorData
    from bonsai.bim.module.model import curved_wall, fill_rehost

    if not is_open_plan(context):
        return None
    region, view = context.region, context.region_data
    mouse = (event.mouse_region_x, event.mouse_region_y)
    origin = region_2d_to_origin_3d(region, view, mouse)
    down = region_2d_to_vector_3d(region, view, mouse)
    metre_per_px = 2.0 / (abs(view.window_matrix[0][0]) * max(region.width, 1))
    best = (NEAR_PX * metre_per_px, None, None)
    margin = max(OPENING_AT_END / metre_per_px, fork_cut_near.MARGIN_PX)
    for element_id in fork_cut_near.near(context, event, DecoratorData.cut_cache, DecoratorData.fill_cache, margin):
        element = tool.Ifc.get_entity_by_id(element_id)
        if element is None or not element.is_a("IfcWall"):
            continue
        obj = tool.Ifc.get_object(element)
        if obj is None or not obj.visible_get():
            continue
        frame = fill_rehost.wall_frame(obj)
        if frame is not None and not curved_wall.is_curved(element):
            height = (frame.matrix @ Vector((0.0, 0.0, 0.0))).z
            at = frame.matrix.inverted() @ (origin + down * ((height - origin.z) / down.z))
            low, high = sorted((frame.base_y, frame.side_y))
            beside = max(frame.x0 - at.x, at.x - frame.x1, 0.0), max(low - at.y, at.y - high, 0.0)
            far = float(np.hypot(*beside))
            local = Vector((min(max(at.x, frame.x0), frame.x1), min(max(at.y, low), high), 0.0))
        else:
            verts, edges = DecoratorData.cut_cache.get(element_id, (False, False))
            if not verts or not edges:
                continue
            points = np.asarray(verts, dtype=float)[:, :2]
            a, b = points[[e[0] for e in edges]], points[[e[1] for e in edges]]
            here, way = np.array(origin[:2]), b - a
            part = np.clip(((here - a) * way).sum(axis=1) / np.maximum((way**2).sum(axis=1), 1e-12), 0, 1)
            feet = a + way * part[:, None]
            gaps = np.linalg.norm(feet - here, axis=1)
            i = int(np.argmin(gaps))
            far = float(gaps[i])
            local = obj.matrix_world.inverted() @ Vector((*feet[i], obj.matrix_world.translation.z))
        if best[1] is None and far <= best[0] or far < best[0]:
            best = (far, obj, local)
    return best[1:] if best[1] is not None else None
