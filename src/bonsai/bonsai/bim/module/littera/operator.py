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
import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.health.littera_bip import BIP_OPENING_CODES
from bonsai.bim.module.littera import logic


def target_type(context):
    obj = context.active_object
    element = tool.Ifc.get_entity(obj) if obj else None
    if element is None:
        return None
    if element.is_a("IfcTypeProduct"):
        return element
    return ifcopenshell.util.element.get_type(element)


def _code_items(self, context):
    # fork review 12-22: Blender keeps only pointers to a dynamic enum's strings, so the list must outlive the call.
    if not hasattr(_code_items, "cache"):
        _code_items.cache = [(code, f"{code}  {name}", name) for code, name in BIP_OPENING_CODES.items()]
    return _code_items.cache


def _code_changed(self, context):
    element_type = target_type(context)
    if element_type is None:
        return
    ifc_file = tool.Ifc.get()
    self.number = logic.propose_number(ifc_file, element_type, self.code)
    self.variant = logic.next_variant(ifc_file, element_type, self.code, self.number)


def _number_changed(self, context):
    element_type = target_type(context)
    if element_type is not None:
        self.variant = logic.next_variant(tool.Ifc.get(), element_type, self.code, self.number)


class LitteraWizard(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.littera_wizard"
    bl_label = "Type Mark"
    bl_description = (
        "Give this door/window type the office type mark: BIP code + module width (windows: running number) + "
        "variant. "
        "Writes the type name, its Tag and a BIP classification reference"
    )
    bl_options = {"REGISTER", "UNDO"}

    code: bpy.props.EnumProperty(name="BIP Code", items=_code_items, update=_code_changed)
    number: bpy.props.StringProperty(
        name="Module / No.",
        description="Module width (width in mm / 100); windows: running number",
        update=_number_changed,
    )
    variant: bpy.props.IntProperty(name="Variant", min=1, default=1)
    sub_variant: bpy.props.IntProperty(name="Sub-variant", description="0 = none (D9-1-2 style when set)", min=0)
    description: bpy.props.StringProperty(name="Description")

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        if not logic.applies_to(target_type(context)):
            cls.poll_message_set("Select a door, window or glazed partition (or its type).")
            return False
        return True

    def invoke(self, context, event):
        element_type = target_type(context)
        ifc_file = tool.Ifc.get()
        self.code = logic.default_code(element_type)
        self.number = logic.propose_number(ifc_file, element_type, self.code)
        self.variant = logic.next_variant(ifc_file, element_type, self.code, self.number)
        self.description = logic.description_of(element_type, self.code)
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        element_type = target_type(context)
        layout.label(text=f"Type: {element_type.Name}")
        layout.prop(self, "code")
        row = layout.row(align=True)
        row.prop(self, "number")
        row.prop(self, "variant")
        row.prop(self, "sub_variant")
        layout.prop(self, "description")
        for twin in logic.twins(tool.Ifc.get(), element_type):
            layout.label(text=f"Its mirrored twin gets the same mark: {twin.Name}", icon="MOD_MIRROR")
        littera = logic.compose(self.code, self.number, self.variant, self.sub_variant)
        why = logic.problem(tool.Ifc.get(), element_type, littera)
        box = layout.box()
        if why:
            box.alert = True
            box.label(text=why, icon="ERROR")
        else:
            box.label(text=f"{littera} {self.description}", icon="CHECKMARK")

    def _execute(self, context):
        element_type = target_type(context)
        ifc_file = tool.Ifc.get()
        littera = logic.compose(self.code, self.number.strip(), self.variant, self.sub_variant)
        why = logic.problem(ifc_file, element_type, littera)
        if why:
            self.report({"ERROR"}, why)
            return {"CANCELLED"}
        description = self.description.strip()
        plain = logic.SIDE_WORDS.sub("", description).strip()
        for twin in logic.twins(ifc_file, element_type):
            side = "".join(m.group() for m in logic.SIDE_WORDS.finditer(twin.Name or ""))
            logic.apply(ifc_file, twin, littera, plain + side)
        logic.apply(ifc_file, element_type, littera, description)
        self.report({"INFO"}, f"Type named {element_type.Name}.")
        return {"FINISHED"}
