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

# This file was generated with the assistance of an AI coding tool.
"""Edit Title Block: fill in the stamp's fields in a form instead of raw property sets.

What is the same on every sheet (client, project, company) is stored in the project's pset "Stämpel", as
titleblock_data has always read it. What belongs to one sheet is one JSON text on the project, like the view
placements: a sheet (IfcDocumentInformation) can't have property sets of its own.
"""

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element

import bonsai.tool as tool

from . import display, own_fields, placement, session

PROPERTY = "Stampelfalt"

# (field in the title block file, label, suggestions). Labels are the stamp's own, so they can be found on the paper.
PROJECT = (
    ("Informationsklass", "Informationsklass", ("ÖPPEN", "INTERN", "KÄNSLIG", "MYCKET KÄNSLIG")),
    ("Bestallare", "Beställare", ()),
    ("Projektnamn", "Projektnamn", ()),
    ("Omrade", "Område", ()),
    ("Projektnummer", "Projektnummer", ()),
    ("Diarienummer", "Diarienummer", ()),
    ("Adress", "Adress", ()),
    ("Fastighet", "Fastighet", ()),
    ("Disciplin", "Disciplin", ("A", "A1", "K", "K1", "E", "V", "W", "L", "M")),
    ("Foretag", "Företag", ()),
    ("Uppdragsnummer", "Uppdragsnummer", ()),
    ("Telefon", "Telefon", ()),
    ("Kontaktperson", "Kontaktperson", ()),
)
SHEET = (
    (
        "Status",
        "Status",
        ("INFORMATION", "PRELIMINÄR", "GRANSKNING", "GODKÄND", "FÖRFRÅGNINGSUNDERLAG", "KONTRAKT"),
    ),
    (
        "Handling",
        "Handling",
        (
            "FÖRSTUDIEHANDLING",
            "PROGRAMHANDLING",
            "FÖRSLAGSHANDLING",
            "SYSTEMHANDLING",
            "BYGGLOVSHANDLING",
            "BYGGHANDLING",
            "RELATIONSHANDLING",
            "FÖRVALTNINGSHANDLING",
        ),
    ),
    ("Datum", "Datum", ()),
    ("GodkandAv", "Godkänd av", ()),
    ("AndringsPM", "Ändrings PM", ()),
    ("SkapadAv", "Skapad av", ()),
    ("Byggnadsverk", "Byggnadsverk", ()),
    ("Vaningsplan", "Våningsplan", ()),
    ("Vaningsdel", "Våningsdel", ()),
    ("Plushojd", "Plushöjd", ()),
    ("Delomrade", "Delområde", ()),
    ("System", "System", ()),
    ("Specifikation", "Specifikation", ()),
    (
        "Ritningskategori",
        "Ritningskategori",
        ("PLAN", "SEKTION", "FASAD", "DETALJ", "UPPSTÄLLNING", "FÖRTECKNING", "SITUATIONSPLAN"),
    ),
    ("Skala", "Skala", ()),
)


def sheet_values(sheet) -> dict[str, str]:
    """What was filled in for this sheet."""
    _key, record = placement._record(placement._all(sheet.file, PROPERTY), sheet)
    fields = (record or {}).get("fields")
    return {k: str(v) for k, v in fields.items()} if isinstance(fields, dict) else {}


def suggested(sheet) -> dict[str, str]:
    """For a sheet that has nothing filled in yet: what sheets share, from the one filled in last. Never who approved
    it, that has to be done for each sheet."""
    records = [v.get("fields") for v in placement._all(sheet.file, PROPERTY).values()]
    records = [f for f in reversed(records) if isinstance(f, dict) and f]
    last = next((f for f in records if f.get("Status") or f.get("Datum")), records[0] if records else {})
    return {k: str(last[k]) for k in ("Status", "Handling", "Datum", "SkapadAv") if last.get(k)}


def _project_values(ifc_file) -> dict[str, str]:
    from bonsai.bim.module.drawing import titleblock_data

    pset = ifcopenshell.util.element.get_pset(ifc_file.by_type("IfcProject")[0], titleblock_data.PSET) or {}
    return {k: str(v) for k, v in pset.items() if k != "id" and v is not None}


def store(sheet, project_values: dict[str, str], values: dict[str, str]) -> bool:
    """Write what changed. An emptied field goes back to the value the model gives, or to nothing."""
    from bonsai.bim.module.drawing import titleblock_data

    ifc_file = sheet.file
    changed = False
    before = _project_values(ifc_file)
    new = {k: v for k, v in project_values.items() if v != before.get(k, "")}
    if new:
        project = ifc_file.by_type("IfcProject")[0]
        pset = ifcopenshell.util.element.get_pset(project, titleblock_data.PSET)
        pset = (
            ifc_file.by_id(pset["id"])
            if pset
            else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=titleblock_data.PSET)
        )
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=new)
        changed = True
    values = {k: v for k, v in values.items() if v}
    if values != sheet_values(sheet):
        data = placement._all(ifc_file, PROPERTY)
        old_key, _old = placement._record(data, sheet)
        if old_key is not None:
            del data[old_key]
        data = placement.of_known_sheets(ifc_file, data)
        if values:
            placement.put(data, sheet, {"fields": values})
        placement.write(ifc_file, PROPERTY, data)
        changed = True
    return changed


