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
"""A click on a door or window in an open plan chooses it. Its symbol is a few thin lines, so a click between them went
to the wall behind, and X then took the wall away with all its doors.

What a drawing cuts is hollow for Blender: a click in the middle of a column chose the floor below it. Here it chooses
what is drawn as cut there, in plans and in sections (fork)."""

import time

import bpy
import numpy as np

import bonsai.tool as tool


def filling_at(context, event) -> bpy.types.Object | None:
    from bonsai.bim.module.model import curved_wall, plan_host
    from bonsai.bim.module.window_trim import karm_box

    if (found := plan_host.wall_at(context, event)) is None:
        return None
    wall_obj, local = found
    wall = tool.Ifc.get_entity(wall_obj)
    if curved_wall.is_curved(wall):
        return None  # Blender's own click has to do there
    at = wall_obj.matrix_world @ local
    for rel in wall.HasOpenings:
        for fill in rel.RelatedOpeningElement.HasFillings:
            obj = tool.Ifc.get_object(fill.RelatedBuildingElement)
            if obj is None or obj.type != "MESH" or not obj.visible_get():
                continue
            xs = [corner.x for corner in karm_box.local_corners(obj)]
            if min(xs) <= (obj.matrix_world.inverted() @ at).x <= max(xs):
                return obj
    return None


def glazed_filling_at(context, event) -> bpy.types.Object | None:
    """The same for the doors and windows that stand in a curtain wall."""
    from bpy_extras.view3d_utils import region_2d_to_origin_3d

    from bonsai.bim.module.curtain_wall import builder, panels
    from bonsai.bim.module.model import plan_host

    view = context.region_data
    at = region_2d_to_origin_3d(context.region, view, (event.mouse_region_x, event.mouse_region_y))
    at.z = context.scene.camera.matrix_world.translation.z
    metre_per_px = 2.0 / (abs(view.window_matrix[0][0]) * max(context.region.width, 1))
    for wall in tool.Ifc.get().by_type("IfcCurtainWall"):
        obj = tool.Ifc.get_object(wall)
        if obj is None or not obj.visible_get() or (layout := panels.layout_of(wall)) is None:
            continue
        local = obj.matrix_world.inverted_safe() @ at
        if not 0 <= local.z <= max((part.z1 for part in layout.parts), default=0) / 1000:
            continue  # of another storey
        key = panels.pane_from_above(layout, local, plan_host.NEAR_PX * metre_per_px + panels.BESIDE)
        filling = tool.Ifc.get_object(element) if key and (element := builder.parts_of(wall).get(key)) else None
        if filling is not None and filling.visible_get():
            return filling
    return None


def cut_at(context, event) -> bpy.types.Object | None:
    """What the open drawing cuts where one points; the smallest if there are several. The drawing's lines and texts
    near the pointer lie on top of it: then Blender's own click chooses. Furniture beside the wall does not, and may
    belong to the storey below, unseen: until 2027-01-01 it made the click take the wall of that storey."""
    from bonsai.bim.module.drawing import fork_cut_near
    from bonsai.bim.module.drawing.data import DecoratorData

    from . import tab_through

    mouse = np.array((event.mouse_region_x, event.mouse_region_y), dtype=float)
    best = (float("inf"), None)
    for element_id in fork_cut_near.near(context, event, DecoratorData.cut_cache, {}, 0.0):
        verts, edges = DecoratorData.cut_cache.get(element_id, (False, False))
        element = tool.Ifc.get_entity_by_id(element_id)
        obj = tool.Ifc.get_object(element) if element and verts and edges else None
        if obj is None or obj.library or obj.hide_select or not obj.visible_get():
            continue
        seen = tab_through._seen(context, np.asarray(verts, dtype=float))
        if seen is None or not tab_through.is_inside(seen, np.asarray(edges, dtype=int), mouse):
            continue
        size = float(np.prod(np.ptp(seen, axis=0)))
        if size < best[0]:
            best = (size, obj)
    return best[1] if best[1] is not None and not tab_through._thin(context, mouse, ON_LINE) else None


ON_LINE = 2.0  # px: a symbol drawn in the wall itself
_added = 0.0  # when Shift added or took away one: a press is followed by a click


class PickInPlan(bpy.types.Operator):
    bl_idname = "bim.fork_simple_pick_in_plan"
    bl_label = "Select What Is Cut"
    bl_description = (
        "In an open drawing: select the door or window that is clicked, also between its lines, or what is cut there"
    )
    bl_options = {"INTERNAL", "UNDO"}

    add: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"}, description="Add it, or take it away")

    @classmethod
    def poll(cls, context):
        if context.mode != "OBJECT" or context.region is None or context.region.type != "WINDOW":
            return False
        view = context.region_data
        return tool.Ifc.get() is not None and view is not None and view.view_perspective == "CAMERA"

    def invoke(self, context, event):
        global _added
        from bonsai.bim.module.model import plan_host

        obj = None
        if plan_host.is_open_plan(context):
            obj = filling_at(context, event) or glazed_filling_at(context, event)
        obj = obj or cut_at(context, event)
        if obj is None:
            return {"PASS_THROUGH"}
        if not self.add:
            tool.Blender.select_and_activate_single_object(context, obj)
            return {"FINISHED"}
        if event.value == "CLICK" and time.monotonic() - _added < 0.5:
            return {"FINISHED"}
        _added = time.monotonic()
        obj.select_set(not obj.select_get())
        if obj.select_get():
            context.view_layer.objects.active = obj
        return {"FINISHED"}
