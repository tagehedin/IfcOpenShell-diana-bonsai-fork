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

import bpy
import shapely

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model import fork_start_from
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.model.slab import outline_is_closed
from bonsai.bim.module.pool import builder

LENGTHS = ("depth", "water", "thickness")


class ForkPoolProperties(bpy.types.PropertyGroup):
    depth: bpy.props.FloatProperty(
        name="Depth (mm)", default=600, min=50, precision=0, step=1000, description="From the floor to the bottom"
    )
    water: bpy.props.FloatProperty(
        name="Water Below Floor (mm)", default=200, min=0, precision=0, step=1000, description="0: level with the floor"
    )
    thickness: bpy.props.FloatProperty(name="Basin Thickness (mm)", default=200, min=10, precision=0, step=1000)
    basin: bpy.props.StringProperty(name="Basin", default="Betong", description="Material of the basin")

    def to_settings(self) -> dict:
        return {**{k: round(getattr(self, k), 1) for k in LENGTHS}, "basin": self.basin.strip() or "Betong"}


class DrawOutline(PolylineOperator):
    """Click round something, then Enter."""

    rounds = True  # points to whole steps, as walls
    asks = "Click a Corner"
    least = 3  # corners
    mends = False  # build() can do with an outline that crosses itself
    more_steps: dict = {}  # shown in the status bar

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _points(self) -> list:
        """The corners, each once, in metres."""
        if fork_start_from.waiting():
            return []
        data, points = tool.Model.get_polyline_props().insertion_polyline, []
        for p in data[0].polyline_points if data else ():
            if not points or abs(p.x - points[-1][0]) + abs(p.y - points[-1][1]) > 0.001:
                points.append((p.x, p.y))
        if len(points) > 1 and abs(points[0][0] - points[-1][0]) + abs(points[0][1] - points[-1][1]) < 0.001:
            points.pop()
        return points

    def _invoke(self, context, event):
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}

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
        steps = {self.asks: {"icons": True, "keys": ["MOUSE_LMB"]}}
        if len(self._points()) >= self.least:
            steps["Done"] = {"icons": True, "keys": ["EVENT_SPACEKEY", "EVENT_RETURN"]}
        self.handle_instructions(context, {**steps, **self.more_steps}, [])
        self.handle_mouse_move(context, event, should_round=self.rounds)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        if (
            not self.tool_state.is_input_on
            and event.value == "RELEASE"
            and event.type in {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
        ):
            return self._finish(context)
        self.handle_keyboard_input(context, event)
        self.handle_inserting_polyline(context, event)
        if outline_is_closed(self, event):
            return self._finish(context)
        cancel = self.handle_cancelation(context, event)
        return cancel if cancel is not None else {"RUNNING_MODAL"}

    def _finish(self, context):
        points = self._points()
        if len(points) < self.least:
            self.report(
                {"INFO"},
                f"Click at least {self.least} {'corners' if self.least > 2 else 'points' if self.least > 1 else 'point'}",
            )
            return {"RUNNING_MODAL"}
        if len(points) > 2 and not self.mends and not shapely.Polygon(points).is_valid:
            self.report({"WARNING"}, "The outline crosses itself. Backspace takes the last corner away")
            return {"RUNNING_MODAL"}
        self.tool_state.plane_method = None
        self.cleanup(context)
        return self.build(context, points)


class DrawPool(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_draw_pool"
    bl_label = "Draw Pool"
    bl_description = "Click round the water, then press Enter. The floor under it is cut open for the basin"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def build(self, context, points):
        container = tool.Root.get_default_container()
        storey = tool.Ifc.get_object(container) if container else None
        level = (storey.matrix_world.translation.z if storey else 0.0) + tool.Model.get_model_props().rl_slab
        try:
            basin = builder.create(points, level, container, context.window_manager.fork_pool.to_settings())
        except builder.PoolError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        bpy.ops.object.select_all(action="DESELECT")
        tool.Blender.set_active_object(tool.Ifc.get_object(basin))
        return {"FINISHED"}


class ChangePool(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_change_pool"
    bl_label = "Change Pool"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    what: bpy.props.EnumProperty(items=[(k, k.title(), "") for k in LENGTHS])
    value: bpy.props.FloatProperty(description="mm")

    @classmethod
    def poll(cls, context):
        element = tool.Ifc.get_entity(context.active_object) if context.active_object else None
        return element is not None and element.is_a("IfcSlab") and builder.data_of(element) is not None

    def _execute(self, context):
        basin = tool.Ifc.get_entity(context.active_object)
        try:
            builder.rebuild(basin, {**builder.data_of(basin), self.what: round(self.value, 1)})
        except builder.PoolError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


def _floors(context) -> list:
    elements = [tool.Ifc.get_entity(obj) for obj in context.selected_objects]
    return [e for e in elements if e is not None and hasattr(e, "HasOpenings") and builder.layered(e)]


class CutHole(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_cut_hole"
    bl_label = "Cut a Hole"
    bl_description = "Click round a hole through the selected floors, then press Enter"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT" and bool(_floors(context))

    def _invoke(self, context, event):
        self.guids = [e.GlobalId for e in _floors(context)]
        return super()._invoke(context, event)

    def build(self, context, points):
        outline, count = shapely.Polygon(points), 0
        for guid in self.guids:
            element = tool.Ifc.get().by_guid(guid)
            obj = tool.Ifc.get_object(element)
            if builder.outline_of(obj).intersection(outline).area < 1e-4:
                continue
            low, high = builder.heights_of(obj)
            builder.cut(element, points, low - builder.BEYOND / 1000, high + builder.BEYOND / 1000)
            count += 1
        if not count:
            self.report({"WARNING"}, "The outline lies beside the floor. No hole was made")
            return {"CANCELLED"}
        return {"FINISHED"}


class FillHoles(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_fill_hole"
    bl_label = "Fill a Hole"
    bl_description = "Take away the hole that was cut last"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and any(own_holes(e) for e in _floors(context))

    def _execute(self, context):
        for element in _floors(context):
            if holes := own_holes(element):
                tool.Geometry.remove_opening_feature(max(holes, key=lambda o: o.id()))
        return {"FINISHED"}


def own_holes(element) -> list:
    """Not those of pools, which go with their basin."""
    pset = builder.ifcopenshell.util.element.get_pset
    return [o for o in builder.holes_of(element) if not pset(o, builder.PSET, "Pool")]
