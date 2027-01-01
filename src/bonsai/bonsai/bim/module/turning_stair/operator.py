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
"""Turning stair: operators and settings (fork, 2026-12-22)."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import fork_start_from
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.turning_stair import builder, headroom, logic

ICONS = {True: "ERROR", False: "CHECKMARK"}


def draw_facts(layout, settings: dict) -> None:
    """The measurements that follow from the settings, and what is wrong with them."""
    col = layout.column(align=True)
    try:
        stair = logic.Stair(logic.solve(settings))
    except logic.StairError as error:
        col.label(text=str(error), icon="ERROR")
        return
    col.label(text=f"Step height {stair.riser:.0f} mm, tread {stair.going:.0f} mm")
    if not stair.drawn:
        col.label(text=f"Turn: {stair.walking_going():.0f} mm on the walking line")
        col.label(text=f"Treads: {stair.lower} + {stair.winders} + {stair.upper}")
    warnings = stair.warnings()
    for text in warnings:
        col.label(text=text, icon="ERROR")
    if not warnings:
        col.label(text=f"Stair formula: {2 * stair.riser + stair.going:.0f} mm", icon="CHECKMARK")


class TurningStairSettings:
    """Shared by the panel (new stairs) and the Edit dialog."""

    shape: bpy.props.EnumProperty(
        name="Shape",
        items=[
            ("STRAIGHT", "Straight", "One straight flight from start to finish"),
            ("L", "L", "Turns 90 degrees between start and finish"),
            ("U", "U", "Turns back: start and finish are beside each other"),
            ("CUSTOM", "By Hand", "Give every measurement yourself and place the stair at the 3D cursor"),
        ],
        default="U",
    )
    span: bpy.props.FloatVectorProperty(size=2, options={"HIDDEN"})
    lower_run: bpy.props.FloatProperty(options={"HIDDEN"})
    upper_run: bpy.props.FloatProperty(options={"HIDDEN"})
    rise: bpy.props.FloatProperty(name="Floor to Floor (mm)", default=3000, min=300, max=20000, precision=0)
    risers: bpy.props.IntProperty(
        name="Number of Steps",
        description="Steps up, counting the last one onto the upper floor",
        default=17,
        min=3,
        max=120,
    )
    width: bpy.props.FloatProperty(name="Width (mm)", default=900, min=400, max=5000, precision=0)
    going: bpy.props.FloatProperty(name="Tread Depth (mm)", default=240, min=100, max=1000, precision=0)
    wanted_going: bpy.props.FloatProperty(
        name="Tread Depth (mm)",
        description="On the walking line. Less makes a U stair shorter. 0: the depth that suits the step height",
        default=0,
        min=0,
        max=1000,
        precision=0,
    )
    turn: bpy.props.EnumProperty(
        name="Turn",
        items=[("RIGHT", "Right", "Turns to the right on the way up"), ("LEFT", "Left", "Turns to the left")],
    )
    angle: bpy.props.FloatProperty(
        name="Turn (degrees)", default=180, min=15, max=360, precision=0, description="90 = L, 180 = U"
    )
    lower: bpy.props.IntProperty(name="Treads Before Turn", default=5, min=0, max=100)
    winders: bpy.props.IntProperty(name="Treads in Turn", default=6, min=1, max=60)
    inner_radius: bpy.props.FloatProperty(name="Inner Radius (mm)", default=60, min=10, max=5000, precision=0)
    thickness: bpy.props.FloatProperty(name="Plate Thickness (mm)", default=12, min=1, max=100, precision=0)
    closed_risers: bpy.props.BoolProperty(name="Closed Risers", default=True)
    outer_guard: bpy.props.FloatProperty(name="Outer Guard (mm)", default=1000, min=0, max=3000, precision=0)
    inner_guard: bpy.props.FloatProperty(name="Inner Guard (mm)", default=1000, min=0, max=3000, precision=0)
    guard_thickness: bpy.props.FloatProperty(name="Guard Thickness (mm)", default=12, min=1, max=200, precision=0)
    post: bpy.props.BoolProperty(
        name="Centre Post", description="Only in a narrow well: one wider than about 300 mm stays open", default=True
    )
    post_above: bpy.props.FloatProperty(
        name="Post Above Floor (mm)",
        default=1000,
        min=0,
        max=5000,
        precision=0,
        description="How far the post reaches above the upper floor. 0 when another stair stands on top of this one",
    )
    material: bpy.props.StringProperty(name="Material", default="Stål")
    guard_material: bpy.props.StringProperty(
        name="Guards", default="", description="IFC material of the guards. Empty = the same as the stair"
    )

    def to_dict(self) -> dict:
        out = {}
        for key in logic.DEFAULTS:
            value = getattr(self, key)
            if key == "span":
                value = [round(v, 3) for v in value]
            out[key] = round(value, 3) if isinstance(value, float) else value
        return out

    def from_dict(self, settings: dict) -> None:
        for key, default in logic.DEFAULTS.items():
            setattr(self, key, settings.get(key, default))

    def draw_settings(self, layout) -> None:
        custom, guarded = self.shape == "CUSTOM", self.outer_guard or self.inner_guard
        for group in (
            ("rise", "risers", "width", *{"CUSTOM": ("going",), "U": ("wanted_going",)}.get(self.shape, ())),
            ("angle", "lower", "winders", "inner_radius") if custom else ("inner_radius",) if self.shape == "L" else (),
            ("thickness", "outer_guard", "inner_guard", *(("guard_thickness",) if guarded else ())),
        ):
            col = layout.column(align=True)
            for name in group:
                col.prop(self, name)
        if custom:
            layout.row(align=True).prop(self, "turn", expand=True)
        layout.prop(self, "closed_risers")
        if self.shape != "STRAIGHT":
            layout.prop(self, "post")
        if self.post and self.shape != "STRAIGHT":
            layout.prop(self, "post_above")
        layout.prop(self, "material")
        if self.outer_guard or self.inner_guard:
            layout.prop(self, "guard_material")
        settings = self.to_dict()
        if not custom and not any(settings["span"]):  # not drawn yet: only the step height is known
            riser = self.rise / self.risers
            high = riser > logic.MAX_RISER + 0.05
            layout.label(text=f"Step height {riser:.0f} mm" + (" (too high)" if high else ""), icon=ICONS[high])
            return
        draw_facts(layout, settings)


class ForkTurningStairProperties(TurningStairSettings, bpy.types.PropertyGroup):
    stair_name: bpy.props.StringProperty(name="Name", default="Trappa", description="Name or littera")
    to_next_storey: bpy.props.BoolProperty(
        name="Up to the Next Storey",
        default=True,
        description="Take the height from the active storey and the one above it",
    )
    flip: bpy.props.BoolProperty(
        name="Turn the Other Way",
        description="U: the flights go out on the other side of the line you draw. L: the shorter flight comes first",
    )
    base: bpy.props.FloatProperty(
        name="Base (mm)", min=-20000, max=20000, precision=0, description="How high above the storey the stair starts"
    )


def next_storey_rise() -> float | None:
    """Millimetres from the active storey to the nearest one above it in the same building."""
    active = tool.Root.get_default_container()
    if active is None:
        return None
    z, building = tool.Root.get_default_container_elevation(), ifcopenshell.util.element.get_aggregate(active)
    above = [
        obj.location.z - z
        for storey in tool.Ifc.get().by_type("IfcBuildingStorey")
        if (obj := tool.Ifc.get_object(storey)) and ifcopenshell.util.element.get_aggregate(storey) == building
    ]
    above = [v for v in above if v > 0.3]
    return round(min(above) * 1000, 1) if above else None


def report_result(operator, context, stair) -> None:
    """One message with everything that is wrong, right after the stair is made or changed."""
    problems = logic.Stair(builder.data_of(stair)).warnings()
    if (result := headroom.measure(context, stair)) and (found := headroom.text(result))[1]:
        problems.append(found[0])
    if problems:
        operator.report({"WARNING"}, ". ".join(problems))


def active_stair(context):
    obj = context.active_object
    if obj is None or tool.Ifc.get() is None:
        return None
    try:
        return builder.stair_of(tool.Ifc.get_entity(obj))
    except RuntimeError:
        return None


def _select(context, stair):
    for obj in context.selected_objects:
        obj.select_set(False)
    obj = tool.Ifc.get_object(stair)
    if obj is not None and context.view_layer.objects.get(obj.name):
        obj.select_set(True)
        context.view_layer.objects.active = obj


class AddTurningStair(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_turning_stair_add"
    bl_label = "Add Stair"
    bl_description = (
        "Add the stair at the 3D cursor on the active storey. The cursor is the centre line of the well at the first "
        "riser; the stair climbs along the cursor's X direction. Move and rotate it afterwards like any object"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return True

    def _execute(self, context):
        props = context.window_manager.fork_turning_stair
        cursor = context.scene.cursor
        angle = cursor.matrix.to_euler("XYZ").z
        x, y, _ = cursor.location
        z = tool.Root.get_default_container_elevation()
        matrix = Matrix.Translation((x, y, z)) @ Matrix.Rotation(angle, 4, "Z")
        try:
            stair = builder.create(matrix, props.stair_name.strip(), dict(props.to_dict(), shape="CUSTOM"))
        except logic.StairError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, stair)
        report_result(self, context, stair)
        return {"FINISHED"}


class DrawStair(bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.fork_turning_stair_draw"
    bl_label = "Draw Stair"
    bl_description = (
        "Click where the first step begins and where the last step ends, both in the middle of the stair. The tread "
        "depth and the turn are worked out from the number of steps. Ctrl turns snapping on and off, type lengths with D"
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
        return [(p.x * 1000, p.y * 1000) for p in data[0].polyline_points] if data else []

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
        what = "Click the End of the Last Step" if self._points() else "Click the Start of the First Step"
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

    def build(self, context, start, finish):
        props = context.window_manager.fork_turning_stair
        z = tool.Root.get_default_container_elevation() + props.base / 1000
        try:
            matrix, settings = builder.matrix_between(props.to_dict(), start, finish, props.flip, z)
            stair = builder.create(matrix, props.stair_name.strip(), settings)
        except logic.StairError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, stair)
        report_result(self, context, stair)
        return {"FINISHED"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        props = context.window_manager.fork_turning_stair
        if props.to_next_storey:
            rise = next_storey_rise()
            if rise is None:
                self.report({"INFO"}, f"There is no storey above this one: the stair rises {props.rise:.0f} mm")
            else:
                props.rise = rise - props.base  # it may start above or below the storey
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


class FlipStair(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_turning_stair_flip"
    bl_label = "Turn the Other Way"
    bl_description = "Keep start and finish, and let the stair go the other way between them"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        stair = active_stair(context)
        if stair is None or builder.data_of(stair).get("shape") not in ("L", "U"):
            cls.poll_message_set("Select an L or U stair drawn from start to finish.")
            return False
        return True

    def _execute(self, context):
        stair = active_stair(context)
        obj, data, ends = tool.Ifc.get_object(stair), builder.data_of(stair), builder.ends_of(stair)
        if ends is None:
            self.report({"ERROR"}, "This stair is not loaded in Blender. Load the whole model first.")
            return {"CANCELLED"}
        # in the stair's own frame: the building, and the stair with it, may have been turned since it was drawn
        now = obj.matrix_world.copy()
        points = [now.inverted() @ Vector((x / 1000, y / 1000, now.translation.z)) for x, y in ends]
        start, finish = [(p.x * 1000, p.y * 1000) for p in points]
        try:
            ways = [builder.matrix_between(data, start, finish, flip, 0.0) for flip in (False, True)]
            # the one that points away from how it goes now
            matrix, settings = min(ways, key=lambda w: w[0][0][0])
            obj.matrix_world = now @ matrix
            context.view_layer.update()
            builder.rebuild(stair, settings, keep_start=False)
        except logic.StairError as error:
            obj.matrix_world = now
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, stair)
        report_result(self, context, stair)
        return {"FINISHED"}


class CheckStair(bpy.types.Operator):
    bl_idname = "bim.fork_turning_stair_check"
    bl_label = "Check Head Height"
    bl_description = "Measure the free height above every step, also against hidden storeys"

    @classmethod
    def poll(cls, context):
        return active_stair(context) is not None

    def execute(self, context):
        result = headroom.measure(context, active_stair(context))
        if result is not None:
            text, bad = headroom.text(result)
            self.report({"WARNING" if bad else "INFO"}, text)
        return {"FINISHED"}


class EditTurningStair(TurningStairSettings, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_turning_stair_edit"
    bl_label = "Edit Stair"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if active_stair(context) is None:
            cls.poll_message_set("Select a stair made with this tool.")
            return False
        return True

    def invoke(self, context, event):
        self.from_dict(builder.data_of(active_stair(context)))
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        self.draw_settings(self.layout)

    def _execute(self, context):
        stair = active_stair(context)
        try:
            builder.rebuild(stair, self.to_dict())
        except logic.StairError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, stair)
        report_result(self, context, stair)
        return {"FINISHED"}
