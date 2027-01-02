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

import os
import re
import xml.etree.ElementTree as ET
from collections import Counter

import bpy
import ifcopenshell.api.document
import ifcopenshell.util.element as ue

import bonsai.core.drawing as core
import bonsai.tool as tool
from bonsai.bim.module.health.littera_bip import BIP_OPENING_CODES
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.type_legend.operator import _reference_document, refresh_sheet_sizes, write_svg
from bonsai.bim.module.uppstallning import choices, drawing, figure, gather, layered, layout, linked, looks, partitions

NAMES = {
    "DOORS": "dorrar",
    "WINDOWS": "fonster",
    "WALLS": "vaggar",
    "FLOORS": "golv",
    "CEILINGS": "undertak",
    "PARTITIONS": "glaspartier",
}
TITLE_BLOCK = "BEAst A1"
# In the office's title blocks for one kind of sheet, as the name of its file ends. The first that the project has
TITLE_BLOCKS = {
    "DOORS": ("Dörrar",),
    "WINDOWS": ("Fönster",),
    "ROOF_WINDOWS": ("Takfönster", "Fönster"),
    "HATCHES": ("Luckor", "Dörrar"),
    "GATES": ("Portar", "Dörrar"),
    "GRILLES": ("Ventilationsgaller", "Fönster"),
    "PARTITIONS": ("Glaspartier", "Entréparti"),
    "WALLS": ("Väggar",),
    "FLOORS": ("Golv", "Bjälklag"),
    "CEILINGS": ("Undertak",),
    "VÅTRUM": ("Våtrum", "Badrum"),
    "KÖK/PENTRY": ("Kök",),
    "TVÄTTSTUGOR": ("Tvättstugor", "Tvättstuga"),
    "RUM": ("Rum", "Rumsuppställningar", "Fast inredning"),
    "STAIRS": ("Trappor", "Trappa"),
    "BALCONIES": ("Balkonger", "Balkong"),
}
# Before those: a title block for one code, as inner wooden doors with their list of sheets somewhere else
TITLE_BLOCKS_OF_CODE = {"D": ("Innerdörrar trä", "Innerdörrar"), "DT": ("Innerdörrar trä", "Innerdörrar"), "TL": ("Takluckor",)}  # fmt: skip
# BIP 3.0, BSABe building part 41 and 42 for codes that do not start with Y
ROOF = looks.ROOF
OUTSIDE = {"F", "FD", "FF", "FL", "FO", "GF", "VG", "LU", layout.NO_LITTERA}
# The office's own order within a building part: A-42-4-101 steel doors, 201 wooden, 301 gates, 401 windows ...
HUNDREDS = {
    1: {"D", "DT", "YD", "YDS"},
    2: {"DS", "YDT"},
    3: {"DA", "YDA", "PO", "POM", "YPO", "YPOM", "YP"},
    4: {"F", "FF", "FO", "FL", "FD"},
    5: {"TF", "TL", "LUR", "LURT", "LUT"},
    6: {"GP", "GPA", "GPS", "GPT", "YGP", "YGPA", "YGPS", "YGPT"},
    7: {"LU", "LUI", "LUB", "YLU", "YLUI", "IL"},
    8: {"GF", "VG", "J", "YJ", "JR", "YJR"},
}
SHEET_NAMES = {
    "D": "INV DÖRRAR",
    "DT": "INV TRÄDÖRRAR",
    "DS": "INV STÅLDÖRRAR",
    "DA": "INV ALUMINIUMDÖRRAR",
    "YD": "UTV DÖRRAR",
    "YDT": "UTV TRÄDÖRRAR",
    "YDS": "UTV STÅLDÖRRAR",
    "YDA": "UTV ALUMINIUMDÖRRAR",
    "PO": "INV PORTAR",
    "POM": "INV PORTAR",
    "YPO": "UTV PORTAR",
    "YPOM": "UTV PORTAR",
    "F": "FÖNSTER",
    "FD": "FÖNSTERDÖRRAR",
    "TF": "TAKFÖNSTER",
    "LU": "LUCKOR",
    "LUI": "INSPEKTIONSLUCKOR",
    "YLU": "UTV LUCKOR",
    "GF": "VENTILATIONSGALLER",
    "VG": "VENTILATIONSGALLER",
    "YP": "UTV PORTAR",
    "IL": "INV LUCKOR",
    "TL": "TAKLUCKOR",
}
SVG = "{http://www.w3.org/2000/svg}"

