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
"""Window trim in the window type: the operators (diana-bonsai-fork, 2026-12-16). The IFC work is in logic.py;
this file adds Blender's side (type objects, meshes) through Bonsai's own core functions. Every operator is one
IFC operator, so one Ctrl+Z undoes it. Nothing here runs by itself: a window that no longer fits its type is only
flagged until the user clicks."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import bpy
import ifcopenshell
import ifcopenshell.api.root
import ifcopenshell.api.type
import ifcopenshell.util.element

import bonsai.core.root
import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.window_trim import logic

BLOCK_ROLE = "bim_block_role"


# ---------------------------------------------------------------------------------------------------------------
# Blender side of the logic's hooks
# ---------------------------------------------------------------------------------------------------------------


def refresh_types(element_types) -> None:
    """Rebuild the Blender meshes of these types and every window of theirs (one mesh per type)."""
    from bonsai.bim.module.type_tools.operator import refresh_shapes

    elements = []
    for element_type in element_types:
        if element_type is None:
            continue
        shown = [o for o in ifcopenshell.util.element.get_types(element_type) if tool.Ifc.get_object(o)]
        elements.append(shown[0] if shown else element_type)
    try:
        refresh_shapes(elements)
    except Exception as error:  # the IFC is right; Bonsai rebuilds the meshes on the next load
        print(f"Window trim: could not refresh meshes ({error!r})")


def _copy_type(element_type, name: str):
    """As Bonsai's Duplicate Type: a copy of the type's Blender object, then Bonsai's copy_class."""
    obj = tool.Ifc.get_object(element_type)
    if obj is None:
        return logic._copy_type_ifc(element_type, name)
    from bonsai.bim.module.type_tools.operator import _mesh_rep_alive

    if obj.data is not None and not _mesh_rep_alive(obj):
        refresh_types([element_type])  # its shape was just rebuilt: copy_class reads the mesh's representation
        obj = tool.Ifc.get_object(element_type)
    new_obj = obj.copy()
    if obj.data:
        new_obj.data = obj.data.copy()
    new = bonsai.core.root.copy_class(tool.Ifc, tool.Collector, tool.Geometry, tool.Root, obj=new_obj)
    new.Name = name
    tool.Root.set_object_name(new_obj, new)
    return new


def _assign(windows: list, element_type) -> None:
    refresh_types([element_type])
    for window in windows:
        if tool.Ifc.get_object(window) is None:
            ifcopenshell.api.type.assign_type(tool.Ifc.get(), related_objects=[window], relating_type=element_type)
        else:
            bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=window, type=element_type)
    refresh_types([element_type])


def _remove(products: list) -> None:
    from bonsai.bim.module.geometry import bulk_delete

    ifc_file = tool.Ifc.get()
    objs = [o for p in products if (o := tool.Ifc.get_object(p)) is not None]
    ids = {p.id() for p in products}
    owner = object()
    bulk_delete.begin(owner, objs, ids)
    try:
        for product in products:
            try:
                ifc_file.by_id(product.id())
            except RuntimeError:
                continue  # removed with something else
            obj = tool.Ifc.get_object(product)
            if obj is not None and tool.Blender.is_valid_data_block(obj):
                tool.Geometry.delete_ifc_object(obj, batch_being_deleted_ids=ids)
            else:
                ifcopenshell.api.root.remove_product(ifc_file, product=product)
    finally:
        bulk_delete.end(owner)


def hooks() -> logic.Hooks:
    return logic.Hooks(copy_type=_copy_type, assign=_assign, remove=_remove)


LIBRARY_NAME = "Bonsai Library.ifc"
_library_cache: dict[str, tuple[float, ifcopenshell.file]] = {}


def project_library_files() -> list:
    """The library files whose variant numbers a project variant must not reuse (review L4): the Project Library
    loaded in Bonsai, and 'Bonsai Library.ifc' in Bonsai's data folder 'libraries' (read once, again when it
    changes)."""
    from bonsai.bim.ifc import IfcStore

    out = []
    if IfcStore.library_file is not None:
        out.append(IfcStore.library_file)
    try:
        paths = [p for p in tool.Blender.get_data_dir_paths("libraries", "*.ifc") if p.name == LIBRARY_NAME]
    except Exception:
        paths = []
    for path in paths:
        key = str(path)
        try:
            mtime = path.stat().st_mtime
            cached = _library_cache.get(key)
            if cached is None or cached[0] != mtime:
                _library_cache[key] = (mtime, ifcopenshell.open(key))
            out.append(_library_cache[key][1])
        except Exception as error:
            print(f"Window trim: {key} not read ({error!r})")
    return out


