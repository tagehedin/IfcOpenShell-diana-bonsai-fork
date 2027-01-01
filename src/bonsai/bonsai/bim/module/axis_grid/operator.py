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
"""Grids: drawing with a preview, changing an axis, columns where the axes cross (fork, 2026-12-26)."""

import math

import blf
import bpy
import gpu
import ifcopenshell.util.element
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.axis_grid import builder, logic
from bonsai.bim.module.model.grid import parse_spacings, places
from bonsai.bim.module.pool.operator import DrawOutline

ABOUT = "Such as 6000, 2x5400, 6000"
MOST = 1000  # columns at a time


class ForkGridProperties(bpy.types.PropertyGroup):
    along: bpy.props.StringProperty(
        name="Along", default="3x6000", description=f"Distances between the numbered axes. {ABOUT}"
    )
    across: bpy.props.StringProperty(
        name="Across", default="2x6000", description=f"Distances between the lettered axes. {ABOUT}"
    )

    along_first: bpy.props.StringProperty(
        name="First Along",
        default="01",
        description="Name of the first numbered axis, such as 01 or B1. Or of several: B1, E1, B2",
    )
    across_first: bpy.props.StringProperty(
        name="First Across",
        default="A",
        description="Name of the first lettered axis, such as A or A1. Or of several: A1, C1, A2",
    )

    def first(self) -> tuple[str, str]:
        names = self.along_first.strip() or "01", self.across_first.strip() or "A"
        if any("/" in name for name in names):
            raise logic.GridError("Write the names without /")
        return names

    def to_places(self) -> tuple[list[float], list[float]]:
        out = []
        for text in (self.along, self.across):
            if not (spacings := parse_spacings(text)):
                raise logic.GridError(f'"{text}" can\'t be read. Write the distances as 6000, 2x5400, 6000')
            out.append(places(spacings, 0.0))
        return out[0], out[1]


# --- drawing ---------------------------------------------------------------------------------------------------

_handles: list = []
_axes: list = []  # [(name, start, end)] in the grid's frame, while it is drawn


def _start() -> tuple[Vector, float] | None:
    """(corner, angle) as the grid would be made now."""
    props = tool.Model.get_polyline_props()
    line = props.insertion_polyline
    points = [Vector((p.x, p.y, p.z)) for p in line[0].polyline_points] if line else []
    mouse = next((Vector((p.x, p.y, p.z)) for p in props.snap_mouse_point), None)
    if not points:
        return (mouse, 0.0) if mouse else None
    to = points[1] if len(points) > 1 else mouse
    way = (to - points[0]).to_2d() if to else Vector((1, 0))
    return points[0], math.atan2(way.y, way.x) if way.length > 0.001 else 0.0


def _preview() -> list[tuple[str, Vector, Vector]]:
    if not _axes or not (start := _start()):
        return []
    frame = Matrix.Translation(start[0]) @ Matrix.Rotation(start[1], 4, "Z")
    return [(name, frame @ Vector((*a, 0)), frame @ Vector((*b, 0))) for name, a, b in _axes]


def _draw_lines() -> None:
    try:
        if not (found := _preview()):
            return
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        batch = batch_for_shader(shader, "LINES", {"pos": [tuple(p) for _n, a, b in found for p in (a, b)]})
        gpu.state.blend_set("ALPHA")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 2.0)
        shader.uniform_float("color", (1.0, 0.55, 0.1, 0.9))
        batch.draw(shader)
        gpu.state.blend_set("NONE")
    except Exception as error:  # a drawing error must not repeat itself for ever
        print(f"Grid: it can't be shown while it is drawn: {error!r}")
        _axes.clear()


def _draw_names() -> None:
    region, view = bpy.context.region, bpy.context.region_data
    size = 13 * bpy.context.preferences.system.ui_scale
    blf.size(0, size)
    blf.enable(0, blf.SHADOW)
    blf.shadow(0, 3, 0, 0, 0, 1)
    blf.color(0, 1.0, 0.75, 0.4, 1.0)
    for name, *ends in _preview():
        for end in ends:
            if at := location_3d_to_region_2d(region, view, end):
                wide, high = blf.dimensions(0, name)
                blf.position(0, at.x - wide / 2, at.y - high / 2, 0)
                blf.draw(0, name)
    blf.disable(0, blf.SHADOW)


