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
from urllib.parse import quote, unquote

import ifcopenshell.api.pset
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.sheet_view.svg_scene import SVG, XLINK, to_mm

PSET = "AS_Arkvyer"
PROPERTY = "Placeringar"
TITLES = "Vytitlar"
RECORDS = (PROPERTY, "Bilder", "Linjer", "Stampelfalt", TITLES)
# JSON each: views, pictures, lines and texts, stamp fields, views without a title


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


def move_titles(path: str, places: dict[int, tuple[float, float]]) -> None:
    """The titles of these views to another place, in mm from the upper left corner of the view."""
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    moved = False
    for group in tree.getroot().findall(f"{SVG}g"):
        ref = group.get("data-id") or ""
        main, title = _images(group)
        if main is None or title is None or not ref.isdigit() or int(ref) not in places:
            continue
        for name, off in zip(("x", "y"), places[int(ref)]):
            wanted = to_mm(main.get(name)) + off
            if abs(wanted - to_mm(title.get(name))) > 0.005:
                title.set(name, f"{wanted:.3f}")
                moved = True
    if moved:
        tree.write(f"{path}.part", encoding="utf-8")
        os.replace(f"{path}.part", path)


VIEWS = ("DRAWING", "SCHEDULE", "REFERENCE")
moved_since_save: set[int] = set()  # sheets whose layout file has to follow when the project is saved
_taken_off: dict[tuple[str, int], str] = {}  # (layout file, reference id) -> the view as it lay in the file


def remember(reference, sheet) -> None:
    """Before a view is taken off a sheet: Ctrl+Z brings back the IFC but not what was in the file."""
    path = layout_path(sheet)
    if not os.path.exists(path):
        return
    for group in ET.parse(path).getroot().findall(f"{SVG}g"):
        if group.get("data-id") == str(reference.id()):
            _taken_off[path, reference.id()] = ET.tostring(group, encoding="unicode")


def _follow_rename(ifc_file, old: str, new: str) -> bool:
    """Ctrl+Z after renaming a drawing: the IFC has the first name again (new here), its file still the later one."""
    if os.path.exists(new) or not os.path.exists(old):
        return False
    for reference in ifc_file.by_type("IfcDocumentReference"):
        if reference.Location and os.path.normpath(tool.Drawing.get_document_uri(reference) or "") == old:
            return False  # another drawing's file
    os.replace(old, new)
    return True


