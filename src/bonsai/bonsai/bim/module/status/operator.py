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

import bpy

import bonsai.tool as tool
from bonsai.bim.module.status import defaults, phase, quantities
from bonsai.bim.module.status import status as st

STATUS_ITEMS = [
    ("EXISTING", "Existing", "Existing: part of the building before the works"),
    ("NEW", "New", "New: built in this project"),
    ("DEMOLISH", "Demolished", "To be demolished: drawn dashed, never counted in schedules"),
    ("TEMPORARY", "Temporary", "Temporary: only during the works"),
    ("NONE", "No Status", "Remove the status"),
]


def _status_arg(value: str) -> str | None:
    return None if value == "NONE" else value


def get_props(context=None):
    return (context or bpy.context).scene.BIMRenovationStatusProperties


def _objects_of(ids) -> list[bpy.types.Object]:
    ifc_file = tool.Ifc.get()
    objs = []
    for i in ids:
        try:
            obj = tool.Ifc.get_object(ifc_file.by_id(i))
        except RuntimeError:
            continue
        if isinstance(obj, bpy.types.Object):
            objs.append(obj)
    return objs


def colour_objects(objs=None) -> int:
    """Viewport colour by status (obj.color, shown with Solid shading's Object colour)."""
    ifc_file = tool.Ifc.get()
    if not ifc_file:
        return 0
    objs = list(objs) if objs is not None else [o for o in bpy.context.view_layer.objects]
    elements = {}
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcElement"):
            elements[obj] = element
    statuses = st.effective_statuses(ifc_file, elements.values())
    for obj, element in elements.items():
        obj.color = st.COLOURS.get(statuses.get(element.id()), st.COLOURS[None])
    return len(elements)


def _set_object_shading(color_type: str) -> None:
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                for space in area.spaces:
                    if space.type == "VIEW_3D":
                        space.shading.color_type = color_type


def apply_visibility(objs=None) -> None:
    """Hide the elements of the statuses switched off in the panel; show the others again."""
    ifc_file = tool.Ifc.get()
    if not ifc_file:
        return
    hidden = set(get_props().hidden_statuses.split())
    objs = list(objs) if objs is not None else list(bpy.context.view_layer.objects)
    elements = {}
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcElement"):
            elements[obj] = element
    statuses = st.effective_statuses(ifc_file, elements.values())
    for obj, element in elements.items():
        key = statuses.get(element.id()) or "NONE"
        should_hide = key in hidden
        if obj.hide_get() != should_hide:
            obj.hide_set(should_hide)


def _after_status_change(ids) -> None:
    props = get_props()
    objs = _objects_of(ids)
    if props.colour_mode:
        colour_objects(objs)
    if props.hidden_statuses.strip():
        apply_visibility(objs)
    try:
        from bonsai.bim.module.cad2 import drawing_view

        drawing_view.request_refresh()
    except Exception:
        pass


