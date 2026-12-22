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

from bpy.types import Panel

import bonsai.tool as tool
from bonsai.bim.module.door_trim import logic
from bonsai.bim.module.door_trim.operator import active_entity, active_type

_cache: dict = {"key": None, "time": 0.0, "value": None}


def _state(context):
    """What the panel shows, cached for half a second (panels redraw often)."""
    element = active_entity(context)
    ifc_file = tool.Ifc.get()
    from bonsai.bim.ifc import IfcStore

    last = IfcStore.history[-1]["key"] if IfcStore.history else None
    key = (id(ifc_file), element.id() if element is not None else 0, len(IfcStore.history), last)
    now = time.monotonic()
    if _cache["key"] == key and now - _cache["time"] < 0.5:
        return _cache["value"]
    element_type = active_type(context)
    value = {"fit": None, "type": element_type, "karm": None, "why_not": None, "design": None, "stale": None}
    if element is not None and element.is_a("IfcDoor"):
        value["fit"] = logic.check(element)
    if element_type is not None:
        value["karm"] = logic.karm(element_type)
        value["why_not"] = logic.why_not(element_type)
        value["design"] = logic.design(element_type)
        value["stale"] = logic.stale_reason(element_type)
    _cache.update(key=key, time=now, value=value)
    return value


class BIM_PT_door_foder(Panel):
    bl_label = "Door Architraves"
    bl_idname = "BIM_PT_door_foder"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_parametric_geometry"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        element = active_entity(context)
        return element is not None and (element.is_a("IfcDoor") or element.is_a("IfcDoorType"))

    def draw(self, context):
        layout = self.layout
        ifc_file = tool.Ifc.get()
        state = _state(context)
        element_type = state["type"]
        if element_type is None:
            layout.label(text="The door has no type", icon="INFO")
            return
        k = state["karm"]
        if k is not None:
            layout.label(text=f"Frame {logic.wt.mm_text(ifc_file, k.y1 - k.y0)} mm deep (fixed, the type's size)")
        design = state["design"]
        fit = state["fit"]
        if design is None:
            layout.label(text="Architraves: do not follow the wall (default)")
            if state["why_not"]:
                layout.label(text=f"Not possible here: {state['why_not']}", icon="INFO")
            elif fit is not None:
                layout.operator("bim.door_foder_enable", icon="ADD")
            else:
                layout.label(text="Select a door of the type to add architraves.")
            return
        if fit is not None:
            row = layout.row()
            if fit.status == "fit":
                row.label(text=fit.text(), icon="CHECKMARK")
            elif fit.status == "mismatch":
                row.alert = True
                col = row.column(align=True)
                for i, line in enumerate(fit.lines()):  # short lines: the panel is narrow
                    col.label(text=line, icon="ERROR" if i == 0 else "BLANK1")
                col = layout.column(align=True)
                if fit.variant is not None:
                    col.operator("bim.door_foder_fit", text=f"Switch to {fit.variant.Name}", icon="CHECKMARK")
                col.operator("bim.door_foder_create_variant", text="Create New Variant…", icon="ADD")
            else:
                layout.label(text=fit.text(), icon="INFO")
        stale = state["stale"]
        if stale == "handmade":
            layout.label(text="The shape was edited by hand: the architraves are no longer generated", icon="INFO")
        elif stale:
            row = layout.row()
            row.alert = True
            row.label(text=f"The architraves are out of date: {stale}", icon="ERROR")
            layout.operator("bim.door_foder_rebuild", icon="FILE_REFRESH")
        box = layout.box()
        col = box.column(align=True)
        col.label(
            text=f"The architraves are made for wall {logic.wt.mm_text(ifc_file, design.thickness)}, "
            f"Inset {logic.wt.mm_text(ifc_file, design.inset)}"
        )
        col.label(text=f"Architraves on {logic.SIDE_TEXT[design.sides]}")
        box.operator_menu_enum("bim.door_foder_sides", "sides", text="Architraves On…", icon="ARROW_LEFTRIGHT")
        box.operator("bim.door_foder_disable", icon="X")
        layout.operator("bim.door_foder_select_mismatched", icon="RESTRICT_SELECT_OFF")
