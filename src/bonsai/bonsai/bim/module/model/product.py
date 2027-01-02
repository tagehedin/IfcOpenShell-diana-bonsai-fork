# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021, 2022 Dion Moult <dion@thinkmoult.com>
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
#
# pyright: reportUnnecessaryTypeIgnoreComment=error

import json
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, get_args

import bmesh
import bpy
import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.system
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.shape_builder
import ifcopenshell.util.system
import ifcopenshell.util.type
import ifcopenshell.util.unit
from bpy_extras.object_utils import AddObjectHelper
from mathutils import Matrix, Vector

import bonsai.core.aggregate
import bonsai.core.geometry
import bonsai.core.model as core
import bonsai.core.root
import bonsai.core.spatial
import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.helper import get_enum_items
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.model.data import AuthoringData
from bonsai.bim.module.model.decorator import PolylineDecorator, ProductDecorator
from bonsai.bim.module.model.fill_rehost import wall_frame
from bonsai.bim.module.model.polyline import PolylineOperator

from . import fork_against_wall, fork_fill_place, fork_linked_hole, mep, profile, slab, wall


class AddEmptyType(bpy.types.Operator, AddObjectHelper):
    bl_idname = "bim.add_empty_type"
    bl_label = "Add Empty Type"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obj = bpy.data.objects.new("TYPEX", None)
        context.scene.collection.objects.link(obj)
        rprops = tool.Root.get_root_props()
        rprops.ifc_product = "IfcElementType"
        tool.Blender.select_and_activate_single_object(context, obj)
        return {"FINISHED"}


PROFILE_TYPES = ("IfcColumnType", "IfcBeamType", "IfcMemberType", "IfcFootingType", "IfcPileType")


class AddDefaultType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.add_default_type"
    bl_label = "Create"
    bl_description = "Create Construction Type"
    bl_options = {"REGISTER", "UNDO"}
    ifc_element_type: bpy.props.StringProperty()

    def _execute(self, context):
        if not self.ifc_element_type:
            self.report({"ERROR"}, "No element type specified.")
            return {"CANCELLED"}
        if tool.Ifc.get_schema() == "IFC2X3" and self.ifc_element_type in PROFILE_TYPES:  # fork: it stopped halfway
            name = self.ifc_element_type.removeprefix("Ifc").removesuffix("Type").lower()
            self.report(
                {"ERROR"},
                f"An IFC2X3 file can't hold {name} types with a profile. Use Create New in the Type Manager with "
                "Custom Extruded Solid, or convert the project to IFC4",
            )
            return {"CANCELLED"}
        props = tool.Root.get_root_props()
        props.ifc_product = "IfcElementType"
        props.ifc_class = self.ifc_element_type
        suggested = not props.name or any(t.Name == props.name for t in tool.Ifc.get().by_type("IfcTypeObject"))
        if suggested:
            # fork: it reused the name of the last created type, so the first column type was called as a door
            props.name = f"New {self.ifc_element_type.removeprefix('Ifc').removesuffix('Type').removesuffix('Style')}"
        if self.ifc_element_type == "IfcWallType":
            if tool.Ifc.get().schema == "IFC2X3":
                props.ifc_predefined_type = "STANDARD"
            else:
                props.ifc_predefined_type = "SOLIDWALL"
            props.representation_template = "LAYERSET_AXIS2"
        elif self.ifc_element_type == "IfcRailingType":
            props.ifc_predefined_type = "BALUSTRADE"
            props.representation_template = "RAILING"

        elif self.ifc_element_type == "IfcRoofType":
            props.ifc_predefined_type = "HIP_ROOF"
            props.representation_template = "ROOF"
        elif self.ifc_element_type == "IfcSlabType":
            props.ifc_predefined_type = "FLOOR"
            props.representation_template = "LAYERSET_AXIS3"

        elif self.ifc_element_type == "IfcDoorStyle":  # fork: IFC2X3; they got the last used representation
            props.representation_template = "DOOR"
        elif self.ifc_element_type == "IfcWindowStyle":
            props.representation_template = "WINDOW"
        elif self.ifc_element_type == "IfcDoorType":
            props.ifc_predefined_type = "DOOR"
            props.representation_template = "DOOR"
        elif self.ifc_element_type == "IfcWindowType":
            props.ifc_predefined_type = "WINDOW"
            props.representation_template = "WINDOW"

        elif self.ifc_element_type == "IfcColumnType":
            props.ifc_predefined_type = "COLUMN"
            props.representation_template = "PROFILESET"
        elif self.ifc_element_type == "IfcBeamType":
            props.ifc_predefined_type = "BEAM"
            props.representation_template = "PROFILESET"
        elif self.ifc_element_type == "IfcMemberType":
            props.ifc_predefined_type = "CHORD"
            props.representation_template = "PROFILESET"
        elif self.ifc_element_type == "IfcPlateType":
            props.ifc_predefined_type = "SHEET"
            props.representation_template = "LAYERSET_AXIS3"
        elif self.ifc_element_type == "IfcFootingType":
            props.ifc_predefined_type = "FOOTING_BEAM"
            props.representation_template = "PROFILESET"
        elif self.ifc_element_type == "IfcPileType":
            props.ifc_predefined_type = "COHESION"
            props.representation_template = "PROFILESET"

        elif self.ifc_element_type == "IfcDuctSegmentType":
            props.ifc_predefined_type = "RIGIDSEGMENT"
            props.representation_template = "FLOW_SEGMENT_RECTANGULAR"
        elif self.ifc_element_type == "IfcPipeSegmentType":
            props.ifc_predefined_type = "RIGIDSEGMENT"
            props.representation_template = "FLOW_SEGMENT_CIRCULAR"

        elif self.ifc_element_type == "IfcStairFlightType":
            props.ifc_predefined_type = "STRAIGHT"
            props.representation_template = "STAIR"
        elif self.ifc_element_type == "IfcRampFlightType":
            props.ifc_predefined_type = "STRAIGHT"
            props.representation_template = "LAYERSET_AXIS3"

        elif self.ifc_element_type == "IfcFurnitureType":
            props.ifc_predefined_type = "CHAIR"
            props.representation_template = "MESH"
        elif self.ifc_element_type == "IfcSanitaryTerminalType":
            props.ifc_predefined_type = "TOILETPAN"
            props.representation_template = "MESH"
        elif self.ifc_element_type == "IfcLightFixtureType":
            props.ifc_predefined_type = "DIRECTIONSOURCE"
            props.representation_template = "MESH"
        elif self.ifc_element_type == "IfcElectricApplianceType":
            props.ifc_predefined_type = "WASHINGMACHINE"
            props.representation_template = "MESH"
        elif self.ifc_element_type == "IfcGeographicElementType":
            if tool.Ifc.get().schema == "IFC4":
                props.ifc_predefined_type = "USERDEFINED"
                props.ifc_userdefined_type = "VEGETATION"
            elif tool.Ifc.get().schema == "IFC4X3":
                props.ifc_predefined_type = "VEGETATION"
            props.representation_template = "MESH"

        if props.representation_template == "PROFILESET":
            props.profile = "-"  # fork: a profile of its own, not the one last chosen in the Create New dialog
        bpy.ops.bim.add_element()
        if suggested:
            props.name = ""  # or the next dialog suggests "New Column" for something else


