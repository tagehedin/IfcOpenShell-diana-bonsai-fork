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
"""Railing: drawing it, along the edges of floors and stairs, and changing one (fork, 2026-12-31)."""

from __future__ import annotations

import math

import bpy
import gpu
from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import arc_drawing
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.railing import builder, edges, logic
from bonsai.bim.module.turning_stair.operator import _select

ARC_SIDE = 0.15  # metres: arcs become straight pieces of this length
_types: list = []  # Blender needs the texts of a list to stay in memory


def _type_items(self, context):
    global _types
    found = sorted(builder.types(), key=lambda t: (t.Name or "").lower())
    _types = [(str(t.id()), t.Name or "Unnamed", "") for t in found] or [("0", "No types yet", "")]
    return _types


class ForkRailingProperties(bpy.types.PropertyGroup):
    """What the next railing gets."""

    railing_type: bpy.props.EnumProperty(name="Type", items=_type_items)
    base: bpy.props.FloatProperty(
        name="Base (mm)", default=0, min=-50000, max=50000, precision=0, description="Above the storey"
    )
    from_edge: bpy.props.FloatProperty(
        name="From Edge (mm)",
        default=60,
        min=-1000,
        max=5000,
        precision=0,
        description="From the edge of the floor or the stair to the middle of the railing. Types that are fixed to "
        "the side of the floor have a distance of their own",
    )


def settings() -> ForkRailingProperties:
    return bpy.context.window_manager.fork_railing


def wanted_type(type_id: int):
    """The type to draw with: the one that is asked for, or the one chosen in the panel."""
    number = type_id or int(tool.Blender.get_enum_safe(settings(), "railing_type") or 0)
    try:
        element_type = tool.Ifc.get().by_id(number) if number else None
    except RuntimeError:
        return None
    return element_type if builder.design_of(element_type) else None


def has_own_edge(design: dict) -> bool:
    """Is it fixed to the side of the floor?"""
    return design["offset"] < 0 or design["posts"]["on"] and design["posts"]["foot"] == "SIDE"


def active_railing(context):
    obj = context.active_object
    if obj is None or not obj.select_get() or tool.Ifc.get() is None:
        return None
    try:
        element = tool.Ifc.get_entity(obj)
        return element if builder.line_of(element) and builder.type_of(element) else None
    except RuntimeError:
        return None


class _In3D:
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"


