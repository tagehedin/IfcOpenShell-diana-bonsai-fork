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
"""What stands in a room, from every file, and the list of it on the sheet (fork).

By position, not by which room or storey a file says it belongs to: the walls, the kitchen and the furniture of a room can
be in different linked models. The columns are the user's choice, from any property (Martin 2026-12-23)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
import shapely
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.rooms import rooms_core
from bonsai.bim.module.uppstallning import drawing, gather, layout, linked

FIXTURES = (
    "IfcFurnishingElement",
    "IfcSanitaryTerminal",
    "IfcElectricAppliance",
    "IfcAudioVisualAppliance",
    "IfcCommunicationsAppliance",
    "IfcMedicalDevice",
    "IfcTransportElement",
)
LIGHTS = ("IfcLightFixture",)
OLD_TYPES = ("IfcSanitaryTerminalType", "IfcElectricApplianceType")  # IFC2X3 says it on the type only
LOOSE = {"CHAIR", "TABLE", "BED", "DESK", "SOFA", "PLANT", "RUG"}
NEAR = 4.0  # metres from an element's own point to its middle, at most

# what is not a property. The headings are on the drawing, so in Swedish
KNOWN = {
    "#nr": ("Nr", "Number in the plan"),
    "#littera": ("Littera", "Type mark"),
    "#namn": ("Benämning", "Name of the type"),
    "#antal": ("Antal", "Count"),
    "#text": ("Anmärkning", "Description"),
    "#fil": ("Fil", "Linked model"),
}
DEFAULT = [
    ["Nr", "#nr"],
    ["Littera", "#littera"],
    ["Benämning", "#namn"],
    ["Antal", "#antal"],
    ["Fabrikat", "Manufacturer"],
    ["Material", "Material"],
    ["Anmärkning", "#text"],
]
WIDEST = 60.0  # mm for one column


@dataclass
class Piece:
    element: object
    source: str
    middle: np.ndarray  # in the 3D view


@dataclass
class Row:
    number: int
    values: list[str]
    pieces: list[Piece] = field(default_factory=list)


def _wanted(element, loose: bool) -> bool:
    if not loose and (ue.get_predefined_type(element) or "").upper() in LOOSE:
        return False
    return True


def _elements(file, loose: bool, lights: bool) -> list:
    out = {}
    for ifc_class in (*FIXTURES, *(LIGHTS if lights else ())):
        try:
            out.update({e.id(): e for e in file.by_type(ifc_class)})
        except RuntimeError:  # not in this schema
            continue
    if file.schema == "IFC2X3":
        types = (*OLD_TYPES, *(("IfcLightFixtureType",) if lights else ()))
        for e in file.by_type("IfcFlowTerminal"):
            if (t := ue.get_type(e)) is not None and t.is_a() in types:
                out[e.id()] = e
    return [e for e in out.values() if _wanted(e, loose)]


def pieces(boxes: list[tuple], with_links: bool, loose: bool, lights: bool) -> tuple[list[Piece], list[str]]:
    """What stands in or near the rooms. boxes: (x0, y0, x1, y1) of each room."""
    out, problems = [], []
    if not boxes:
        return out, problems
    reach = np.array(boxes, float)
    for e in _elements(tool.Ifc.get(), loose, lights):
        obj = tool.Ifc.get_object(e)
        if obj is not None and obj.type == "MESH":
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            out.append(Piece(e, "", np.mean([tuple(c) for c in corners], axis=0)))
    classes = "|".join(
        c.upper() for c in (*FIXTURES, "IfcFurniture", "IfcSystemFurnitureElement", "IfcFlowTerminal", *LIGHTS)
    )
    for place in linked.placements() if with_links else ():
        try:
            file = linked.open_file(place.path, classes)
        except (OSError, RuntimeError) as e:
            problems.append(f"{place.name} could not be read, what stands in its rooms is missing: {e}")
            continue
        if file is None:
            continue
        scale = ifcopenshell.util.unit.calculate_unit_scale(file)
        to_view = linked.to_view(place, file)
        near = []
        for e in _elements(file, loose, lights):
            if e.ObjectPlacement is None:
                continue
            at = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement)[:3, 3] * scale
            x, y = (to_view[:3, :3] @ at + to_view[:3, 3])[:2]
            if np.any((x > reach[:, 0] - NEAR) & (y > reach[:, 1] - NEAR) & (x < reach[:, 2] + NEAR) & (y < reach[:, 3] + NEAR)):  # fmt: skip
                near.append(e)
        shapes = rooms_core.build_shapes(file, near)
        for e in near:
            if (shape := shapes.get(e.id())) is not None:
                verts = shape["verts"] @ to_view[:3, :3].T + to_view[:3, 3]
                out.append(Piece(e, place.name, (verts.min(0) + verts.max(0)) / 2))
    return out, problems


def in_room(room: dict, found: list[Piece]) -> list[Piece]:
    area = room["poly"].buffer(0.05)
    shapely.prepare(area)
    return [
        p
        for p in found
        if room["floor"] - 0.1 <= p.middle[2] <= room["top"] + 0.1 and area.contains(shapely.Point(*p.middle[:2]))
    ]


def _name(element) -> str:
    source = ue.get_type(element) or element
    name = littera_logic.SIDE_WORDS.sub("", source.Name or "")
    return re.sub(r"\s*\(\d+\)\s*$", "", name).strip() or element.is_a().removeprefix("Ifc")


def _value(piece: Piece, source: str, psets: dict) -> str:
    e = piece.element
    if source == "#littera":
        return littera_logic.littera_of(ue.get_type(e) or e) or ""
    if source == "#namn":
        return _name(e)
    if source == "#text":
        return e.Description or getattr(ue.get_type(e), "Description", None) or ""
    if source == "#fil":
        return piece.source
    if source.startswith("#"):
        return ""
    if "." in source:
        pset, name = source.split(".", 1)
        return gather.text_of((psets.get(pset) or {}).get(name))
    found = (gather.text_of(p[source]) for p in psets.values() if p.get(source) not in (None, ""))
    return next(found, "")


def rows(found: list[Piece], columns: list) -> list[Row]:
    """One row for everything that reads the same."""
    groups: dict[tuple, list] = {}
    for piece in found:
        psets = ue.get_psets(piece.element)
        key = tuple(_value(piece, source, psets) for _h, source in columns)
        what = _value(piece, "#littera", psets), _name(piece.element)
        groups.setdefault((what, key), []).append(piece)
    out = []
    order = sorted(
        groups, key=lambda k: (k[0][0] == "", layout.natural_key(k[0][0]), layout.natural_key(k[0][1]), k[1])
    )
    for number, group in enumerate(order, 1):
        special = {"#nr": str(number), "#antal": str(len(groups[group]))}
        values = [special.get(source, v) for (_h, source), v in zip(columns, group[1])]
        out.append(Row(number, values, groups[group]))
    return out


def properties(found: list) -> list[str]:
    """["Pset.Property"] that these elements have, the most common first."""
    seen, types = Counter(), set()
    for e in found:
        t = ue.get_type(e)
        if t is not None and t in types:
            continue
        types.add(t)
        for pset, values in ue.get_psets(e).items():
            seen.update(f"{pset}.{name}" for name in values if name != "id")
    return [name for name, _n in sorted(seen.items(), key=lambda s: (-s[1], s[0]))]


def table(title: str, columns: list, found: list[Row]) -> tuple[str, tuple[float, float]]:
    """(the list as SVG, its size in mm)"""
    cells = [[h for h, _s in columns], *(r.values for r in found)]
    widths = []
    for column in zip(*cells):
        word = max(drawing.measure(w) for text in column for w in (text.split() or [""]))
        widths.append(max(word, min(WIDEST, max(drawing.measure(t) for t in column))) * 1.04 + 2.6)
    lines = [[layout.wrap(t, w - 1.9, drawing.measure) for t, w in zip(row, widths)] for row in cells]
    top = 6.0
    size = sum(widths) + 0.6, top + drawing.table_height(lines) + 0.6
    page = drawing.Page(size)
    page.group("header")
    page.text(title, 0.3 + 0.9, 3.6, "start", bold=True)
    page.group("table")
    drawing.table(page, top, widths, lines, left=0.3)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode"), size