def reconcile(sheet) -> int:
    """The layout file holds the views that the IFC has on this sheet. They differ after Ctrl+Z, which takes back
    the IFC but not a file, and when the file was made with other ids. A view whose reference is on the sheet is never
    taken out of the file. Returns the number of corrections."""
    from bonsai.bim.module.drawing import sheeter

    ifc_file = sheet.file
    path = layout_path(sheet)
    folder = os.path.dirname(path)
    references, kinds = {}, {}
    for r in tool.Drawing.get_document_references(sheet):
        if (kind := tool.Drawing.get_reference_description(r)) in VIEWS:
            uri = os.path.normpath(tool.Drawing.get_document_uri(r) or "")
            references[r.id()], kinds[r.id()] = uri if kind == "DRAWING" else f"{os.path.splitext(uri)[0]}.svg", kind
    drawings = {}
    for drawing in ifc_file.by_type("IfcAnnotation"):
        if drawing.ObjectType == "DRAWING" and (reference := tool.Drawing.get_drawing_reference(drawing)):
            drawings[os.path.normpath(tool.Drawing.get_document_uri(reference) or "")] = drawing
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    root = tree.getroot()
    groups = []
    for group in root.findall(f"{SVG}g"):
        main, _title = _images(group)
        if (group.get("data-type") or "").upper() in VIEWS and main is not None:
            groups.append((group, _href(main, folder)))
    found, astray, fixed = set(), [], 0
    for group, file in groups:
        ref = int(group.get("data-id")) if (group.get("data-id") or "").isdigit() else 0
        if references.get(ref) == file and ref not in found:
            found.add(ref)
        else:
            astray.append((group, file, ref))
    for group, file, old in astray:
        fixed += 1
        kind = group.get("data-type").upper()
        ref = next((r for r, f in references.items() if f == file and r not in found and kinds[r] == kind), None)
        if ref is not None:  # the same drawing under another id: it keeps its place
            group.set("data-id", str(ref))
            found.add(ref)
            continue
        same = old in references and old not in found and kinds[old] == kind
        if same and kind == "DRAWING":
            drawing = drawings.get(references[old])
            same = drawing is not None and group.get("data-drawing") in (None, drawing.GlobalId)
        if not same:
            if not old or (old in found and references[old] == file):
                fixed -= 1  # not placed by us, or a copy the user made in another program: theirs to remove
            else:
                root.remove(group)
            continue
        found.add(old)  # the same view, whose file has another name
        if os.path.exists(references[old]) or _follow_rename(ifc_file, file, references[old]):
            for image in group.findall(f"{SVG}image"):
                if _href(image, folder) == file:
                    image.set(XLINK, quote(os.path.relpath(references[old], folder).replace("\\", "/")))
        else:
            fixed -= 1  # nothing to show under either name: left as it is
    missing = [r for r in references if r not in found]
    for ref in list(missing):
        if kept := _taken_off.get((path, ref)):
            group = ET.fromstring(kept)
            main, _title = _images(group)
            if main is not None and _href(main, folder) == references[ref]:
                root.append(group)
                missing.remove(ref)
                fixed += 1
    if fixed:
        tree.write(f"{path}.part", encoding="utf-8")
        os.replace(f"{path}.part", path)
    back = 0
    for ref in missing:
        if not os.path.exists(references[ref]):
            continue
        if kinds[ref] == "DRAWING":
            if (drawing := drawings.get(references[ref])) is None:
                continue
            sheeter.SheetBuilder().add_drawing(ifc_file.by_id(ref), drawing, sheet)
        else:
            location = ifc_file.by_id(ref).Location
            document = next((d for d in ifc_file.by_type("IfcDocumentInformation") if _shows(d, location)), None)
            if document is None:
                continue
            sheeter.SheetBuilder().add_document(ifc_file.by_id(ref), document, sheet)
        back += 1
    if back and (centres := stored(sheet)):
        move_in_layout(path, centres)
    return fixed + back


def _shows(document, location: str) -> bool:
    if document.Scope not in ("SCHEDULE", "REFERENCE"):
        return False
    return any(r.Location == location for r in tool.Drawing.get_document_references(document))


# --- the IFC ---------------------------------------------------------------------------------------------------


def _all(ifc_file, name: str = PROPERTY) -> dict:
    raw = ifcopenshell.util.element.get_pset(ifc_file.by_type("IfcProject")[0], PSET, name)
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _is_sheet(ifc_file, step_id, number) -> bool:
    try:
        found = ifc_file.by_id(step_id)
    except (RuntimeError, TypeError):
        return False
    if not found.is_a("IfcDocumentInformation") or found.Scope != "SHEET":
        return False
    return (tool.Drawing.get_sheet_identification(found) or "") == number


def _record(data: dict, sheet) -> tuple[str, dict] | tuple[None, None]:
    """A sheet's record: the one with its id. Another program may have given the file new ids; then a record's id and
    number no longer point to the same sheet, and the number decides. renumbered() keeps the numbers right."""
    number = tool.Drawing.get_sheet_identification(sheet) or ""
    others = []
    for key, record in data.items():
        its = record.get("number", key)
        if its == number and record.get("id") == sheet.id():
            return key, record
        others.append((key, record, its))
    for key, record, its in others:
        if its == number and not _is_sheet(sheet.file, record.get("id"), its):
            return key, record
    for key, record, its in others:  # the number was changed in the attributes, not with Rename Sheet
        if record.get("id") == sheet.id() and not any(
            d.Scope == "SHEET" and tool.Drawing.get_sheet_identification(d) == its
            for d in sheet.file.by_type("IfcDocumentInformation")
        ):
            return key, record
    return None, None


