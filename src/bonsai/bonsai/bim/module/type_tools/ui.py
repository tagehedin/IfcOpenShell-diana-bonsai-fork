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

# This file was generated with the assistance of an AI coding tool.
from __future__ import annotations

import time

import ifcopenshell.util.element
from bpy.types import Menu, Panel, UIList

import bonsai.tool as tool
from bonsai.bim.module.type_tools import logic
from bonsai.bim.module.type_tools.operator import get_props, shape_link_of

# ----------------------------------------------------------------------------------------------------------
# Banner in the 3D view header while a type's shape is being edited
# ----------------------------------------------------------------------------------------------------------

_banner_cache: dict = {"key": None, "time": 0.0, "value": None}


def _edited_object(context):
    if not tool.Ifc.get():
        return None
    # Bonsai's item mode (Tab on an IFC object): the element being edited, also while one of its items is in
    # Blender's edit mode.
    if obj := tool.Geometry.get_geometry_props().representation_obj:
        return obj
    if context.mode == "EDIT_MESH":
        return context.edit_object
    if _changes_sizes(obj := context.active_object):
        return obj
    return None


def _changes_sizes(obj) -> bool:
    """A door or window with its sizes open (Tab)."""
    return obj is not None and (tool.Parametric.DOOR.is_editing(obj) or tool.Parametric.WINDOW.is_editing(obj))


def _banner(obj):
    """(text, alert) for the edited object, cached for half a second (the header redraws often)."""
    data = obj.data
    key = (obj.name, data.name if data else None)
    now = time.monotonic()
    if _banner_cache["key"] == key and now - _banner_cache["time"] < 0.5:
        return _banner_cache["value"]
    value = None
    try:
        link = shape_link_of(obj)
    except Exception:
        link = None
    if link is not None and link.element_type is not None:
        name = link.element_type.Name or link.element_type.is_a()[3:]
        if link.shared and link.linked_to_type:
            if link.copies > 1:
                value = (f"All {link.copies} copies of '{name}' change", True)
            else:
                value = (f"Editing type '{name}' (its only copy)", False)
        elif link.shared:
            value = (
                f"This shape is shared by {link.copies} copies but not linked to type '{name}' (Check Type Links)",
                True,
            )
        elif link.element_type.RepresentationMaps:
            value = ("This copy has its own shape: only it changes", False)
        if (
            value is not None
            and link.linked_to_type
            and not _changes_sizes(obj)
            and _has_generated_trim(link.element_type)
        ):
            value = (*value, "The trim is not rebuilt after a hand edit")
    _banner_cache.update(key=key, time=now, value=value)
    return value


def _has_generated_trim(element_type) -> bool:
    """A window type whose trim (window_trim) is generated: editing its shape by hand freezes the trim."""
    try:
        from bonsai.bim.module.window_trim import logic as window_trim

        return window_trim.has_trim(element_type) and window_trim.is_parametric(element_type)
    except Exception:
        return False


def draw_edit_banner(self, context):
    obj = _edited_object(context)
    if obj is None:
        return
    banner = _banner(obj)
    if not banner:
        return
    text, alert, *extra = banner
    row = self.layout.row()
    row.alert = alert
    row.label(text=text, icon="ERROR" if alert else "INFO")
    for line in extra:  # e.g. a window type's generated trim (window_trim, 2026-12-17)
        row.label(text=line, icon="INFO")


# ----------------------------------------------------------------------------------------------------------
# Object properties: Type Tools (under Bonsai's Type panel)
# ----------------------------------------------------------------------------------------------------------


