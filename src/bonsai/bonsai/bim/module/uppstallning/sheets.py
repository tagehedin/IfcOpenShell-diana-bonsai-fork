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
"""Door and window sheets, made and kept up to date (fork, Martin 2026-12-23).

One press makes a sheet for every group of type marks (DT, YD, GP, windows ...). Pressing again redraws the same sheets
in place: a sheet is recognised by its drawing, so its number, name, title block, place and everything else on it
stay as the user left them. Doors and windows of linked models are included, and never changed.
"""

import mmap
import os
import re
from collections import Counter

import bpy
import ifcopenshell
import ifcopenshell.api.document
import ifcopenshell.util.element as ue
import numpy as np

import bonsai.core.drawing as core
import bonsai.tool as tool
from bonsai.bim.module.health.littera_bip import BIP_OPENING_CODES
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.type_legend.operator import _reference_document, refresh_sheet_sizes, write_svg
from bonsai.bim.module.uppstallning import drawing, figure, gather, layout

NAMES = {"DOORS": "dorrar", "WINDOWS": "fonster"}
TITLE_BLOCK = "BEAst A1"
# BIP 3.0, BSABe building part 41 and 42 for codes that do not start with Y
ROOF = {"TF", "LUR", "LURT", "LUT"}
OUTSIDE = {"F", "FD", "FF", "FL", "FO", "GF", "LU", layout.NO_LITTERA}
SVG = "{http://www.w3.org/2000/svg}"

_linked: dict[str, tuple] = {}  # path -> (stamp, file)
last_notes: list[str] = []
unmarked: list[int] = []  # types in the open file without a type mark


# ---------------------------------------------------------------- where the doors are


def links() -> list[tuple[str, str, bool]]:
    """[(name, path, mirrored)] of the linked models that are drawn, one for every time a model is placed."""
    out = []
    for link in tool.Project.get_project_props().links:
        path = str(tool.Project.get_link_ifc_path(link.filepath))
        if link.include_in_drawings:
            out.append((os.path.basename(path), path, _is_mirrored(link)))
    return out


def _is_mirrored(link) -> bool:
    reference = tool.Project.get_link_reference(link)
    numbers = (reference[1] if reference is not None else link.transformation) or ""
    try:
        matrix = np.array([float(n) for n in numbers.split(",")]).reshape(4, 4)
    except ValueError:  # not moved: no matrix, or the reference is only a number
        return False
    return bool(np.linalg.det(matrix[:3, :3]) < 0)


def _open_link(path: str):
    """The linked file, read once and again when it has changed. None when it has no door or window types."""
    stat = os.stat(path)
    stamp = stat.st_mtime_ns, stat.st_size
    if path not in _linked or _linked[path][0] != stamp:
        found = True
        if path.lower().endswith(".ifc") and stat.st_size:
            with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as text:
                found = re.search(rb"IFC(?:DOOR|WINDOW)(?:TYPE|STYLE)\s*\(", text) is not None
        _linked[path] = stamp, ifcopenshell.open(path) if found else None
    return _linked[path][1]


def sources(with_links: bool) -> tuple[list[tuple[str, object, bool]], list[str]]:
    """([(name, ifc file, mirrored)], what could not be read)"""
    files, problems = [("this file", tool.Ifc.get(), False)], []
    if with_links:
        for name, path, mirrored in links():
            try:
                file = _open_link(path)
            except (OSError, RuntimeError) as e:
                problems.append(f"{name} could not be read, its doors and windows are missing: {e}")
                continue
            if file is not None:
                files.append((name, file, mirrored))
    return files, problems


# ---------------------------------------------------------------- numbers and names


def _sheets() -> list:
    return [d for d in tool.Ifc.get().by_type("IfcDocumentInformation") if d.Scope == "SHEET"]


def sheet_with(uri: str):
    for sheet in _sheets():
        if any(r.Location == uri for r in tool.Drawing.get_document_references(sheet)):
            return sheet
    return None


def uri_of(kind: str, group: str, page: int) -> str:
    name = "utan_littera" if group == layout.NO_LITTERA else group
    return f"references/uppstallning_{NAMES[kind]}_{name}_{page}.svg"


def name_of(kind: str, group: str, page: int) -> str:
    if group == layout.NO_LITTERA:
        what = ("DÖRRAR" if kind == "DOORS" else "FÖNSTER") + " UTAN LITTERA"
    else:
        what = f"{group} {BIP_OPENING_CODES.get(group, '')}".strip().upper()
    return f"UPPSTÄLLNING {what}" + (f" ({page})" if page > 1 else "")


