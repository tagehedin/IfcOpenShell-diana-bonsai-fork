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
"""Where the views sit on a sheet: metadata in the IFC, and the layout SVG that the sheet export reads.

The IFC is the original (Martin 2026-12-23): one JSON text on the project, per sheet the CENTRE of each view in paper
millimetres from the sheet's top left corner. The centre, because Bonsai keeps a view's centre when its drawing gets
another size. No sheet geometry goes into the model. The layout file is brought in line before a sheet is exported.
"""

from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import unquote

import ifcopenshell.api.pset
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.sheet_view.svg_scene import SVG, XLINK, to_mm

PSET = "AS_Arkvyer"
PROPERTY = "Placeringar"


@dataclass
class Entry:
    ref: int  # step id of the sheet's IfcDocumentReference
    kind: str  # drawing, schedule, reference
    drawing: str  # GlobalId of the drawing, "" for schedules and references
    path: str  # its SVG
    x: float  # top left corner and size on the paper, mm
    y: float
    width: float
    height: float
    title_path: str = ""
    title_offset: tuple[float, float] = (0.0, 0.0)  # of the title's top left corner from the view's centre
    title_size: tuple[float, float] = (0.0, 0.0)

    @property
    def centre(self) -> tuple[float, float]:
        return self.x + self.width / 2, self.y + self.height / 2


def _images(group) -> tuple:
    main = title = None
    for image in group.findall(f"{SVG}image"):
        if image.get("data-type") == "view-title":
            title = image
        elif image.get("data-type") in ("foreground", "content"):
            main = image
    return main, title


def _href(image, folder: str) -> str:
    return os.path.normpath(os.path.join(folder, unquote(image.get(XLINK) or "").replace("\\", "/")))


def read_layout(path: str) -> tuple[float, float, str, list[Entry]]:
    """(paper width, paper height, title block file, views) of a layout SVG."""
    root = ET.parse(path).getroot()
    folder = os.path.dirname(path)
    titleblock, entries = "", []
    for group in root.findall(f"{SVG}g"):
        kind = group.get("data-type")
        if kind == "titleblock":
            image = group.find(f"{SVG}image")
            titleblock = _href(image, folder) if image is not None else ""
        elif kind in ("drawing", "schedule", "reference"):
            main, title = _images(group)
            if main is None or not (group.get("data-id") or "").isdigit():
                continue
            box = [to_mm(main.get(k)) for k in ("x", "y", "width", "height")]
            entry = Entry(int(group.get("data-id")), kind, group.get("data-drawing") or "", _href(main, folder), *box)
            if title is not None:
                cx, cy = entry.centre
                entry.title_path = _href(title, folder)
                entry.title_offset = (to_mm(title.get("x")) - cx, to_mm(title.get("y")) - cy)
                entry.title_size = (to_mm(title.get("width")), to_mm(title.get("height")))
            entries.append(entry)
    return to_mm(root.get("width")), to_mm(root.get("height")), titleblock, entries


def move_in_layout(path: str, centres: dict[int, tuple[float, float]]) -> int:
    """Move views in a layout SVG to these centres, each with its title. Returns how many moved; the file is only
    written when one did."""
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    moved = 0
    for group in tree.getroot().findall(f"{SVG}g"):
        ref = group.get("data-id") or ""
        main, _title = _images(group)
        if main is None or not ref.isdigit() or int(ref) not in centres:
            continue
        x, y, w, h = (to_mm(main.get(k)) for k in ("x", "y", "width", "height"))
        dx, dy = centres[int(ref)][0] - x - w / 2, centres[int(ref)][1] - y - h / 2
        if abs(dx) < 0.005 and abs(dy) < 0.005:
            continue
        for image in group.findall(f"{SVG}image"):
            image.set("x", f"{to_mm(image.get('x')) + dx:.3f}")
            image.set("y", f"{to_mm(image.get('y')) + dy:.3f}")
        moved += 1
    if moved:
        part = f"{path}.part"
        tree.write(part, encoding="utf-8")
        os.replace(part, path)  # never a half written layout
    return moved


