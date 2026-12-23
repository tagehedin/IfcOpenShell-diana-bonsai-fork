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
"""Wall, floor, roof and ceiling types on sheets: a piece of each, its layers drawn and listed (fork, Martin 2026-12-23).

The first layer is up: the outside of an outer wall, the finish of a floor. Every piece is equally long on paper, at any
scale. Studs are drawn only when the type says how far apart they are, as in "GT 70/70 (450)"; nothing is guessed."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

import ifcopenshell.util.element as ue
import ifcopenshell.util.unit
import numpy as np

from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.type_legend import logic as legend
from bonsai.bim.module.uppstallning import drawing, layout

KINDS = ("WALLS", "FLOORS", "CEILINGS")
CLASSES = {"WALLS": ("IfcWallType",), "FLOORS": ("IfcSlabType", "IfcCoveringType"), "CEILINGS": ("IfcCoveringType",)}
ELEMENTS = {"WALLS": "IfcWall", "FLOORS": "IfcSlab"}
PIECE = 135.0  # mm on paper
PITCH, LEFT, PER_ROW = 170.0, 40.0, 4  # LEFT: from the area's edge to the first piece
ROW, OVER, UNDER, AIR = 80.0, 8.0, 7.0, 8.0
LINE = 4.2
STUD = 45.0

GROUPS = {
    "YV": "YTTERVÄGGAR, TYPER",
    "IV": "INNERVÄGGAR, TYPER",
    "V": "ÖVRIGA VÄGGAR, TYPER",
    "G": "GOLV OCH BJÄLKLAG, TYPER",
    "T": "YTTERTAK, TYPER",
    "UT": "UNDERTAK, TYPER",
}
PART = {"YV": 42, "T": 41}  # building part in the sheet's number, else 43


@dataclass
class Layer:
    name: str
    thickness: float  # mm
    look: str  # INSULATION, STUDS, CONCRETE, WOOD or ""


@dataclass
class Item:
    littera: str
    name: str
    layers: list[Layer]
    fire: str
    sound: str
    group: str
    count: int
    spacing: float = 0.0  # mm between the studs, 0: not said
    notes: list[str] = field(default_factory=list)

    @property
    def thickness(self) -> float:
        return sum(l.thickness for l in self.layers)


def number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def look_of(name: str, category: str) -> str:
    text = f"{name} {category}".lower()
    if re.search(r"regel|\bstud", text):
        return "STUDS"
    if re.search(r"insul|isoler|mineralull|stenull|glasull|cellplast|\beps\b|\bxps\b", text):
        return "INSULATION"
    if re.search(r"concrete|betong", text):
        return "CONCRETE"
    if re.search(r"wood|\bträ|trä\b|plywood|parkett", text):
        return "WOOD"
    return ""


def _layers(element_type, occurrences, scale: float) -> list[Layer]:
    for source in (element_type, *occurrences[:1]):  # some programs give only the walls themselves their layers
        material = ue.get_material(source, should_skip_usage=True)
        if material is not None and material.is_a("IfcMaterialLayerSet"):
            out = []
            for layer in material.MaterialLayers:
                name = (layer.Material and layer.Material.Name) or getattr(layer, "Name", None) or "-"
                category = getattr(layer.Material, "Category", None) or "" if layer.Material else ""
                if thickness := float(layer.LayerThickness or 0.0) * scale:
                    out.append(Layer(name, round(thickness, 2), look_of(name, category)))
            if out:
                return out[::-1] if _from_below(occurrences) else out
    return []


def _from_below(occurrences) -> bool:
    """The first layer is the lowest one, as many programs write floors. The sheets draw the upper side first."""
    votes = Counter()
    for e in occurrences:
        usage = ue.get_material(e, should_skip_usage=False)
        if usage is not None and usage.is_a("IfcMaterialLayerSetUsage") and usage.LayerSetDirection == "AXIS3":
            votes[usage.DirectionSense] += 1
    return votes["POSITIVE"] > votes["NEGATIVE"]


def group_of(kind: str, element_type, littera: str) -> str:
    """ "" when the type belongs on no sheet of this kind."""
    predefined = getattr(element_type, "PredefinedType", None) or ""
    if kind == "WALLS":
        return next((g for g in ("YV", "IV") if littera.upper().startswith(g)), "V")
    if kind == "CEILINGS":
        return "UT" if predefined == "CEILING" else ""
    if element_type.is_a("IfcCoveringType"):
        return "G" if predefined == "FLOORING" else ""
    return "T" if predefined == "ROOF" else "G"


def gather(sources: list[tuple], kind: str) -> tuple[list[Item], list[str]]:
    """(one item for each type mark, what is not shown). The same type in several files is one, its counts added up."""
    from bonsai.bim.module.uppstallning.gather import text_of

    found: dict[tuple, list] = {}
    notes, untyped = [], Counter()
    for source, file, *_mirrored in sources:
        scale = ifcopenshell.util.unit.calculate_unit_scale(file) * 1000.0
        for t, occurrences in legend._in_use(file, CLASSES[kind]).items():
            littera = littera_logic.littera_of(t)
            group = group_of(kind, t, littera)
            name = t.Name or "Unnamed"
            if not group:
                if (getattr(t, "PredefinedType", None) or "NOTDEFINED") in ("NOTDEFINED", "USERDEFINED"):
                    notes.append(f"{name} in {source}: not said if it is a floor or a ceiling, not shown")
                continue
            layers = _layers(t, occurrences, scale)
            if not layers:
                notes.append(f"{name} in {source}: no material layers, not shown")
                continue
            psets = ue.get_psets(t).values()
            fire, sound = (
                next((text_of(p[k]) for p in psets if p.get(k) not in (None, "")), "")
                for k in ("FireRating", "AcousticRating")
            )
            apart = re.search(r"\((?:s|cc? ?)?([346]\d0)\)", name)
            item = Item(littera, name, layers, fire, sound, group, len(occurrences), float(apart[1]) if apart else 0.0)
            found.setdefault((group, littera or name), []).append((source, item))
        if kind in ELEMENTS:
            untyped[source] += sum(ue.get_type(e) is None for e in file.by_type(ELEMENTS[kind]))
    items = []
    for (_group, mark), members in found.items():
        votes = Counter()
        for _source, item in members:
            votes[_signature(item)] += item.count
        signature = votes.most_common(1)[0][0]
        shown = max((i for _s, i in members if _signature(i) == signature), key=lambda i: i.count)
        for source, item in members:
            if _signature(item) != signature:
                notes.append(f"{mark}: {item.count} in {source} left out, same mark but {_difference(shown, item)}")
        shown.count = votes[signature]
        if not shown.littera:
            notes.append(f"{shown.name}: no type mark (littera)")
        items.append(shown)
    name = {"WALLS": "Walls", "FLOORS": "Floors"}.get(kind)
    notes += [f"{name} without a type in {source}, not shown: {n}" for source, n in untyped.items() if n]
    return sorted(items, key=lambda i: (layout.natural_key(i.littera or "~"), i.name)), notes


def _signature(item: Item) -> tuple:
    return tuple((l.name, l.thickness) for l in item.layers), item.fire, item.sound


def _difference(shown: Item, other: Item) -> str:
    if other.thickness != shown.thickness:
        return f"{number(other.thickness)} mm thick instead of {number(shown.thickness)}"
    if _signature(other)[0] != _signature(shown)[0]:
        return "other layers"
    if other.fire != shown.fire:
        return f"fire rating {other.fire or '-'} instead of {shown.fire or '-'}"
    return f"sound rating {other.sound or '-'} instead of {shown.sound or '-'}"


# ---------------------------------------------------------------- the paper


def info(item: Item) -> list[str]:
    name = item.name
    if item.littera and name.startswith(item.littera):
        name = name[len(item.littera) :].strip(" -")
    head = f"{item.littera or 'SAKNAR LITTERA'} ({number(item.thickness)} mm)" + (f" - {name}" if name else "")
    lines = [head, *(f"{number(l.thickness)} {l.name}" for l in item.layers)]
    if item.fire:
        lines.append(f"Brandklass: {item.fire}")
    if item.sound:
        lines.append(f"Ljudreduktion: {item.sound}")
    lines.append(f"Antal i modellen: {item.count}")
    return [part for line in lines for part in layout.wrap(line, PITCH - 12.0, drawing.measure)]


def pages(items: list[Item], scale: float) -> list[list[tuple[Item, float, float]]]:
    """[[(item, x of the piece's left end, y of its upper side)] for each sheet], filled row by row."""
    out, y = [[]], 0.0
    for i in range(0, len(items), PER_ROW):
        row = items[i : i + PER_ROW]
        height = max(OVER + t.thickness / scale + UNDER + len(info(t)) * LINE + AIR for t in row)
        if out[-1] and y + height > layout.AREA[1]:
            out.append([])
            y = 0.0
        out[-1] += [(t, LEFT + n * PITCH, y + OVER) for n, t in enumerate(row)]
        y += max(height, ROW)
    return [p for p in out if p]


def _diagonals(top: float, bottom: float, step: float) -> list:
    """Lines at 45 degrees in the strip, cut at the piece's ends. y is down."""
    high = bottom - top
    out = []
    for x in np.arange(step - high, PIECE, step):
        a, b = max(x, 0.0), min(x + high, PIECE)
        if b - a > 0.05:
            out.append(((a, bottom - (a - x)), (b, bottom - (b - x))))
    return out


def _batting(top: float, bottom: float, left: float, right: float) -> list:
    """The zigzag of soft insulation."""
    high = bottom - top
    if right - left < 1.0 or high < 0.4:
        return []
    n = max(1, round((right - left) / max(high * 0.35, 1.2)))
    xs = np.linspace(left, right, n + 1)
    points = [(x, top if i % 2 else bottom) for i, x in enumerate(xs)]
    return list(zip(points, points[1:]))


def _fill(layer: Layer, top: float, bottom: float, scale: float, spacing: float) -> tuple[list, list]:
    """(thin lines, studs)"""
    if layer.look == "CONCRETE":
        return _diagonals(top, bottom, 3.0), []
    if layer.look == "INSULATION":
        return _batting(top, bottom, 0.0, PIECE), []
    if layer.look == "STUDS":
        soft = re.search(r"ull|isoler|insul", layer.name.lower())
        studs, thin, at = [], [], 0.0
        if spacing:
            wide = STUD / scale
            for x in np.arange(spacing / scale / 2, PIECE - wide, spacing / scale):
                studs += [((x, top), (x, bottom)), ((x + wide, top), (x + wide, bottom))]
                studs += [((x, top), (x + wide, bottom)), ((x, bottom), (x + wide, top))]
                thin += _batting(top, bottom, at, x) if soft else []
                at = x + wide
        return thin + (_batting(top, bottom, at, PIECE) if soft else []), studs
    if layer.look == "WOOD" and bottom - top > 2.0:
        return [((0.0, y), (PIECE, y)) for y in np.arange(top + 1.0, bottom - 0.4, 1.0)], []
    return [], []


def sheet(page_items: list[tuple[Item, float, float]], scale: float) -> str:
    page = drawing.Page()

    def lines(segments, x, y, width):
        page.lines([((a[0], -a[1]), (b[0], -b[1])) for a, b in segments], x, y, width)

    for item, x, y in page_items:
        page.group("figure")
        high = item.thickness / scale
        at, inner = 0.0, []
        for layer in item.layers:
            below = at + layer.thickness / scale
            thin, studs = _fill(layer, at, below, scale, item.spacing)
            lines(thin, x, y, 0.09)
            lines(studs, x, y, drawing.THIN)
            inner.append(((0.0, below), (PIECE, below)))
            at = below
        lines(inner[:-1], x, y, drawing.THIN)
        lines([((0.0, 0.0), (PIECE, 0.0)), ((0.0, high), (PIECE, high))], x, y, 0.35)
        page.group("dimensions")
        page.dimension([-y - high, -y], x - 6.0, [number(item.thickness)], True)
        page.group("littera")
        middle = y + high / 2 + 0.36 * layout.TEXT
        page.text(item.littera or "?", x - 16.0, middle, "end", "#000000" if item.littera else drawing.RED, bold=True)
        page.group("info")
        for n, line in enumerate(info(item)):
            colour = drawing.RED if n == 0 and not item.littera else "#000000"
            page.text(line, x, y + high + UNDER + n * LINE, "start", colour, bold=n == 0)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode")
