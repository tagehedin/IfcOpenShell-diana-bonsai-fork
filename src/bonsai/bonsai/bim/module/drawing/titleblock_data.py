# Bonsai fork bolt-on: data for titleblock (stamp) fields.
#
# Upstream fills a titleblock template only with the sheet's IfcDocumentInformation attributes. A Swedish drawing
# stamp needs more: project data, data of the drawing on the sheet, and values the model already knows. This
# module collects them, in increasing priority:
#   1. derived from the model: Skala, Vaningsplan, Plushojd, Byggnadsverk, Format, Filnamn
#      (storey: EPset_Drawing.AssociatedLevel, else the nearest storey below a plan's camera)
#   2. pset "Stämpel" on IfcProject (Projektnamn, Omrade, Projektnummer, Adress, Fastighet, Foretag, ...)
#   3. pset "Stämpel" on the drawing (IfcAnnotation DRAWING): Status, Handling, Datum, System, Specifikation, ...
#   4. the sheet's own attributes (Identification, Name, Revision, ...), as upstream
#   5. what was filled in for the sheet with Edit Title Block (sheet_view/title_block.py)
# With several drawings on a sheet: the storeys as a range (12-14), a scale only when they share it, no height.
# Keys are plain ASCII so they work as mustache fields: {{Projektnamn}}.
from __future__ import annotations

import os
import re
from fractions import Fraction

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit

import bonsai.tool as tool

PSET = "Stämpel"


def _drawings_on_sheet(sheet: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    # A sheet's DRAWING reference points to the drawing's SVG by Location; the drawing (IfcAnnotation) has its own
    # document reference with the same Location.
    locations = [
        r.Location
        for r in tool.Drawing.get_document_references(sheet)
        if tool.Drawing.get_reference_description(r) == "DRAWING"
    ]
    out = []
    for annotation in tool.Ifc.get().by_type("IfcAnnotation"):
        if annotation.ObjectType != "DRAWING":
            continue
        document = tool.Drawing.get_drawing_document(annotation)
        if document and document.Location in locations:
            out.append(annotation)
    return out


def _derived(sheet, drawings) -> dict:
    data = {}
    drawing = drawings[0] if drawings else None
    ifc_path = tool.Ifc.get_path()
    if ifc_path:
        data["Filnamn"] = ifc_path
    layout = next(
        (
            r.Location
            for r in tool.Drawing.get_document_references(sheet)
            if tool.Drawing.get_reference_description(r) == "TITLEBLOCK"
        ),
        "",
    )
    if layout:
        m = re.search(r"(\d?A\d)\b", os.path.basename(layout))
        if m:
            data["Format"] = m.group(1)
    if not drawing:
        return data
    data.update(_of_drawing(drawing))
    others = [_of_drawing(d) for d in drawings[1:]]
    if others:
        every = [_of_drawing(drawing), *others]
        for key in ("Skala", "Plushojd", "Vaningsplan"):
            values = sorted({d[key] for d in every if key in d}, key=_by_number)
            if len(values) == 1:
                data[key] = values[0]
            elif key == "Vaningsplan" and values:
                data[key] = f"{values[0]}-{values[-1]}"
            else:
                data.pop(key, None)
    return data


def _by_number(text: str) -> tuple:
    """9, 10, 11"""
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _of_drawing(drawing: ifcopenshell.entity_instance) -> dict:
    data = {}
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
    if pset.get("HumanScale"):
        data["Skala"] = pset["HumanScale"]
    elif pset.get("Scale"):
        data["Skala"] = f"1:{round(1 / float(Fraction(pset['Scale'])))}"
    storey = None
    if level := pset.get("AssociatedLevel"):
        try:
            storey = tool.Ifc.get().by_guid(level)
        except RuntimeError:
            storey = None
        if storey is not None and not storey.is_a("IfcBuildingStorey"):
            storey = None
    if storey is None:
        # No (or a dangling) AssociatedLevel: drawings made before the fork stored it. Same fallback as the
        # Active Drawing panel (ui._get_associated_storey_name): the nearest storey at or below a plan's camera.
        storey = _storey_below_plan_camera(drawing)
    if storey:
        unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        if storey.Elevation is not None:
            data["Plushojd"] = f"{storey.Elevation * unit:+.2f}".replace(".", ",")
        digits = re.findall(r"\d+", storey.Name or "")
        data["Vaningsplan"] = digits[-1] if digits else (storey.Name or "")
        building = ifcopenshell.util.element.get_aggregate(storey)
        if building and building.Name:
            data["Byggnadsverk"] = building.Name.upper()
    return data


def storey_of_view(drawing):
    """The storey a plan belongs to: the one it was made for, otherwise the one it is cut in."""
    level = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "AssociatedLevel")
    try:
        storey = tool.Ifc.get().by_guid(level) if level else None
    except RuntimeError:
        storey = None
    if storey is not None and storey.is_a("IfcBuildingStorey"):
        return storey
    return _storey_below_plan_camera(drawing)


