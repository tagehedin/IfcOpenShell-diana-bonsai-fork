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
"""Ramp: operators and settings (fork, 2026-12-24)."""

from __future__ import annotations

import math

import bpy
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import fork_start_from
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.ramp import builder, logic
from bonsai.bim.module.turning_stair.operator import _select, next_storey_rise


class RampSettings:
    """Shared by the panel (new ramps) and the Edit dialog."""

    shape: bpy.props.EnumProperty(
        name="Shape",
        items=[
            ("U", "U", "Up to a landing and back beside the first run"),
            ("STRAIGHT", "Straight", "One slope from start to finish"),
        ],
    )
    rise: bpy.props.FloatProperty(name="Height (mm)", default=3000, min=50, max=50000, precision=0)
    run: bpy.props.FloatProperty(name="First Slope (mm)", default=8000, min=300, max=200000, precision=0)
    run_back: bpy.props.FloatProperty(
        name="Second Slope (mm)",
        default=0,
        min=0,
        max=200000,
        precision=0,
        description="Length of the slope back, seen from above. 0 = as long as the first",
    )
    width: bpy.props.FloatProperty(name="Width (mm)", default=1200, min=300, max=20000, precision=0)
    gap: bpy.props.FloatProperty(name="Between the Runs (mm)", default=100, min=0, max=20000, precision=0)
    landing: bpy.props.FloatProperty(name="Landing Depth (mm)", default=1200, min=300, max=20000, precision=0)
    turn: bpy.props.EnumProperty(
        name="Turn",
        items=[("RIGHT", "Right", "Turns to the right on the way up"), ("LEFT", "Left", "Turns to the left")],
    )
    thickness: bpy.props.FloatProperty(name="Slab Thickness (mm)", default=200, min=20, max=2000, precision=0)
    outer_guard: bpy.props.FloatProperty(
        name="Outer Guard (mm)", default=0, min=0, max=5000, precision=0, description="Height above the ramp; 0 = none"
    )
    landing_guard: bpy.props.BoolProperty(
        name="Around the Landing",
        default=True,
        description="The outer guard goes round the landing too. Turn off where walls stand around it",
    )
    inner_guard: bpy.props.FloatProperty(
        name="Inner Guard (mm)", default=900, min=0, max=5000, precision=0, description="Between the runs; 0 = none"
    )
    guard_thickness: bpy.props.FloatProperty(
        name="Outer Guard Thickness (mm)", default=80, min=10, max=1000, precision=0
    )
    material: bpy.props.StringProperty(name="Slab", default="Betong", description="IFC material of the slab")
    guard_material: bpy.props.StringProperty(
        name="Guards", default="Vit puts", description="IFC material of the guards"
    )

    def to_dict(self) -> dict:
        out = {}
        for key in logic.DEFAULTS:
            value = getattr(self, key)
            out[key] = round(value, 3) if isinstance(value, float) else value
        return out

    def from_dict(self, settings: dict) -> None:
        for key, default in logic.DEFAULTS.items():
            setattr(self, key, settings.get(key, default))

    def draw_settings(self, layout, drawn: bool) -> None:
        u = self.shape == "U"
        groups = (
            ("rise", *(("run",) if drawn else ()), *(("run_back", "landing", "gap") if u else ()), "width"),
            (
                "thickness",
                "outer_guard",
                *(("landing_guard",) if u and self.outer_guard else ()),
                *(("inner_guard",) if u else ()),
                *(("guard_thickness",) if self.outer_guard else ()),
            ),
            ("material", *(("guard_material",) if self.outer_guard or (u and self.inner_guard) else ())),
        )
        for names in groups:
            col = layout.column(align=True)
            for name in names:
                col.prop(self, name)
        if u:
            layout.row(align=True).prop(self, "turn", expand=True)
        if drawn:
            try:
                layout.label(text=logic.Ramp(self.to_dict()).facts(), icon="INFO")
            except logic.RampError as error:
                layout.label(text=str(error), icon="ERROR")


