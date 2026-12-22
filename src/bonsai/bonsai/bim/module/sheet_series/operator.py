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
import os

import bpy
import ifcopenshell.api.document
import ifcopenshell.api.geometry
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit

import bonsai.core.drawing as drawing_core
import bonsai.tool as tool
from bonsai.bim.module.sheet_series import logic

PLACED = ("DRAWING", "SCHEDULE", "REFERENCE")


def _active_sheet(context):
    props = tool.Drawing.get_document_props()
    if not len(props.sheets):
        return None
    try:
        return tool.Ifc.get().by_id(tool.Drawing.get_active_sheet().ifc_definition_id)
    except (StopIteration, RuntimeError):
        return None


def _model_plan(sheet):
    ifc_file = tool.Ifc.get()
    for ref in tool.Drawing.get_document_references(sheet):
        if tool.Drawing.get_reference_description(ref) != "DRAWING":
            continue
        for drawing in ifc_file.by_type("IfcAnnotation"):
            if drawing.ObjectType != "DRAWING":
                continue
            dref = tool.Drawing.get_drawing_reference(drawing)
            if dref is not None and dref.Location == ref.Location:
                if ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "TargetView") == "PLAN_VIEW":
                    return drawing
    return None


def _storey_of(drawing):
    """The plan's storey: its AssociatedLevel, else the highest storey at or below its camera (older drawings)."""
    guid = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "AssociatedLevel")
    try:
        if guid:
            return tool.Ifc.get().by_guid(guid)
    except RuntimeError:
        pass
    z = _z(drawing)
    below = [s for s in tool.Ifc.get().by_type("IfcBuildingStorey") if s.ObjectPlacement and _z(s) <= z + 1e-6]
    return max(below, key=_z) if below else None


def _ref_identification(ref):
    # fork review 12-22: IFC2X3 calls IfcDocumentReference.Identification ItemReference
    return ref.ItemReference if ref.file.schema == "IFC2X3" else ref.Identification


def _member_sheet(ifc_file, member):
    """fork review 12-22: the sheet of a series member. A member is a dict {"sheet": identification,
    "sheet_id": step id, "storey": storey GlobalId}, or (series stored before 12-22) just the identification."""
    if isinstance(member, dict):
        try:
            info = ifc_file.by_id(int(member.get("sheet_id") or 0))
            if info.is_a("IfcDocumentInformation") and info.Scope == "SHEET":
                return info
        except RuntimeError:
            pass
        ident = member.get("sheet")
    else:
        ident = member
    for info in ifc_file.by_type("IfcDocumentInformation"):
        if info.Scope == "SHEET" and tool.Drawing.get_sheet_identification(info) == ident:
            return info
    return None


def _z(element) -> float:
    return float(ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)[2][3])


class SeriesStorey(bpy.types.PropertyGroup):
    storey_id: bpy.props.IntProperty()
    use: bpy.props.BoolProperty(name="", default=True)
    done: bpy.props.BoolProperty()