def _storey_below_plan_camera(drawing: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance | None:
    if tool.Drawing.get_drawing_target_view(drawing) not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
        return None
    if not drawing.ObjectPlacement:
        return None
    camera_z = ifcopenshell.util.placement.get_placement(drawing.ObjectPlacement)[2][3]
    best, best_z = None, None
    for storey in tool.Ifc.get().by_type("IfcBuildingStorey"):
        if storey.ObjectPlacement:
            z = ifcopenshell.util.placement.get_placement(storey.ObjectPlacement)[2][3]
        elif storey.Elevation is not None:
            z = storey.Elevation
        else:
            continue
        if z <= camera_z + 1e-6 and (best_z is None or z > best_z):
            best, best_z = storey, z
    return best


REFERENCE_LINE = 4.895  # mm between two lines of the list, as the other texts of a title block
# BIP: the drawing list, and the plans of the whole and of the roof
REFERRED_TO = re.compile(r"(?:^|-)(?:40-0+-|4[01]-1-)")


def references(sheet: ifcopenshell.entity_instance) -> list[dict[str, str]]:
    """The project's drawing list and plans, by number, for a list of references in the title block:

    {{#Hanvisningar}}<g transform="translate(0 {{HanvisningY}})"><text ...>{{HanvisningNummer}}</text>
    <text ...>{{HanvisningNamn}}</text></g>{{/Hanvisningar}}"""
    found = []
    for other in tool.Ifc.get().by_type("IfcDocumentInformation"):
        if other.Scope != "SHEET" or other == sheet:
            continue
        number = tool.Drawing.get_sheet_identification(other) or ""
        if REFERRED_TO.search(number):
            found.append((number, other.Name or ""))
    return [
        {"HanvisningNummer": number, "HanvisningNamn": name, "HanvisningY": f"{i * REFERENCE_LINE:.2f}"}
        for i, (number, name) in enumerate(sorted(found))
    ]


def collect(sheet: ifcopenshell.entity_instance) -> dict:
    drawings = _drawings_on_sheet(sheet)
    drawing = drawings[0] if drawings else None
    data = _derived(sheet, drawings)
    project = tool.Ifc.get().by_type("IfcProject")[0]
    for source in (project, drawing):
        if source is not None:
            for key, value in (ifcopenshell.util.element.get_pset(source, PSET) or {}).items():
                if key != "id" and value not in (None, ""):
                    data[key] = value
    for key, value in sheet.get_info().items():
        if key in ("id", "type") or value in (None, "") or isinstance(value, ifcopenshell.entity_instance):
            continue
        data[key] = value
    # fork 7a-7: the revision table (Rev1 = newest: Rev1, Rev1Datum, Rev1Text ... Rev5)
    from bonsai.bim.module.revision import core as revision

    if revision.supported(tool.Ifc.get()):
        data.update(revision.titleblock_fields(sheet))
    from bonsai.bim.module.revision import pages

    data.update(pages.fields(sheet))  # fork: the change memo and the drawing list know these themselves
    from bonsai.bim.module.sheet_view import title_block

    data.update(title_block.sheet_values(sheet))
    from bonsai.bim.module.sheet_view import own_fields

    data.update(own_fields.shown(own_fields.file_of(sheet), data))
    if "HanvisningNummer" in own_fields.tags(own_fields.file_of(sheet))[0]:
        data["Hanvisningar"] = references(sheet)
    return data