logic.LIBRARY_FILES = project_library_files


def after_window_regenerated(element, props) -> None:
    """'# fork:' hook at the end of window.py update_window_modifier_representation: Bonsai's window panel
    regenerated the body and reset the constituent set, which drops the trim. Build it again for the type's stored
    wall. The new BBIM_Window data is written first (upstream writes it only after this hook, with the same
    values)."""
    try:
        element_type = element if element.is_a("IfcTypeObject") else ifcopenshell.util.element.get_type(element)
        if element_type is None or not logic.has_trim(element_type):
            return
        data = props.get_general_kwargs(convert_to_project_units=True)
        data["lining_properties"] = props.get_lining_kwargs(convert_to_project_units=True)
        data["panel_properties"] = props.get_panel_kwargs(convert_to_project_units=True)
        holder = element_type if tool.Pset.get_element_pset(element_type, "BBIM_Window") else element
        tool.Pset.write_bbim_data(holder, "BBIM_Window", data)
        logic.rebuild(element_type)
        refresh_types([element_type])
    except Exception as error:  # never break Bonsai's window edit; Modellkontroll lists the stale trim
        print(f"Window trim not rebuilt after the window edit: {error!r}")


# ---------------------------------------------------------------------------------------------------------------
# Selection helpers
# ---------------------------------------------------------------------------------------------------------------


def active_entity(context) -> Optional[ifcopenshell.entity_instance]:
    obj = context.active_object
    if obj is None or not tool.Ifc.get():
        return None
    return tool.Ifc.get_entity(obj)


def active_type(context):
    element = active_entity(context)
    if element is None:
        return None
    if element.is_a("IfcWindowType"):
        return element
    if element.is_a("IfcWindow"):
        return ifcopenshell.util.element.get_type(element)
    return None


def selected_windows(context) -> list:
    out = []
    objs = list(context.selected_objects or ())
    if context.active_object is not None and context.active_object not in objs:
        objs.append(context.active_object)
    for obj in objs:
        if obj.library is not None:
            continue
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcWindow"):
            out.append(element)
    return list(dict.fromkeys(out))


def _without_blocks(windows: list) -> tuple[list, list[str]]:
    keep, skipped = [], []
    for window in windows:
        obj = tool.Ifc.get_object(window)
        if (obj is not None and obj.get(BLOCK_ROLE)) or logic.is_block_member(window):
            skipped.append(f"{window.Name}: part of a Block (change the Block's definition)")
        else:
            keep.append(window)
    return keep, skipped


def _report(op, report: dict) -> None:
    for line in report.get("skipped", [])[:6]:
        op.report({"WARNING"}, line)
    parts = []
    if report.get("moved"):
        parts.append(f"{report['moved']} window(s) changed type")
    if report.get("created"):
        parts.append("new: " + ", ".join(report["created"]))
    if report.get("reused"):
        parts.append("to: " + ", ".join(report["reused"]))
    if parts:
        op.report({"INFO"}, "Window trim: " + "; ".join(parts) + ". Ctrl+Z undoes it.")


def _ifc4_poll(cls) -> bool:
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        cls.poll_message_set("Load an IFC project first.")
        return False
    if not logic.supported(ifc_file):
        cls.poll_message_set("Window trim in the type needs IFC4 (this file is IFC2X3).")
        return False
    return True


# ---------------------------------------------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------------------------------------------


