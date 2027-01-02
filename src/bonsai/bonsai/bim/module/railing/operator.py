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
import textwrap

import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import arc_drawing
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.railing import builder, edges, follow, logic, rules, stair_parts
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
    one_flight: bpy.props.BoolProperty(
        name="One Flight",
        description="Follow only one flight of a stair, up to its landing, instead of the whole stair",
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
    return design["offset"] < 0 or design["posts"]["on"] and design["posts"]["foot"] in ("SIDE", "ARM")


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
    extension: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"}, description="A line for the selected extension")

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def cleanup(self, context):
        arc_drawing.stop(self)
        if getattr(self, "pointer", None):
            self.pointer.stop()
            self.pointer = None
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
        if self.pointer:
            if event.type == "MOUSEMOVE" and not self._is_navigating:
                self.pointer.point(context, event, stairs_only=True)
            if event.type == "L" and event.value == "PRESS" and not self.tool_state.is_input_on:
                settings().one_flight = not settings().one_flight
                self.pointer.point(context, event, stairs_only=True)
            if self.pointer.pointed:
                one = settings().one_flight
                instructions["Follow the Flight" if one else "Follow the Stair"] = {"icons": True, "keys": ["EVENT_F"]}
                instructions["Whole Stair" if one else "One Flight"] = {"icons": True, "keys": ["EVENT_L"]}
            if (
                event.type == "F"
                and event.value == "PRESS"
                and self.pointer.pointed
                and not self.tool_state.is_input_on
            ):
                return self.follow(context)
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

    def follow(self, context):
        """The whole stair that is pointed at, after what was drawn so far."""
        data = tool.Model.get_polyline_props().insertion_polyline
        drawn = arc_drawing.chords(list(data[0].polyline_points) if data else [], ARC_SIDE)
        sides = list(self.pointer.pointed)
        self.tool_state.plane_method = None
        self.cleanup(context)
        z = tool.Root.get_default_container_elevation() + settings().base / 1000
        ((path, _closed, steps),) = edges.chains(sides)
        inset = 0.0 if has_own_edge(self.design()) else settings().from_edge / 1000
        before = [(x, y, z) for x, y in drawn]
        if before and math.dist(before[-1][:2], path[-1][:2]) < math.dist(before[-1][:2], path[0][:2]):
            back = [edges.turned(s) for s in sides[::-1]]  # it was drawn towards the other end
            ((path, _closed, steps),) = edges.chains(back)
            inset = -inset
        if before:  # the stair's edge is beside the drawn line: that line is moved out to it
            lone = logic.Line({"path": [[c * 1000 for c in p] for p in path], "closed": False})
            shift = [[c / 1000 for c in p] for p in lone.beside(inset * 1000)]
            path, inset = [tuple(p) for p in shift], 0.0
            if _is_start(before[-1], path):
                before.pop()
        return self.build(context, [*before, *path], [None] * len(before) + list(steps), inset * 1000)

    def design(self) -> dict:
        ifc_file = tool.Ifc.get()
        return builder.design_of(
            builder.type_of(ifc_file.by_id(self.railing_id)) if self.again else ifc_file.by_id(self.railing_type)
        )

    def build(self, context, points, steps=None, inset=0.0):
        if self.extension:
            return self.build_extension(context, points)
        if len(points) < 2:
            self.report({"WARNING"}, "No railing was drawn: it needs at least two points.")
            return {"CANCELLED"}
        closed = len(points) > 3 and math.dist(points[0], points[-1]) < 0.001
        points = points[:-1] if closed else points
        ifc_file, in_space = tool.Ifc.get(), steps is not None
        try:
            if self.again:
                railing = ifc_file.by_id(self.railing_id)
                z = tool.Ifc.get_object(railing).matrix_world.translation.z
                builder.redraw(railing, points if in_space else [(x, y, z) for x, y in points], closed, steps)
            else:
                z = tool.Root.get_default_container_elevation() + settings().base / 1000
                element_type = ifc_file.by_id(self.railing_type)
                points = points if in_space else [(x, y, z) for x, y in points]
                railing = builder.create(element_type, points, closed, steps, offset=inset)
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, railing)
        tell(self, railing)
        return {"FINISHED"}

    def build_extension(self, context, points):
        element = tool.Ifc.get().by_id(self.extension_id)
        back = tool.Ifc.get_object(element).matrix_world.inverted()
        path = [back @ Vector((x, y, 0.0)) for x, y in points]
        path = [[round(p.x * 1000, 1), round(p.y * 1000, 1), 0.0] for p in path]
        if path and math.dist(path[0][:2], (0, 0)) < 150:
            path = path[1:]  # the first click was on the end of the handrail
        try:
            builder.change_extension(element, shape="FREE", path=path)
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, element)
        return {"FINISHED"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        self.pointer = None
        if self.extension:
            if (element := active_extension(context)) is None:
                self.report({"WARNING"}, "Select the extension of a handrail first")
                return {"CANCELLED"}
            self.extension_id = element.id()
        elif self.again:
            if (railing := active_railing(context)) is None:
                self.report({"WARNING"}, "Select the railing that gets another line first")
                return {"CANCELLED"}
            self.railing_id = railing.id()
        elif (element_type := wanted_type(self.type_id)) is None:
            self.report({"WARNING"}, "Make a railing type first")
            return {"CANCELLED"}
        else:
            self.railing_type = element_type.id()
        if not self.extension:
            self.pointer = EdgePointer(view_region(context))
        self.arc_faces = (-0.03, 0.03)
        arc_drawing.start(self)
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


def facts(railing) -> str:
    return logic.Railing(builder.design_of(builder.type_of(railing)), builder.line_of(railing)).facts()


def faults_of(railing) -> list[rules.Fault]:
    """What is wrong with it by the building rules."""
    design, line = builder.design_of(builder.type_of(railing)), builder.line_of(railing)
    if design is None or line is None:
        return []
    try:
        return rules.check(design, line, tuple(sorted({key.partition(":")[0] for key in line["bare"]})))
    except logic.RailingError:
        return []


def tell(operator, railing) -> None:
    """What was made, and what is wrong with it."""
    faults = faults_of(railing)
    if faults:
        operator.report({"WARNING"}, "; ".join(f.text for f in faults[:2]) + (" ..." if len(faults) > 2 else ""))
    else:
        operator.report({"INFO"}, facts(railing))


# ---------------------------------------------------------------- along edges


def view_region(context):
    """The 3D view itself, also when a tool is started from the panel beside it."""
    return next((r for r in context.area.regions if r.type == "WINDOW"), context.region)


def _is_start(point, path) -> bool:
    """Was the last point a click at the first step? A point exactly ahead of the steps is one the railing goes through."""
    first, way = Vector(path[0][:2]), Vector(path[1][:2]) - Vector(path[0][:2])
    off = Vector(point[:2]) - first
    ahead = -off.dot(way.normalized())
    aside = (off + way.normalized() * ahead).length
    return off.length < 0.3 and not (ahead > 0.05 and aside < 0.003)


class EdgePointer:
    """Finds the edge or the stair at the pointer, and shows it."""

    def __init__(self, region):
        self.region = region
        self.read: dict = {}  # object: its edges
        self.known: dict = {}
        self.taken: list = []
        self.pointed: list = []
        self.whole = False
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.show, (), "WINDOW", "POST_VIEW")

    def stop(self) -> None:
        if self.handler:
            bpy.types.SpaceView3D.draw_handler_remove(self.handler, "WINDOW")
            self.handler = None
        self.region.tag_redraw()

    def point(self, context, event, stairs_only: bool = False) -> None:
        before, self.pointed = self.pointed, []
        region, view = self.region, context.space_data.region_3d
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        best = None
        for obj in self.around(context, region, view, (x, y)):
            if obj.name not in self.read:
                whole = stair_parts.parts(obj)
                known = next((self.read[o.name] for o in whole if o.name in self.read), None)
                self.read[obj.name] = known or stair_parts.edges_of(obj, context.evaluated_depsgraph_get())
            found = self.read[obj.name].near(x, y, view.perspective_matrix, region.width, region.height)
            if found and (best is None or found[0] < best[0] - 2):  # what is hit first goes first
                best = (*found, self.read[obj.name])
        if best is not None:
            _far, i, of = best
            one = settings().one_flight
            key = (id(of), i, self.whole, stairs_only, one)
            if key not in self.known:
                stair = of.flight(i) if one else of.stair(i)
                self.known[key] = stair or ([] if stairs_only else of.around(i) if self.whole else [of.side(i)])
            self.pointed = self.known[key]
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


