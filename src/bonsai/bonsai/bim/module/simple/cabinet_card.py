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
and on other pieces of furniture, on its card (fork)."""

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder, logic, row
from bonsai.bim.module.furniture import builder as furniture
from bonsai.bim.module.furniture import foliage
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


def _maker(element):
    return builder if builder.data_of(element) else furniture


def _letter(element) -> str | None:
    """None for what has no letter to change."""
    if data := builder.data_of(element):
        return logic.letter_of(data)
    data = furniture.data_of(element)
    if data is None or data["kind"] in foliage.KINDS:  # trees and people are no furniture
        return None
    return pieces.letter_of(data)


def letter_of(_obj, element) -> str | None:
    letter = _letter(element)
    return None if letter is None else letter or "None"


def write_letter() -> None:
    bpy.ops.bim.fork_simple_letter("INVOKE_DEFAULT")


class Letter(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_letter"
    bl_label = "Letter on Plans"
    bl_description = (
        "What plans write on a piece: a letter or two, or words, which follow its long side. Empty: nothing"
    )
    bl_options = {"REGISTER", "UNDO"}

    letter: bpy.props.StringProperty(
        name="Letter", description='Such as K, F, DM or TM, or words as "TV 1200 mm". Empty: nothing', maxlen=60
    )
    every: bpy.props.BoolProperty(
        name="All of This Type", description="Also those on other storeys and in blocks. Off: only the selected ones"
    )
    others = count = 0  # pieces made as the selected ones: besides them, and in all

    @staticmethod
    def elements(context) -> list:
        found = (tool.Ifc.get_entity(obj) for obj in context.selected_objects)
        return [e for e in found if e is not None and not e.is_a("IfcTypeObject") and _letter(e) is not None]

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and bool(cls.elements(context))

    def invoke(self, context, event):
        chosen = self.elements(context)
        self.letter, self.every = _letter(chosen[0]), True
        alike = set()
        for element in chosen:
            for element_type in builder.same_types(element, _maker(element).data_of):
                alike.update(e.id() for e in ifcopenshell.util.element.get_types(element_type))
        self.others = len(alike - {e.id() for e in chosen})
        self.count = len(alike)
        return context.window_manager.invoke_props_dialog(self, width=260, confirm_text="Write")

    def draw(self, context):
        line = self.layout.row()
        line.activate_init = True  # it can be typed at once
        line.prop(self, "letter", placeholder="No letter")
        if self.others:
            self.layout.prop(self, "every", text=f"All {self.count} of This Type")

    def _execute(self, context):
        letter = self.letter.strip()
        for element in self.elements(context):
            if not self.every:
                _maker(element).set_letter(element, letter)
            elif _letter(element) != letter:  # not written already, with another that is made alike
                _maker(element).set_type_letter(element, letter)
        from . import card

        card.forget()
        return {"FINISHED"}
