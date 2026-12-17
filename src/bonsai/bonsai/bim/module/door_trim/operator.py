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
"""Door foder that follows the wall: the operators (diana-bonsai-fork, 2026-12-17). The IFC work is in logic.py;
the Blender side (type objects, meshes, copying a type, assigning a type) is window_trim's, which is generic. Every
operator is one IFC operator, so one Ctrl+Z undoes it. Nothing runs by itself: a door in another wall is only
flagged until the user clicks."""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

import bpy
import ifcopenshell
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.door_trim import logic
from bonsai.bim.module.window_trim import operator as window_trim_operator

BLOCK_ROLE = window_trim_operator.BLOCK_ROLE
hooks = window_trim_operator.hooks


def _ensure_foder_material() -> None:
    """The foder's surface style needs a Blender material before the meshes are rebuilt, or the foder shows without
    colour until the project is reloaded (the style may have just been made). As Bonsai's Add Style does."""
    ifc_file = tool.Ifc.get()
    for material in ifc_file.by_type("IfcMaterial"):
        if material.Name != logic.MATERIAL:
            continue
        style = logic.wt._material_style(material)
        if style is None or tool.Ifc.get_object(style) is not None:
            return
        blender_material = bpy.data.materials.new(style.Name)
        tool.Ifc.link(style, blender_material)
        blender_material.use_fake_user = True
        for surface_style in style.Styles or ():
            if surface_style.is_a("IfcSurfaceStyleRendering"):
                tool.Loader.create_surface_style_rendering(blender_material, surface_style)
            elif surface_style.is_a("IfcSurfaceStyleShading"):
                tool.Loader.create_surface_style_shading(blender_material, surface_style)
        return


def refresh_types(element_types) -> None:
    """Rebuild the Blender meshes of these door types and their doors (window_trim's, which is generic)."""
    try:
        _ensure_foder_material()
    except Exception as error:  # colour only; the IFC is right
        print(f"Door foder: no Blender material for the foder style ({error!r})")
    window_trim_operator.refresh_types(element_types)


def after_door_regenerated(element, props) -> None:
    """'# fork:' hook at the end of door.py update_door_modifier_representation: Bonsai's door panel regenerated
    the body (with its own casing on the karm, and without our foder) and reset the constituent set. Build the
    foder again for the type's stored wall. The new BBIM_Door data is written first (upstream writes it after
    this hook, with the same values)."""
    try:
        element_type = element if element.is_a("IfcTypeObject") else ifcopenshell.util.element.get_type(element)
        if element_type is None or not logic.has_foder(element_type):
            return
        data = props.get_general_kwargs(convert_to_project_units=True)
        data["lining_properties"] = props.get_lining_kwargs(convert_to_project_units=True)
        data["panel_properties"] = props.get_panel_kwargs(convert_to_project_units=True)
        holder = element_type if tool.Pset.get_element_pset(element_type, "BBIM_Door") else element
        tool.Pset.write_bbim_data(holder, "BBIM_Door", data)
        logic.rebuild(element_type)
        refresh_types([element_type])
    except Exception as error:  # never break Bonsai's door edit; Modellkontroll lists the stale foder
        print(f"Door foder not rebuilt after the door edit: {error!r}")


# ---------------------------------------------------------------------------------------------------------------
# Selection helpers
# ---------------------------------------------------------------------------------------------------------------


def active_entity(context) -> Optional[ifcopenshell.entity_instance]:
    return window_trim_operator.active_entity(context)


def active_type(context):
    element = active_entity(context)
    if element is None:
        return None
    if element.is_a("IfcDoorType"):
        return element
    if element.is_a("IfcDoor"):
        return ifcopenshell.util.element.get_type(element)
    return None


def selected_doors(context) -> list:
    out = []
    objs = list(context.selected_objects or ())
    if context.active_object is not None and context.active_object not in objs:
        objs.append(context.active_object)
    for obj in objs:
        if obj.library is not None:
            continue
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcDoor"):
            out.append(element)
    return list(dict.fromkeys(out))


def _without_blocks(doors: list) -> tuple[list, list[str]]:
    keep, skipped = [], []
    for door in doors:
        obj = tool.Ifc.get_object(door)
        if (obj is not None and obj.get(BLOCK_ROLE)) or logic.wt.is_block_member(door):
            skipped.append(f"{door.Name}: del av ett Block (ändra Blockets definition)")
        else:
            keep.append(door)
    return keep, skipped


def _report(op, report: dict) -> None:
    for line in report.get("skipped", [])[:6]:
        op.report({"WARNING"}, line)
    parts = []
    if report.get("moved"):
        parts.append(f"{report['moved']} dörr(ar) bytte typ")
    if report.get("created"):
        parts.append("ny: " + ", ".join(report["created"]))
    if report.get("reused"):
        parts.append("till: " + ", ".join(report["reused"]))
    if parts:
        op.report({"INFO"}, "Dörrfoder: " + "; ".join(parts) + ". Ctrl+Z ångrar.")


