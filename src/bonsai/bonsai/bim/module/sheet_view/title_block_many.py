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

"""Edit Ticked Sheets: one title block form for every sheet ticked in the list.

A field that differs between the sheets stands empty with "varies" in grey, and is left alone unless something is typed
in it. Its X empties it on all of them. The sheet number is not here: it has to be unique, so it is changed one by one.
"""

import bpy

import bonsai.tool as tool

from . import display, session
from .title_block import PROJECT, SHEET, _pick, _project_values, sheet_values, store

VARIES = "varies"
SHOWN = 8  # sheets named in the form before "and n more"


def ticked() -> list:
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        return []
    known = {s.id(): s for s in ifc_file.by_type("IfcDocumentInformation") if s.Scope == "SHEET"}
    items = tool.Drawing.get_document_props().sheets
    return [known[i.ifc_definition_id] for i in items if i.is_sheet and i.is_selected and i.ifc_definition_id in known]


def common(records: list[dict]) -> dict:
    """Per field: the value every sheet has ("" when none has any), or None where they differ."""
    out = {}
    for key, *_ in SHEET:
        values = {str(r.get(key) or "") for r in records}
        out[key] = values.pop() if len(values) == 1 else None
    return out


def changes(shared: dict, typed: dict[str, str], emptied: set[str]) -> dict[str, str]:
    """What the form changes on every sheet. An empty field that varies is not a change."""
    out = {}
    for key, value in typed.items():
        if key in emptied:
            out[key] = ""
        elif shared[key] is None:
            if value:
                out[key] = value
        elif value != shared[key]:
            out[key] = value
    return out


def store_many(sheets: list, project_values: dict[str, str], new: dict[str, str]) -> int:
    """Returns how many sheets got other values of their own."""
    n = 0
    for sheet in sheets:
        own = sheet_values(sheet)
        n += bool(new) and store(sheet, {}, {**own, **new})
    if sheets:
        store(sheets[0], project_values, sheet_values(sheets[0]))
    return n


FIELDS = [(f"p_{key}", label, choices) for key, label, choices in PROJECT] + [
    (f"s_{key}", label, choices) for key, label, choices in SHEET
]


class EditTickedSheets(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_title_block_edit_many"
    bl_label = "Edit Ticked Sheets"
    bl_description = "Fill in the title block of all sheets ticked in the list at once"
    bl_options = {"REGISTER", "UNDO"}

    __annotations__ = {
        **{name: bpy.props.StringProperty(name=label) for name, label, _choices in FIELDS},
        **{f"pick_{name}": _pick(name, label, choices) for name, label, choices in FIELDS if choices},
        **{
            f"empty_{key}": bpy.props.BoolProperty(name=f"Empty {label}", description="Empty this field on all of them")
            for key, label, _choices in SHEET
        },
        "sheet_ids": bpy.props.StringProperty(options={"HIDDEN"}),
    }

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            return False
        if not any(i.is_sheet and i.is_selected for i in tool.Drawing.get_document_props().sheets):
            cls.poll_message_set("Tick one or more sheets in the list first")
            return False
        return True

    def invoke(self, context, event):
        from bonsai.bim.module.drawing import titleblock_data

        sheets = ticked()
        if not sheets:
            self.report({"ERROR"}, "The ticked sheets are no longer in the project. Load the sheets again")
            return {"CANCELLED"}
        self.sheet_ids = ",".join(str(s.id()) for s in sheets)
        self.names = [f"{tool.Drawing.get_sheet_identification(s) or ''}  {s.Name or ''}".strip() for s in sheets]
        project = _project_values(tool.Ifc.get())
        self.shared = common([sheet_values(s) for s in sheets])
        self.known = common([titleblock_data.collect(s) for s in sheets])  # what stands in the stamps now
        for key, *_ in PROJECT:
            setattr(self, f"p_{key}", project.get(key, ""))
        for key, *_ in SHEET:
            setattr(self, f"s_{key}", self.shared[key] or "")
            setattr(self, f"empty_{key}", False)
        return context.window_manager.invoke_props_dialog(self, width=760, confirm_text="Save")

    def draw(self, context):
        layout = self.layout
        names = getattr(self, "names", [])
        layout.label(text=f"{len(names)} sheet{'' if len(names) == 1 else 's'} will change:", icon="FILE")
        col = layout.column(align=True)
        for i in range(0, min(len(names), SHOWN), 2):
            row = col.row()
            for name in names[i : min(i + 2, SHOWN)]:
                row.label(text=name)
        if len(names) > SHOWN:
            col.label(text=f"and {len(names) - SHOWN} more")
        split = layout.split(factor=0.5)
        col = self._column(split, "All Sheets in the Project")
        for key, _label, choices in PROJECT:
            row = col.row(align=True)
            row.prop(self, f"p_{key}")
            if choices:
                row.prop(self, f"pick_p_{key}", text="", icon_only=True)
        col = self._column(split, "Ticked Sheets")
        shared, known = getattr(self, "shared", {}), getattr(self, "known", {})
        for key, _label, choices in SHEET:
            row = col.row(align=True)
            emptied = getattr(self, f"empty_{key}")
            field = row.row(align=True)
            field.enabled = not emptied
            hint = "will be emptied" if emptied else VARIES if known.get(key, "") is None else known.get(key, "")
            if hint and (emptied or not getattr(self, f"s_{key}")):
                field.prop(self, f"s_{key}", placeholder=hint)
            else:
                field.prop(self, f"s_{key}")
            if choices:
                field.prop(self, f"pick_s_{key}", text="", icon_only=True)
            if shared.get(key, "") is None:
                row.prop(self, f"empty_{key}", text="", icon="X")
        layout.label(text='"varies" is left as it is on each sheet. Type over it to give all the same', icon="INFO")

    @staticmethod
    def _column(split, title):
        col = split.column()
        col.label(text=title)
        col.use_property_split = True
        col.use_property_decorate = False
        return col

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        if self.sheet_ids:
            sheets = [ifc_file.by_id(int(i)) for i in self.sheet_ids.split(",")]
        else:
            sheets = ticked()
        given = self.properties.is_property_set  # a script gives only the fields it means to change
        typed = {key: getattr(self, f"s_{key}").strip() for key, *_ in SHEET if given(f"s_{key}")}
        emptied = {key for key, *_ in SHEET if getattr(self, f"empty_{key}")}
        typed.update(dict.fromkeys(emptied, ""))
        project = {key: getattr(self, f"p_{key}").strip() for key, *_ in PROJECT if given(f"p_{key}")}
        before = _project_values(ifc_file)
        project_changed = any(value != before.get(key, "") for key, value in project.items())
        n = store_many(sheets, project, changes(common([sheet_values(s) for s in sheets]), typed, emptied))
        if not n and not project_changed:
            self.report({"INFO"}, "Nothing was changed")
            return {"CANCELLED"}
        if session.collection() is not None:
            display.load()
            display.redraw()
        text = f"{n} sheet{'' if n == 1 else 's'} changed"
        self.report({"INFO"}, text + (", and the fields all sheets share" if project_changed else ""))
        return {"FINISHED"}
