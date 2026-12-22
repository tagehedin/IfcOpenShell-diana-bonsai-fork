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
from bonsai.bim.module.window_trim import logic
from bonsai.bim.module.window_trim.operator import active_entity, active_type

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
    value = {"legacy": len(logic.legacy_coverings(ifc_file)), "fit": None, "type": active_type(context)}
    if element is not None and element.is_a("IfcWindow"):
        value["fit"] = logic.check(element)
    element_type = value["type"]
    if element_type is not None and logic.supported(ifc_file):
        value["stale"] = logic.stale_reason(element_type)
        value["design"] = logic.design(element_type)
        value["switches"] = logic.switches(element_type)
        qto = next(
            (p for p in element_type.HasPropertySets or () if p.is_a("IfcElementQuantity") and p.Name == logic.QTO),
            None,
        )
        value["lengths"] = [(q.Name, q.LengthValue) for q in (qto.Quantities if qto else ())]
        value["family"] = len(logic.family_index(ifc_file).get(logic.family(element_type)) or [])
    _cache.update(key=key, time=now, value=value)
    return value


class BIM_PT_window_trim(Panel):
    bl_label = "Window Trim"
    bl_idname = "BIM_PT_window_trim"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_parametric_geometry"

    @classmethod
    def poll(cls, context):
        element = active_entity(context)
        return element is not None and (element.is_a("IfcWindow") or element.is_a("IfcWindowType"))

    def draw(self, context):
        layout = self.layout
        ifc_file = tool.Ifc.get()
        state = _state(context)
        if state["legacy"]:
            box = layout.box()
            box.label(text=f"The model has old window trim ({state['legacy']} objects)", icon="ERROR")
            box.operator("bim.window_trim_upgrade", icon="FILE_REFRESH")
        if not logic.supported(ifc_file):
            layout.label(text="Window trim in the type needs IFC4 (this file is IFC2X3)", icon="INFO")
            return
        fit = state["fit"]
        element_type = state["type"]
        if fit is not None:
            row = layout.row()
            if fit.status == "fit":
                row.label(text=fit.text(), icon="CHECKMARK")
                if fit.side is None:
                    layout.label(text="The room side cannot be checked here (no room data, no façade)")
            elif fit.status in logic.MISFITS:
                row.alert = True
                col = row.column(align=True)
                for i, line in enumerate(fit.lines()):  # short lines: the panel is narrow
                    col.label(text=line, icon="ERROR" if i == 0 else "BLANK1")
                if fit.side_wrong:
                    col.label(text=f"(room side {logic.SIDE_SOURCE_TEXT.get(fit.side_source, '')})", icon="BLANK1")
                col = layout.column(align=True)
                if fit.side_wrong:
                    col.operator("bim.window_trim_turn", icon="LOOP_BACK")
                if fit.status == "wrong_side":
                    col.operator("bim.window_trim_flip_side", icon="ARROW_LEFTRIGHT")
                else:
                    if fit.variant is not None:
                        col.operator("bim.window_trim_fit", text=f"Switch to {fit.variant.Name}", icon="CHECKMARK")
                    col.operator("bim.window_trim_create_variant", text="Create New Variant…", icon="ADD")
            else:
                layout.label(text=fit.text(), icon="INFO")
            if fit.status == "no_trim" and element_type is not None:
                layout.operator("bim.window_trim_add_to_type", icon="ADD")
        if element_type is None:
            return
        design = state.get("design")
        if design is None:
            if fit is None:
                layout.label(text=f"{element_type.Name}: no trim yet. Select a window of the type to add it.")
            return
        stale = state.get("stale")
        if stale == "handmade":
            layout.label(text="The shape was edited by hand: its trim is no longer generated", icon="INFO")
        elif stale:
            row = layout.row()
            row.alert = True
            row.label(text=f"Trim out of date: {stale}", icon="ERROR")
            layout.operator("bim.window_trim_rebuild", icon="FILE_REFRESH")
        box = layout.box()
        side = "behind the window (+Y)" if design.side == logic.ROOM_BACK else "in front of the window (-Y)"
        col = box.column(align=True)
        col.label(
            text=f"The type is made for wall {logic.mm_text(ifc_file, design.thickness)}, "
            f"Inset {logic.mm_text(ifc_file, design.inset)}"
        )
        col.label(text=f"The room is {side}")
        row = box.row(align=True)
        row.operator("bim.window_trim_flip_side", icon="ARROW_LEFTRIGHT")
        col = box.column(align=True)
        for name in logic.SWITCHES:
            on = state["switches"][name]
            col.operator(
                "bim.window_trim_toggle_part",
                text=logic.SWITCH_TEXT.get(name, name),
                icon="CHECKBOX_HLT" if on else "CHECKBOX_DEHLT",
                depress=on,
            ).part = name
        if state.get("family", 0) > 1:
            box.prop(context.scene.BIMWindowTrimProperties, "whole_family")
        if state["lengths"]:
            col = box.column(align=True)
            for name, value in state["lengths"]:
                col.label(
                    text=f"{logic.QUANTITY_TEXT.get(name, name)}: {logic.to_mm(ifc_file, value):.0f} mm per window"
                )
        layout.operator("bim.window_trim_select_mismatched", icon="RESTRICT_SELECT_OFF")