class SetRenovationStatus(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.set_renovation_status"
    bl_label = "Set Status"
    bl_description = (
        "Set the renovation status of the selected elements (stored as IFC Status in Pset_<Class>Common).\n"
        "Doors and windows follow their wall: a wall set to Demolished takes its doors and windows with it"
    )
    bl_options = {"REGISTER", "UNDO"}
    status: bpy.props.EnumProperty(items=STATUS_ITEMS, name="Status")

    @classmethod
    def description(cls, context, properties):
        for key, label, text in STATUS_ITEMS:
            if key == properties.status:
                if key == "NONE":
                    return "Remove the renovation status of the selected elements"
                return f"Set the selected elements to {label}. {text}"
        return cls.bl_description

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Load an IFC project first")
            return False
        if not context.selected_objects:
            cls.poll_message_set("Select the elements first")
            return False
        return True

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        elements = [tool.Ifc.get_entity(o) for o in context.selected_objects]
        elements = [e for e in elements if e is not None]
        status = _status_arg(self.status)
        with quantities.deferred(ifc_file):  # batch 6: cost items of Rivs elements, one check at the end
            report = st.set_status(ifc_file, elements, status)
        label = st.LABELS.get(status, "no status") if status else "no status"
        parts = []
        n = len(report["changed"])
        parts.append(f"{n} element{'s' if n != 1 else ''} set to {label}" if n else f"Already {label}")
        if report["fillings"]:
            parts.append(f"{len(report['fillings'])} door(s)/window(s) in them followed their wall")
        if report["parts"]:
            parts.append(f"{len(report['parts'])} part(s) followed their whole")
        if report["skipped"]:
            parts.append(f"{report['skipped']} selected object(s) cannot have a status (openings, rooms, drawings)")
        level = {"INFO"}
        if report["from_type"]:
            # review 2026-12-16: a status on the type reaches every element of that type
            names = ", ".join((e.Name or e.is_a()) for e in report["from_type"][:3])
            parts.append(
                f"{len(report['from_type'])} element(s) still have a status from their type ({names}). "
                "Change the Status property of the type to change it for all its elements, or set a status here "
                "to override it for the selected ones"
            )
            level = {"WARNING"}
        if report["refused"]:
            names = ", ".join((e.Name or e.is_a()) for e in report["refused"][:3])
            parts.append(
                f"{len(report['refused'])} door(s)/window(s) not changed ({names}): their wall is Demolished, "
                "so they are demolished with it. Change the wall's status first"
            )
            level = {"WARNING"}
        if quantities.last_report.get("changed") and (report["changed"] or report["fillings"] or report["parts"]):
            n_items = len(quantities.last_report["changed"])
            parts.append(
                f"{n_items} cost item(s) updated (Demolished is {'counted' if quantities.include_demolished(ifc_file) else 'not counted'})"
            )
            quantities.last_report.clear()
        self.report(level, ". ".join(parts) + ".")
        _after_status_change(report["changed"] | report["fillings"] | report["parts"])


class SetDefaultRenovationStatus(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.set_default_renovation_status"
    bl_label = "Status for New Elements"
    bl_description = (
        "The status every new, copied or pasted element gets automatically. In a renovation project, choose New "
        "so only the existing building needs marking. Stored in the IFC project"
    )
    bl_options = {"REGISTER", "UNDO"}
    status: bpy.props.EnumProperty(items=STATUS_ITEMS, name="Status")

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def _execute(self, context):
        status = _status_arg(self.status)
        defaults.set_default(tool.Ifc.get(), status)
        if status:
            self.report({"INFO"}, f"New elements now get the status {st.LABELS[status]}.")
        else:
            self.report({"INFO"}, "New elements get no status.")


class SetIncludeDemolishedQuantities(bpy.types.Operator, tool.Ifc.Operator):
    """Batch 6: the project option "Include Demolished" (bim/module/status/quantities.py)."""

    bl_idname = "bim.set_include_demolished_quantities"
    bl_label = "Include Demolished in Quantities and Costing"
    bl_description = (
        "Off (default): elements with the status Demolished are left out of cost schedule quantities and the quantity "
        "calculator; their own quantities are still calculated. On: they are counted like everything else.\n"
        "Stored in the IFC project, so it travels with the file"
    )
    bl_options = {"REGISTER", "UNDO"}
    include: bpy.props.BoolProperty(name="Include Demolished")

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Load an IFC project first")
            return False
        return True

    def _execute(self, context):
        report = quantities.set_include_demolished(tool.Ifc.get(), self.include)
        n_items, n_elements = len(report["changed"]), len(report["left_out"])
        if self.include:
            text = "Demolished elements are now counted in quantities and cost schedules"
        else:
            text = "Demolished elements are now left out of quantities and cost schedules"
            if n_elements:
                text += f" ({n_elements} demolished element(s) assigned to cost items)"
        if n_items:
            text += f". {n_items} cost item(s) updated"
        self.report({"INFO"}, text + ".")


class SyncDemolishedCostQuantities(bpy.types.Operator, tool.Ifc.Operator):
    """Batch 6: re-check every cost item against the statuses of its elements."""

    bl_idname = "bim.sync_demolished_cost_quantities"
    bl_label = "Update"
    bl_description = (
        "Check every cost item again: demolished elements out (or in, when Include Demolished is on), elements "
        "that are no longer demolished back in. Needed only if a status reached an element some other way than the status tools"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Load an IFC project first")
            return False
        return True

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        # quantities of elements that are not Rivs come back only if they were taken out for being Rivs: every
        # element whose status is not Rivs is offered, but only quantities of the item's own quantity name
        products = {}
        for cost_item in ifc_file.by_type("IfcCostItem"):
            for product in quantities.controlled_products(cost_item):
                products[product.id()] = product
        report = quantities.sync(ifc_file, readd_ids=set(products), readd_all_demolished=True)
        n_items, n_elements = len(report["changed"]), len(report["left_out"])
        text = f"{n_items} cost item(s) updated" if n_items else "All cost items were up to date"
        if n_elements:
            text += f". {n_elements} demolished element(s) not counted"
        self.report({"INFO"}, text + ".")


class ColourByRenovationStatus(bpy.types.Operator):
    bl_idname = "bim.colour_by_renovation_status"
    bl_label = "Colour by Status"
    bl_description = (
        "Colour the model by status: Existing grey, New red, Demolished yellow, Temporary blue, no status white. "
        "Click again to go back to the normal colours"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def execute(self, context):
        props = get_props(context)
        if props.colour_mode:
            for obj in context.view_layer.objects:
                if tool.Ifc.get_entity(obj) is not None:
                    obj.color = (1.0, 1.0, 1.0, 1.0)
            _set_object_shading("MATERIAL")
            props.colour_mode = False
            return {"FINISHED"}
        n = colour_objects()
        _set_object_shading("OBJECT")
        props.colour_mode = True
        self.report({"INFO"}, f"{n} elements coloured by status.")
        return {"FINISHED"}


class ToggleRenovationStatusVisibility(bpy.types.Operator):
    bl_idname = "bim.toggle_renovation_status_visibility"
    bl_label = "Show or Hide Status"
    bl_description = "Show or hide every element with this status in the viewport (drawings have their own phase)"
    bl_options = {"REGISTER", "UNDO"}
    status: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def execute(self, context):
        props = get_props(context)
        hidden = set(props.hidden_statuses.split())
        hidden ^= {self.status}
        props.hidden_statuses = " ".join(sorted(hidden))
        apply_visibility()
        return {"FINISHED"}


class SelectByRenovationStatus(bpy.types.Operator):
    bl_idname = "bim.select_by_renovation_status"
    bl_label = "Select by Status"
    bl_description = "Select every visible element with this status (Shift: add to the selection)"
    bl_options = {"REGISTER", "UNDO"}
    status: bpy.props.StringProperty()
    extend: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        self.extend = event.shift
        return self.execute(context)

    def execute(self, context):
        ifc_file = tool.Ifc.get()
        objs = {}
        for obj in context.visible_objects:
            element = tool.Ifc.get_entity(obj)
            if element is not None and element.is_a("IfcElement"):
                objs[obj] = element
        statuses = st.effective_statuses(ifc_file, objs.values())
        if not self.extend:
            for obj in context.selected_objects:
                obj.select_set(False)
        n = 0
        for obj, element in objs.items():
            if (statuses.get(element.id()) or "NONE") == self.status:
                obj.select_set(True)
                n += 1
        label = st.LABELS.get(self.status, "no status")
        self.report({"INFO"}, f"{n} element(s) with {label} selected.")
        return {"FINISHED"}


class CheckRenovationStatuses(bpy.types.Operator):
    bl_idname = "bim.check_renovation_statuses"
    bl_label = "Check Statuses"
    bl_description = "Find doors and windows whose status does not fit their wall (e.g. New in a wall that is Demolished) and select them"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def execute(self, context):
        problems = st.contradictions(tool.Ifc.get())
        props = get_props(context)
        props.check_messages = "\n".join(message for _, message in problems[:20])
        props.check_count = len(problems)
        props.has_checked = True
        if not problems:
            self.report({"INFO"}, "All doors and windows fit the status of their walls.")
            return {"FINISHED"}
        for obj in context.selected_objects:
            obj.select_set(False)
        for element, _ in problems:
            obj = tool.Ifc.get_object(element)
            if isinstance(obj, bpy.types.Object) and obj.visible_get():
                obj.select_set(True)
        self.report(
            {"WARNING"}, f"{len(problems)} door(s)/window(s) do not fit their wall's status; they are selected."
        )
        return {"FINISHED"}


class SetDrawingPhase(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.set_drawing_phase"
    bl_label = "Drawing Phase"
    bl_description = "Which renovation statuses the active drawing shows. Stored with the drawing in the IFC"
    bl_options = {"REGISTER", "UNDO"}
    phase: bpy.props.EnumProperty(
        items=[(p, phase.PHASE_LABELS[p], phase.PHASE_DESCRIPTIONS[p]) for p in phase.PHASES], name="Phase"
    )

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Activate a drawing first")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        if drawing is None:
            self.report({"ERROR"}, "The active camera is not an IFC drawing.")
            return {"CANCELLED"}
        phase.set_phase(tool.Ifc.get(), drawing, self.phase)
        bpy.ops.bim.activate_drawing(drawing=drawing.id(), should_view_from_camera=False)  # apply it now
        try:
            from bonsai.bim.module.cad2 import drawing_view

            drawing_view.request_refresh()
        except Exception:
            pass
        self.report(
            {"INFO"}, f"{drawing.Name}: {phase.PHASE_LABELS[self.phase]}. {phase.PHASE_DESCRIPTIONS[self.phase]}."
        )


@bpy.app.handlers.persistent
def forget_defaults(*args) -> None:
    defaults.forget()
    quantities.forget()  # batch 6: the Ta med Rivs option and the cost panel's count