def number_of(kind: str, group: str, page: int) -> str:
    """A-<building part>-4-: 41 roof, 42 outer walls, 43 inside, as BIP places the code. Each code has its own
    hundreds: 101, 102 ... 201 ... The first page's number decides for the others."""
    used = {tool.Drawing.get_sheet_identification(s) or "" for s in _sheets()}
    first = sheet_with(uri_of(kind, group, 1)) if page > 1 else None
    number = re.fullmatch(r"(.*?)(\d+)", tool.Drawing.get_sheet_identification(first) or "") if first else None
    if number:
        base, digits = number.groups()
        n = int(digits) + page - 1
        while f"{base}{n:0{len(digits)}d}" in used:
            n += 1
        return f"{base}{n:0{len(digits)}d}"
    if group in ROOF:
        part = 41
    elif kind == "WINDOWS" or group.startswith("Y") or group in OUTSIDE:
        part = 42
    else:
        part = 43
    base = f"A-{part}-4-"
    hundred = 1
    while any(u.startswith(f"{base}{hundred}") and len(u) == len(base) + len(str(hundred)) + 2 for u in used):
        hundred += 1
    return f"{base}{hundred}01"


# ---------------------------------------------------------------- one sheet


def _new_sheet(number: str, name: str, paper: str):
    from bonsai.bim.module.sheet_view import title_block

    before = {s.id() for s in _sheets()}
    core.add_sheet(tool.Ifc, tool.Drawing, titleblock=paper)
    sheet = next(s for s in _sheets() if s.id() not in before)
    core.rename_sheet(tool.Ifc, tool.Drawing, sheet, number, name)
    fields = {**title_block.suggested(sheet), "Ritningskategori": "UPPSTÄLLNING", "Skala": f"1:{layout.SCALE:.0f}"}
    title_block.store(sheet, {}, fields)
    return sheet


def _put_on(sheet, info, uri: str) -> None:
    import xml.etree.ElementTree as ET

    from bonsai.bim.module.drawing import sheeter
    from bonsai.bim.module.sheet_view import placement

    ifc_file = tool.Ifc.get()
    kinds = ("DRAWING", "SCHEDULE", "REFERENCE")
    n = sum(tool.Drawing.get_reference_description(r) in kinds for r in tool.Drawing.get_document_references(sheet))
    reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
    attributes = tool.Drawing.generate_reference_attributes(
        reference, Identification=str(n + 1), Location=uri, Description="REFERENCE"
    )
    ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
    sheeter.SheetBuilder().add_document(reference, info, sheet)
    path = placement.layout_path(sheet)
    # the figures carry their own marks: no view title under them
    tree = ET.parse(path)
    for group in tree.getroot().findall(f"{SVG}g"):
        if group.get("data-id") == str(reference.id()):
            for title in group.findall(f'{SVG}image[@data-type="view-title"]'):
                group.remove(title)
    tree.write(path, encoding="utf-8", xml_declaration=True)
    middle = tuple(o + a / 2 for o, a in zip(layout.ORIGIN, layout.AREA))
    placement.move_in_layout(path, {reference.id(): middle})


def make(kinds: list[str], with_links: bool, title_block: str) -> tuple[int, int, list[str]]:
    """(new sheets, redrawn sheets, what the user should know)"""
    ifc_file = tool.Ifc.get()
    files, notes = sources(with_links)
    new = redrawn = 0
    unmarked.clear()
    for kind in kinds:
        items = gather.gather(files, kind)
        notes += [n for item in items for n in item.notes]
        unmarked.extend(item.unmarked for item in items if item.unmarked)
        notes += gather.left_out(files, kind)
        groups: dict[str, list] = {}
        for item in items:
            groups.setdefault(layout.group_of(item.littera), []).append(item)
        made = set()
        for group in sorted(groups, key=layout.group_key):
            if group != layout.NO_LITTERA and group not in BIP_OPENING_CODES:
                marks = ", ".join(item.littera for item in groups[group][:4])
                notes.append(f"{group} is not a BIP code: {marks}")
            figures = [figure.of(item, kind, turned=kind == "DOORS") for item in groups[group]]
            notes += [f"{f.item.littera or f.item.name}: no 3D shape to draw" for f in figures if not len(f.front)]
            for page, rows in enumerate(drawing.pages(kind, figures), 1):
                uri = uri_of(kind, group, page)
                made.add(uri)
                path = tool.Ifc.resolve_uri(uri)
                write_svg(path, drawing.sheet(kind, rows))
                name = name_of(kind, group, page)
                info = _reference_document(ifc_file, uri)
                if info is None:
                    core.add_document(tool.Ifc, tool.Drawing, "REFERENCE", uri=uri)
                    info = _reference_document(ifc_file, uri)
                    info.Name = name.capitalize()
                if sheet_with(uri) is None:
                    _put_on(_new_sheet(number_of(kind, group, page), name, title_block), info, uri)
                    new += 1
                else:
                    refresh_sheet_sizes(ifc_file, uri, path)
                    redrawn += 1
                if rows[-1].bottom > layout.AREA[1]:
                    notes.append(f"{name}: the table goes below the drawing area")
        for sheet in _sheets():
            for r in tool.Drawing.get_document_references(sheet):
                location = r.Location or ""
                if location.startswith(f"references/uppstallning_{NAMES[kind]}_") and location not in made:
                    number = tool.Drawing.get_sheet_identification(sheet)
                    notes.append(f"Sheet {number} {sheet.Name} is out of date: its types are gone or have moved")
    tool.Drawing.import_sheets()
    return new, redrawn, list(dict.fromkeys(notes))