class ForkRampProperties(RampSettings, bpy.types.PropertyGroup):
    ramp_name: bpy.props.StringProperty(name="Name", default="Ramp", description="Name or littera")
    to_next_storey: bpy.props.BoolProperty(
        name="Up to the Next Storey",
        default=True,
        description="Take the height from the active storey and the one above it",
    )
    base: bpy.props.FloatProperty(
        name="Base (mm)", default=0, min=-50000, max=50000, precision=0, description="Where it starts, above the storey"
    )


def next_rise(props) -> float:
    """How high the next ramp will be."""
    found = next_storey_rise() if props.to_next_storey else None
    return props.rise if found is None else found - props.base


def active_ramp(context):
    obj = context.active_object
    if obj is None or not obj.select_get() or tool.Ifc.get() is None:
        return None
    try:
        element = tool.Ifc.get_entity(obj)
        return element if builder.data_of(element) else None
    except RuntimeError:
        return None


class DrawRamp(bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.fork_ramp_draw"
    bl_label = "Draw Ramp"
    bl_description = (
        "Click where the ramp begins and where its first slope ends, both in the middle of the ramp. Hold Ctrl to "
        "snap, type lengths with D"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def _points(self):
        if fork_start_from.waiting():
            return []
        data = tool.Model.get_polyline_props().insertion_polyline
        return [(p.x, p.y) for p in data[0].polyline_points] if data else []

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def _modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        self.handle_lock_axis(context, event)  # before any PASS_THROUGH
        if event.type == "MIDDLEMOUSE":
            self._is_navigating = event.value == "PRESS"
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        what = "Click the End of the First Slope" if self._points() else "Click the Start of the Ramp"
        self.handle_instructions(context, {what: {"icons": True, "keys": ["MOUSE_LMB"]}}, [])
        self.handle_mouse_move(context, event, should_round=True)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        points = self._points()
        if len(points) >= 2:
            self.tool_state.plane_method = None
            self.cleanup(context)
            return self.build(context, points[0], points[1])
        cancel = self.handle_cancelation(context, event)
        return cancel if cancel is not None else {"RUNNING_MODAL"}

    def build(self, context, start, end):
        props = context.window_manager.fork_ramp
        z = tool.Root.get_default_container_elevation() + props.base / 1000
        turn = Matrix.Rotation(math.atan2(end[1] - start[1], end[0] - start[0]), 4, "Z")
        settings = dict(props.to_dict(), run=round(math.dist(start, end) * 1000, 1))
        try:
            ramp = builder.create(Matrix.Translation((*start, z)) @ turn, props.ramp_name.strip(), settings)
        except logic.RampError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, ramp)
        self.report({"INFO"}, logic.Ramp(settings).facts())
        return {"FINISHED"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        props = context.window_manager.fork_ramp
        if props.to_next_storey:
            rise = next_storey_rise()
            if rise is not None and rise - props.base < 50:
                self.report({"ERROR"}, "The ramp starts above the next storey. Change its Base")
                return {"CANCELLED"}
            if rise is None:
                self.report({"ERROR"}, "There is no storey above the active one. Turn off Up to the Next Storey.")
                return {"CANCELLED"}
            props.rise = rise - props.base
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


class EditRamp(RampSettings, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_ramp_edit"
    bl_label = "Edit Ramp"
    bl_description = "Change the ramp's measurements, guards and materials"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if active_ramp(context) is None:
            cls.poll_message_set("Select a ramp made with this tool.")
            return False
        return True

    def invoke(self, context, event):
        self.from_dict(builder.data_of(active_ramp(context)))
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        self.layout.row(align=True).prop(self, "shape", expand=True)
        self.draw_settings(self.layout, drawn=True)

    def _execute(self, context):
        ramp = active_ramp(context)
        try:
            builder.rebuild(ramp, self.to_dict())
        except logic.RampError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, ramp)
        return {"FINISHED"}