DOORS_AND_WINDOWS = ("IfcDoorType", "IfcWindowType", "IfcDoorStyle", "IfcWindowStyle")  # the last two: IFC2X3


class DrawOccurrence(bpy.types.Operator, PolylineOperator, tool.Ifc.Operator):
    bl_idname = "bim.draw_occurrence"
    bl_label = "Draw Occurrence"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.space_data.type == "VIEW_3D"

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    # fork: a door or window goes into the wall under the mouse, without holding Ctrl. Before, the click went through
    # the wall to the floor plane behind it and left a loose door there, without a word.
    def _needs_wall(self) -> bool:
        relating_type = getattr(self, "relating_type", None)  # not known yet when the first event comes
        return bool(relating_type and relating_type.is_a() in DOORS_AND_WINDOWS)

    # fork: a door or a window looks for a wall, not for points. Ctrl held places it loose, and is no switch then
    def _has_switch(self) -> bool:
        return not self._needs_wall() and super()._has_switch()

    def _wants_snap(self, event) -> bool:
        return event.ctrl if self._needs_wall() else super()._wants_snap(event)

    def _type_object(self):
        return tool.Ifc.get_object(self.relating_type)

    def _aim_at_wall(self, context, event) -> None:
        """Remember the wall under the mouse and let the preview stand in it."""
        self.wall_hit = fork_linked_hole.aimed = None
        PolylineDecorator.wall_text = ()
        points = tool.Model.get_polyline_props().snap_mouse_point
        if not self._needs_wall() or not points:
            return
        snapped = self.snapping_points[0]
        # to a corner, midpoint or edge. A grid line has no object: a wall that stands on it is still a wall
        if event.ctrl and snapped["type"] != "Face" and snapped.get("object") is not None:
            return
        from bonsai.bim.module.model import curved_wall, plan_host

        if plan_host.is_open_plan(context):
            if (found := plan_host.wall_at(context, event)) is None:
                self._aim_at_linked_hole(context, event)
                return
            obj, local = found
        else:
            mouse = (event.mouse_region_x, event.mouse_region_y)
            origin, _, direction = tool.Raycast.get_viewport_ray_data(context, mouse)
            hit, location, _, _, obj, _ = tool.Raycast.visible_ray_cast(
                context, context.evaluated_depsgraph_get(), Vector(origin), Vector(direction)
            )
            obj = obj.original if hit and obj is not None else None
            element = tool.Ifc.get_entity(obj) if obj is not None else None
            if element is None or not element.is_a("IfcWall"):
                self._aim_at_linked_hole(context, event)
                return
            local = obj.matrix_world.inverted() @ location
        frame, type_obj, text = wall_frame(obj), self._type_object(), None
        if frame is None or type_obj is None or curved_wall.is_curved(tool.Ifc.get_entity(obj)):
            local.x = round(local.x, 2)  # 10 mm steps from the start of the wall
        else:
            within = partial(self._within_wall, frame, type_obj, fork_fill_place.turned(frame, local))
            local.x, text = fork_fill_place.place(context, frame, local, self.relating_type, type_obj, within)
        location = obj.matrix_world @ local
        self.wall_hit = (obj.name, location)
        points[0].x, points[0].y, points[0].z = location
        points[0].snap_object = obj.name
        PolylineDecorator.wall_text = self._wall_distances(obj, local) if text is None else text

    def _aim_at_linked_hole(self, context, event) -> None:
        """A wall of a linked file has its holes already: the door is put in the one that is pointed at."""
        if event.ctrl:
            return
        found = fork_linked_hole.aim(context, event, self.relating_type, tool.Ifc.get_object(self.relating_type))
        if found is None:
            return
        fork_linked_hole.aimed, PolylineDecorator.wall_text = found
        points = tool.Model.get_polyline_props().snap_mouse_point
        points[0].x, points[0].y, points[0].z = fork_linked_hole.aimed.translation
        points[0].snap_object = ""

    FLUSH = 0.03  # m: this close to an end it stands exactly at the end

    def _within_wall(self, frame, type_obj, turned: bool, x: float, left: float, right: float) -> float:
        """x, moved so the door or window stops at the corners, or else at the wall's ends (as with Slide): beside a
        corner it used to be cut into the crossing wall as well. One that is wider than that stays where it was aimed."""
        xs = [corner[0] for corner in type_obj.bound_box]
        low, high = (-max(xs), -min(xs)) if turned else (min(xs), max(xs))
        if high - low > right - left + 1e-6:
            left, right = frame.x0, frame.x1
        if high - low > right - left + 1e-6:
            return x
        ends = (left - low, right - high)
        near = min(ends, key=lambda end: abs(end - x))
        return near if abs(near - x) < self.FLUSH else min(max(x, ends[0]), ends[1])

    # fork: a toilet or a cabinet turns its back to the wall one points at
    def _aim_against_wall(self, context, event, typed: Vector | None = None) -> None:
        fork_against_wall.aimed = None
        points = tool.Model.get_polyline_props().snap_mouse_point
        if not fork_against_wall.is_for(self.relating_type) or not (points or typed):
            return
        if getattr(self, "against", None) is None:
            self.against = fork_against_wall.Aim()
        point = typed or Vector((points[0].x, points[0].y, tool.Root.get_default_container_elevation()))
        fork_against_wall.aimed = self.against.place(
            context, self.relating_type, point, exact=typed is not None or self._snapped_to_a_point()
        )

    def _wall_distances(self, wall_obj, local) -> tuple[str, ...]:
        """How far the door or window will stand from both ends of a curved wall, for the label at the mouse."""
        from bonsai.bim.module.model import curved_wall

        type_obj = self._type_object()
        if type_obj is None or not curved_wall.is_curved(tool.Ifc.get_entity(wall_obj)):
            return ()
        centre = curved_wall._local_centre(type_obj)
        aimed = curved_wall.aimed_matrix(wall_obj, wall_obj.matrix_world @ local, centre)
        gaps = curved_wall.distances(wall_obj, aimed, centre)
        return tuple(f"{n}: {tool.Polyline.format_input_ui_units(g)}" for n, g in zip(("To start", "To end"), gaps))

    def _read_place(self, context, event) -> bool:
        """fork: the distance to the corner, typed, and F for the other hinge side. Was the event one of these?"""
        if event.type == "F" and not (event.ctrl or event.alt or event.oskey):
            if event.value == "PRESS" and not event.is_repeat:
                if (twin := fork_fill_place.other_hand(self.relating_type)) is None:
                    what = "door" if "Door" in self.relating_type.is_a() else "window"
                    self.report({"INFO"}, f"This {what} has no hinge side")
                else:
                    tool.Model.get_model_props().relating_type_id = str(twin.id())
                    self.relating_type = twin
                    ProductDecorator.install(context)
                    self._aim_at_wall(context, event)
            return True
        if not (what := fork_fill_place.read(event)):
            return False
        if what == "PLACE":
            self._place_in_wall(context, event)
        else:
            self._aim_at_wall(context, event)
        return True

    def _place_in_wall(self, context, event) -> None:
        self.create_occurrence(context, event)
        fork_fill_place.typed = ""

    def cleanup(self, context) -> None:
        PolylineDecorator.wall_text = ()
        fork_against_wall.aimed = None
        fork_linked_hole.forget()
        fork_fill_place.typed = ""
        super().cleanup(context)

    def _create_in_wall(self, context) -> None:
        from bonsai.bim.module.littera import auto
        from bonsai.bim.module.model import fill_inset

        name, location = self.wall_hit
        if (obj := bpy.data.objects.get(name)) is None:
            return
        tool.Blender.select_and_activate_single_object(context, obj)
        context.scene.cursor.location = location
        tool.Polyline.clear_polyline()
        auto.given.clear()
        fill_inset.by_hand = True
        try:
            bpy.ops.bim.add_occurrence("INVOKE_DEFAULT")
        finally:
            fill_inset.by_hand = False
        auto.tell(self)
        obj.select_set(False)

    def _create_in_linked_hole(self, context) -> None:
        from bonsai.bim.module.littera import auto

        bpy.ops.object.select_all(action="DESELECT")  # or it would be placed in the selected wall
        context.view_layer.objects.active = None
        context.scene.cursor.location = fork_linked_hole.aimed.translation
        tool.Polyline.clear_polyline()
        auto.given.clear()
        bpy.ops.bim.add_occurrence("INVOKE_DEFAULT")
        auto.tell(self)

    def _place_typed(self, context, event) -> None:
        """fork: Tab and a typed X and Y, then Enter, as when drawing walls. The label at the mouse showed the
        coordinates, but nothing that was typed counted."""
        if self.recalculate_inputs(context):
            self.create_occurrence(context, event, typed=True)
        self.tool_state.mode = "Mouse"
        self.tool_state.is_input_on = False
        self.input_type = self.tool_state.input_type = None
        self.number_input, self.number_output = [], ""

    def create_occurrence(self, context, event, typed: bool = False):
        from bonsai.bim.module.littera import auto

        if not self.relating_type:
            return {"FINISHED"}

        if self._needs_wall():
            self._aim_at_wall(context, event)
            if self.wall_hit:
                self._create_in_wall(context)
                return
            if fork_linked_hole.aimed is not None:
                self._create_in_linked_hole(context)
                return
            if not event.ctrl:
                self.report(
                    {"WARNING"},
                    "Point at a wall, or at a hole in a linked one. Hold Ctrl to place it loose, outside a wall",
                )
                return

        result = tool.Polyline.insert_polyline_point(self.input_ui, self.tool_state)
        if result:
            self.report({"WARNING"}, result)

        # TODO: when this workflow matures a bit, recode it so it doesn't rely on selection and cursor
        # Select snapped object so we can insert doors and windows
        polyline_props = tool.Model.get_polyline_props()
        snap_prop = polyline_props.snap_mouse_point[0]
        snap_obj = None if typed else bpy.data.objects.get(snap_prop.snap_object)
        if typed:
            bpy.ops.object.select_all(action="DESELECT")  # or it would be placed in the selected object
        if snap_obj:
            try:
                # During undo, sometimes objects get invalidated.
                # This is a safe way to check for invalid objects.
                snap_obj.name
                snap_obj = bpy.data.objects.get(snap_obj.name)
                snap_obj.name
                tool.Blender.select_and_activate_single_object(context, snap_obj)
            except:
                pass

        point = polyline_props.insertion_polyline[0].polyline_points[0]
        context.scene.cursor.location = Vector((point.x, point.y, point.z))
        self._aim_against_wall(context, event, context.scene.cursor.location.copy() if typed else None)
        if fork_against_wall.aimed is not None:
            context.scene.cursor.location.xy = fork_against_wall.aimed.translation.xy
        tool.Polyline.clear_polyline()

        auto.given.clear()
        bpy.ops.bim.add_occurrence("INVOKE_DEFAULT")
        auto.tell(self)

        if snap_obj:
            snap_obj.select_set(False)

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def _modal(self, context, event):
        if self._handle_snap_timer(context, event):
            if event.type == "TIMER" and hasattr(self, "relating_type"):
                self._aim_at_wall(context, event)  # the timer has just put the preview back on the floor plane
                self._aim_against_wall(context, event)
            return {"RUNNING_MODAL"}

        # Ensure state of BIM tool props is valid
        props = tool.Model.get_model_props()
        relating_type_id = tool.Blender.get_enum_safe(props, "relating_type_id")
        relating_type_id_data = AuthoringData.data["relating_type_id"]
        if not relating_type_id and relating_type_id_data:
            props.relating_type_id = relating_type_id_data[0][0]

        self.relating_type = None
        relating_type_id = props.relating_type_id
        if relating_type_id:
            self.relating_type = tool.Ifc.get().by_id(int(relating_type_id))

        if not self.relating_type:
            self.report({"WARNING"}, "You need to select a type.")
            self.cleanup(context)
            return {"FINISHED"}

        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()

        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}

        turns = fork_against_wall.is_for(self.relating_type)
        hints = {"Turn": {"icons": True, "keys": ["EVENT_R"]}} if turns else {}
        if self._needs_wall():
            hints = {"Type the Distance to the Corner": {"icons": False, "keys": [""]}}
            if "Door" in self.relating_type.is_a() or fork_fill_place.has_other_hand(self.relating_type):
                hints |= {"Hinge Side": {"icons": True, "keys": ["EVENT_F"]}}
        self.handle_instructions(context, hints)
        self.handle_mouse_move(context, event)
        if self._needs_wall() and self._read_place(context, event):
            return {"RUNNING_MODAL"}
        if turns and event.type == "R" and event.value == "PRESS" and not self.tool_state.is_input_on:
            if getattr(self, "against", None) is None:
                self.against = fork_against_wall.Aim()
            self.against.quarters += -1 if event.shift else 1
            self._aim_against_wall(context, event)
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            self._aim_at_wall(context, event)
            self._aim_against_wall(context, event)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)

        if not self.tool_state.is_input_on and event.value == "RELEASE" and event.type in {"RIGHTMOUSE"}:
            self.tool_state.axis_method = None
            self.cleanup(context)
            return {"FINISHED"}

        if not self._needs_wall():
            if self.tool_state.is_input_on and event.value == "RELEASE" and event.type in {"RET", "NUMPAD_ENTER"}:
                self._place_typed(context, event)
                return {"RUNNING_MODAL"}
            self.handle_keyboard_input(context, event)

        # fork: Enter is a click for what goes in a wall, if it was pressed here and not to take the tool
        if self._needs_wall() and event.type in {"RET", "NUMPAD_ENTER"}:
            pressed, self.enter_pressed = getattr(self, "enter_pressed", False), event.value == "PRESS"
            if pressed and event.value == "RELEASE":
                self._place_in_wall(context, event)
            return {"RUNNING_MODAL"}

        if not self.tool_state.is_input_on and event.value == "RELEASE" and event.type == "LEFTMOUSE":
            self._place_in_wall(context, event)

        cancel = self.handle_cancelation(context, event)
        if cancel is not None:
            return cancel

        return {"RUNNING_MODAL"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        from bonsai.bim.module.model import type_memory

        type_memory.restore_height()  # fork: a beam may still be selected
        type_memory.restore_slope()
        super().invoke(context, event)
        ProductDecorator.install(context)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


class AddOccurrence(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.add_occurrence"
    bl_label = "Add Type Occurrence"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Add Type Instance"
    relating_type_id: bpy.props.IntProperty(default=0, options={"SKIP_SAVE"})
    from_invoke: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})
    representation_template: bpy.props.EnumProperty(
        name="Representation Template",
        items=(
            ("EMPTY", "No Geometry", "Start with an empty object"),
            None,
            (
                "MESH",
                "Custom Tessellation",
                "Create a basic tessellated or faceted cube",
            ),
            (
                "EXTRUSION",
                "Custom Extruded Solid",
                "An extrusion from an arbitrary profile",
            ),
        ),
    )

    def invoke(self, context, event):
        props = tool.Model.get_model_props()
        relating_type_id = self.relating_type_id or props.relating_type_id
        if (
            relating_type_id
            and (relating_type := tool.Ifc.get().by_id(int(relating_type_id)))
            and not relating_type.RepresentationMaps
        ):
            if (material := ifcopenshell.util.element.get_material(relating_type)) and (
                material.is_a("IfcMaterialProfileSet") or material.is_a("IfcMaterialLayerSet")
            ):
                return self.execute(context)
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def draw(self, context):
        row = self.layout.row()
        row.prop(self, "representation_template", text="")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        props = tool.Model.get_model_props()
        relating_type_id = self.relating_type_id or props.relating_type_id

        if not relating_type_id:
            return {"FINISHED"}

        # Check relating_type_id enum_items since it's possible
        # that we're adding e.g. IfcRoofType being in a Slab Tool
        # and roof type id won't be present in the relating_type_id enum.
        if self.from_invoke and str(self.relating_type_id) in AuthoringData.data["relating_type_id"]:
            props.relating_type_id = str(self.relating_type_id)

        building_obj, building_element = None, None
        if len(context.selected_objects) == 1 and context.active_object:
            building_obj = context.active_object
            building_element = tool.Ifc.get_entity(building_obj)

        self.container = None
        self.container_obj = None
        if (
            building_obj
            and building_element
            and (container := ifcopenshell.util.element.get_container(building_element))
        ):
            self.container = container
            self.container_obj = tool.Ifc.get_object(container)
        elif container := tool.Root.get_default_container():
            self.container = container
            self.container_obj = tool.Ifc.get_object(container)

        try:
            relating_type = tool.Ifc.get().by_id(int(relating_type_id))
        except (RuntimeError, ValueError):
            self.report({"ERROR"}, "Invalid type specified.")
            return {"CANCELLED"}
        ifc_class = relating_type.is_a()
        instance_class = ifcopenshell.util.type.get_applicable_entities(ifc_class, tool.Ifc.get().schema)[0].ifc_class
        material = ifcopenshell.util.element.get_material(relating_type)

        existing_context = None
        for existing_occurrence in ifcopenshell.util.element.get_types(relating_type):
            if existing_obj := tool.Ifc.get_object(existing_occurrence):
                existing_context = tool.Geometry.get_active_representation_context(existing_obj)
                if existing_context and existing_context.ContextType == "Plan":
                    existing_context = None  # fork: a drawing's flat symbol; holes and levels need the real shape
                break

        if material and material.is_a("IfcMaterialProfileSet"):
            if obj := profile.DumbProfileGenerator(relating_type).generate():
                tool.Blender.select_and_activate_single_object(context, obj)
                if relating_type.is_a("IfcFlowSegmentType"):
                    self.set_flow_segment_rl(obj)
                    mep.MEPGenerator(relating_type).setup_ports(obj)
                return {"FINISHED"}
        elif material and material.is_a("IfcMaterialLayerSet"):
            if self.generate_layered_element(ifc_class, relating_type):
                tool.Blender.select_and_activate_single_object(context, context.selected_objects[-1])
                return {"FINISHED"}
        elif not relating_type.RepresentationMaps:
            mesh = None if self.representation_template == "EMPTY" else bpy.data.meshes.new("Mesh")
            obj = bpy.data.objects.new(tool.Model.generate_occurrence_name(relating_type, instance_class), mesh)
            obj.location = bpy.context.scene.cursor.location
            element = bonsai.core.root.assign_class(
                tool.Ifc,
                tool.Collector,
                tool.Root,
                obj=obj,
                ifc_class=instance_class,
                should_add_representation=False,
            )
            bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating_type)

            rprops = tool.Root.get_root_props()
            ifc_context = None
            if get_enum_items(rprops, "contexts", context):
                ifc_context = int(rprops.contexts or "0") or None
                if ifc_context:
                    ifc_context = tool.Ifc.get().by_id(ifc_context)

            if self.representation_template == "EMPTY" or not ifc_context:
                pass
            elif self.representation_template == "MESH":
                builder = ifcopenshell.util.shape_builder.ShapeBuilder(tool.Ifc.get())
                unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
                bm = bmesh.new()
                bmesh.ops.create_cube(bm, size=0.5)
                verts = [v.co / unit_scale for v in bm.verts]
                faces = [[v.index for v in p.verts] for p in bm.faces]
                item = builder.mesh(verts, faces)
                bm.free()
                representation = builder.get_representation(ifc_context, [item])
                ifcopenshell.api.geometry.assign_representation(tool.Ifc.get(), element, representation)
                bonsai.core.geometry.switch_representation(
                    tool.Ifc,
                    tool.Geometry,
                    obj=obj,
                    representation=representation,
                )
            elif self.representation_template == "EXTRUSION":
                builder = ifcopenshell.util.shape_builder.ShapeBuilder(tool.Ifc.get())
                unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
                curve = builder.rectangle(size=Vector((0.5, 0.5)) / unit_scale)
                item = builder.extrude(curve, magnitude=0.5 / unit_scale)
                representation = builder.get_representation(ifc_context, [item])
                ifcopenshell.api.geometry.assign_representation(tool.Ifc.get(), element, representation)
                bonsai.core.geometry.switch_representation(
                    tool.Ifc,
                    tool.Geometry,
                    obj=obj,
                    representation=representation,
                )
            return

        mesh = bpy.data.meshes.new(name="Instance")
        obj = bpy.data.objects.new(tool.Model.generate_occurrence_name(relating_type, instance_class), mesh)

        obj.location = context.scene.cursor.location
        fork_against_wall.turn_new(obj)
        fork_linked_hole.stand_new(obj)

        element = bonsai.core.root.assign_class(
            tool.Ifc, tool.Collector, tool.Root, obj=obj, ifc_class=instance_class, should_add_representation=False
        )

        element = tool.Ifc.get_entity(obj)
        bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating_type)

        if existing_context:
            representation = ifcopenshell.util.representation.get_representation(element, existing_context)
        else:
            representation = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
        if not representation and element.Representation:
            representation = element.Representation.Representations[0]

        from bonsai.bim.module.drawing import fork_new_shape

        if representation and not fork_new_shape.has_shape(obj, representation):  # fork
            bonsai.core.geometry.switch_representation(
                tool.Ifc,
                tool.Geometry,
                obj=obj,
                representation=representation,
            )

        # Update required as core.type.assign_type may change obj.data
        context.view_layer.update()

        if (
            building_obj
            and building_element
            and building_element.is_a() in ["IfcWall", "IfcWallStandardCase", "IfcCovering", "IfcElementAssembly"]
            and instance_class in ["IfcWindow", "IfcDoor"]
        ):
            # Fills should be a sibling to the building element
            parent = ifcopenshell.util.element.get_aggregate(building_element)
            if parent:
                parent_obj = tool.Ifc.get_object(parent)
                bonsai.core.aggregate.assign_object(
                    tool.Ifc, tool.Aggregate, tool.Collector, relating_obj=parent_obj, related_obj=obj
                )
            else:
                parent = ifcopenshell.util.element.get_container(building_element)
                if parent:
                    bonsai.core.spatial.assign_container(
                        tool.Ifc, tool.Collector, tool.Spatial, container=parent, objs=[obj]
                    )

        # set occurrences properties for the types defined with modifiers
        if instance_class in ["IfcWindow", "IfcDoor"]:
            pset_name = f"BBIM_{instance_class[3:]}"
            bbim_pset = ifcopenshell.util.element.get_psets(element).get(pset_name, None)
            if bbim_pset:
                bbim_prop_data = json.loads(bbim_pset["Data"])
                element.OverallWidth = bbim_prop_data["overall_width"]
                element.OverallHeight = bbim_prop_data["overall_height"]

        if (
            building_obj
            and building_element
            and building_element.is_a() in ["IfcWall", "IfcWallStandardCase", "IfcCovering", "IfcElementAssembly"]
            and instance_class in ["IfcWindow", "IfcDoor"]
        ):
            # TODO For now we are hardcoding windows and doors as a prototype
            if error := tool.Model.add_filled_opening(building_obj, obj):
                # The filling still exists (contained like its host) but is not cut
                # into the host: tell the user instead of failing silently.
                self.report(
                    {"WARNING"},
                    f"{obj.name} was added but NOT cut into {building_obj.name}: the 3D cursor is not on "
                    f"a solid part of it (e.g. inside another opening). Undo, move the cursor and add again. ({error})",
                )
        else:
            if self.container_obj:
                bonsai.core.spatial.assign_container(
                    tool.Ifc, tool.Collector, tool.Spatial, container=self.container, objs=[obj]
                )
                if props.rl_mode == "BOTTOM":
                    # fork: raised when a part of it is below its origin, but what hangs on a wall stays at its height.
                    # The type is asked: in a plan the object itself shows a flat symbol
                    shape = tool.Ifc.get_object(relating_type)
                    shape = shape if shape is not None and shape.type == "MESH" and len(shape.data.vertices) else obj
                    lowest = min(tool.Blender.get_object_bounding_box(shape)["min_z"], 0.0)
                    obj.location.z = self.container_obj.location.z - lowest
                elif props.rl_mode == "CONTAINER":
                    obj.location.z = self.container_obj.location.z
                elif props.rl_mode == "CURSOR":
                    pass

        fork_linked_hole.stand_new(obj)
        context.view_layer.update()  # fork: or the height it just got is not written before the file is saved
        tool.Model.sync_object_ifc_position(obj)

        if instance_class in ("IfcWindow", "IfcDoor"):  # fork: the first one placed gives its type a type mark
            from bonsai.bim.module.littera import auto

            auto.placed(self, context, relating_type, obj, building_element)

        for port in ifcopenshell.util.system.get_ports(relating_type):
            mat = Matrix(ifcopenshell.util.placement.get_placement(port.ObjectPlacement, should_return_si=True))
            mat = obj.matrix_world @ mat
            new_port = ifcopenshell.api.system.add_port(ifc_file, element=element)
            new_port.PredefinedType = port.PredefinedType
            new_port.SystemType = port.SystemType
            ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=new_port, matrix=mat, is_si=True)

        fork_new_shape.show(context, element)

        if ifc_class == "IfcDoorType" and len(context.selected_objects) >= 1:
            pass
        else:
            tool.Blender.select_and_activate_single_object(context, obj)
        return {"FINISHED"}

    def set_flow_segment_rl(self, obj):
        if self.container_obj:
            props = tool.Model.get_model_props()
            obj.location[2] = self.container_obj.location[2] + props.rl2

    @staticmethod
    def generate_layered_element(ifc_class: str, relating_type: ifcopenshell.entity_instance) -> bool:
        usage = tool.Model.get_usage_type(relating_type)

        obj = None
        if usage == "LAYER3":
            obj = slab.DumbSlabGenerator(relating_type).generate()
        elif usage == "LAYER2":
            obj = wall.DumbWallGenerator(relating_type).generate()
        else:
            pass  # Dumb block generator? Eh? :)

        if obj:
            material = ifcopenshell.util.element.get_material(tool.Ifc.get_entity(obj))
            material.LayerSetDirection = f"AXIS{usage[-1]}"
            return True
        return False