class MakeTypeSheets(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_type_sheets"
    bl_label = "Door and Window Sheets"
    bl_description = (
        "One sheet for every group of type marks: each type from the front and in plan, with dimensions, and a table "
        "with counts. Press again to update the sheets; numbers, names and what you added stay"
    )
    bl_options = {"REGISTER", "UNDO"}

    kinds: bpy.props.EnumProperty(
        name="Types",
        items=[("DOORS", "Doors", "And hatches and glazed partitions with a door"), ("WINDOWS", "Windows", "")],
        options={"ENUM_FLAG"},
        default={"DOORS", "WINDOWS"},
    )
    with_links: bpy.props.BoolProperty(
        name="Linked Models",
        default=True,
        description="Include doors and windows of the linked models that are shown in drawings",
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (the sheets are stored next to it)")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        self.layout.row().prop(self, "kinds")
        self.layout.prop(self, "with_links")
        names = []
        for name, times in Counter(name for name, *_ in links()).items():
            names.append(name if times == 1 else f"{name}, placed {times} times")
        if self.with_links:
            col = self.layout.column(align=True)
            for name in names[:8]:
                col.label(text=name, icon="LINKED")
            if len(names) > 8:
                col.label(text=f"and {len(names) - 8} more")
            if not names:
                col.label(text="No linked models in this project", icon="INFO")

    def _execute(self, context):
        if not self.kinds:
            self.report({"ERROR"}, "Choose doors, windows or both")
            return {"CANCELLED"}
        kinds = [k for k in NAMES if k in self.kinds]
        try:
            new, redrawn, notes = make(kinds, self.with_links, TITLE_BLOCK)
        except PermissionError as e:
            self.report(
                {"ERROR"}, f"{os.path.basename(e.filename or '')} is open in another program. Close it and retry"
            )
            return {"CANCELLED"}
        last_notes[:] = notes
        if not new and not redrawn:
            self.report({"WARNING"}, "No door or window types are in use")
            return {"FINISHED"}
        todo = len(notes) + len(unmarked)
        text = f"{new} new and {redrawn} updated sheets"
        self.report({"WARNING"} if todo else {"INFO"}, text + (f", {todo} things to check" if todo else ""))
        return {"FINISHED"}


def _without_mark(type_id: int):
    """The type, while it still has no mark. The file may have changed since the sheets were made."""
    try:
        t = tool.Ifc.get().by_id(type_id)
    except RuntimeError:
        return None
    return t if t.is_a("IfcTypeProduct") and not littera_logic.littera_of(t) else None


class GiveTypeMark(bpy.types.Operator):
    bl_idname = "bim.fork_type_sheets_mark"
    bl_label = "Give Type Mark"
    bl_description = "Select one of these doors or windows and choose the type mark. Make the sheets again afterwards"
    bl_options = {"REGISTER"}

    type_id: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        element_type = _without_mark(self.type_id)
        objects = [tool.Ifc.get_object(e) for e in ue.get_types(element_type)] if element_type else []
        objects = [o for o in objects if o is not None and o.name in context.view_layer.objects]
        if not objects:
            self.report({"WARNING"}, "This type is gone, or none of its objects are in the view")
            return {"CANCELLED"}
        for o in context.selected_objects:
            o.select_set(False)
        obj = next((o for o in objects if o.visible_get()), objects[0])
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return bpy.ops.bim.littera_wizard("INVOKE_DEFAULT")


def draw_panel(layout_, context) -> None:
    col = layout_.column(align=True)
    col.operator("bim.fork_type_sheets", icon="MESH_GRID")
    missing = [t for t in map(_without_mark, unmarked) if t is not None]
    if last_notes or missing:
        box = layout_.box().column(align=True)
        box.label(text="To Check", icon="ERROR")
        for t in missing[:12]:
            row = box.row(align=True)
            row.label(text=t.Name or "Unnamed")
            row.operator("bim.fork_type_sheets_mark", text="Give Type Mark").type_id = t.id()
        if len(missing) > 12:
            box.label(text=f"and {len(missing) - 12} more without a type mark")
        for note in last_notes[:12]:
            box.label(text=note)
        if len(last_notes) > 12:
            box.label(text=f"and {len(last_notes) - 12} more")


@bpy.app.handlers.persistent
def forget(*_args) -> None:
    _linked.clear()
    last_notes.clear()
    unmarked.clear()