OPENINGS = "IFCDOORTYPE|IFCWINDOWTYPE|IFCDOORSTYLE|IFCWINDOWSTYLE"
LAYERED = "IFCWALLTYPE|IFCSLABTYPE|IFCCOVERINGTYPE"
CURTAIN = "IFCCURTAINWALL"

OUT_OF_DATE = " is out of date: its types are gone or have moved"

last_notes: list[str] = []
unmarked: list[int] = []  # types in the open file without a type mark
lists: dict[str, tuple] = {}  # {group of layered types: (picture of how much there is of each, its place)}


# ---------------------------------------------------------------- where the doors are


def links() -> list[tuple[str, str, bool]]:
    """[(name, path, mirrored)] of the linked models that are drawn, one for every time a model is placed."""
    return [(p.name, p.path, p.mirrored) for p in linked.placements()]


def sources(with_links: bool, classes: str = OPENINGS) -> tuple[list[tuple[str, object, bool]], list[str]]:
    """([(name, ifc file, mirrored)], what could not be read)"""
    files, problems = [("this file", tool.Ifc.get(), False)], []
    if with_links:
        for name, path, mirrored in links():
            try:
                file = linked.open_file(path, classes)
            except (OSError, RuntimeError) as e:
                problems.append(f"{name} could not be read, its types are missing: {e}")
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
    if kind in layered.KINDS:
        return layered.GROUPS[group] + (f" ({page})" if page > 1 else "")
    if group == layout.NO_LITTERA:
        what = {"DOORS": "DÖRRAR", "WINDOWS": "FÖNSTER"}.get(kind, "GLASPARTIER") + " UTAN LITTERA"
    elif group in SHEET_NAMES and kind in ("DOORS", "WINDOWS"):
        return f"{SHEET_NAMES[group]} - UPPSTÄLLNING" + (f" ({page})" if page > 1 else "")
    else:
        what = f"{group} {BIP_OPENING_CODES.get(group, '')}".strip().upper()
    return f"UPPSTÄLLNING {what}" + (f" ({page})" if page > 1 else "")


def number_of(kind: str, group: str, page: int) -> str:
    """A-<building part>-4-: 41 roof, 42 outer walls, 43 inside, as BIP places the code. Each code has its own
    hundreds: 101, 102 ... 201 ..., windows and balcony doors the same; what is built up of layers has 001, 002 ... The
    first page's number decides for the others."""
    used = {tool.Drawing.get_sheet_identification(s) or "" for s in _sheets()}
    first = sheet_with(uri_of(kind, group, 1)) if page > 1 else None
    number = re.fullmatch(r"(.*?)(\d+)", tool.Drawing.get_sheet_identification(first) or "") if first else None
    if number:
        base, digits = number.groups()
        n = int(digits) + page - 1
        while f"{base}{n:0{len(digits)}d}" in used:
            n += 1
        return f"{base}{n:0{len(digits)}d}"
    if kind in layered.KINDS:
        part, first = layered.PART.get(group, 43), layered.FIRST_NUMBER.get(group, 1)
    elif group in ROOF:
        part = 41
    elif kind == "WINDOWS" or group.startswith("Y") or group in OUTSIDE:
        part = 42
    else:
        part = 43
    base = f"A-{part}-4-"
    if kind in layered.KINDS:
        return next(n for i in range(first, 1000) if (n := f"{base}{i:03d}") not in used)

    def taken(hundred: int) -> list[str]:
        return [u for u in used if u.startswith(f"{base}{hundred}") and len(u) == len(base) + len(str(hundred)) + 2]

    own = next((h for h, codes in HUNDREDS.items() if group in codes), 0)
    if own == 4 or (group == layout.NO_LITTERA and kind == "WINDOWS"):
        return next(n for i in range(1, 100) if (n := f"{base}4{i:02d}") not in used)
    if own and not taken(own):
        return f"{base}{own}01"
    hundred = 9 if own else 1  # past the ones that other codes have their place in
    while taken(hundred):
        hundred += 1
    return f"{base}{hundred}01"