def _show(along: list[float], across: list[float], first: tuple[str, str]) -> None:
    stop_showing()
    numbered, lettered = logic.layout(along, across, first)
    _axes[:] = numbered + lettered
    add = bpy.types.SpaceView3D.draw_handler_add
    _handles.append(add(_draw_lines, (), "WINDOW", "POST_VIEW"))
    _handles.append(add(_draw_names, (), "WINDOW", "POST_PIXEL"))


def stop_showing() -> None:
    _axes.clear()
    while _handles:
        bpy.types.SpaceView3D.draw_handler_remove(_handles.pop(), "WINDOW")


class DrawGrid(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_grid_draw"
    bl_label = "Draw Grid"
    bl_description = "Click where A and 01 cross, then the direction the numbers go in. Enter after the first click: straight to the right"
    bl_options = {"REGISTER", "UNDO"}

    asks = "Corner, Then Direction"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def _invoke(self, context, event):
        try:
            self.places = context.window_manager.fork_grid.to_places()
            self.first = context.window_manager.fork_grid.first()
            logic.layout(*self.places, self.first)
        except logic.GridError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        result = super()._invoke(context, event)
        _show(*self.places, self.first)
        return result

    def cleanup(self, context):
        stop_showing()
        super().cleanup(context)

    def cancel(self, context):
        stop_showing()
        if hasattr(super(), "cancel"):
            super().cancel(context)

    def _modal(self, context, event):
        result = super()._modal(context, event)
        if result == {"RUNNING_MODAL"} and not self.tool_state.is_input_on and len(self._points()) > 1:
            return self._finish(context)
        return result

    def _finish(self, context):
        if not (points := self._points()):
            self.report({"INFO"}, "Click where the first two axes cross")
            return {"RUNNING_MODAL"}
        angle = math.atan2(points[1][1] - points[0][1], points[1][0] - points[0][0]) if len(points) > 1 else 0.0
        self.tool_state.plane_method = None
        self.cleanup(context)
        storey = tool.Root.get_default_container_elevation()
        grid = builder.create((*points[0], storey), angle, *self.places, self.first)
        for obj in context.selected_objects:
            obj.select_set(False)
        self.report({"INFO"}, f"{len(builder.all_of(grid))} axes. Click the letter or number of one to change it")
        return {"FINISHED"}


# --- changing --------------------------------------------------------------------------------------------------


def chosen_axis(context):
    obj = context.active_object
    element = tool.Ifc.get_entity(obj) if obj is not None and obj.select_get() else None
    return element if element is not None and element.is_a("IfcGridAxis") else None


class OfAxis(tool.Ifc.Operator):
    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT" and chosen_axis(context) is not None

    def _execute(self, context):
        try:
            self.change(context, chosen_axis(context))
        except logic.GridError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class RenameAxis(OfAxis, bpy.types.Operator):
    bl_idname = "bim.fork_grid_rename"
    bl_label = "Name of the Axis"
    bl_description = "Change its name here and in the drawings"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    bl_property = "name"

    name: bpy.props.StringProperty(name="Name")

    def invoke(self, context, event):
        self.name = chosen_axis(context).AxisTag or ""
        return context.window_manager.invoke_props_dialog(self, width=220, confirm_text="Rename")

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, "name")

    def change(self, context, axis):
        builder.rename(axis, self.name)


class ChangeAxis(OfAxis, bpy.types.Operator):
    bl_idname = "bim.fork_grid_change"
    bl_label = "Change Axis"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    what: bpy.props.EnumProperty(
        items=[
            ("DISTANCE", "Distance", ""),
            ("START", "Past the First", ""),
            ("END", "Past the Last", ""),
            ("ADD", "Add", ""),
            ("REMOVE", "Remove", ""),
        ]
    )
    value: bpy.props.FloatProperty(description="mm")

    def change(self, context, axis):
        if self.what == "DISTANCE":
            builder.set_distance(axis, round(self.value / 1000, 6))
            return
        if self.what in ("START", "END"):
            chosen = [tool.Ifc.get_entity(obj) for obj in context.selected_objects]
            chosen = tuple(e for e in chosen if e is not None and e != axis and e.is_a("IfcGridAxis"))
            count = builder.set_past(axis, self.what == "END", round(self.value / 1000, 6), chosen)
            if count > 1:
                self.report({"INFO"}, f"{count} axes end in line")
            return
        if self.what == "ADD":
            axis = builder.add_after(axis)
            tool.Blender.select_and_activate_single_object(context, tool.Ifc.get_object(axis))
            return
        builder.remove_axis(axis)