def put(data: dict, sheet, record: dict) -> None:
    """The record under the sheet's number. Two sheets may have the same number for a while."""
    number = tool.Drawing.get_sheet_identification(sheet) or ""
    key = number if number not in data else f"{number}#{sheet.id()}"
    data[key] = {"id": sheet.id(), "number": number, **record}


def renumbered(sheet, change) -> None:
    """Run change() (the sheet gets another number, or is removed when it returns None) and let what is stored for
    this sheet follow, so that it never ends up on the sheet that gets the number next."""
    ifc_file = sheet.file
    mine = {}
    for name in RECORDS:
        key, record = _record(_all(ifc_file, name), sheet)
        if key is not None:
            mine[name] = key, record
    still_there = change()
    for name, (key, record) in mine.items():
        data = _all(ifc_file, name)
        data.pop(key, None)
        if still_there:
            put(data, sheet, {k: v for k, v in record.items() if k not in ("id", "number")})
        write(ifc_file, name, data)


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
    views = [
        {"ref": ref, "file": references[ref].Location, "x": round(x, 3), "y": round(y, 3)}
        for ref, (x, y) in centres.items()
        if ref in references
    ]
    put(data, sheet, {"views": views})
    write(ifc_file, PROPERTY, data)
    moved_since_save.add(sheet.id())
    return True


def untitled(sheet) -> set[int]:
    """The reference ids of the views on this sheet that are shown without their title."""
    _key, record = _record(_all(sheet.file, TITLES), sheet)
    if not record:
        return set()
    references = {r.id(): r.Location for r in tool.Drawing.get_document_references(sheet)}
    by_location = {location: ref for ref, location in references.items() if location}
    out = set()
    for view in record.get("without", ()):
        ref, file = view.get("ref"), view.get("file")
        if ref not in references or references[ref] != file:  # renumbered by another program
            ref = by_location.get(file)
        if ref is not None:
            out.add(ref)
    return out


def show_titles(sheet, refs, shown: bool) -> bool:
    """Returns False (and touches nothing) when they are so already."""
    now = untitled(sheet)
    wanted = now - set(refs) if shown else now | set(refs)
    if wanted == now:
        return False
    data = _all(sheet.file, TITLES)
    key, _old = _record(data, sheet)
    if key is not None:
        del data[key]
    data = of_known_sheets(sheet.file, data)
    if wanted:
        references = {r.id(): r.Location for r in tool.Drawing.get_document_references(sheet)}
        put(data, sheet, {"without": [{"ref": r, "file": references[r]} for r in sorted(wanted) if r in references]})
    write(sheet.file, TITLES, data)
    return True


def add_missing_titles(sheet, refs) -> int:
    """For views whose title was taken out of the layout file itself."""
    from bonsai.bim.module.drawing import sheeter

    path = layout_path(sheet)
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(path)
    added = 0
    for group in tree.getroot().findall(f"{SVG}g"):
        main, title = _images(group)
        if main is None or title is not None or group.get("data-id") not in {str(r) for r in refs}:
            continue
        x, y, height = (to_mm(main.get(k)) for k in ("x", "y", "height"))
        sheeter.SheetBuilder().add_view_title(x, y + height + sheeter.VIEW_TITLE_OFFSET_Y, group, os.path.dirname(path))
        added += 1
    if added:
        tree.write(f"{path}.part", encoding="utf-8")
        os.replace(f"{path}.part", path)
    return added


def of_known_sheets(ifc_file, data: dict) -> dict:
    """Without the records of sheets that were removed."""
    sheets = [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"]
    known = {tool.Drawing.get_sheet_identification(s) for s in sheets}
    ids = {s.id() for s in sheets}
    return {k: v for k, v in data.items() if v.get("number", k) in known or v.get("id") in ids}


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
    if os.path.exists(path):
        reconcile(sheet)  # nothing of what Ctrl+Z took off the sheet is printed
    centres = stored(sheet)
    return move_in_layout(path, centres) if centres and os.path.exists(path) else 0