# ---------------------------------------------------------------- one sheet


def title_blocks() -> list[str]:
    """The names of the project's own."""
    path = tool.Drawing.get_default_titleblock_path("x")
    folder = os.path.dirname(tool.Ifc.resolve_uri(path))
    return sorted(f[:-4] for f in os.listdir(folder) if f.lower().endswith(".svg")) if os.path.isdir(folder) else []


def title_block_for(kind: str, group: str) -> str:
    """The project's own title block for this kind of sheet if it has one, else the one its last type sheet got."""
    there = title_blocks()
    table = looks.table_of(kind, group) if kind in ("DOORS", "WINDOWS") else kind
    for word in (*TITLE_BLOCKS_OF_CODE.get(group, ()), *TITLE_BLOCKS.get(table.replace("OUTER_", ""), ())):
        for name in there:
            if re.search(rf"\bA1 {word}$", name):
                return name
    return TITLE_BLOCK


def new_sheet(number: str, name: str, paper: str, scale: float = layout.SCALE):
    from bonsai.bim.module.sheet_view import title_block

    before = {s.id() for s in _sheets()}
    core.add_sheet(tool.Ifc, tool.Drawing, titleblock=paper)
    sheet = next(s for s in _sheets() if s.id() not in before)
    core.rename_sheet(tool.Ifc, tool.Drawing, sheet, number, name)
    fields = {
        **title_block.suggested(sheet),
        "Specifikation": name.upper(),
        "Ritningskategori": "UPPSTÄLLNING",
        "Skala": f"1:{scale:g}",
    }
    title_block.store(sheet, {}, fields)
    return sheet


def put_on(sheet, info, uri: str, middle: tuple[float, float] | None = None):
    """Middle: on the paper, else that of the drawing area. Returns the sheet's reference."""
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
    middle = middle or tuple(o + a / 2 for o, a in zip(layout.ORIGIN, layout.AREA))
    placement.move_in_layout(path, {reference.id(): middle})
    return reference


def grouped(kind: str, items: list) -> dict[str, list]:
    """{BIP code: its types}. Inner doors without a word for what they are made of stand with the wooden ones, unless
    they already have a sheet of their own."""
    groups = choices.regrouped(kind, items, lambda item: layout.group_of(item.littera))
    if kind == "DOORS" and "D" in groups and "DT" in groups and sheet_with(uri_of(kind, "D", 1)) is None:
        groups["DT"] = [*groups.pop("D"), *groups["DT"]]
    return groups


def figures_of(kind: str, items: list) -> list:
    """The figures for the types of one group, in order: variants that look the same share one."""
    to = choices.moved(kind)
    return figure.together([figure.of(i, kind) for i in items], lambda item: to.get(choices.key_of(item)))


