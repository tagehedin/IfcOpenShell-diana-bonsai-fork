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
"""Pointing at the wall works as for a door (model/product.py): the distance to the corner can be typed."""

from __future__ import annotations

from types import SimpleNamespace

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import fork_fill_place
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.model.product import DrawOccurrence

from . import builder


class ForkWallOpeningProperties(bpy.types.PropertyGroup):
    """In millimetres, as the other tools of the fork."""

    width: bpy.props.FloatProperty(name="Width (mm)", default=900, min=50, max=20000, precision=0)
    height: bpy.props.FloatProperty(name="Height (mm)", default=2100, min=50, max=20000, precision=0)
    level: bpy.props.FloatProperty(
        name="Level (mm)", default=0, min=-20000, max=100000, precision=0, description="Of its foot, above the storey"
    )


def props() -> ForkWallOpeningProperties:
    return bpy.context.window_manager.fork_wall_opening


class DrawWallOpening(bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.fork_wall_opening_draw"
    bl_label = "Opening in a Wall"
    bl_description = "Click a wall to cut an opening in it, without a door or a window"
    bl_options = {"REGISTER", "UNDO"}

    relating_type = None  # asked for by what is shared with doors
    FLUSH = DrawOccurrence.FLUSH
    _aim_at_wall = DrawOccurrence._aim_at_wall
    _within_wall = DrawOccurrence._within_wall
    _wall_distances = DrawOccurrence._wall_distances

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)
        self.wall_hit = None

    def _needs_wall(self) -> bool:
        return True

    def _has_switch(self) -> bool:
        return False

    def _wants_snap(self, event) -> bool:
        return False

    def _type_object(self):
        """As wide as the opening, round its middle."""
        half = props().width / 2000
        return SimpleNamespace(bound_box=[(x, y, z) for x in (-half, half) for y in (0.0, 0.0) for z in (0.0, 1.0)])

    def _aim_at_linked_hole(self, context, event) -> None:
        pass  # nothing is cut in a linked file

    def aimed(self):
        """(wall, matrix, near side, far side) of where it comes now."""
        if not self.wall_hit or (obj := bpy.data.objects.get(self.wall_hit[0])) is None:
            return None
        found = builder.place_of(obj, self.wall_hit[1], props().width / 1000, props().level / 1000)
        return (obj, *found) if found else None

    def draw_outline(self, context) -> None:
        try:
            found = self.aimed()
        except ReferenceError:  # the tool was put down by another file being opened
            return
        if found is None:
            return
        _obj, matrix, near, far = found
        half, high = props().width / 2000, props().height / 1000
        edges = []
        for y in (near + builder.BEYOND, far - builder.BEYOND):
            corners = [matrix @ Vector((x, y, z)) for x, z in ((-half, 0), (half, 0), (half, high), (-half, high))]
            edges += [p for i in range(4) for p in (corners[i], corners[(i + 1) % 4])]
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.bind()
        shader.uniform_float("viewportSize", (context.region.width, context.region.height))
        shader.uniform_float("lineWidth", 2.0)
        shader.uniform_float("color", tool.Blender.get_addon_preferences().decorator_color_special)
        batch_for_shader(shader, "LINES", {"pos": edges}).draw(shader)

    def place(self, context, event) -> None:
        self._aim_at_wall(context, event)
        fork_fill_place.typed = ""
        if (found := self.aimed()) is None:
            self.report({"WARNING"}, "Point at a wall of this file")
            return
        obj, matrix, near, far = found
        width, height = props().width / 1000, props().height / 1000
        if not builder.fits(obj, matrix, width, height):
            self.report({"WARNING"}, "There is no wall at this level. Change Level in the row")
            return
        builder.cut(obj, matrix, near, far, width, height)

    def cleanup(self, context) -> None:
        PolylineDecorator.wall_text = ()
        fork_fill_place.typed = ""
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
            self.handle = None
        super().cleanup(context)

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def _modal(self, context, event):
        if self._handle_snap_timer(context, event):
            if event.type == "TIMER":
                self._aim_at_wall(context, event)
            return {"RUNNING_MODAL"}
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        self.handle_instructions(context, {"Type the Distance to the Corner": {"icons": False, "keys": [""]}})
        self.handle_mouse_move(context, event)
        if what := fork_fill_place.read(event):
            self.place(context, event) if what == "PLACE" else self._aim_at_wall(context, event)
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            self._aim_at_wall(context, event)
        if event.type in {"RET", "NUMPAD_ENTER"}:  # a click, if it was pressed here and not to take the tool
            pressed, self.enter_pressed = self.enter_pressed, event.value == "PRESS"
            if pressed and event.value == "RELEASE":
                self.place(context, event)
            return {"RUNNING_MODAL"}
        if event.value == "RELEASE" and event.type == "RIGHTMOUSE":
            self.cleanup(context)
            return {"FINISHED"}
        if event.value == "RELEASE" and event.type == "LEFTMOUSE":
            self.place(context, event)
        cancel = self.handle_cancelation(context, event)
        return cancel if cancel is not None else {"RUNNING_MODAL"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        super().invoke(context, event)
        self.enter_pressed = False
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.draw_outline, (context,), "WINDOW", "POST_VIEW")
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


def _walls(context) -> list:
    found = (tool.Ifc.get_entity(obj) for obj in context.selected_objects)
    return [e for e in found if e is not None and e.is_a("IfcWall")]


class FillWallOpening(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_wall_opening_fill"
    bl_label = "Fill an Opening"
    bl_description = "Take away the opening without a door that was made last in this wall"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and any(builder.own_openings(w) for w in _walls(context))

    def _execute(self, context):
        for wall in _walls(context):
            if found := builder.own_openings(wall):
                tool.Geometry.remove_opening_feature(found[-1])
        return {"FINISHED"}
