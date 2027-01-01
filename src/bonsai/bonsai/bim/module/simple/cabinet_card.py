# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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
"""What a kitchen cabinet or a wardrobe is behind its front, the row it stands in, and the letter a plan writes on it
and on other fittings, on its card (fork)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder, logic, row
from bonsai.bim.module.furniture import builder as furniture
from bonsai.bim.module.furniture import fittings
from bonsai.bim.module.furniture import logic as pieces


def kind_of(_obj, element) -> str | None:
    """None for what is not one of these cabinets; then the card does not mention it."""
    data = builder.data_of(element)
    return logic.KINDS[data["kind"]][1] if data else None


class CabinetMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_cabinet"
    bl_label = "Change to"

    def draw(self, context):
        data = builder.data_of(tool.Ifc.get_entity(context.active_object))
        if data is None:
            return
        run = logic.KINDS[data["kind"]][0]
        for kind, (of_run, name, *_rest) in logic.KINDS.items():
            if of_run == run:
                self.layout.operator("bim.fork_cabinets_change", text=name).kind = kind


def choose() -> None:
    bpy.ops.wm.call_menu(name=CabinetMenu.bl_idname)


def is_in_a_row(_obj, element) -> bool | None:
    return row.is_in_a_row(element) or None


def edit_row() -> None:
    bpy.ops.bim.fork_cabinets_row("INVOKE_DEFAULT")


FIXED = (*fittings.KINDS, "WC", "BASIN", "BATH", "HOB")  # the card of a chair does not ask for a letter


def _letter(element) -> str | None:
    """None for what has no letter to change."""
    if data := builder.data_of(element):
        return logic.letter_of(data)
    data = furniture.data_of(element)
    if data is None:
        return None
    letter = pieces.letter_of(data)
    return letter if letter or data["kind"] in FIXED else None


def letter_of(_obj, element) -> str | None:
    letter = _letter(element)
    return None if letter is None else letter or "None"


def write_letter() -> None:
    bpy.ops.bim.fork_simple_letter("INVOKE_DEFAULT")


class Letter(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_letter"
    bl_label = "Letter on Plans"
    bl_description = "What plans write on the selected pieces. Empty: nothing"
    bl_options = {"REGISTER", "UNDO"}

    letter: bpy.props.StringProperty(name="Letter", description="Such as K, F, DM or TM. Empty: nothing", maxlen=12)

    @staticmethod
    def elements(context) -> list:
        found = (tool.Ifc.get_entity(obj) for obj in context.selected_objects)
        return [e for e in found if e is not None and not e.is_a("IfcTypeObject") and _letter(e) is not None]

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and bool(cls.elements(context))

    def invoke(self, context, event):
        self.letter = _letter(self.elements(context)[0])
        return context.window_manager.invoke_props_dialog(self, width=260, confirm_text="Write")

    def draw(self, context):
        line = self.layout.row()
        line.activate_init = True  # it can be typed at once
        line.prop(self, "letter", placeholder="No letter")

    def _execute(self, context):
        letter = self.letter.strip()
        for element in self.elements(context):
            (builder if builder.data_of(element) else furniture).set_letter(element, letter)
        from . import card

        card.forget()
        return {"FINISHED"}
