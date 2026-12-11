# Bonsai fork bolt-on: data for titleblock (stamp) fields.
#
# Upstream fills a titleblock template only with the sheet's IfcDocumentInformation attributes. A Swedish drawing
# stamp needs more: project data, data of the drawing on the sheet, and values the model already knows. This
# module collects them, in increasing priority:
#   1. derived from the model: Skala, Vaningsplan, Plushojd, Byggnadsverk, Format, Filnamn
#   2. pset "Stämpel" on IfcProject (Projektnamn, Omrade, Projektnummer, Adress, Fastighet, Foretag, ...)
#   3. pset "Stämpel" on the drawing (IfcAnnotation DRAWING): Status, Handling, Datum, System, Specifikation, ...
#   4. the sheet's own attributes (Identification, Name, Revision, ...), as upstream
# Keys are plain ASCII so they work as mustache fields: {{Projektnamn}}.
from __future__ import annotations

import os
import re
from fractions import Fraction

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.unit

import bonsai.tool as tool

PSET = "Stämpel"


def _drawings_on_sheet(sheet: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    # A sheet's DRAWING reference points to the drawing's SVG by Location; the drawing (IfcAnnotation) has its own
    # document reference with the same Location.
    locations = [r.Location for r in tool.Drawing.get_document_references(sheet) if r.Description == "DRAWING"]
    out = []
    for annotation in tool.Ifc.get().by_type("IfcAnnotation"):
        if annotation.ObjectType != "DRAWING":
            continue
        document = tool.Drawing.get_drawing_document(annotation)
        if document and document.Location in locations:
            out.append(annotation)
    return out


def _derived(sheet, drawing) -> dict:
    data = {}
    ifc_path = tool.Ifc.get_path()
    if ifc_path:
        data["Filnamn"] = ifc_path
    layout = next(
        (r.Location for r in tool.Drawing.get_document_references(sheet) if r.Description == "TITLEBLOCK"), ""
    )
    if layout:
        m = re.search(r"(\d?A\d)\b", os.path.basename(layout))
        if m:
            data["Format"] = m.group(1)
    if not drawing:
        return data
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


def collect(sheet: ifcopenshell.entity_instance) -> dict:
    drawings = _drawings_on_sheet(sheet)
    drawing = drawings[0] if drawings else None
    data = _derived(sheet, drawing)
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
    return data
