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

from bpy.types import Panel

import bonsai.tool as tool
from bonsai.bim.module.status import defaults, phase, quantities
from bonsai.bim.module.status import status as st

ICONS = {
    "EXISTING": "STRIP_COLOR_09",
    "NEW": "STRIP_COLOR_01",
    "DEMOLISH": "STRIP_COLOR_03",
    "TEMPORARY": "STRIP_COLOR_05",
    "NONE": "STRIP_COLOR_09",
}


class BIM_PT_renovation_status(Panel):
    """Existing / New / Demolished / Temporary for the selected elements (3D view, Bonsai tab)."""

    bl_label = "Renovation Status"
    bl_idname = "BIM_PT_renovation_status"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        props = context.scene.BIMRenovationStatusProperties
        ifc_file = tool.Ifc.get()

        # The active element only: cheap enough for every redraw on a large model.
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj else None
        n_selected = len(context.selected_objects)
        if element is not None and st.can_have_status(element):
            own = st.own_status(element)
            effective = st.effective_status(element)
            text = f"{element.Name or element.is_a()}: {st.LABELS.get(effective, 'no status')}"
            if effective != own:
                text += " (from its wall)" if st.host_of(element) is not None else " (from its whole)"
            layout.label(text=text, icon="OBJECT_DATA")
        elif n_selected:
            layout.label(text="The active object cannot have a status", icon="INFO")
        else:
            layout.label(text="Select elements to set their status", icon="INFO")

        col = layout.column(align=True)
        row = col.row(align=True)
        row.enabled = n_selected > 0
        for key in ("EXISTING", "NEW"):
            row.operator("bim.set_renovation_status", text=st.LABELS[key]).status = key
        row = col.row(align=True)
        row.enabled = n_selected > 0
        for key in ("DEMOLISH", "TEMPORARY"):
            row.operator("bim.set_renovation_status", text=st.LABELS[key]).status = key
        row.operator("bim.set_renovation_status", text="", icon="X").status = "NONE"

        default = defaults.get_default(ifc_file)
        row = layout.row(align=True)
        row.label(text="New elements:")
        row.operator_menu_enum("bim.set_default_renovation_status", "status", text=st.LABELS.get(default, "No Status"))
        draw_include_demolished(layout, ifc_file)

        box = layout.box()
        row = box.row(align=True)
        row.operator(
            "bim.colour_by_renovation_status",
            text="Colour by Status",
            icon="COLOR",
            depress=props.colour_mode,
        )
        hidden = set(props.hidden_statuses.split())
        for key in ("EXISTING", "NEW", "DEMOLISH", "TEMPORARY", "NONE"):
            row = box.row(align=True)
            label = st.LABELS.get(key, "No status")
            if props.colour_mode:
                row.label(text=label, icon=ICONS[key])
            else:
                row.label(text=label)
            op = row.operator("bim.select_by_renovation_status", text="", icon="RESTRICT_SELECT_OFF")
            op.status = key
            row.operator(
                "bim.toggle_renovation_status_visibility",
                text="",
                icon="HIDE_ON" if key in hidden else "HIDE_OFF",
                emboss=False,
            ).status = key

        row = layout.row(align=True)
        row.operator("bim.check_renovation_statuses", icon="CHECKMARK")
        if props.has_checked:
            if props.check_count:
                col = layout.column(align=True)
                col.label(text=f"{props.check_count} door(s)/window(s) do not fit their wall:", icon="ERROR")
                for line in props.check_messages.splitlines()[:8]:
                    col.label(text=line)
            else:
                layout.label(text="All doors and windows fit their walls.", icon="CHECKMARK")


def draw_include_demolished(layout, ifc_file) -> None:
    """The "Include Demolished" option as a checkbox (it lives in the IFC project, so it is an operator, not a property)."""
    include = quantities.include_demolished(ifc_file)
    # IFC2X3 has no cost quantities: there the option reaches only the quantity calculator
    text = (
        "Include Demolished in Quantities and Costing"
        if quantities.has_cost_quantities(ifc_file)
        else "Include Demolished in Quantities"
    )
    row = layout.row(align=True)
    op = row.operator(
        "bim.set_include_demolished_quantities",
        text=text,
        icon="CHECKBOX_HLT" if include else "CHECKBOX_DEHLT",
        emboss=False,
    )
    op.include = not include


class BIM_PT_cost_demolished(Panel):
    """Batch 6: demolished elements in the active cost schedule (Costing tab, under the cost schedule)."""

    bl_label = "Demolished (Status)"
    bl_idname = "BIM_PT_cost_demolished"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_cost_schedules"

    @classmethod
    def poll(cls, context):
        ifc_file = tool.Ifc.get()
        if ifc_file is None or ifc_file.schema == "IFC2X3":
            return False
        return bool(tool.Cost.get_cost_props().active_cost_schedule_id)

    def draw(self, context):
        layout = self.layout
        ifc_file = tool.Ifc.get()
        draw_include_demolished(layout, ifc_file)
        try:
            schedule = tool.Cost.get_active_cost_schedule()
        except RuntimeError:
            schedule = None
        col = layout.column(align=True)
        if quantities.include_demolished(ifc_file):
            col.label(text="Demolished elements are counted like all others.", icon="INFO")
        elif schedule is not None:
            n = quantities.schedule_left_out(ifc_file, schedule)
            if n:
                col.label(text=f"{n} demolished element(s) assigned here are not counted.", icon="INFO")
                col.label(text="They stay listed with quantity 0.")
            else:
                col.label(text="Demolished elements are left out of the totals.", icon="INFO")
        layout.operator("bim.sync_demolished_cost_quantities", icon="FILE_REFRESH")


class BIM_PT_drawing_phase(Panel):
    """The renovation phase of the active drawing, in the Drawings tab."""

    bl_label = "Renovation Phase"
    bl_idname = "BIM_PT_drawing_phase"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_drawings"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        if not tool.Drawing.is_drawing_active():
            layout.label(text="Activate a drawing to choose its phase", icon="INFO")
            return
        drawing = tool.Ifc.get_entity(context.scene.camera)
        current = phase.get_phase(drawing)
        row = layout.row(align=True)
        row.label(text="Phase:")
        row.operator_menu_enum("bim.set_drawing_phase", "phase", text=phase.PHASE_LABELS[current])
        col = layout.column(align=True)
        col.label(text=phase.PHASE_DESCRIPTIONS[current] + ".")
        col.label(text="Elements without a status are drawn in every phase.")
        from bonsai.bim.module.drawing_template.ui import draw_template_warning  # fork review 12-22

        draw_template_warning(layout, tool.Ifc.get(), drawing, "phase")