class DrawRailing(_In3D, bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_draw"
    bl_label = "Draw Railing"
    bl_description = (
        "Click the points of the railing's line. Type lengths with D, R for an arc, C closes it, Enter or right-click "
        "finishes"
    )

    type_id: bpy.props.IntProperty(options={"SKIP_SAVE", "HIDDEN"})
    again: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"}, description="A new line for the selected railing")

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def cleanup(self, context):
        arc_drawing.stop(self)
        PolylineOperator.cleanup(self, context)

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
        instructions = {
            "Choose Axis": {"icons": True, "keys": ["EVENT_X", "EVENT_Y"]},
            "Arc": {"icons": True, "keys": ["EVENT_R"]},
        }
        self.handle_instructions(context, instructions, arc_drawing.info(self))
        if arc_drawing.handle(self, context, event):
            return {"RUNNING_MODAL"}
        points_before = arc_drawing.point_count()
        self.handle_mouse_move(context, event, should_round=True)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        if (
            not self.tool_state.is_input_on
            and event.value == "RELEASE"
            and event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
        ):
            data = tool.Model.get_polyline_props().insertion_polyline
            points = arc_drawing.chords(list(data[0].polyline_points) if data else [], ARC_SIDE)
            self.tool_state.plane_method = None
            self.cleanup(context)
            return self.build(context, points)
        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        arc_drawing.after_insert(self, points_before)
        cancel = self.handle_cancelation(context, event)
        return cancel if cancel is not None else {"RUNNING_MODAL"}

    def build(self, context, points):
        if len(points) < 2:
            self.report({"WARNING"}, "No railing was drawn: it needs at least two points.")
            return {"CANCELLED"}
        closed = len(points) > 3 and math.dist(points[0], points[-1]) < 0.001
        points = points[:-1] if closed else points
        ifc_file = tool.Ifc.get()
        try:
            if self.again:
                railing = ifc_file.by_id(self.railing_id)
                z = tool.Ifc.get_object(railing).matrix_world.translation.z
                builder.redraw(railing, [(x, y, z) for x, y in points], closed)
            else:
                z = tool.Root.get_default_container_elevation() + settings().base / 1000
                element_type = ifc_file.by_id(self.railing_type)
                railing = builder.create(element_type, [(x, y, z) for x, y in points], closed)
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, railing)
        self.report({"INFO"}, facts(railing))
        return {"FINISHED"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        if self.again:
            if (railing := active_railing(context)) is None:
                self.report({"WARNING"}, "Select the railing that gets another line first")
                return {"CANCELLED"}
            self.railing_id = railing.id()
        elif (element_type := wanted_type(self.type_id)) is None:
            self.report({"WARNING"}, "Make a railing type first")
            return {"CANCELLED"}
        else:
            self.railing_type = element_type.id()
        self.arc_faces = (-0.03, 0.03)
        arc_drawing.start(self)
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


def facts(railing) -> str:
    return logic.Railing(builder.design_of(builder.type_of(railing)), builder.line_of(railing)).facts()


# ---------------------------------------------------------------- along edges


class PlaceOnEdges(_In3D, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_place_edges"
    bl_label = "Railing along Edges"
    bl_description = (
        "Click the edges of floors, stairs and ramps that get a railing. Edges that meet become one railing. A takes "
        "the whole outline, Enter or right-click finishes"
    )

    type_id: bpy.props.IntProperty(options={"SKIP_SAVE", "HIDDEN"})

    def invoke(self, context, event):
        if (element_type := wanted_type(self.type_id)) is None:
            self.report({"WARNING"}, "Make a railing type first")
            return {"CANCELLED"}
        self.railing_type = element_type.id()
        self.read: dict = {}  # object: its edges
        self.taken: list = []
        self.pointed: list = []
        self.whole = False
        self.region = context.region
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.show, (), "WINDOW", "POST_VIEW")
        context.window_manager.modal_handler_add(self)
        self.tell(context)
        self.point(context, event)
        return {"RUNNING_MODAL"}

    def tell(self, context) -> None:
        text = "Click the edges that get a railing     A: whole outline " + ("(on)" if self.whole else "(off)")
        context.workspace.status_text_set(text + "     Backspace: one back     Enter: make it     Esc: leave")

    def modal(self, context, event):
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            if event.type == "MOUSEMOVE":
                self.point(context, event)
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"PASS_THROUGH"} if event.type == "MIDDLEMOUSE" else {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE":
            self.point(context, event)
            keys = {s.key for s in self.taken}
            new = [s for s in self.pointed if s.key not in keys]
            if new:
                self.taken += new
            else:  # clicked again: taken away
                gone = {s.key for s in self.pointed}
                self.taken = [s for s in self.taken if s.key not in gone]
        elif event.type == "A":
            self.whole = not self.whole
            self.tell(context)
            self.point(context, event)
        elif event.type == "BACK_SPACE":
            self.taken = self.taken[:-1]
        elif event.type in {"RET", "NUMPAD_ENTER", "SPACE", "RIGHTMOUSE"}:
            self.leave(context)
            if not self.taken:
                self.report({"WARNING"}, "No edge was clicked, so no railing was made")
                return {"CANCELLED"}
            return self.execute(context)
        elif event.type == "ESC":
            self.leave(context)
            return {"CANCELLED"}
        else:
            return {"PASS_THROUGH"}  # turning and zooming the view
        self.region.tag_redraw()
        return {"RUNNING_MODAL"}

    def leave(self, context) -> None:
        bpy.types.SpaceView3D.draw_handler_remove(self.handler, "WINDOW")
        context.workspace.status_text_set(None)
        self.region.tag_redraw()

    def point(self, context, event) -> None:
        before, self.pointed = self.pointed, []
        region, view = self.region, context.region_data
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        best = None
        for obj in self.around(context, region, view, (x, y)):
            if obj.name not in self.read:
                self.read[obj.name] = edges.Edges(obj, context.evaluated_depsgraph_get())
            found = self.read[obj.name].near(x, y, view.perspective_matrix, region.width, region.height)
            if found and (best is None or found[0] < best[0] - 2):  # what is hit first goes first
                best = (*found, self.read[obj.name])
        if best is not None:
            _far, i, of = best
            self.pointed = of.around(i) if self.whole else [of.side(i)]
        if [s.key for s in before] != [s.key for s in self.pointed]:
            region.tag_redraw()

    def around(self, context, region, view, mouse) -> list:
        """The objects at the pointer and just beside it: on an edge one easily points past it, at the floor below."""
        depsgraph, out = context.evaluated_depsgraph_get(), []
        for dx, dy in ((0, 0), (12, 0), (-12, 0), (0, 12), (0, -12)):
            at = (mouse[0] + dx, mouse[1] + dy)
            origin, way = region_2d_to_origin_3d(region, view, at), region_2d_to_vector_3d(region, view, at)
            if view.view_perspective == "CAMERA" and context.scene.camera:  # a drawing: begin where it is cut
                camera = context.scene.camera
                ahead = -camera.matrix_world.col[2].to_3d()
                start = camera.matrix_world.translation + ahead * camera.data.clip_start
                if (along := way.dot(ahead)) > 1e-6:
                    origin = origin + way * ((start - origin).dot(ahead) / along)
            hit, _at, _normal, _index, obj, _matrix = tool.Raycast.visible_ray_cast(context, depsgraph, origin, way)
            if hit and obj is not None and obj.type == "MESH" and obj not in out:
                out.append(obj)
        return out

    def show(self) -> None:
        if bpy.context.region != self.region:
            return
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("NONE")
        shader.bind()
        shader.uniform_float("viewportSize", (self.region.width, self.region.height))
        for sides, colour, width in (
            (self.taken, (1.0, 0.45, 0.1, 1.0), 5.0),
            (self.pointed, (0.2, 0.6, 1.0, 1.0), 3.0),
        ):
            if sides:
                points = [Vector(p) for s in sides for p in (s.a, s.b)]
                shader.uniform_float("lineWidth", width)
                shader.uniform_float("color", colour)
                batch_for_shader(shader, "LINES", {"pos": points}).draw(shader)
        gpu.state.blend_set("NONE")

    def _execute(self, context):
        element_type = tool.Ifc.get().by_id(self.railing_type)
        inset = 0.0 if has_own_edge(builder.design_of(element_type)) else settings().from_edge
        made, wrong = [], ""
        for points, closed, steps in edges.chains(self.taken):
            try:
                made.append(builder.create(element_type, points, closed, steps, offset=inset))
            except logic.RailingError as error:
                wrong = str(error)
        if wrong:
            self.report({"ERROR"} if not made else {"WARNING"}, wrong)
        if not made:
            return {"CANCELLED"}
        _select(context, made[-1])
        if not wrong:
            self.report({"INFO"}, facts(made[0]) if len(made) == 1 else f"{len(made)} railings")
        return {"FINISHED"}


# ---------------------------------------------------------------- one railing


class _OfOne:
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if active_railing(context) is None:
            cls.poll_message_set("Select a railing made with the Railing tool.")
            return False
        return True

    def change(self, context, **values):
        railing = active_railing(context)
        try:
            builder.rebuild(railing, dict(builder.line_of(railing), **values))
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def has_sides(design: dict) -> bool:
    """Does it look different from its two sides?"""
    parts = [design, design["infill"], *design["rails"]] + ([design["posts"]] if design["posts"]["on"] else [])
    return any(abs(p["offset"]) > 0.01 for p in parts) or any(not h["both"] for h in design["handrails"])


class FlipRailing(_OfOne, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_flip"
    bl_label = "Flip Railing"
    bl_description = "Turn it over to the other side of its line"

    @classmethod
    def poll(cls, context):
        return super().poll(context) and has_sides(builder.design_of(builder.type_of(active_railing(context))))

    def _execute(self, context):
        return self.change(context, flip=not builder.line_of(active_railing(context))["flip"])


class EditRailing(_OfOne, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_edit"
    bl_label = "Ends and Position"
    bl_description = "Posts at its ends, and how far it stands from its line. How it looks belongs to its type"

    start_post: bpy.props.BoolProperty(name="Post at the Start")
    end_post: bpy.props.BoolProperty(name="Post at the End")
    offset: bpy.props.FloatProperty(name="From Its Line (mm)", min=-10000, max=10000, precision=0)

    def invoke(self, context, event):
        line = builder.line_of(active_railing(context))
        self.start_post, self.end_post, self.offset = line["start_post"], line["end_post"], line["offset"]
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        railing = active_railing(context)
        if railing is None:
            return
        layout = self.layout
        if builder.design_of(builder.type_of(railing))["posts"]["on"] and not builder.line_of(railing)["closed"]:
            layout.prop(self, "start_post")
            layout.prop(self, "end_post")
        layout.prop(self, "offset")
        layout.label(text=facts(railing), icon="INFO")

    def _execute(self, context):
        return self.change(context, start_post=self.start_post, end_post=self.end_post, offset=round(self.offset, 2))


def length_of(railing) -> float | None:
    """Metres, for a railing with one straight side: only that can be typed."""
    line = builder.line_of(railing)
    if line is None or len(line["path"]) != 2 or builder.type_of(railing) is None:
        return None
    a, b = line["path"]
    return math.dist(a, b) / 1000


class RailingLength(_OfOne, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_length"
    bl_label = "Railing Length"
    bl_description = "Move the end of a straight railing"

    length: bpy.props.FloatProperty(name="Length", min=0.05, default=1.0, subtype="DISTANCE", unit="LENGTH")

    def _execute(self, context):
        railing = active_railing(context)
        if not (now := length_of(railing)):
            return {"CANCELLED"}
        a, b = builder.line_of(railing)["path"]
        k = self.length / now
        return self.change(context, path=[a, [round(p + (q - p) * k, 2) for p, q in zip(a, b)]])


classes = (ForkRailingProperties, DrawRailing, PlaceOnEdges, FlipRailing, EditRailing, RailingLength)