class BIM_PT_type_tools(Panel):
    bl_label = "Type Tools"
    bl_idname = "BIM_PT_type_tools"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "object"
    bl_parent_id = "BIM_PT_type"

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj else None
        return bool(element and element.is_a("IfcProduct"))

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        element_type = ifcopenshell.util.element.get_type(element)
        if element_type is None:
            layout.operator("bim.make_type", icon="OUTLINER_OB_GROUP_INSTANCE")
            if element.is_a("IfcElement"):
                layout.operator("bim.match_properties", icon="EYEDROPPER")
            return
        link = shape_link_of(obj)
        col = layout.column(align=True)
        if link is not None and link.shared and link.linked_to_type:
            col.label(text=f"Shape shared by {link.copies} copies of this type.", icon="LINKED")
        elif link is not None and link.shared:
            row = col.row()
            row.alert = True
            row.label(text="Shape not linked to its type. Run Check Type Links.", icon="ERROR")
        elif element_type.RepresentationMaps:
            col.label(text="This copy has its own shape, not its type's.", icon="UNLINKED")
        from bonsai.bim.module.littera import logic as littera_logic

        if littera_logic.applies_to(element_type):
            row = layout.row(align=True)
            if not littera_logic.has_valid_littera(element_type):
                row.alert = True
                row.label(text="Type mark missing", icon="ERROR")
            row.operator("bim.littera_wizard", icon="SORTALPHA")
            layout.prop(context.scene.BIMTypeToolsProperties, "auto_mark")
            if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
                row = layout.row(align=True)
                row.label(text=f"This {element.is_a()[3:].lower()}: {element.Tag or '-'}")
                row.operator("bim.fork_instance_marks", text="Mark All", icon="LINENUMBERS_ON")
        row = layout.row(align=True)
        row.operator("bim.edit_type_shape", icon="EDITMODE_HLT")
        row.operator("bim.type_from_copy", icon="DUPLICATE")
        if element.is_a("IfcElement"):
            layout.operator("bim.match_properties", icon="EYEDROPPER")


# ----------------------------------------------------------------------------------------------------------
# Project tab: Type Links check
# ----------------------------------------------------------------------------------------------------------


class BIM_UL_type_link_findings(UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name, icon="CHECKMARK" if item.fixable else "QUESTION")
        row.label(text=f"{item.count} {'copy' if item.count == 1 else 'copies'}")
        op = row.operator("bim.select_type_link_finding", text="", icon="RESTRICT_SELECT_OFF")
        op.index = index


class BIM_PT_type_links(Panel):
    bl_label = "Type Links"
    bl_idname = "BIM_PT_type_links"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_order = 21
    bl_options = {"DEFAULT_CLOSED"}
    bim_tab_name = "PROJECT"

    @classmethod
    def poll(cls, context):
        return bool(tool.Blender.should_show_panel(context, cls.bim_tab_name, cls.bl_idname) and tool.Ifc.get())

    def draw(self, context):
        layout = self.layout
        props = get_props()
        layout.label(text="Copies must show their type's shape, or editing the type misses them.")
        row = layout.row(align=True)
        row.operator("bim.check_type_links", icon="VIEWZOOM")
        row.prop(props, "include_unshared", text="", icon="LINKED")
        if not props.has_checked:
            return
        layout.label(text=props.check_summary, icon="INFO")
        if not props.findings:
            return
        layout.template_list("BIM_UL_type_link_findings", "", props, "findings", props, "active_finding_index", rows=4)
        if 0 <= props.active_finding_index < len(props.findings):
            item = props.findings[props.active_finding_index]
            box = layout.box()
            box.label(text=logic.KIND_LABELS.get(item.kind, item.kind) + ":")
            for line in _wrap(item.note, 60):
                box.label(text=line)
        layout.operator("bim.repair_type_links", icon="TOOL_SETTINGS")


def _wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        if len(line) + len(word) + 1 > width and line:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    if line:
        lines.append(line)
    return lines


# ----------------------------------------------------------------------------------------------------------
# Right-click menu in the 3D view
# ----------------------------------------------------------------------------------------------------------


class BIM_MT_type_tools(Menu):
    bl_idname = "BIM_MT_type_tools"
    bl_label = "Type"

    def draw(self, context):
        layout = self.layout
        layout.operator("bim.make_type", icon="OUTLINER_OB_GROUP_INSTANCE")
        layout.operator("bim.edit_type_shape", icon="EDITMODE_HLT")
        layout.operator("bim.type_from_copy", icon="DUPLICATE")
        layout.operator("bim.match_properties", icon="EYEDROPPER")


def object_menu(self, context):
    if not tool.Ifc.get() or not context.active_object:
        return
    self.layout.separator()
    self.layout.menu("BIM_MT_type_tools", icon="OUTLINER_OB_GROUP_INSTANCE")