class FitWindowTrim(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_fit"
    bl_label = "Switch to Fitting Variant"
    bl_description = (
        "Give the selected windows that do not fit their wall the variant of their type made for this wall "
        "(wall thickness and Inset). With 'make missing' it also makes variants that don't exist yet, with "
        "proposed names (FO05-2, FO05-3 ...). The original type is never renamed. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}
    create_missing: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        create_missing: bool

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        if not selected_windows(context):
            cls.poll_message_set("Select one or more windows.")
            return False
        return True

    def _execute(self, context):
        windows, skipped = _without_blocks(selected_windows(context))
        if not self.create_missing:
            index = logic.family_index(tool.Ifc.get())
            fits = [logic.check(w, index) for w in windows]
            without = [f for f in fits if f.status == "mismatch" and f.variant is None]
            windows = [f.window for f in fits if not (f.status == "mismatch" and f.variant is None)]
            skipped += [f"{f.window.Name}: no variant fits yet (use Create New Variant)" for f in without]
        report = logic.fit_windows(windows, hooks())
        report["skipped"] = skipped + report["skipped"]
        _report(self, report)
        return {"FINISHED"} if report["moved"] else {"CANCELLED"}


class CreateWindowTrimVariant(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_create_variant"
    bl_label = "Create New Variant"
    bl_description = (
        "Make a new variant of the active window's type for the wall it sits in now (wall thickness and Inset), "
        "with its own trim, and give it to the selected windows of that type that sit the same way. "
        "The name follows the type mark rule (FO05 -> FO05-2) and can be changed. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty(name="Name")

    if TYPE_CHECKING:
        name: str

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element = active_entity(context)
        if element is None or not element.is_a("IfcWindow"):
            cls.poll_message_set("Make a window active.")
            return False
        fit = logic.check(element)
        if fit.status not in logic.MISFITS:
            cls.poll_message_set("The active window fits its type (or cannot be checked).")
            return False
        return True

    def _targets(self, context):
        active = active_entity(context)
        fit = logic.check(active)
        ifc_file = tool.Ifc.get()
        same = []
        for window in selected_windows(context):
            other = logic.check(window)
            if (
                other.status in logic.MISFITS
                and other.element_type == fit.element_type
                and other.target_side == fit.target_side
                and logic._close(ifc_file, other.measured.thickness, fit.measured.thickness)
                and logic._close(ifc_file, other.measured.inset, fit.measured.inset)
            ):
                same.append(window)
        return fit, same

    def invoke(self, context, event):
        fit, _ = self._targets(context)
        self.name = logic.propose_name(fit.element_type)
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        fit, same = self._targets(context)
        layout = self.layout
        layout.prop(self, "name")
        if self.name in {t.Name for t in tool.Ifc.get().by_type("IfcWindowType")}:
            row = layout.row()
            row.alert = True
            row.label(text="A window type with this name exists already.", icon="ERROR")
        col = layout.column(align=True)
        col.label(text=fit.text(), icon="INFO")
        col.label(text=f"{len(same)} selected window(s) get the new type; '{fit.element_type.Name}' stays as it is.")

    def _execute(self, context):
        fit, same = self._targets(context)
        same, skipped = _without_blocks(same)
        if not same:
            for line in skipped:
                self.report({"WARNING"}, line)
            return {"CANCELLED"}
        name = self.name.strip() or logic.propose_name(fit.element_type)
        if name in {t.Name for t in tool.Ifc.get().by_type("IfcWindowType")}:
            self.report({"ERROR"}, f"A window type named '{name}' exists already")
            return {"CANCELLED"}
        variant = logic.create_variant(
            fit.element_type, fit.measured.thickness, fit.measured.inset, fit.target_side, name, hooks=hooks()
        )
        logic.assign_windows(same, variant, hooks())
        _report(self, {"moved": len(same), "created": [variant.Name], "skipped": skipped})
        return {"FINISHED"}


class FlipWindowTrimSide(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_flip_side"
    bl_label = "Flip Room Side"
    bl_description = (
        "The trim (reveal linings, window board, architraves) is on the wrong side: give the selected windows the variant of "
        "their type with the room on the other side (made if missing). Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        if not selected_windows(context):
            cls.poll_message_set("Select one or more windows.")
            return False
        return True

    def _execute(self, context):
        windows, skipped = _without_blocks(selected_windows(context))
        report = logic.flip_side(windows, hooks())
        report["skipped"] = skipped + report["skipped"]
        _report(self, report)
        return {"FINISHED"} if report["moved"] else {"CANCELLED"}


class TurnWindowForTrim(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_turn"
    bl_label = "Turn the Window"
    bl_description = (
        "The window's trim (reveal linings, window board, architraves) is on the façade side: turn the selected "
        "windows round in "
        "their openings so the type's room side faces the room. Each window keeps its place along the wall and its "
        "Inset (as Bonsai's Flip Fill does); its type is not changed. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        if not selected_windows(context):
            cls.poll_message_set("Select one or more windows.")
            return False
        return True

    def _execute(self, context):
        windows, skipped = _without_blocks(selected_windows(context))
        cache: dict = {}
        turn = [w for w in windows if logic.check(w, cache=cache).side_wrong]
        objs = [o for w in turn if (o := tool.Ifc.get_object(w)) is not None]
        for line in skipped[:6]:
            self.report({"WARNING"}, line)
        if not objs:
            self.report({"INFO"}, "No selected window has its trim on the façade side")
            return {"CANCELLED"}
        with context.temp_override(selected_objects=objs, active_object=objs[0]):
            bpy.ops.bim.flip_fill()
        bpy.context.view_layer.update()
        still = [w.Name for w in turn if logic.check(w).side_wrong]
        for name in still[:6]:
            self.report({"WARNING"}, f"{name}: the trim is still on the façade side")
        self.report({"INFO"}, f"Window trim: {len(objs)} window(s) turned. Ctrl+Z undoes it.")
        return {"FINISHED"}


class ToggleWindowTrimPart(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_toggle_part"
    bl_label = "Window Trim: Part On/Off"
    bl_description = (
        "Switch this part on or off in the window type: every window of the type changes. "
        "With 'Also the Family's Other Variants' also in its variants. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}
    part: bpy.props.StringProperty(options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        part: str

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        if active_type(context) is None:
            cls.poll_message_set("Select a window or a window type.")
            return False
        return True

    def _execute(self, context):
        element_type = active_type(context)
        if self.part not in logic.SWITCHES:
            return {"CANCELLED"}
        value = not logic.switches(element_type)[self.part]
        targets = [element_type]
        if context.scene.BIMWindowTrimProperties.whole_family:
            targets = logic.family_index(tool.Ifc.get()).get(logic.family(element_type)) or [element_type]
        rebuilt, windows = [], 0
        for target in targets:
            logic.set_switch(target, self.part, value)
            if logic.has_trim(target):
                logic.rebuild(target)
                rebuilt.append(target)
            windows += len(ifcopenshell.util.element.get_types(target))
        refresh_types(rebuilt)
        state = "on" if value else "off"
        part = logic.SWITCH_TEXT.get(self.part, self.part)
        self.report({"INFO"}, f"{part} {state} in {len(targets)} type(s), {windows} window(s). Ctrl+Z undoes it.")
        return {"FINISHED"}


class RebuildWindowTrim(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_rebuild"
    bl_label = "Rebuild Trim"
    bl_description = "Build the window type's trim again from its size, switches and wall values. Ctrl+Z undoes it"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element_type = active_type(context)
        if element_type is None or not logic.has_trim(element_type):
            cls.poll_message_set("Select a window whose type has window trim.")
            return False
        return True

    def _execute(self, context):
        element_type = active_type(context)
        if logic.stale_reason(element_type) == "handmade":
            self.report({"ERROR"}, f"{element_type.Name} was edited by hand: its trim is no longer generated")
            return {"CANCELLED"}
        logic.rebuild(element_type)
        refresh_types([element_type])
        self.report({"INFO"}, f"Trim of {element_type.Name} rebuilt")
        return {"FINISHED"}


class AddWindowTrimToType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_add_to_type"
    bl_label = "Add Trim to the Type"
    bl_description = (
        "Give the active window's type trim (reveal linings, window board, architraves, flashing) made for the wall "
        "this window sits in. Every window of the type gets it. The room side comes from the door/window data (To "
        "room), else from the wall's layers (the façade side of an exterior wall), else from the deeper reveal; "
        "'Flip Room Side' "
        "changes it. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element = active_entity(context)
        if element is None or not element.is_a("IfcWindow"):
            cls.poll_message_set("Make a window in a wall active.")
            return False
        element_type = ifcopenshell.util.element.get_type(element)
        if element_type is None:
            cls.poll_message_set("The window has no type.")
            return False
        if logic.has_trim(element_type):
            cls.poll_message_set("The type has window trim already.")
            return False
        return True

    def invoke(self, context, event):
        element_type = ifcopenshell.util.element.get_type(active_entity(context))
        if logic.parametric_data(element_type) is None:  # a foreign or handmade type: ask first
            return context.window_manager.invoke_confirm(
                self,
                event,
                title="Add Trim",
                message=(
                    f"'{element_type.Name}' is not a Bonsai window (e.g. from Revit or Archicad). Its shape may "
                    "already contain trim. Add trim to it anyway?"
                ),
                confirm_text="Add",
            )
        return self.execute(context)

    def _execute(self, context):
        window = active_entity(context)
        if tool.Ifc.get_object(window) is not None and tool.Ifc.get_object(window).get(BLOCK_ROLE):
            self.report({"ERROR"}, "This window is part of a Block: change the Block's definition")
            return {"CANCELLED"}
        try:
            result = logic.add_trim_to_type(window, hooks())
        except logic.TrimError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        element_type = ifcopenshell.util.element.get_type(window)
        refresh_types([element_type])
        side = "behind the window (+Y)" if result["side"] == logic.ROOM_BACK else "in front of the window (-Y)"
        self.report({"INFO"}, f"{element_type.Name}: trim added, room {side} ({result['why']})")
        return {"FINISHED"}


class SelectMismatchedWindows(bpy.types.Operator):
    bl_idname = "bim.window_trim_select_mismatched"
    bl_label = "Select Windows That Don't Fit"
    bl_description = (
        "Select every window whose type's trim is made for another wall thickness or Inset, or whose trim is on "
        "the façade side"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(tool.Ifc.get())

    def execute(self, context):
        fits = logic.mismatches(tool.Ifc.get())
        objs = [o for f in fits if (o := tool.Ifc.get_object(f.window)) is not None and o.visible_get()]
        if not fits:
            self.report({"INFO"}, "Every window fits its type's wall.")
            return {"FINISHED"}
        bpy.ops.object.select_all(action="DESELECT")
        for obj in objs:
            obj.select_set(True)
        if objs:
            context.view_layer.objects.active = objs[0]
        hidden = len(fits) - len(objs)
        self.report(
            {"INFO"},
            f"{len(fits)} window(s) do not fit their wall" + (f" ({hidden} hidden, not selected)" if hidden else ""),
        )
        return {"FINISHED"}


class UpgradeWindowTrim(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.window_trim_upgrade"
    bl_label = "Upgrade Window Trim"
    bl_description = (
        "This model has window trim made the old way (one object per reveal lining, window board ... per window). "
        "Move it into the window types: the old objects are removed, each window type gets the trim for its "
        "wall, and windows in other walls get variants (FO05-2 ...). Drawings keep their trim setting. "
        "One step, Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        ifc_file = tool.Ifc.get()
        if ifc_file is None:
            cls.poll_message_set("Load an IFC project first.")
            return False
        if not logic.legacy_coverings(ifc_file):
            cls.poll_message_set("This model has no old window trim.")
            return False
        return True

    def invoke(self, context, event):
        ifc_file = tool.Ifc.get()
        n = len(logic.legacy_coverings(ifc_file))
        what = (
            "The old trim objects are removed; IFC2X3 cannot hold trim in types, so nothing else changes."
            if not logic.supported(ifc_file)
            else "The trim moves into the window types; windows in other walls get variants."
        )
        return context.window_manager.invoke_confirm(
            self,
            event,
            title="Upgrade Window Trim",
            message=f"{n} old trim objects. {what} Ctrl+Z undoes it.",
            confirm_text="Upgrade",
        )

    def _execute(self, context):
        report = logic.migrate(tool.Ifc.get(), hooks())
        refresh_types({ifcopenshell.util.element.get_type(w) for w in tool.Ifc.get().by_type("IfcWindow")} - {None})
        lines = report.lines()
        print("Upgrade Window Trim:\n  " + "\n  ".join(lines))
        for line in lines[1:6]:
            self.report({"INFO"}, line)
        self.report({"INFO"}, lines[0] + " Details in the console. Ctrl+Z undoes it.")
        return {"FINISHED"}
