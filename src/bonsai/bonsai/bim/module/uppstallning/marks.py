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
"""Type marks for curtain walls and glazed partitions (fork, 2026-12-23).

They are objects without a type, so Type Mark for doors can't take them. One dialog lists every design that has no
mark, with a proposal in the office's way: BIP code, width in 100 mm, variant (YGPA54-1). Walls of the same design get
the same mark. A field left empty gives no mark."""

from __future__ import annotations

import re

import bpy
import ifcopenshell.util.element as ue

import bonsai.tool as tool
from bonsai.bim.module.health.littera_bip import check
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.uppstallning import partitions

METALS = (("alum", "A"), ("stål", "S"), ("steel", "S"), ("trä", "T"), ("wood", "T"), ("timber", "T"))


def designs(ifc_file) -> list:
    """The open file's designs without a type mark."""
    return [i for i in partitions.gather([("this file", ifc_file, False)])[0] if not i.littera]


def used(ifc_file) -> set[str]:
    elements = [*ifc_file.by_type("IfcTypeProduct"), *ifc_file.by_type("IfcCurtainWall")]
    return {mark for e in elements if (mark := littera_logic.littera_of(e))}


def code_of(item) -> str:
    kinds = {k for k in item.contents if k != "OPEN"}
    if kinds == {"GRATING"}:
        return "GF"
    outside = any(ue.get_pset(w, "Pset_CurtainWallCommon", "IsExternal") for w in item.walls)
    frame = item.frame.lower()
    return ("YGP" if outside else "GP") + next((letter for word, letter in METALS if word in frame), "")


def propose(items: list, taken: set[str]) -> list[str]:
    taken, out = set(taken), []
    for item in items:
        stem, n = f"{code_of(item)}{min(999, max(1, round(item.size[0] / 100)))}", 1
        while f"{stem}-{n}" in taken:
            n += 1
        out.append(f"{stem}-{n}")
        taken.add(out[-1])
    return out


def problems(marks: list[str], taken: set[str]) -> dict[int, str]:
    """{row: why its mark can't be used}"""
    out = {}
    for i, mark in enumerate(marks):
        if not mark:
            continue
        verdict = check(mark, "IfcCurtainWallType")
        if not verdict.ok:
            out[i] = verdict.reason
        elif not re.search(r"\d", mark):
            out[i] = "the number is missing."
        elif mark in taken:
            out[i] = f"{mark} is already used."
        elif mark in marks[:i]:
            out[i] = f"{mark} is on two rows; different designs need marks of their own."
    return out


class MarkRow(bpy.types.PropertyGroup):
    label: bpy.props.StringProperty()
    walls: bpy.props.StringProperty()  # GlobalIds
    mark: bpy.props.StringProperty(name="Type Mark", description="Empty: no mark")


class MarkCurtainWalls(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_curtain_wall_marks"
    bl_label = "Give Type Marks"
    bl_description = "Type marks for the curtain walls and glazed partitions that have none, all in one list"
    bl_options = {"REGISTER", "UNDO"}

    rows: bpy.props.CollectionProperty(type=MarkRow, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first")
            return False
        return True

    def fill(self) -> None:
        self.rows.clear()
        items = designs(tool.Ifc.get())
        for item, mark in zip(items, propose(items, used(tool.Ifc.get()))):
            row = self.rows.add()
            width, height = item.size
            row.label = f"{item.name}   {width:.0f} x {height:.0f}" + (f"   ({item.count})" if item.count > 1 else "")
            row.walls = " ".join(w.GlobalId for w in item.walls)
            row.mark = mark

    def invoke(self, context, event):
        self.fill()
        if not self.rows:
            self.report({"INFO"}, "Every curtain wall and glazed partition in this file has a type mark")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=520, confirm_text="Give Type Marks")

    def draw(self, context):
        wrong = problems([r.mark.strip() for r in self.rows], used(tool.Ifc.get()))
        col = self.layout.column(align=True)
        for i, row in enumerate(self.rows):
            split = col.split(factor=0.68, align=True)
            split.label(text=row.label)
            field = split.row(align=True)
            field.alert = i in wrong
            field.prop(row, "mark", text="")
            if i in wrong:
                col.label(text=wrong[i], icon="ERROR")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        if not self.rows:  # from a script or a search, without the dialog
            self.fill()
        marks = [r.mark.strip() for r in self.rows]
        # Blender closes the dialog whatever is in it: keep what is right, so only the wrong rows are left to do again
        wrong = problems(marks, used(ifc_file))
        marks = ["" if i in wrong else mark for i, mark in enumerate(marks)]
        done = 0
        for row, mark in zip(self.rows, marks):
            for guid in row.walls.split() if mark else ():
                wall = ifc_file.by_guid(guid)
                target = ue.get_type(wall) or wall  # another program's type carries the mark for all its walls
                if littera_logic.littera_of(target) != mark:
                    littera_logic.apply(ifc_file, target, mark, target.Name or "")
                    if obj := tool.Ifc.get_object(target):
                        tool.Root.set_object_name(obj, target)
            done += bool(mark)
        left = f"{len(wrong)} not given: {next(iter(wrong.values()))}" if wrong else ""
        if not done:
            self.report({"WARNING"}, left or "No type marks given")
            return {"CANCELLED"}
        from bonsai.bim.module.uppstallning import sheets

        still = designs(ifc_file)
        sheets.last_notes[:] = [n for n in sheets.last_notes if not n.startswith(partitions.NO_MARK)]
        if still:
            sheets.last_notes.append(partitions.unmarked_note(still))
        text = f"{done} type mark{'' if done == 1 else 's'} given. "
        self.report({"WARNING"} if wrong else {"INFO"}, text + (left or "Press Type Sheets to update the sheets"))
        return {"FINISHED"}
