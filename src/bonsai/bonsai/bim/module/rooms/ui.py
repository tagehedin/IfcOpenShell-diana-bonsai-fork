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

from __future__ import annotations

import ifcopenshell.util.element
import ifcopenshell.util.unit
from bpy.types import Panel, UIList

import bonsai.tool as tool
from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.bim.module.rooms.operator import current_storey, selected_spaces

STATUS_ICONS = {
    "OK": "CHECKMARK",
    "NOTE": "INFO",
    "UPDATED": "FILE_REFRESH",
    "MOVED": "MOD_LENGTH",
    "OPEN": "ERROR",
    "MERGE": "ERROR",
    "SPLIT": "ERROR",
    "NO_GEOMETRY": "ERROR",
    "ERROR": "CANCEL",
}


class BIM_UL_room_results(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.label(text=item.label, icon=STATUS_ICONS.get(item.status, "DOT"))
        op = row.operator("bim.rooms_select", text="", icon="RESTRICT_SELECT_OFF", emboss=False)
        op.space_id = item.space_id


class BIM_PT_rooms(Panel):
    bl_label = "Rooms"
    bl_idname = "BIM_PT_rooms"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        props = context.scene.BIMRoomsProperties
        storey = current_storey(context)
        layout.label(text=f"Storey: {storey.Name}" if storey else "No storey: set a default container", icon="FILE_3D")

        col = layout.column(align=True)
        col.operator("bim.rooms_place", icon="ADD")
        row = col.row(align=True)
        row.operator("bim.rooms_check", icon="VIEWZOOM")
        op = row.operator("bim.rooms_update", icon="FILE_REFRESH")
        op.scope = "STOREY"
        row = col.row(align=True)
        row.operator("bim.rooms_number", icon="LINENUMBERS_ON")
        row.operator("bim.rooms_number_all", text="All Storeys")
        retire = rc.retire_numbers(tool.Ifc.get())
        op = col.operator(
            "bim.rooms_set_retire_numbers",
            text="Never Reuse Room Numbers",
            icon="CHECKBOX_HLT" if retire else "CHECKBOX_DEHLT",
            emboss=False,
        )
        op.retire = not retire
        # Bonsai hides all spatial elements (rooms included) unless they are switched on.
        visible = tool.Spatial.get_spatial_props().is_visible
        op = col.operator(
            "bim.toggle_spatial_elements", text="Hide Rooms" if visible else "Show Rooms", icon="HIDE_OFF"
        )
        op.is_visible = not visible

        spaces = selected_spaces(context)
        box = layout.box()
        if spaces:
            space = spaces[0]
            title = " ".join(x for x in (space.Name, space.LongName) if x) or "Room"
            box.label(text=title if len(spaces) == 1 else f"{len(spaces)} rooms selected", icon="HOME")
            function = ifcopenshell.util.element.get_pset(space, rc.PSET_ROOM, "Rumsfunktion")
            box.operator_menu_enum(
                "bim.rooms_set_function", "function", text=rc.function_label(function) or "Set Room Function"
            )
            follows = rc.follows_walls(space)
            row = box.row(align=True)
            op = row.operator(
                "bim.rooms_set_follows_walls",
                text="Follows Walls" if follows else "Keeps Own Shape",
                icon="SNAP_ON" if follows else "LOCKED",
                depress=follows,
            )
            op.follows = not follows
            op = row.operator("bim.rooms_update", text="", icon="FILE_REFRESH")
            op.scope = "SELECTED"
            locked = rc.is_number_locked(space)
            op = box.operator(
                "bim.rooms_set_number_locked",
                text="Number Locked" if locked else "Lock Number",
                icon="LOCKED" if locked else "UNLOCKED",
                depress=locked,
            )
            op.locked = not locked
            data = ifcopenshell.util.element.get_pset(space, rc.PSET_DATA) if len(spaces) == 1 else None
            if data:
                self.draw_room_data(box, space, data)
        else:
            box.label(text="Select a room to set its function.", icon="INFO")

        if props.results:
            layout.label(text=f"Last check: {props.storey_name}")
            layout.template_list("BIM_UL_room_results", "", props, "results", props, "active_result_index", rows=4)
            if 0 <= props.active_result_index < len(props.results):
                item = props.results[props.active_result_index]
                if item.message:
                    col = layout.box().column(align=True)
                    for line in wrap(item.message, 42):
                        col.label(text=line)

    def draw_room_data(self, layout, space, data):
        ifc_file = tool.Ifc.get()
        scale = rc.unit_scale(ifc_file)
        area_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
        qto = ifcopenshell.util.element.get_pset(space, rc.QTO) or {}
        col = layout.column(align=True)

        def length(key):
            v = data.get(key)
            return "-" if v is None else f"{v * scale:.3f} m"

        def area(v):
            return "-" if v is None else f"{v * area_scale:.2f} m²"

        col.label(text=f"Area: {area(qto.get('NetFloorArea'))}")
        col.label(text=f"Perimeter: {length('Nettoomkrets')}")
        col.label(text=f"Skirting length: {length('Sockellängd')}")
        col.label(text=f"Door area: {area(data.get('Dörrarea'))}   Window area: {area(data.get('Fönsterarea'))}")
        flag = data.get("Rumshöjd") or ""
        row = col.row()
        row.alert = flag in ("Låg", "Delvis låg")
        row.label(
            text=f"Free height: {length('Fri rumshöjd')} (min {length('Fri rumshöjd min')}) "
            f"{rc.HEIGHT_FLAG_LABELS.get(flag, flag)}"
        )


def wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return lines


DOOR_STATUS_ICONS = {
    "NEW": "FILE_REFRESH",
    "TYPED": "GREASEPENCIL",
    "PROBLEM": "ERROR",
    "DUPLICATE": "ERROR",
}


def draw_hand_side(layout) -> None:
    from bonsai.bim.module.rooms import door_core as dc

    other = dc.hand_side(tool.Ifc.get()) == dc.OTHER_SIDE
    layout.label(text="Hand H (right) / V (left), seen from:")
    row = layout.row(align=True)
    row.operator("bim.door_hand_side", text="Hinge Side", depress=not other).side = "HINGE"
    row.operator("bim.door_hand_side", text="Other Side", depress=other).side = "OTHER"


class BIM_UL_door_results(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.label(text=item.label, icon=DOOR_STATUS_ICONS.get(item.status, "DOT"))
        op = row.operator("bim.door_data_select", text="", icon="RESTRICT_SELECT_OFF", emboss=False)
        op.element_id = item.space_id


class BIM_PT_door_data(Panel):
    bl_label = "Doors and Windows"
    bl_idname = "BIM_PT_door_data"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_parent_id = "BIM_PT_rooms"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        from bonsai.bim.module.rooms import door_core as dc

        layout = self.layout
        props = context.scene.BIMRoomsProperties
        row = layout.row(align=True)
        row.operator("bim.door_data_check", icon="VIEWZOOM")
        row.operator("bim.door_data_update", icon="FILE_REFRESH")
        col = layout.column(align=True)
        col.prop(props, "door_number_format", text="Number")
        col.prop(props, "door_room_rule", text="Belongs To")
        col.prop(props, "door_lone_without_suffix")
        col.prop(props, "door_renumber_all")
        col.prop(props, "door_replace_typed")
        draw_hand_side(layout)

        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj else None
        if element is not None and (element.is_a("IfcDoor") or element.is_a("IfcWindow")):
            box = layout.box()
            is_door = element.is_a("IfcDoor")
            data = ifcopenshell.util.element.get_pset(element, dc.PSET_DOOR if is_door else dc.PSET_WINDOW) or {}
            box.label(text=f"{element.Name or element.is_a()[3:]}", icon="MOD_WIREFRAME")
            c = box.column(align=True)
            if is_door:
                c.label(text=f"Door number: {element.Tag or '-'}")
            c.label(text=f"From room: {data.get('Från rum') or '-'}   To room: {data.get('Till rum') or '-'}")
            if is_door:
                hand = data.get("Hängning") or ""
                c.label(text=f"Hand: {({'H': 'H (right)', 'V': 'V (left)'}).get(hand, hand or '-')}")

        if props.door_results:
            layout.label(text=props.door_results_title)
            layout.template_list(
                "BIM_UL_door_results", "", props, "door_results", props, "active_door_result_index", rows=4
            )
            if 0 <= props.active_door_result_index < len(props.door_results):
                item = props.door_results[props.active_door_result_index]
                if item.message:
                    col = layout.box().column(align=True)
                    for line in wrap(item.message, 42):
                        col.label(text=line)