class PlaceOnEdges(_In3D, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_place_edges"
    bl_label = "Railing along Edges"
    bl_description = (
        "Click the edges of floors, stairs and ramps that get a railing. A stair is followed all the way, and edges that "
        "meet become one railing. A takes the whole outline, L only one flight of a stair, Enter or right-click finishes"
    )

    type_id: bpy.props.IntProperty(options={"SKIP_SAVE", "HIDDEN"})

    def invoke(self, context, event):
        if (element_type := wanted_type(self.type_id)) is None:
            self.report({"WARNING"}, "Make a railing type first")
            return {"CANCELLED"}
        self.railing_type = element_type.id()
        self.region = view_region(context)
        self.pointer = EdgePointer(self.region)
        context.window_manager.modal_handler_add(self)
        self.tell(context)
        self.pointer.point(context, event)
        return {"RUNNING_MODAL"}

    def tell(self, context) -> None:
        on = ("(off)", "(on)")
        text = f"Click the edges that get a railing     A: whole outline {on[self.pointer.whole]}"
        text += f"     L: one flight of a stair {on[settings().one_flight]}"
        context.workspace.status_text_set(text + "     Backspace: one back     Enter: make it     Esc: leave")

    def modal(self, context, event):
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            if event.type == "MOUSEMOVE":
                self.pointer.point(context, event)
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"PASS_THROUGH"} if event.type == "MIDDLEMOUSE" else {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE":
            self.pointer.point(context, event)
            keys = {s.key for s in self.pointer.taken}
            new = [s for s in self.pointer.pointed if s.key not in keys]
            if new:
                self.pointer.taken += new
            else:  # clicked again: taken away
                gone = {s.key for s in self.pointer.pointed}
                self.pointer.taken = [s for s in self.pointer.taken if s.key not in gone]
        elif event.type == "L":
            settings().one_flight = not settings().one_flight
            self.tell(context)
            self.pointer.point(context, event)
        elif event.type == "A":
            self.pointer.whole = not self.pointer.whole
            self.tell(context)
            self.pointer.point(context, event)
        elif event.type == "BACK_SPACE":
            self.pointer.taken = self.pointer.taken[:-1]
        elif event.type in {"RET", "NUMPAD_ENTER", "SPACE", "RIGHTMOUSE"}:
            self.leave(context)
            if not self.pointer.taken:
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
        self.pointer.stop()
        context.workspace.status_text_set(None)
        self.region.tag_redraw()

    def _execute(self, context):
        element_type = tool.Ifc.get().by_id(self.railing_type)
        inset = 0.0 if has_own_edge(builder.design_of(element_type)) else settings().from_edge
        made, wrong = [], ""
        for points, closed, steps in edges.chains(self.pointer.taken):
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
            if len(made) == 1:
                tell(self, made[0])
            else:
                self.report({"INFO"}, f"{len(made)} railings")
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


LONGER = "From where it was drawn. Below 0: shorter. On a stair it keeps following the steps"


class EditRailing(_OfOne, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_edit"
    bl_label = "Ends and Position"
    bl_description = "Posts at its ends, and how far it stands from its line. How it looks belongs to its type"

    start_post: bpy.props.BoolProperty(name="Post at the Start")
    end_post: bpy.props.BoolProperty(name="Post at the End")
    offset: bpy.props.FloatProperty(name="From Its Line (mm)", min=-10000, max=10000, precision=0)

    start: bpy.props.FloatProperty(
        name="Longer at the Start (mm)", min=-100000, max=100000, precision=0, description=LONGER
    )
    end: bpy.props.FloatProperty(
        name="Longer at the End (mm)", min=-100000, max=100000, precision=0, description=LONGER
    )

    follow: bpy.props.BoolProperty(
        name="Follow Stairs and Floors",
        description="It is built again when the stair or the floor it stands on is changed or moved",
    )

    def invoke(self, context, event):
        line = builder.line_of(active_railing(context))
        self.follow = line["follow"]
        self.start_post, self.end_post, self.offset = line["start_post"], line["end_post"], line["offset"]
        self.start, self.end = line["start"], line["end"]
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        railing = active_railing(context)
        if railing is None:
            return
        layout = self.layout
        if builder.design_of(builder.type_of(railing))["posts"]["on"] and not builder.line_of(railing)["closed"]:
            layout.prop(self, "start_post")
            layout.prop(self, "end_post")
        if not builder.line_of(railing)["closed"]:
            layout.prop(self, "start")
            layout.prop(self, "end")
        layout.prop(self, "offset")
        layout.prop(self, "follow")
        layout.label(text=follow.words(railing), icon="LINKED" if self.follow else "UNLINKED")
        layout.label(text=facts(railing), icon="INFO")

    def _execute(self, context):
        line = builder.line_of(active_railing(context))
        if self.follow != line["follow"]:
            follow.turn(active_railing(context), self.follow)
        return self.change(
            context,
            start_post=self.start_post,
            end_post=self.end_post,
            offset=round(self.offset, 2),
            start=round(self.start, 2),
            end=round(self.end, 2),
        )


def length_of(railing) -> float | None:
    """Metres, for a railing with one straight side: only that can be typed."""
    line = builder.line_of(railing)
    if line is None or len(line["path"]) != 2 or builder.type_of(railing) is None:
        return None
    try:
        path = logic.drawn_path(line)["path"]
    except logic.RailingError:
        return None
    return math.dist(*path) / 1000 if len(path) == 2 else None


class RailingLength(_OfOne, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_length"
    bl_label = "Railing Length"
    bl_description = "Move the end of a straight railing"

    length: bpy.props.FloatProperty(name="Length", min=0.05, default=1.0, subtype="DISTANCE", unit="LENGTH")

    def _execute(self, context):
        railing = active_railing(context)
        if not (now := length_of(railing)):
            return {"CANCELLED"}
        line = builder.line_of(railing)
        a, b = line["path"]
        level = math.dist(a[:2], b[:2]) / max(math.dist(a, b), 1e-9)  # what is kept is measured in plan
        return self.change(context, end=round(line["end"] + (self.length - now) * 1000 * level, 2))


# ---------------------------------------------------------------- its ends, by mouse


def _on_screen(context, region, view, point):
    return location_3d_to_region_2d(region, view, point)


class _AtEnds(_OfOne):
    """Asks for one of the ends with the mouse. `spots`: [(place in the model, what it is)]."""

    words = ""

    def begin(self, context, event):
        self.region, self.spots, self.near, self.line, self.typed = (
            view_region(context),
            self.ends(context),
            None,
            [],
            "",
        )
        if not self.spots:
            self.report({"WARNING"}, self.nothing)
            return {"CANCELLED"}
        self.handler = bpy.types.SpaceView3D.draw_handler_add(self.show, (), "WINDOW", "POST_VIEW")
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(self.words)
        self.look(context, event)
        return {"RUNNING_MODAL"}

    def leave(self, context) -> None:
        bpy.types.SpaceView3D.draw_handler_remove(self.handler, "WINDOW")
        context.workspace.status_text_set(None)
        self.region.tag_redraw()

    def look(self, context, event) -> None:
        mouse = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
        far = []
        for i, (point, _what) in enumerate(self.spots):
            at = _on_screen(context, self.region, context.space_data.region_3d, point)
            far.append(((at - mouse).length if at else math.inf, i))
        self.near = min(far)[1]
        self.region.tag_redraw()

    def show(self) -> None:
        if bpy.context.region != self.region:
            return
        gpu.state.depth_test_set("NONE")
        points = gpu.shader.from_builtin("UNIFORM_COLOR")
        points.bind()
        for i, (point, _what) in enumerate(self.spots):
            gpu.state.point_size_set(14 if i == self.near else 8)
            points.uniform_float("color", (1.0, 0.45, 0.1, 1.0) if i == self.near else (0.2, 0.6, 1.0, 1.0))
            batch_for_shader(points, "POINTS", {"pos": [Vector(point)]}).draw(points)
        if len(self.line) > 1:
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            shader.bind()
            shader.uniform_float("viewportSize", (self.region.width, self.region.height))
            shader.uniform_float("lineWidth", 4.0)
            shader.uniform_float("color", (1.0, 0.45, 0.1, 1.0))
            batch_for_shader(shader, "LINE_STRIP", {"pos": [Vector(p) for p in self.line]}).draw(shader)


class StretchRailing(_AtEnds, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_stretch"
    bl_label = "Longer or Shorter"
    bl_description = "Click an end of the railing and move it. On a stair it keeps following the steps"
    words = "Click the end to move     Esc: leave"
    nothing = "This railing has no ends"
    MORE = 10000.0  # mm that can be added in one go

    end: bpy.props.StringProperty(options={"SKIP_SAVE", "HIDDEN"})
    amount: bpy.props.FloatProperty(options={"SKIP_SAVE", "HIDDEN"})

    def ends(self, context) -> list:
        railing = active_railing(context)
        self.data, self.matrix = builder.line_of(railing), context.active_object.matrix_world.copy()
        if self.data["closed"]:
            return []
        self.high = builder.design_of(builder.type_of(railing))["height"]
        path = self.path(self.data)
        return [(path[0], "start"), (path[-1], "end")]

    def path(self, line) -> list:
        """Its line in the model, at the top of the railing."""
        out = logic.Line(logic.drawn_path(logic.complete_line(line))).points
        return [self.matrix @ (Vector((p[0], p[1], p[2] + self.high)) / 1000) for p in out]

    def invoke(self, context, event):
        self.moving, self.by = "", 0.0
        return self.begin(context, event)

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            if self.moving:
                self.follow(context, event)
            else:
                self.look(context, event)
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"PASS_THROUGH"} if event.type == "MIDDLEMOUSE" else {"RUNNING_MODAL"}
        if event.type == "ESC":
            self.leave(context)
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE" and not self.moving:
            self.look(context, event)
            self.moving = self.spots[self.near][1]
            self.was = self.data[self.moving]
            self.lay_out(context)
            self.follow(context, event)
        elif self.moving and event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER", "SPACE"}:
            self.leave(context)
            self.end, self.amount = self.moving, self.by
            return self.execute(context)
        elif self.moving and event.type == "BACK_SPACE":
            self.typed = self.typed[:-1]
            self.set_to(context, self.typed_number() or 0.0)
        elif self.moving and event.ascii and event.ascii in "0123456789-.,":
            self.typed += event.ascii
            if (number := self.typed_number()) is not None:
                self.set_to(context, number)
        else:
            return {"PASS_THROUGH"}
        return {"RUNNING_MODAL"}

    def typed_number(self) -> float | None:
        try:
            return float(self.typed.replace(",", "."))
        except ValueError:
            return None

    def lay_out(self, context) -> None:
        """Every place the end can go to, 10 mm apart: (mm longer, place)."""
        line = logic.complete_line(dict(self.data, **{self.moving: self.MORE}))
        path = logic.Line(logic.drawn_path(line))
        n = int((path.length - 100) // 10)
        spots = [path.length - 10 * k if self.moving == "end" else 10.0 * k for k in range(n)]
        self.places = []
        for k, s in enumerate(spots):
            x, y, z = path.spot(s)
            self.places.append((self.MORE - 10 * k - self.was, self.matrix @ (Vector((x, y, z + self.high)) / 1000)))

    def follow(self, context, event) -> None:
        if self.typed:
            return
        mouse = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
        best = (math.inf, 0.0)
        for step in (self.places[::20], None):  # coarse first
            for by, place in step or [p for p in self.places if abs(p[0] - best[1]) <= 200]:
                at = _on_screen(context, self.region, context.space_data.region_3d, place)
                if at is not None:
                    best = min(best, ((at - mouse).length, by))
            best = (math.inf, best[1]) if step else best
        self.set_to(context, best[1])

    def set_to(self, context, by: float) -> None:
        try:
            self.line = self.path(dict(self.data, **{self.moving: self.was + by}))
        except logic.RailingError:
            return
        self.by = by
        long = sum((a - b).length for a, b in zip(self.line, self.line[1:])) * 1000
        words = f"{by:+.0f} mm     {long:.0f} mm long     Type mm     Click or Enter: done     Esc: leave"
        context.workspace.status_text_set(words)
        self.region.tag_redraw()

    def _execute(self, context):
        railing = active_railing(context)
        if self.end not in ("start", "end"):
            return {"CANCELLED"}
        done = self.change(context, **{self.end: round(builder.line_of(railing)[self.end] + self.amount, 2)})
        if done == {"FINISHED"}:
            tell(self, railing)
        return done


class ExtendHandrail(_AtEnds, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_handrail_extend"
    bl_label = "Extend Handrail"
    bl_description = (
        "Click an end of the handrail: it goes on 300 mm in a piece of its own, that can go round a corner, turn to the "
        "wall or be drawn freely"
    )
    words = "Click the end of the handrail that goes on     Esc: leave"
    nothing = "Every end of this handrail goes on already, or there is nothing to hold on to"

    key: bpy.props.StringProperty(options={"SKIP_SAVE", "HIDDEN"})

    def ends(self, context) -> list:
        matrix = context.active_object.matrix_world
        return [(matrix @ (Vector(t["point"]) / 1000), t["key"]) for t in builder.tips_of(active_railing(context))]

    def invoke(self, context, event):
        return self.begin(context, event)

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            self.look(context, event)
            return {"PASS_THROUGH"}
        if event.type == "ESC" and event.value == "PRESS":
            self.leave(context)
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            self.look(context, event)
            self.leave(context)
            self.key = self.spots[self.near][1]
            return self.execute(context)
        return {"PASS_THROUGH"} if event.type != "LEFTMOUSE" else {"RUNNING_MODAL"}

    def _execute(self, context):
        railing = active_railing(context)
        tip = next((t for t in builder.tips_of(railing) if t["key"] == self.key), None)
        if tip is None:
            return {"CANCELLED"}
        try:
            element = builder.extend(railing, tip, length=rules.PAST, bend=max(60.0, tip["section"][1]))
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, element)
        return {"FINISHED"}


def active_extension(context):
    obj = context.active_object
    if obj is None or not obj.select_get() or tool.Ifc.get() is None:
        return None
    try:
        element = tool.Ifc.get_entity(obj)
        return element if builder.extension_of(element) else None
    except RuntimeError:
        return None


EXTENSIONS = [
    ("STRAIGHT", "Straight On", ""),
    ("CORNER", "Round a Corner", ""),
    ("WALL", "Turned In", "To the wall or the railing"),
    ("DOWN", "Turned Down", ""),
    ("SCROLL", "Scroll", "On in the slope of the stair, then down and back into a coil"),
    ("FREE", "Drawn Line", "As it was drawn with Draw Line"),
]


EXTENSION_VALUES = ("shape", "on", "length", "turn", "second", "bend", "tall", "slim")


class EditExtension(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_handrail_extension"
    bl_label = "Handrail Extension"
    bl_description = "How it goes on: straight, round a corner, turned in or down, and how far"
    bl_options = {"REGISTER", "UNDO"}

    shape: bpy.props.EnumProperty(name="Goes", items=EXTENSIONS)
    on: bpy.props.FloatProperty(name="First in the Slope (mm)", min=0, max=5000, precision=0)
    length: bpy.props.FloatProperty(name="Length (mm)", min=0, max=50000, precision=0)
    turn: bpy.props.EnumProperty(name="To the", items=[("LEFT", "Left", ""), ("RIGHT", "Right", "")])
    second: bpy.props.FloatProperty(name="After the Corner (mm)", min=10, max=50000, precision=0)
    bend: bpy.props.FloatProperty(name="Bent, Radius (mm)", min=0, max=2000, precision=0)
    tall: bpy.props.FloatProperty(name="Height of the Scroll (mm)", min=60, max=2000, precision=0)
    slim: bpy.props.FloatProperty(name="Thickness of Its Bar (mm)", min=4, max=100, precision=0)

    @classmethod
    def poll(cls, context):
        if active_extension(context) is None:
            cls.poll_message_set("Select the extension of a handrail.")
            return False
        return True

    def invoke(self, context, event):
        data = builder.extension_of(active_extension(context))
        for name in EXTENSION_VALUES:
            setattr(self, name, data[name])
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        if (element := active_extension(context)) is None:
            return
        layout, data = self.layout, builder.extension_of(element)
        layout.prop(self, "shape")
        if self.shape == "SCROLL":
            layout.prop(self, "length", text="On in the Slope (mm)")
            layout.prop(self, "tall")
            layout.prop(self, "slim")
            return
        if abs(data["slope"]) > 0.02:
            layout.prop(self, "on")
        if self.shape == "FREE":
            if not data["path"]:
                layout.label(text="Draw its line first: Draw Line", icon="ERROR")
        else:
            layout.prop(self, "length")
        if self.shape == "CORNER":
            layout.row().prop(self, "turn", expand=True)
        if self.shape in ("CORNER", "DOWN"):
            layout.prop(self, "second", text="Down (mm)" if self.shape == "DOWN" else "After the Corner (mm)")
        layout.prop(self, "bend")

    def _execute(self, context):
        values = {k: getattr(self, k) for k in EXTENSION_VALUES}
        values = {k: round(v, 2) if isinstance(v, float) else v for k, v in values.items()}
        try:
            builder.change_extension(active_extension(context), **values)
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class ExtensionLength(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_handrail_extension_length"
    bl_label = "Length of the Extension"
    bl_options = {"REGISTER", "UNDO"}

    length: bpy.props.FloatProperty(name="Length", min=0.01, default=0.3, subtype="DISTANCE", unit="LENGTH")
    poll = EditExtension.poll

    def _execute(self, context):
        builder.change_extension(active_extension(context), length=round(self.length * 1000, 2))
        return {"FINISHED"}


def extension_length(element) -> float | None:
    data = builder.extension_of(element)
    return data["length"] / 1000 if data and data["shape"] != "FREE" else None


def extension_words(element) -> str | None:
    data = builder.extension_of(element)
    return next((words for key, words, _about in EXTENSIONS if key == data["shape"]), None) if data else None


# ---------------------------------------------------------------- gates


def active_gate(context):
    obj = context.active_object
    if obj is None or not obj.select_get() or tool.Ifc.get() is None:
        return None
    try:
        element = tool.Ifc.get_entity(obj)
        return element if element is not None and builder.railing_of(element)[0] is not None else None
    except RuntimeError:
        return None


class AddGate(_AtEnds, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_gate_add"
    bl_label = "Add Gate"
    bl_description = "Click where the gate comes in the railing. It looks like the railing, and is an object of its own"
    words = "Click where the gate comes     Type: width in mm     Esc: leave"
    nothing = "This railing has no level part that is long enough for a gate"

    at: bpy.props.FloatProperty(options={"SKIP_SAVE", "HIDDEN"})
    width: bpy.props.FloatProperty(default=900.0, min=300, max=6000, options={"HIDDEN"})
    chosen: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})

    def ends(self, context) -> list:
        """Every place its middle can have, 50 mm apart."""
        railing = active_railing(context)
        self.data, self.matrix = builder.line_of(railing), context.active_object.matrix_world.copy()
        self.data["gates"] = builder._own_gates(railing, self.data)
        self.design = builder.design_of(builder.type_of(railing))
        self.own = logic.Line(logic.drawn_path(self.data))
        self.first = 0.0 if self.own.closed else self.data["start"]
        out = []
        for i in range(self.own.n):
            if abs(self.own.slopes[i]) > 0.02 or (i < len(self.own.steps) and self.own.steps[i]):
                continue
            n = max(1, int(self.own.lengths[i] // 50))
            for k in range(n + 1):
                s = self.own.at[i] + self.own.lengths[i] * k / n
                x, y, z = self.own.spot(s, before=k == n)
                place = self.matrix @ (Vector((x, y, z + self.design["height"] / 2)) / 1000)
                out.append((place, s - self.first))
        return out

    def invoke(self, context, event):
        return self.begin(context, event)

    def look(self, context, event) -> None:
        super().look(context, event)
        self.fit(context)

    def fit(self, context) -> None:
        """Show it where it would stand, or say why it cannot."""
        self.line, self.fits = [], False
        new = {**logic.GATE, "at": self.spots[self.near][1], "width": self.width, "gate": "new"}
        try:
            places = logic.places_of(self.design, dict(self.data, gates=[*self.data["gates"], new]))
        except logic.RailingError as error:
            context.workspace.status_text_set(f"{error}     Type: width in mm     Esc: leave")
            return
        g = next(g for g in places if g["gate"] == "new")
        a, b = self.own.spot(g["from"]), self.own.spot(g["to"], before=True)
        high = self.design["height"]
        ring = [(*a[:2], a[2]), (*b[:2], b[2]), (*b[:2], b[2] + high), (*a[:2], a[2] + high), (*a[:2], a[2])]
        self.line, self.fits = [self.matrix @ (Vector(p) / 1000) for p in ring], True
        before, after = g["from"] - self.own.at[g["side"]], self.own.at[g["side"] + 1] - g["to"]
        context.workspace.status_text_set(
            f"{self.width:.0f} mm wide     {before:.0f} mm and {after:.0f} mm beside it     Type: width     Click: done     Esc: leave"
        )

    def show(self) -> None:
        spots, self.spots = self.spots, [self.spots[self.near]] if not self.line else []
        near, self.near = self.near, 0
        try:
            if self.spots or self.line:
                super().show()
        finally:
            self.spots, self.near = spots, near

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            self.look(context, event)
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"PASS_THROUGH"} if event.type != "LEFTMOUSE" else {"RUNNING_MODAL"}
        if event.type == "ESC":
            self.leave(context)
            return {"CANCELLED"}
        if event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER", "SPACE"}:
            if event.type == "LEFTMOUSE":
                self.look(context, event)
            if not self.fits:
                return {"RUNNING_MODAL"}
            self.leave(context)
            self.at, self.chosen = self.spots[self.near][1], True
            return self.execute(context)
        if event.type == "BACK_SPACE" or (event.ascii and event.ascii in "0123456789"):
            self.typed = self.typed[:-1] if event.type == "BACK_SPACE" else self.typed + event.ascii
            wide = float(self.typed or 0)
            if 300 <= wide <= 6000:
                self.width = wide
            self.fit(context)
            self.region.tag_redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def _execute(self, context):
        railing = active_railing(context)
        if not self.chosen:
            return {"CANCELLED"}
        try:
            gate = builder.add_gate(
                railing, round(self.at, 2), width=round(self.width, 2), **_free(railing, self.width)
            )
        except logic.RailingError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _select(context, gate)
        tell(self, railing)
        return {"FINISHED"}


def _free(railing, width: float) -> dict:
    """How far above the floor it begins, and to which side it opens. Outside the edge of a floor it hangs lower, or the
    gap would be too large there; then it can only open outwards."""
    line, design = builder.line_of(railing), builder.design_of(builder.type_of(railing))
    if not design["children"]:
        return {}
    level = {"path": [[0, 0, 0], [width + 1000, 0, 0]], "flip": line["flip"], "offset": line["offset"]}
    for under in (logic.GATE["under"], 20.0, 0.0, -30.0, -60.0):
        gate = {"at": width / 2 + 500, "width": width, "under": under}
        if rules.gate_gap(design, dict(level, gates=[gate])) <= rules.FOOT:
            return {"under": under, "opens": "IN" if under > 0 else "OUT"}
    return {}


class EditGate(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_gate"
    bl_label = "Gate"
    bl_description = "How wide it is, on which side it hangs and to which side it opens"
    bl_options = {"REGISTER", "UNDO"}

    width: bpy.props.FloatProperty(name="Between the Posts (mm)", min=300, max=6000, precision=0)
    double: bpy.props.BoolProperty(name="Two Leaves")
    hinge: bpy.props.EnumProperty(
        name="Hangs",
        items=[("START", "At the Start", "Of the line, as it was drawn"), ("END", "At the End", "")],
    )
    opens: bpy.props.EnumProperty(name="Opens", items=[("IN", "Inwards", "To the floor"), ("OUT", "Outwards", "")])
    under: bpy.props.FloatProperty(name="Above the Floor (mm)", min=-500, max=500, precision=0)
    at: bpy.props.FloatProperty(name="Its Middle along the Railing (mm)", precision=0)

    @classmethod
    def poll(cls, context):
        if active_gate(context) is None:
            cls.poll_message_set("Select a gate in a railing.")
            return False
        return True

    def invoke(self, context, event):
        _railing, g = builder.railing_of(active_gate(context))
        for name in GATE_VALUES:
            setattr(self, name, g[name])
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "width")
        layout.prop(self, "double")
        if not self.double:
            layout.row().prop(self, "hinge", expand=True)
        layout.row().prop(self, "opens", expand=True)
        layout.prop(self, "under")
        layout.prop(self, "at")
        railing = builder.railing_of(active_gate(context))[0] if active_gate(context) else None
        if railing is not None:
            draw_faults(layout, [f for f in faults_of(railing) if f.short.startswith("Gate")], 44)

    def _execute(self, context):
        values = {k: getattr(self, k) for k in GATE_VALUES}
        return change_gate(self, context, **{k: round(v, 2) if isinstance(v, float) else v for k, v in values.items()})


GATE_VALUES = ("width", "double", "hinge", "opens", "under", "at")


def change_gate(operator, context, **values):
    try:
        builder.change_gate(active_gate(context), **values)
    except logic.RailingError as error:
        operator.report({"ERROR"}, str(error))
        return {"CANCELLED"}
    return {"FINISHED"}


class GateWidth(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_gate_width"
    bl_label = "Width of the Gate"
    bl_options = {"REGISTER", "UNDO"}

    width: bpy.props.FloatProperty(name="Width", min=0.3, default=0.9, subtype="DISTANCE", unit="LENGTH")
    poll = EditGate.poll

    def _execute(self, context):
        return change_gate(self, context, width=round(self.width * 1000, 2))


class TurnGate(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railing_gate_turn"
    bl_label = "Turn Gate"
    bl_description = "Hang it on the other side, or let it open the other way"
    bl_options = {"REGISTER", "UNDO"}

    what: bpy.props.EnumProperty(items=[("hinge", "Hinge Side", ""), ("opens", "Opens Other Way", "")])
    poll = EditGate.poll

    def _execute(self, context):
        _railing, g = builder.railing_of(active_gate(context))
        other = {"START": "END", "END": "START", "IN": "OUT", "OUT": "IN"}
        return change_gate(self, context, **{self.what: other[g[self.what]]})


def is_part(element) -> bool:
    """A gate, or the extension of a handrail."""
    return bool(builder.gate_of(element) or builder.extension_of(element))


def gate_width(element) -> float | None:
    _railing, g = builder.railing_of(element)
    return g["width"] / 1000 if g else None


def gate_words(element) -> str | None:
    """How it opens, in a few words."""
    _railing, g = builder.railing_of(element)
    if not g:
        return None
    return ("Two leaves, " if g["double"] else "One leaf, ") + ("inwards" if g["opens"] == "IN" else "outwards")


# ---------------------------------------------------------------- the building rules


def draw_faults(layout, faults, width: int = 70, sources: bool = True) -> int:
    """Returns the number of lines."""
    lines = 0
    for fault in faults:
        column = layout.column(align=True)
        for i, words in enumerate(textwrap.wrap(fault.text, width)):
            lines += 1
            column.label(text=words, icon="ERROR" if i == 0 else "BLANK1")
        if sources:
            column.label(text=fault.source, icon="BLANK1")
            lines += 1
    return lines


class RailingRules(_OfOne, bpy.types.Operator):
    bl_idname = "bim.fork_railing_rules"
    bl_label = "Building Rules"
    bl_description = "What the Swedish building rules say about this railing"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        return {"FINISHED"}

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=440)

    def draw(self, context):
        railing = active_railing(context)
        if railing is None:
            return
        layout = self.layout
        layout.label(text="Building Rules")
        faults = faults_of(railing)
        if faults:
            draw_faults(layout, faults)
        else:
            layout.label(text="Nothing wrong in what can be measured", icon="CHECKMARK")
        column = layout.column(align=True)
        column.scale_y = 0.8
        for words in textwrap.wrap(rules.ABOUT, 78):
            column.label(text=words)


def rules_words(railing) -> str | None:
    if builder.type_of(railing) is None or builder.line_of(railing) is None:
        return None
    faults = faults_of(railing)
    return "Kept" if not faults else faults[0].short + (f" +{len(faults) - 1}" if len(faults) > 1 else "")


classes = (
    ForkRailingProperties,
    DrawRailing,
    PlaceOnEdges,
    FlipRailing,
    EditRailing,
    RailingLength,
    StretchRailing,
    ExtendHandrail,
    EditExtension,
    ExtensionLength,
    RailingRules,
    AddGate,
    EditGate,
    GateWidth,
    TurnGate,
)
