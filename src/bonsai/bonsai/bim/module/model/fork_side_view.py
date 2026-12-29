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
"""Drawing in an elevation, a section or any other view from the side (fork). A free point lies on the surface that is
seen under the pointer: upstream puts it 10 m into the view, which is behind the house. Angles are those on the screen,
0 to the right and 90 up: upstream measures from the X axis, which in half of the views points straight into them."""

import math

import bpy
import ifcopenshell.util.element
from mathutils import Matrix, Vector

import bonsai.core.spatial
import bonsai.tool as tool

FLOOR_THICKNESS = 0.5  # m: a facade panel begins at the underside of its floor

_seen: tuple[tuple, Vector] | None = None  # (the view, the last surface that was pointed at in it)


def _view_of(context) -> tuple:
    towards = context.region_data.view_matrix.inverted().col[2]
    return context.area.as_pointer(), *(round(c, 3) for c in towards[:3])


def origin(context: bpy.types.Context, event: bpy.types.Event) -> Vector | None:
    """A point at that depth. Beside the building: as deep as what was pointed at last. None: nothing yet."""
    global _seen
    start, _, way = tool.Raycast.get_viewport_ray_data(context, (event.mouse_region_x, event.mouse_region_y))
    hit, place, *_ = tool.Raycast.visible_ray_cast(context, context.evaluated_depsgraph_get(), start, way)
    if hit:
        _seen = _view_of(context), place.copy()
        return place.copy()
    return _seen[1].copy() if _seen and _seen[0] == _view_of(context) else None


def towards_viewer(context: bpy.types.Context, tool_state) -> Vector | None:
    """For a tool whose points follow the view. None when it is not from the side, or a plane or the storey decides."""
    view = context.region_data
    if view is None or view.is_perspective or tool_state.plane_method or tool_state.use_default_container:
        return None
    towards = Vector(view.view_matrix.inverted().col[2][:3]).normalized()
    return towards if abs(towards.z) < 0.01 else None


def _from(towards: Vector, last: Vector, before: Vector | None) -> Vector:
    """What an angle is measured from: the way back along the previous leg, or to the right."""
    back = before - last if before is not None else Vector((0.0, 0.0, 1.0)).cross(towards)
    back = back - towards * back.dot(towards)
    return back.normalized() if back.length > 1e-6 else Vector((0.0, 0.0, 1.0)).cross(towards).normalized()


def angle(towards: Vector, last: Vector, before: Vector | None, point: Vector) -> float:
    """In degrees, counter-clockwise on the screen."""
    first, way = _from(towards, last, before), point - last
    return math.degrees(math.atan2(towards.dot(first.cross(way)), first.dot(way)))


def direction(towards: Vector, last: Vector, before: Vector | None, degrees: float) -> Vector:
    return Matrix.Rotation(math.radians(degrees), 3, towards) @ _from(towards, last, before)


def give_storey(context: bpy.types.Context, tool_state, objs: list[bpy.types.Object]) -> None:
    """In a plan everything belongs to the storey of the plan. In an elevation all storeys are seen, and what is drawn
    belongs to the one it starts on, not to the one that was used last. In the model the user has chosen the storey."""
    if towards_viewer(context, tool_state) is None or context.region_data.view_perspective != "CAMERA":
        return
    now = tool.Root.get_default_container()
    if now is None or not now.is_a("IfcBuildingStorey"):
        return
    building = ifcopenshell.util.element.get_aggregate(now)
    levels = [
        (obj.matrix_world.translation.z, storey)
        for storey in tool.Ifc.get().by_type("IfcBuildingStorey")
        if ifcopenshell.util.element.get_aggregate(storey) == building and (obj := tool.Ifc.get_object(storey))
    ]
    if not levels:
        return
    context.view_layer.update()
    for obj in objs:
        lowest = min((obj.matrix_world @ Vector(c)).z for c in obj.bound_box)
        below = [level for level in levels if level[0] <= lowest + FLOOR_THICKNESS]
        storey = (max if below else min)(below or levels, key=lambda level: level[0])[1]
        if storey != ifcopenshell.util.element.get_container(tool.Ifc.get_entity(obj)):
            bonsai.core.spatial.assign_container(tool.Ifc, tool.Collector, tool.Spatial, container=storey, objs=[obj])
