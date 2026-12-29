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
to the wall behind, and X then took the wall away with all its doors (fork)."""

import bpy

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


class PickInPlan(bpy.types.Operator):
    bl_idname = "bim.fork_simple_pick_in_plan"
    bl_label = "Select Door or Window"
    bl_description = "In an open plan: select the door or window that is clicked, also between its lines"
    bl_options = {"INTERNAL", "UNDO"}

    @classmethod
    def poll(cls, context):
        from bonsai.bim.module.model import plan_host

        if context.mode != "OBJECT" or context.region is None or context.region.type != "WINDOW":
            return False
        return tool.Ifc.get() is not None and plan_host.is_open_plan(context)

    def invoke(self, context, event):
        if (obj := filling_at(context, event)) is None:
            return {"PASS_THROUGH"}
        tool.Blender.select_and_activate_single_object(context, obj)
        return {"FINISHED"}