def _openings(files, kind: str) -> tuple[list[tuple[str, list[tuple[int, str]]]], list[str]]:
    """([(group, [(page, its picture)])], what the user should know)"""
    items = gather.gather(files, kind)
    notes = [n for item in items for n in item.notes]
    unmarked.extend(item.unmarked for item in items if item.unmarked)
    notes += gather.left_out(files, kind)
    groups = grouped(kind, items)
    out = []
    for group in sorted(groups, key=layout.group_key):
        if group != layout.NO_LITTERA and group not in BIP_OPENING_CODES:
            marks = ", ".join(item.littera for item in groups[group][:4])
            notes.append(f"{group} is not a BIP code: {marks}")
        figures = figures_of(kind, groups[group])
        notes += [f"{f.item.littera or f.item.name}: no 3D shape to draw" for f in figures if not len(f.front)]
        glazed = [f for f in figures if f.panes and not f.mark]
        notes += [
            f"{f.item.littera or f.item.name}: {f.mark} but no glass found" for f in figures if f.mark and not f.panes
        ]
        if kind == "DOORS" and glazed:
            names = ", ".join(f.item.littera or f.item.name for f in glazed)
            notes.append(f"Doors with glass but no SG or HG (write it in the type's Övrigt): {names}")
        pages, full = choices.spread(kind, figures, drawing.pages, lambda f: f.item)
        notes += full
        for page, rows in pages:
            if rows[-1].bottom > layout.AREA[1]:
                notes.append(f"{name_of(kind, group, page)}: the table goes below the drawing area")
        out.append((group, [(page, drawing.sheet(rows)) for page, rows in pages]))
    return out, notes


def list_uri(kind: str, group: str) -> str:
    """The list of how much there is of each type, which stands on every sheet of its group."""
    return f"references/uppstallning_{NAMES[kind]}_{group}_lista.svg"


def _layered(files, kind: str, scale: float) -> tuple[list[tuple[str, list[tuple[int, str]]]], list[str]]:
    items, notes = layered.gather(files, kind, measure=True)
    groups = choices.regrouped(kind, items, lambda item: item.group)
    out = []
    lists.clear()
    for group in layered.GROUPS:
        if mine := groups.get(group):
            pages, full = choices.spread(kind, mine, lambda some: layered.pages(some, scale))
            notes += full
            out.append((group, [(page, layered.sheet(content, scale)) for page, content in pages]))
            picture, high = layered.quantities(mine, group)
            lists[group] = picture, layered.list_middle(high)
    return out, notes


def _partitions(files) -> tuple[list[tuple[str, list[tuple[int, str]]]], list[str]]:
    items, notes = partitions.gather(files)
    by_mark = choices.regrouped("PARTITIONS", items, lambda item: layout.group_of(item.littera))
    groups = {group: [partitions.figure_of(item) for item in mine] for group, mine in by_mark.items()}
    out = []
    for group in sorted(groups, key=layout.group_key):
        for f in groups[group]:
            if f.width > layout.GRID_WIDTH:
                notes.append(f"{f.item.littera or f.item.name}: too long for the sheet in 1:{layout.SCALE:g}")
        pages, full = choices.spread("PARTITIONS", groups[group], partitions.pages, lambda f: f.item)
        notes += full
        out.append((group, [(page, partitions.sheet(rows)) for page, rows in pages]))
    return out, notes


def _show_scale(sheet, scale: float) -> None:
    """Skala in the title block follows, unless the user has written something else there."""
    from bonsai.bim.module.sheet_view import title_block

    values = title_block.sheet_values(sheet)
    if re.fullmatch(r"1:\d+", values.get("Skala") or "") and values["Skala"] != f"1:{scale:g}":
        title_block.store(sheet, {}, {**values, "Skala": f"1:{scale:g}"})


def _document(ifc_file, uri: str, name: str):
    info = _reference_document(ifc_file, uri)
    if info is None:
        core.add_document(tool.Ifc, tool.Drawing, "REFERENCE", uri=uri)
        info = _reference_document(ifc_file, uri)
        info.Name = name
    return info