def reconcile(sheet) -> int:
    """The layout file holds the drawings that the IFC has on this sheet. They differ after Ctrl+Z, which takes back
    the IFC but not a file, and when the file was made with other ids. Returns the number of corrections."""
    from bonsai.bim.module.drawing import sheeter

    path = layout_path(sheet)
    folder = os.path.dirname(path)
    references = {
        r.id(): os.path.normpath(tool.Drawing.get_document_uri(r) or "")
        for r in tool.Drawing.get_document_references(sheet)
        if tool.Drawing.get_reference_description(r) == "DRAWING"
    }
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    root = tree.getroot()
    groups = []
    for group in root.findall(f"{SVG}g"):
        main, _title = _images(group)
        if group.get("data-type") == "drawing" and main is not None:
            groups.append((group, _href(main, folder)))
    found, astray = set(), []
    for group, file in groups:
        ref = int(group.get("data-id")) if (group.get("data-id") or "").isdigit() else 0
        if references.get(ref) == file and ref not in found:
            found.add(ref)
        else:
            astray.append((group, file))
    for group, file in astray:
        ref = next((r for r, f in references.items() if f == file and r not in found), None)
        if ref is None:
            root.remove(group)
        else:  # the same drawing under another id: it keeps its place
            group.set("data-id", str(ref))
            found.add(ref)
    if astray:
        tree.write(f"{path}.part", encoding="utf-8")
        os.replace(f"{path}.part", path)
    back = 0
    drawings = {}
    if missing := [r for r in references if r not in found and os.path.exists(references[r])]:
        for drawing in sheet.file.by_type("IfcAnnotation"):
            if drawing.ObjectType == "DRAWING":
                reference = tool.Drawing.get_drawing_reference(drawing)
                drawings[os.path.normpath(tool.Drawing.get_document_uri(reference) or "")] = drawing
    for ref in missing:
        if (drawing := drawings.get(references[ref])) is not None:
            sheeter.SheetBuilder().add_drawing(sheet.file.by_id(ref), drawing, sheet)
            back += 1
    if back and (centres := stored(sheet)):
        move_in_layout(path, centres)
    return len(astray) + back


# --- the IFC ---------------------------------------------------------------------------------------------------


def _all(ifc_file, name: str = PROPERTY) -> dict:
    raw = ifcopenshell.util.element.get_pset(ifc_file.by_type("IfcProject")[0], PSET, name)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _record(data: dict, sheet) -> tuple[str, dict] | tuple[None, None]:
    """A sheet's record: by its number, or by its id when it was given another number since."""
    number = tool.Drawing.get_sheet_identification(sheet) or ""
    if number in data:
        return number, data[number]
    for key, record in data.items():
        if record.get("id") == sheet.id():
            return key, record
    return None, None


def stored(sheet) -> dict[int, tuple[float, float]]:
    """{reference id: centre in mm} as the IFC has it, for the views that are still on the sheet."""
    _key, record = _record(_all(sheet.file), sheet)
    if not record:
        return {}
    references = {r.id(): r for r in tool.Drawing.get_document_references(sheet)}
    by_location = {r.Location: i for i, r in references.items() if r.Location}
    out = {}
    for view in record.get("views", ()):
        try:
            centre = (float(view["x"]), float(view["y"]))
        except (KeyError, TypeError, ValueError):
            continue
        ref = view.get("ref")
        # Ids can be renumbered by another program; the file the view shows still tells which one it is.
        if ref not in references or (view.get("file") and references[ref].Location != view["file"]):
            ref = by_location.get(view.get("file"), ref if ref in references else None)
        if ref is not None:
            out[ref] = centre
    return out


def store(sheet, centres: dict[int, tuple[float, float]]) -> bool:
    """Write the placements into the IFC. Returns False (and touches nothing) when they are there already."""
    ifc_file = sheet.file
    now = stored(sheet)
    if now.keys() == centres.keys() and all(
        abs(now[k][0] - x) < 0.005 and abs(now[k][1] - y) < 0.005 for k, (x, y) in centres.items()
    ):
        return False
    data = _all(ifc_file)
    old_key, _old = _record(data, sheet)
    if old_key is not None:
        del data[old_key]
    data = of_known_sheets(ifc_file, data)
    references = {r.id(): r for r in tool.Drawing.get_document_references(sheet)}
    data[tool.Drawing.get_sheet_identification(sheet) or ""] = {
        "id": sheet.id(),
        "views": [
            {"ref": ref, "file": references[ref].Location, "x": round(x, 3), "y": round(y, 3)}
            for ref, (x, y) in centres.items()
            if ref in references
        ],
    }
    write(ifc_file, PROPERTY, data)
    return True


def of_known_sheets(ifc_file, data: dict) -> dict:
    """Without the records of sheets that were removed."""
    sheets = [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"]
    known = {tool.Drawing.get_sheet_identification(s) for s in sheets}
    ids = {s.id() for s in sheets}
    return {k: v for k, v in data.items() if k in known or v.get("id") in ids}


def write(ifc_file, name: str, data: dict) -> None:
    """One JSON text on the project."""
    project = ifc_file.by_type("IfcProject")[0]
    pset = ifcopenshell.util.element.get_pset(project, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET)
    text = json.dumps(data, ensure_ascii=False)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={name: ifc_file.createIfcText(text)})


def placed_sheets(ifc_file) -> list:
    """The sheets that have placements in the IFC."""
    data = _all(ifc_file)
    if not data:
        return []
    sheets = [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"]
    return [s for s in sheets if _record(data, s)[1]]


def layout_path(sheet) -> str:
    return tool.Drawing.get_document_uri(sheet, "LAYOUT") or ""


def bring_layout_in_line(sheet) -> int:
    """Before a sheet is exported: the layout file follows the IFC. A sheet never opened in the Sheet View has no
    placements in the IFC and keeps its layout file as it is."""
    from bonsai.bim.module.sheet_view import session

    session.store_if_open(sheet)
    path = layout_path(sheet)
    centres = stored(sheet)
    return move_in_layout(path, centres) if centres and os.path.exists(path) else 0