def _ifc4_poll(cls) -> bool:
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        cls.poll_message_set("Load an IFC project first.")
        return False
    if not logic.supported(ifc_file):
        cls.poll_message_set("Door foder in the type needs IFC4 (this file is IFC2X3).")
        return False
    return True


# ---------------------------------------------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------------------------------------------


class EnableDoorFoder(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_foder_enable"
    bl_label = "Låt fodret följa väggen"
    bl_description = (
        "Give the active door's type foder on the wall faces, made for the wall this door sits in (wall thickness "
        "and Inset). The karm keeps its fixed depth. Every door of the type gets it; doors of the type in other "
        "walls are then flagged (Byt till / Skapa ny variant). Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element = active_entity(context)
        if element is None or not element.is_a("IfcDoor"):
            cls.poll_message_set("Make a door in a wall active.")
            return False
        element_type = ifcopenshell.util.element.get_type(element)
        if (reason := logic.why_not(element_type)) is not None:
            cls.poll_message_set(f"Not for this door: {reason}.")
            return False
        if logic.has_foder(element_type):
            cls.poll_message_set("The type's foder follows the wall already.")
            return False
        return True

    def _execute(self, context):
        door = active_entity(context)
        obj = tool.Ifc.get_object(door)
        if (obj is not None and obj.get(BLOCK_ROLE)) or logic.wt.is_block_member(door):
            self.report({"ERROR"}, "Dörren är del av ett Block: ändra Blockets definition")
            return {"CANCELLED"}
        try:
            result = logic.enable(door, hooks())
        except logic.TrimError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        element_type = ifcopenshell.util.element.get_type(door)
        refresh_types([element_type])
        if result["others"]:
            self.report(
                {"WARNING"},
                f"{len(result['others'])} andra dörr(ar) av typen sitter i en annan vägg: se Dörrfoder-panelen "
                "eller Modellkontroll",
            )
        self.report(
            {"INFO"},
            f"{element_type.Name}: foder på {logic.SIDE_TEXT[result['sides']]} ({result['why']}). Ctrl+Z ångrar.",
        )
        return {"FINISHED"}


class DisableDoorFoder(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_foder_disable"
    bl_label = "Ta bort fodret (bara karm)"
    bl_description = (
        "Take the wall-following foder out of the door type: every door of the type shows the karm only. "
        "The doors keep their type. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element_type = active_type(context)
        if element_type is None or not logic.has_foder(element_type):
            cls.poll_message_set("Select a door whose type's foder follows the wall.")
            return False
        return True

    def _execute(self, context):
        element_type = active_type(context)
        logic.remove(element_type)
        refresh_types([element_type])
        self.report({"INFO"}, f"{element_type.Name}: bara karm. Ctrl+Z ångrar.")
        return {"FINISHED"}


class SetDoorFoderSides(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_foder_sides"
    bl_label = "Foder på"
    bl_description = (
        "Foder on both wall faces, or only on one (e.g. an exterior door). The whole type changes. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}
    sides: bpy.props.EnumProperty(
        name="Sidor",
        items=[
            (logic.BOTH, "Båda sidor", "Foder on both wall faces"),
            (logic.BACK, "Bara bakom (+Y)", "Foder only on the wall face behind the door (+Y)"),
            (logic.FRONT, "Bara framför (-Y)", "Foder only on the wall face in front of the door (-Y)"),
        ],
        options={"SKIP_SAVE"},
    )

    if TYPE_CHECKING:
        sides: str

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element_type = active_type(context)
        if element_type is None or not logic.has_foder(element_type):
            cls.poll_message_set("Select a door whose type's foder follows the wall.")
            return False
        return True

    def _execute(self, context):
        element_type = active_type(context)
        if logic.design(element_type).sides == self.sides:
            return {"CANCELLED"}
        try:
            logic.set_sides(element_type, self.sides)
        except logic.TrimError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        refresh_types([element_type])
        self.report({"INFO"}, f"{element_type.Name}: foder på {logic.SIDE_TEXT[self.sides]}. Ctrl+Z ångrar.")
        return {"FINISHED"}


class FitDoorFoder(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_foder_fit"
    bl_label = "Byt till passande variant"
    bl_description = (
        "Give the selected doors whose foder does not fit their wall the variant of their type made for this wall "
        "(wall thickness and Inset). With 'make missing' it also makes variants that don't exist yet, with "
        "proposed names (DT01-2 ...). The original type is never renamed. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}
    create_missing: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        create_missing: bool

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        if not selected_doors(context):
            cls.poll_message_set("Select one or more doors.")
            return False
        return True

    def _execute(self, context):
        doors, skipped = _without_blocks(selected_doors(context))
        report = logic.fit_doors(doors, hooks(), create_missing=self.create_missing)
        report["skipped"] = skipped + report["skipped"]
        _report(self, report)
        return {"FINISHED"} if report["moved"] else {"CANCELLED"}


class CreateDoorFoderVariant(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_foder_create_variant"
    bl_label = "Skapa ny variant"
    bl_description = (
        "Make a new variant of the active door's type for the wall it sits in now (wall thickness and Inset), with "
        "its own foder, and give it to the selected doors of that type that sit the same way. The karm is the "
        "type's. The name follows the littera rule (DT01 -> DT01-2) and can be changed. Ctrl+Z undoes it"
    )
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty(name="Namn")

    if TYPE_CHECKING:
        name: str

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element = active_entity(context)
        if element is None or not element.is_a("IfcDoor"):
            cls.poll_message_set("Make a door active.")
            return False
        if logic.check(element).status != "mismatch":
            cls.poll_message_set("The active door's foder fits its wall (or cannot be checked).")
            return False
        return True

    def _targets(self, context):
        fit = logic.check(active_entity(context))
        ifc_file = tool.Ifc.get()
        same = []
        for door in selected_doors(context):
            other = logic.check(door)
            if (
                other.status == "mismatch"
                and other.element_type == fit.element_type
                and logic._close(ifc_file, other.measured.thickness, fit.measured.thickness)
                and logic._close(ifc_file, other.measured.inset, fit.measured.inset)
            ):
                same.append(door)
        return fit, same

    def invoke(self, context, event):
        fit, _ = self._targets(context)
        self.name = logic.propose_name(fit.element_type)
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        fit, same = self._targets(context)
        layout = self.layout
        layout.prop(self, "name")
        if self.name in {t.Name for t in tool.Ifc.get().by_type("IfcDoorType")}:
            row = layout.row()
            row.alert = True
            row.label(text="Det finns redan en dörrtyp med det namnet.", icon="ERROR")
        col = layout.column(align=True)
        col.label(text=fit.text(), icon="INFO")
        col.label(text=f"{len(same)} vald(a) dörr(ar) får den nya typen; '{fit.element_type.Name}' ändras inte.")

    def _execute(self, context):
        fit, same = self._targets(context)
        same, skipped = _without_blocks(same)
        if not same:
            for line in skipped:
                self.report({"WARNING"}, line)
            return {"CANCELLED"}
        name = self.name.strip() or logic.propose_name(fit.element_type)
        if name in {t.Name for t in tool.Ifc.get().by_type("IfcDoorType")}:
            self.report({"ERROR"}, f"Det finns redan en dörrtyp som heter '{name}'")
            return {"CANCELLED"}
        variant = logic.create_variant(
            fit.element_type, fit.measured.thickness, fit.measured.inset, fit.design.sides, name, hooks=hooks()
        )
        logic.wt.assign_windows(same, variant, hooks())
        _report(self, {"moved": len(same), "created": [variant.Name], "skipped": skipped})
        return {"FINISHED"}


class RebuildDoorFoder(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_foder_rebuild"
    bl_label = "Bygg om fodret"
    bl_description = "Build the door type's foder again from its size and wall values. Ctrl+Z undoes it"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _ifc4_poll(cls):
            return False
        element_type = active_type(context)
        if element_type is None or not logic.has_foder(element_type):
            cls.poll_message_set("Select a door whose type's foder follows the wall.")
            return False
        return True

    def _execute(self, context):
        element_type = active_type(context)
        if logic.stale_reason(element_type) == "handmade":
            self.report({"ERROR"}, f"{element_type.Name} är ändrad för hand: fodret genereras inte längre")
            return {"CANCELLED"}
        try:
            logic.rebuild(element_type)
        except logic.TrimError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        refresh_types([element_type])
        self.report({"INFO"}, f"Fodret i {element_type.Name} är ombyggt")
        return {"FINISHED"}


class SelectMismatchedDoors(bpy.types.Operator):
    bl_idname = "bim.door_foder_select_mismatched"
    bl_label = "Välj dörrar vars foder inte passar väggen"
    bl_description = "Select every door whose type's foder is made for another wall thickness or Inset"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(tool.Ifc.get())

    def execute(self, context):
        fits = logic.mismatches(tool.Ifc.get())
        if not fits:
            self.report({"INFO"}, "Alla dörrars foder passar väggen.")
            return {"FINISHED"}
        objs = [o for f in fits if (o := tool.Ifc.get_object(f.door)) is not None and o.visible_get()]
        bpy.ops.object.select_all(action="DESELECT")
        for obj in objs:
            obj.select_set(True)
        if objs:
            context.view_layer.objects.active = objs[0]
        hidden = len(fits) - len(objs)
        self.report(
            {"INFO"},
            f"{len(fits)} dörr(ar) passar inte väggen" + (f" ({hidden} dolda, inte valda)" if hidden else ""),
        )
        return {"FINISHED"}