def make(
    kinds: list[str], with_links: bool, title_block: str | None = None, layer_scale: float = 10.0
) -> tuple[int, int, list[str]]:
    """(new sheets, redrawn sheets, what the user should know). title_block None: the project's own for each kind."""
    ifc_file = tool.Ifc.get()
    new = redrawn = 0
    fresh, seen = [], []
    notes: list[str] = []
    unmarked.clear()
    for kind in kinds:
        is_layered = kind in layered.KINDS
        scale = layer_scale if is_layered else layout.SCALE
        classes = CURTAIN if kind in partitions.KINDS else LAYERED if is_layered else OPENINGS
        files, problems = sources(with_links, classes)
        if kind in partitions.KINDS:
            groups, more = _partitions(files)
        else:
            groups, more = _layered(files, kind, scale) if is_layered else _openings(files, kind)
        notes += problems + more
        if groups:
            choices.remember_how(kind, with_links, scale)
        made = set()
        for group, pictures in groups:
            for page, picture in pictures:
                uri = uri_of(kind, group, page)
                made.add(uri)
                path = tool.Ifc.resolve_uri(uri)
                write_svg(path, picture)
                name = name_of(kind, group, page)
                info = _document(ifc_file, uri, name.capitalize())
                if (sheet := sheet_with(uri)) is None:
                    paper = title_block or title_block_for(kind, group)
                    fresh.append(sheet := new_sheet(number_of(kind, group, page), name, paper, scale))
                    put_on(sheet, info, uri)
                    if is_layered:  # a sheet that lost its list keeps it lost: somebody took it away
                        its_list = list_uri(kind, group)
                        made.add(its_list)
                        write_svg(tool.Ifc.resolve_uri(its_list), lists[group][0])
                        title = f"{layered.LISTS[group].capitalize()}, förteckning"
                        put_on(sheet, _document(ifc_file, its_list, title), its_list, lists[group][1])
                    new += 1
                else:
                    refresh_sheet_sizes(ifc_file, uri, path)
                    if is_layered:
                        _show_scale(sheet, scale)
                        its_list = list_uri(kind, group)
                        made.add(its_list)
                        if os.path.exists(there := tool.Ifc.resolve_uri(its_list)):
                            write_svg(there, lists[group][0])
                            refresh_sheet_sizes(ifc_file, its_list, there)
                    seen.append(sheet)
                    redrawn += 1
        for sheet in _sheets():
            for r in tool.Drawing.get_document_references(sheet):
                location = r.Location or ""
                if location.startswith(f"references/uppstallning_{NAMES[kind]}_") and location not in made:
                    number = tool.Drawing.get_sheet_identification(sheet)
                    notes.append(f"Sheet {number} {sheet.Name}{OUT_OF_DATE}")
    list_and_choose(fresh or seen)
    return new, redrawn, list(dict.fromkeys(notes))


def kinds_made() -> list[str]:
    """The kinds there are type sheets of in this project."""
    places = [r.Location or "" for s in _sheets() for r in tool.Drawing.get_document_references(s)]
    return [k for k, name in NAMES.items() if any(p.startswith(f"references/uppstallning_{name}_") for p in places)]


def laid_out(kind: str) -> dict[tuple[str, int], list[str]]:
    """{(group, page): its types} as the sheets are made from the model now."""
    made = choices.stored().get("made") or {}
    with_links = bool((made.get("links") or {}).get(kind, True))
    scale = float((made.get("scale") or {}).get(kind) or 20.0)
    is_layered = kind in layered.KINDS
    classes = CURTAIN if kind in partitions.KINDS else LAYERED if is_layered else OPENINGS
    files, _problems = sources(with_links, classes)
    if is_layered:
        things, _notes = layered.gather(files, kind)
        groups = choices.regrouped(kind, things, lambda item: item.group)
        order = [g for g in layered.GROUPS if g in groups]
    else:
        if kind in partitions.KINDS:
            items = partitions.gather(files)[0]
            groups = choices.regrouped(kind, items, lambda item: layout.group_of(item.littera))
        else:
            groups = grouped(kind, gather.gather(files, kind))
        order = sorted(groups, key=layout.group_key)
    out = {}
    for group in order:
        mine = groups[group]
        if is_layered:
            pages, _full = choices.spread(kind, mine, lambda some: layered.pages(some, scale))
            found = [(page, [item for item, _x, _y in content]) for page, content in pages]
        else:
            if kind in partitions.KINDS:
                figures, pages_of = [partitions.figure_of(i) for i in mine], partitions.pages
            else:
                figures, pages_of = figures_of(kind, mine), drawing.pages
            pages, _full = choices.spread(kind, figures, pages_of, lambda f: f.item)
            found = [
                (page, [i for row in rows for f in row.figures for i in getattr(f, "items", [f.item])])
                for page, rows in pages
            ]
        for page, there in found:
            out[group, page] = [choices.key_of(item) for item in there]
    return out