def _pick(name: str, label: str, choices) -> bpy.props.EnumProperty:
    """A list beside the text field. Not the field's own search: that one keeps the Tab key to itself."""

    def update(self, context):
        value = getattr(self, f"pick_{name}")
        if value != "-":
            setattr(self, name, "" if value == "EMPTY" else value)
            setattr(self, f"pick_{name}", "-")

    items = [("-", label, ""), *((c, c, "") for c in choices), ("EMPTY", "(empty)", "")]
    return bpy.props.EnumProperty(name=label, items=items, update=update, options={"SKIP_SAVE"})


ALL = [(f"p_{key}", label, choices) for key, label, choices in PROJECT] + [
    (f"s_{key}", label, choices) for key, label, choices in SHEET
]


class TitleBlockOwnField(bpy.types.PropertyGroup):
    """A field that only this title block has."""

    name: bpy.props.StringProperty()
    value: bpy.props.StringProperty(name="Value")
    known: bpy.props.StringProperty()
    values: bpy.props.StringProperty()


class EditTitleBlock(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_title_block_edit"
    bl_label = "Edit Title Block"
    bl_description = "Fill in the title block of the open or selected sheet"
    bl_options = {"REGISTER", "UNDO"}

    __annotations__ = {
        **{name: bpy.props.StringProperty(name=label) for name, label, _choices in ALL},
        **{f"pick_{name}": _pick(name, label, choices) for name, label, choices in ALL if choices},
        "number": bpy.props.StringProperty(name="Dokumentnummer"),
        "own": bpy.props.CollectionProperty(type=TitleBlockOwnField, options={"HIDDEN", "SKIP_SAVE"}),
        "sheet_id": bpy.props.IntProperty(options={"HIDDEN"}),
    }

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            return False
        if _sheet() is None:
            cls.poll_message_set("Open a sheet, or select one in the list, first")
            return False
        return True

    def invoke(self, context, event):
        from bonsai.bim.module.drawing import titleblock_data

        sheet = _sheet()
        self.sheet_id = sheet.id()
        self.number = f"{tool.Drawing.get_sheet_identification(sheet) or ''}  {sheet.Name or ''}"
        project, own = _project_values(tool.Ifc.get()), sheet_values(sheet) or suggested(sheet)
        self.shown = titleblock_data.collect(sheet)  # what stands in the stamp now
        for key, _label, _choices in PROJECT:
            setattr(self, f"p_{key}", project.get(key, ""))
        for key, _label, _choices in SHEET:
            setattr(self, f"s_{key}", own.get(key, ""))
        self.own.clear()
        usual = {key for key, *_ in PROJECT + SHEET}
        for name, known, values in own_fields.of_sheet(sheet, usual, self.shown):
            field = self.own.add()
            field.name, field.value, field.known, field.values = name, own.get(name, ""), known, values
        return context.window_manager.invoke_props_dialog(self, width=760, confirm_text="Save")

    def draw(self, context):
        self.layout.label(text=self.number.strip(), icon="FILE")
        split = self.layout.split(factor=0.5)
        for title, prefix, fields in (("All Sheets", "p_", PROJECT), ("This Sheet", "s_", SHEET)):
            col = split.column()
            col.label(text=title)
            col.use_property_split = True
            col.use_property_decorate = False
            for key, _label, choices in fields:
                name = prefix + key
                known = getattr(self, "shown", {}).get(key)
                row = col.row(align=True)
                if known and not getattr(self, name):
                    # Known without being filled in: from the model, or from the drawing.
                    row.prop(self, name, placeholder=str(known))
                else:
                    row.prop(self, name)
                if choices:
                    row.prop(self, f"pick_{name}", text="", icon_only=True)
        if len(self.own):
            col.separator()
            col.label(text="Of This Title Block")
            for field in self.own:
                hint = field.known or (f"one or more of {field.values}" if field.values else "")
                if hint and not field.value:
                    col.prop(field, "value", text=field.name, placeholder=hint)
                else:
                    col.prop(field, "value", text=field.name)
        self.layout.label(text="Grey text comes from the model. Type over it to change it on the sheet", icon="INFO")

    def _execute(self, context):
        sheet = tool.Ifc.get().by_id(self.sheet_id)
        here = {key for key, *_ in SHEET}
        others = {
            key: value for key, value in sheet_values(sheet).items() if key not in here
        }  # of an earlier title block
        others.update({field.name: field.value.strip() for field in self.own})
        changed = store(
            sheet,
            {key: getattr(self, f"p_{key}").strip() for key, *_ in PROJECT},
            {**others, **{key: getattr(self, f"s_{key}").strip() for key in here}},
        )
        if changed and session.collection() is not None:
            display.load()
            display.redraw()
        return {"FINISHED"} if changed else {"CANCELLED"}


def _sheet():
    from . import _chosen_sheet

    return session.sheet() or _chosen_sheet()