class SheetSeries(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_series"
    bl_label = "Create Plan Sheets"
    bl_description = (
        "From the active sheet and its plan: a plan and a sheet per chosen storey, same framing, title block and "
        "positions, with the model sheet's legends and notes on every sheet. Run again to add storeys or to copy "
        "references added to the model sheet"
    )
    bl_options = {"REGISTER", "UNDO"}

    storeys: bpy.props.CollectionProperty(type=SeriesStorey)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first.")
            return False
        sheet = _active_sheet(context)
        if sheet is None or _model_plan(sheet) is None:
            cls.poll_message_set("Select a sheet that holds a plan drawing (the model sheet).")
            return False
        return True

    def invoke(self, context, event):
        ifc_file = tool.Ifc.get()
        sheet = _active_sheet(context)
        model = _model_plan(sheet)
        model_storey = _storey_of(model)
        existing = {a.Name for a in ifc_file.by_type("IfcAnnotation") if a.ObjectType == "DRAWING"}
        # fork review 12-22: "exists" from the storey GlobalIds stored with the series (a member whose sheet was
        # deleted no longer counts); the drawing-name match only for members stored before 12-22
        members = logic.series(ifc_file).get(tool.Drawing.get_sheet_identification(sheet), [])
        live = [m for m in members if _member_sheet(ifc_file, m) is not None]
        done_storeys = {m.get("storey") for m in live if isinstance(m, dict)}
        legacy = any(not isinstance(m, dict) for m in live)
        self.storeys.clear()
        for s in sorted(ifc_file.by_type("IfcBuildingStorey"), key=_z, reverse=True):
            if s == model_storey:
                continue
            item = self.storeys.add()
            item.storey_id = s.id()
            name = logic.replace_storey(model.Name, model_storey.Name if model_storey else "", s.Name or "")
            item.done = s.GlobalId in done_storeys or (
                legacy and ((name and name in existing) or f"PLAN {s.Name}".upper() in existing)
            )
            item.use = not item.done
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        ifc_file = tool.Ifc.get()
        sheet = _active_sheet(context)
        self.layout.label(text=f"Model sheet: {tool.Drawing.get_sheet_identification(sheet)} {sheet.Name}")
        col = self.layout.column(align=True)
        for item in self.storeys:
            row = col.row()
            row.enabled = not item.done
            row.prop(
                item, "use", text=(ifc_file.by_id(item.storey_id).Name or "-") + ("  (exists)" if item.done else "")
            )

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        model_sheet = _active_sheet(context)
        model = _model_plan(model_sheet)
        model_storey = _storey_of(model)
        if model_storey is None:
            self.report({"ERROR"}, "The model plan has no storey (AssociatedLevel).")
            return {"CANCELLED"}
        data = logic.series(ifc_file)
        key = tool.Drawing.get_sheet_identification(model_sheet)
        # fork review 12-22: members whose sheet was deleted are dropped; the rest keep their order
        members = [m for m in data.get(key, []) if _member_sheet(ifc_file, m) is not None]
        data[key] = members
        done = {m.get("storey") for m in members if isinstance(m, dict)}
        earlier = [_member_sheet(ifc_file, m) for m in members]
        made = []
        for i, item in enumerate([x for x in self.storeys if x.use and not x.done], start=len(members) + 2):
            storey = ifc_file.by_id(item.storey_id)
            if storey.GlobalId in done:
                continue  # fork review 12-22: never a second sheet for a storey already in the series
            sheet = self._make(ifc_file, model_sheet, model, model_storey, storey, i)
            members.append(
                {
                    "sheet": tool.Drawing.get_sheet_identification(sheet),
                    "sheet_id": sheet.id(),
                    "storey": storey.GlobalId,
                }
            )
            done.add(storey.GlobalId)
            made.append(sheet)
        # references added to the model sheet later: onto the other sheets of the series as well
        added = sum(self._copy_entries(ifc_file, model_sheet, info, only_new=True) for info in earlier)
        logic.save_series(ifc_file, data)
        tool.Drawing.import_drawings()
        tool.Drawing.import_sheets()
        self.report(
            {"INFO"},
            f"{len(made)} sheets made" + (f", {added} references added to earlier sheets" if added else "") + ".",
        )
        return {"FINISHED"}

    def _make(self, ifc_file, model_sheet, model, model_storey, storey, index):
        # the plan
        plan = drawing_core.duplicate_drawing(
            tool.Ifc, tool.Blender, tool.Drawing, tool.Geometry, drawing=model, should_duplicate_annotations=False
        )
        name = logic.replace_storey(model.Name, model_storey.Name, storey.Name or "") or f"PLAN {storey.Name}".upper()
        name = tool.Drawing.ensure_unique_drawing_name(name)
        plan.Name = name
        tool.Drawing.get_drawing_group(plan).Name = name
        dref = tool.Drawing.get_drawing_reference(plan)
        dref.Location = tool.Drawing.get_default_drawing_path(name)
        if (info := tool.Drawing.get_reference_document(dref)) is not None:
            info.Name = name
        dz = _z(storey) - _z(model_storey)
        m = ifcopenshell.util.placement.get_local_placement(plan.ObjectPlacement).copy()
        m[2, 3] += dz
        ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=plan, matrix=m, is_si=False)
        pset = ifcopenshell.util.element.get_pset(plan, "EPset_Drawing")
        ifcopenshell.api.pset.edit_pset(
            ifc_file, pset=ifc_file.by_id(pset["id"]), properties={"AssociatedLevel": storey.GlobalId}
        )
        if (obj := tool.Ifc.get_object(plan)) is not None:
            obj.location.z += dz * ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
            bpy.context.view_layer.update()
            tool.Geometry.record_object_position(obj)

        # the sheet
        before = {i.id() for i in ifc_file.by_type("IfcDocumentInformation")}
        titleblock = os.path.splitext(os.path.basename(tool.Drawing.get_document_uri(model_sheet, "TITLEBLOCK")))[0]
        drawing_core.add_sheet(tool.Ifc, tool.Drawing, titleblock=titleblock)
        sheet = next(
            i for i in ifc_file.by_type("IfcDocumentInformation") if i.id() not in before and i.Scope == "SHEET"
        )
        ident = tool.Drawing.ensure_unique_identification(
            logic.sheet_identification(
                tool.Drawing.get_sheet_identification(model_sheet), model_storey.Name, storey.Name or "", index
            )
        )
        sheet_name = (
            logic.replace_storey(model_sheet.Name, model_storey.Name, storey.Name or "") or (storey.Name or "").upper()
        )
        drawing_core.rename_sheet(tool.Ifc, tool.Drawing, sheet, ident, sheet_name)

        # its layout: the model sheet's entries at the same positions
        self._copy_entries(ifc_file, model_sheet, sheet, model, plan)
        return sheet

    def _copy_entries(self, ifc_file, model_sheet, sheet, model=None, plan=None, only_new=False) -> int:
        model_layout = tool.Drawing.get_document_uri(model_sheet, "LAYOUT")
        new_layout = tool.Drawing.get_document_uri(sheet, "LAYOUT")
        layout_dir = os.path.dirname(new_layout)
        model_refs = {r.id(): r for r in tool.Drawing.get_document_references(model_sheet)}
        have = {r.Location for r in tool.Drawing.get_document_references(sheet)}
        model_dref = tool.Drawing.get_drawing_reference(model) if model else None

        def rewrite(entry) -> bool:
            ref = model_refs.get(int(entry.get("data-id", "0") or 0))
            if ref is None or tool.Drawing.get_reference_description(ref) not in PLACED:
                return False
            location = ref.Location
            is_plan = model_dref is not None and ref.Location == model_dref.Location
            if is_plan:
                if only_new:
                    return False
                location = tool.Drawing.get_drawing_reference(plan).Location
            elif tool.Drawing.get_reference_description(ref) == "DRAWING":
                return False  # another drawing on the model sheet (a detail) is not the same on every storey
            if location in have:
                return False
            new_ref = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
            attributes = tool.Drawing.generate_reference_attributes(
                new_ref,
                Identification=_ref_identification(ref),
                Location=location,
                Description=tool.Drawing.get_reference_description(ref),
            )
            ifcopenshell.api.document.edit_reference(ifc_file, reference=new_ref, attributes=attributes)
            entry.set("data-id", str(new_ref.id()))
            if is_plan:
                entry.set("data-drawing", plan.GlobalId)
                logic.relink(entry, tool.Ifc.resolve_uri(ref.Location), tool.Ifc.resolve_uri(location), layout_dir)
            have.add(location)
            return True

        return logic.copy_layout_entries(model_layout, new_layout, rewrite)