def list_and_choose(sheets: list) -> None:
    """Read the sheet list again with the first of these sheets selected, ready for Open Sheet View."""
    tool.Drawing.import_sheets()
    props = tool.Drawing.get_document_props()
    ids = {s.id() for s in sheets}
    for i, row in enumerate(props.sheets):
        if row.is_sheet and row.ifc_definition_id in ids:
            props.active_sheet_index = i
            break


def count(n: int, thing: str) -> str:
    return f"{n} {thing}" + ("" if n == 1 else "s")


class MakeTypeSheets(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_type_sheets"
    bl_label = "Type Sheets"
    bl_description = (
        "Doors and windows: a sheet for every group of type marks, each type from the front and in plan, with a table. Glazed partitions the same way. "
        "Walls, floors, roofs and ceilings: a piece of each type with its layers. Press again to update the sheets; numbers, names and what you added stay"
    )
    bl_options = {"REGISTER", "UNDO"}

    kinds: bpy.props.EnumProperty(
        name="Types",
        items=[
            ("DOORS", "Doors", "And hatches and glazed partitions with a door"),
            ("WINDOWS", "Windows", ""),
            ("PARTITIONS", "Glazed Partitions", "Curtain walls and glazed partitions, each design with its sides"),
            ("WALLS", "Walls", ""),
            ("FLOORS", "Floors", "Floors, slabs and roofs"),
            ("CEILINGS", "Ceilings", ""),
        ],
        options={"ENUM_FLAG"},
        default={"DOORS", "WINDOWS"},
    )
    layer_scale: bpy.props.EnumProperty(
        name="Scale",
        items=[("10", "1:10", ""), ("20", "1:20", "")],
        default="10",
        description="For walls, floors and ceilings. Doors, windows and glazed partitions are drawn at 1:50",
    )
    with_links: bpy.props.BoolProperty(
        name="Linked Models",
        default=True,
        description="Include the types of the linked models that are shown in drawings",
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
        self.layout.column(align=True).prop(self, "kinds")
        self.layout.label(text="Shift-click to choose several", icon="INFO")
        row = self.layout.row()
        row.active = bool(self.kinds & set(layered.KINDS))
        row.prop(self, "layer_scale", expand=True)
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
            self.report({"ERROR"}, "Choose what to make sheets for")
            return {"CANCELLED"}
        kinds = [k for k in NAMES if k in self.kinds]
        try:
            new, redrawn, notes = make(kinds, self.with_links, None, float(self.layer_scale))
        except PermissionError as e:
            self.report(
                {"ERROR"}, f"{os.path.basename(e.filename or '')} is open in another program. Close it and retry"
            )
            return {"CANCELLED"}
        last_notes[:] = notes
        if not new and not redrawn:
            self.report({"WARNING"}, "No types of this kind are in use" + (f": {notes[0]}" if notes else ""))
            return {"FINISHED"}
        todo = len(notes) + len(unmarked)
        from bonsai.bim.module.simple import sheet_menu

        sheet_menu.show_chosen(context)
        parts = [count(n, f"{word} sheet") for n, word in ((new, "new"), (redrawn, "updated")) if n]
        text = " and ".join(parts) + (f", {count(todo, 'thing')} to check" if todo else "")
        self.report({"WARNING"} if todo else {"INFO"}, text)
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


def left_behind() -> list:
    """The sheets the notes call out of date that hold nothing but our own picture, so nothing of the user's is lost."""
    names = {n.removesuffix(OUT_OF_DATE) for n in last_notes if n.endswith(OUT_OF_DATE)}
    if not names or tool.Ifc.get() is None:
        return []
    return [
        s for s in _sheets() if f"Sheet {tool.Drawing.get_sheet_identification(s)} {s.Name}" in names and _only_ours(s)
    ]


def _only_ours(sheet) -> bool:
    from bonsai.bim.module.sheet_view import placement

    ours = set()
    for r in tool.Drawing.get_document_references(sheet):
        description = tool.Drawing.get_reference_description(r)
        if description in ("LAYOUT", "SHEET", "RASTER", "TITLEBLOCK"):
            continue
        if not (r.Location or "").startswith("references/uppstallning_"):  # a view, a picture, an issue
            return False
        ours.add(str(r.id()))
    try:
        root = ET.parse(placement.layout_path(sheet)).getroot()
    except (OSError, ET.ParseError, TypeError):
        return False
    return all(e.tag == f"{SVG}g" and (e.get("data-type") == "titleblock" or e.get("data-id") in ours) for e in root)


class RemoveLeftBehind(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_type_sheets_remove_old"
    bl_label = "Remove Out-of-Date Sheets"
    bl_description = (
        "Remove the type sheets whose types are gone or have moved. Sheets you have added something to stay"
    )
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        numbers = ", ".join(tool.Drawing.get_sheet_identification(s) for s in left_behind())
        return context.window_manager.invoke_confirm(
            self,
            event,
            title="Remove Out-of-Date Sheets",
            message=f"Remove {numbers}? Ctrl+Z does not bring the layout back",
            confirm_text="Remove",
        )

    def _execute(self, context):
        old = left_behind()
        for sheet in old:
            note = f"Sheet {tool.Drawing.get_sheet_identification(sheet)} {sheet.Name}{OUT_OF_DATE}"
            for r in tool.Drawing.get_document_references(sheet):
                location = r.Location or ""
                if location.startswith("references/uppstallning_") and (
                    info := _reference_document(tool.Ifc.get(), location)
                ):
                    core.remove_document(tool.Ifc, tool.Drawing, "REFERENCE", info)
            core.remove_sheet(tool.Ifc, tool.Drawing, sheet=sheet)
            last_notes[:] = [n for n in last_notes if n != note]
        self.report({"INFO"}, f"{count(len(old), 'sheet')} removed")
        return {"FINISHED"}


def draw_notes(box, context, notes: list[str]) -> None:
    """The notes in full: a label cuts what is wider than the panel."""
    from bonsai.bim.module.spatial.container_delete import wrapped_labels

    width = max(24, int((context.region.width / context.preferences.system.ui_scale - 50) / 7))
    for note in notes[:12]:
        wrapped_labels(box, note, width)
    if len(notes) > 12:
        box.label(text=f"and {len(notes) - 12} more")


def draw_panel(layout_, context) -> None:
    col = layout_.column(align=True)
    col.operator("bim.fork_type_sheets", icon="MESH_GRID")
    row = col.row(align=True)
    row.operator("bim.fork_type_columns", icon="PRESET")
    row.operator("bim.fork_type_sheets_move", icon="FORWARD")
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
        draw_notes(box, context, last_notes)
        if any(n.startswith(partitions.NO_MARK) for n in last_notes):
            box.operator("bim.fork_curtain_wall_marks", text="Give Type Marks")
        if any(n.endswith(OUT_OF_DATE) for n in last_notes):
            box.operator("bim.fork_type_sheets_remove_old")


@bpy.app.handlers.persistent
def forget(*_args) -> None:
    linked.forget()
    last_notes.clear()
    unmarked.clear()