class RemoveGrid(OfAxis, bpy.types.Operator):
    bl_idname = "bim.fork_grid_remove"
    bl_label = "Take the Whole Grid Away?"
    bl_description = "All its axes, here and in the drawings"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def change(self, context, axis):
        builder.remove_grid(builder.grid_of(axis))


class ColumnsOnGrid(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_grid_columns"
    bl_label = "Column on Every Crossing"
    bl_description = "Place the chosen column wherever two axes cross. Where one stands already nothing is added"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT"

    def _execute(self, context):
        ifc_file, container = tool.Ifc.get(), tool.Root.get_default_container()
        kind = _column_type()
        if kind is None:
            self.report({"ERROR"}, "This project has no types for column yet. Make one with the Column tool")
            return {"CANCELLED"}
        axis = chosen_axis(context)
        grids = [builder.grid_of(axis)] if axis else ifc_file.by_type("IfcGrid")
        if not (found := builder.crossings(grids)):
            self.report({"ERROR"}, "There are no axes that cross. Draw a grid with the Grid tool first")
            return {"CANCELLED"}
        standing = [
            obj.matrix_world.translation.to_2d()
            for e in ifc_file.by_type("IfcColumn")
            if ifcopenshell.util.element.get_container(e) == container and (obj := tool.Ifc.get_object(e))
        ]
        free = [(p, turn) for p, turn in found if not any((p.to_2d() - s).length < 0.05 for s in standing)]
        if len(free) > MOST:
            self.report({"ERROR"}, f"That would be {len(free)} columns. {MOST} at a time is the most")
            return {"CANCELLED"}
        cursor, level = context.scene.cursor.location.copy(), tool.Root.get_default_container_elevation()
        made = []
        try:
            for point, turn in free:
                for obj in context.selected_objects:  # or it would go to the storey of what is selected
                    obj.select_set(False)
                context.scene.cursor.location = (point.x, point.y, level)
                bpy.ops.bim.add_occurrence("EXEC_DEFAULT", relating_type_id=kind.id())
                obj = context.active_object
                if turn:
                    place = obj.matrix_world.translation.copy()
                    obj.matrix_world = (
                        Matrix.Translation(place)
                        @ Matrix.Rotation(turn, 4, "Z")
                        @ (Matrix.Translation(-place) @ obj.matrix_world)
                    )
                    context.view_layer.update()
                    tool.Model.sync_object_ifc_position(obj)
                made.append(obj)
        finally:
            context.scene.cursor.location = cursor
        for obj in made:
            obj.select_set(True)
        there = len(found) - len(free)
        say = f"{len(made)} column{'' if len(made) == 1 else 's'} placed"
        self.report({"INFO"}, say + (f". {there} crossings had one already" if there else ""))
        return {"FINISHED"}


def _column_type():
    """The one that is chosen for the Column tool; before that has been used: the first by name."""
    ifc_file, props = tool.Ifc.get(), tool.Model.get_model_props()
    chosen = tool.Blender.get_enum_safe(props, "relating_type_id")
    if chosen and chosen.isdigit() and (kind := tool.Ifc.get_entity_by_id(int(chosen))) and kind.is_a("IfcColumnType"):
        return kind
    from bonsai.bim.module.model import type_memory

    last = type_memory._last.get((type_memory.file_token(ifc_file), "IfcColumnType"))
    kinds = sorted(ifc_file.by_type("IfcColumnType"), key=lambda t: (t.Name or "").lower())
    return next((k for k in kinds if k.id() == last), kinds[0] if kinds else None)