class ChangeTypePage(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.change_type_page"
    bl_label = "Change Type Page"
    bl_options = {"REGISTER"}
    page: bpy.props.IntProperty()

    if TYPE_CHECKING:
        page: int

    def _execute(self, context):
        props = tool.Model.get_model_props()
        props.type_page = self.page
        bpy.ops.bim.load_type_thumbnails()
        return {"FINISHED"}


class SetActiveType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.set_active_type"
    bl_label = "Set Active Type"
    bl_options = {"REGISTER"}
    relating_type: bpy.props.IntProperty()

    def _execute(self, context):
        relating_type_id = str(self.relating_type)
        valid_ids = {item[0] for item in AuthoringData.data.get("relating_type_id", [])}
        if relating_type_id not in valid_ids:
            self.report({"ERROR"}, "Invalid type specified.")
            return {"CANCELLED"}
        props = tool.Model.get_model_props()
        props.relating_type_id = relating_type_id
        return {"FINISHED"}


# TODO: not exposed to UI.
class AlignProduct(bpy.types.Operator):
    bl_idname = "bim.align_product"
    bl_label = "Align Product"
    bl_description = "Align the selected objects to the active object"
    bl_options = {"REGISTER", "UNDO"}

    AlignType = Literal["CENTERLINE", "POSITIVE", "NEGATIVE"]
    align_type: bpy.props.EnumProperty(  # pyright: ignore [reportRedeclaration]
        items=[(i, i, "") for i in get_args(AlignType)]
    )

    if TYPE_CHECKING:
        align_type: AlignType

    def execute(self, context):
        try:
            core.align_objects(tool.Blender, tool.Model, self.align_type)
        except core.RequireAtLeastTwoElements as e:
            self.report({"ERROR"}, str(e))
        return {"FINISHED"}


class LoadTypeThumbnails(bpy.types.Operator):
    bl_idname = "bim.load_type_thumbnails"
    bl_label = "Load Type Thumbnails"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if bpy.app.background:
            return {"FINISHED"}

        # Only process at most one paginated class at a time.
        # Large projects have hundreds of types which can lead to unnecessary lag.
        if not AuthoringData.is_loaded:
            AuthoringData.load_again()
        queue = [tool.Ifc.get().by_id(t["id"]) for t in AuthoringData.data["paginated_relating_types"]]

        # The active type may be in another page than the active one:
        if relating_type_id_current := AuthoringData.data["relating_type_data"].get("id"):
            active_element = tool.Ifc.get_entity_by_id(relating_type_id_current)
            if active_element and active_element not in queue:
                queue.append(active_element)

        while queue:
            # if bpy.app.is_job_running("RENDER_PREVIEW") does not seem to reflect asset preview generation
            element = queue.pop()
            tool.Model.update_thumbnail_for_element(element)
        return {"FINISHED"}


class MirrorElements(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.mirror_elements"
    bl_label = "Mirror Elements"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Faux-mirrors the selected objects by an active empty along a mirror plane"

    @classmethod
    def poll(cls, context):
        return context.selected_objects

    def _execute(self, context):
        # This is not a true mirror operation. In BIM, objects that are
        # mirrored are not the same type. (i.e. a mirrored asymmetric desk is a
        # completely different product). To preserve types, we calculate
        # bounding box centroids, and mirror the position of the object.  The
        # mirrored object performs the necessary rotation to preserve the
        # mirrored intention, but never actually truly mirror anything (i.e.
        # scale = -1).

        # Objects are mirrored along the YZ plane of the mirror object.
        # Mirrored objects have their relative local Y and Z axes preserved,
        # and the new X axis is calculated.

        # In theory, untyped objects may be truly mirrored, but this is not yet
        # implemented.
        mirror = context.active_object
        reflection = Matrix()
        reflection[0][0] = -1

        mirror.select_set(False)

        if not context.selected_objects:
            self.report(
                {"INFO"},
                "At least two objects must be selected: an object to be mirrored, and a mirror axis as the active object.",
            )
            return {"FINISHED"}

        bpy.ops.bim.override_object_duplicate_move(is_interactive=False)

        from bonsai.bim.module.curtain_wall import mirrored  # fork

        plane = Matrix.LocRotScale(mirror.matrix_world.to_translation(), mirror.matrix_world.to_quaternion(), None)
        assemblies = mirrored.places([o for o in context.selected_objects if o != mirror])

        for obj in context.selected_objects:
            if obj == mirror:
                continue

            objmat = mirror.matrix_world.inverted() @ obj.matrix_world.copy()
            x, y, z = objmat.to_3x3().col
            centroid = Vector(obj.bound_box[0]).lerp(Vector(obj.bound_box[6]), 0.5)
            c = mirror.matrix_world.inverted() @ obj.matrix_world @ centroid
            newy = mirror.matrix_world.to_quaternion() @ (y @ reflection)
            newz = mirror.matrix_world.to_quaternion() @ (z @ reflection)
            newx = newy.cross(newz)
            newc = mirror.matrix_world @ (c @ reflection)

            newmat = Matrix((newx.to_4d(), newy.to_4d(), newz.to_4d(), newc.to_4d())).transposed()
            newmat.translation = Vector(newmat.translation) - (newmat.to_quaternion() @ centroid)

            obj.matrix_world = newmat

        mirrored.mirror(assemblies, plane @ reflection @ plane.inverted())  # fork: built again from mirrored settings


def generate_box(usecase_path: str, ifc_file: ifcopenshell.file, settings: dict[str, Any]) -> None:
    box_context = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Box", "MODEL_VIEW")
    if not box_context:
        return
    obj = settings["blender_object"]
    if 0 in list(obj.dimensions):
        return
    product = tool.Ifc.get_entity(obj)
    assert product
    old_box = ifcopenshell.util.representation.get_representation(product, "Model", "Box", "MODEL_VIEW")
    if settings["context"].ContextType == "Model" and getattr(settings["context"], "ContextIdentifier") == "Body":
        if old_box:
            bonsai.core.geometry.remove_representation(tool.Ifc, tool.Geometry, obj=obj, representation=old_box)

        new_settings = settings.copy()
        new_settings["context"] = box_context
        new_box = ifcopenshell.api.geometry.add_representation(
            ifc_file,
            should_run_listeners=False,  # ty:ignore[unknown-argument]
            **new_settings,
        )
        ifcopenshell.api.geometry.assign_representation(
            ifc_file,
            should_run_listeners=False,  # ty:ignore[unknown-argument]
            product=product,
            representation=new_box,
        )


def regenerate_profile_usage(usecase_path, ifc_file, settings):
    elements = []
    if ifc_file.schema == "IFC2X3":
        for rel in ifc_file.get_inverse(settings["usage"]):
            if not rel.is_a("IfcRelAssociatesMaterial"):
                continue
            for element in rel.RelatedObjects:
                elements.append(element)
    else:
        for rel in settings["usage"].AssociatedTo:
            for element in rel.RelatedObjects:
                elements.append(element)

    for element in elements:
        obj = tool.Ifc.get_object_by_identifier(element.id())
        if not obj:
            continue
        representation = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
        if representation:
            bonsai.core.geometry.switch_representation(
                tool.Ifc,
                tool.Geometry,
                obj=obj,
                representation=representation,
            )
