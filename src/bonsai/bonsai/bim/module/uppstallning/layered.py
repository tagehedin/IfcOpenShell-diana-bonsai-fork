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

The look is that of the office's own sheets (A-43-4-001 and 002 of a housing project, 2027-01-02): three columns in
1:10, the mark with its fire and sound rating over the piece, its layers under it, and how much there is of each type in
a list of its own. The first layer is up: the outside of an outer wall, the finish of a floor. Every piece is equally
long on paper, at any scale. Steel studs stand as a symbol 450 apart unless the type says something else, as in
"GT 70/70 (600)"; timber studs are drawn only when it does."""

from __future__ import annotations

import functools
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

import bpy
import ifcopenshell.util.element as ue
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_standard, layer_colours
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.type_legend import logic as legend
from bonsai.bim.module.uppstallning import drawing, layout

KINDS = ("WALLS", "FLOORS", "CEILINGS")
CLASSES = {"WALLS": ("IfcWallType",), "FLOORS": ("IfcSlabType", "IfcCoveringType"), "CEILINGS": ("IfcCoveringType",)}
ELEMENTS = {"WALLS": "IfcWall", "FLOORS": "IfcSlab"}
PIECE = 130.0  # mm on paper
PITCH, LEFT, PER_ROW = 200.0, 68.88, 3  # LEFT: from the area's edge to the first piece
TOP, ROW = 30.0, 102.9  # the first piece under the area's edge, and the least distance between two rows
UNDER, AIR = 8.6, 12.0  # from the piece to its list's first line, and from a list to what stands under it
LINE = 4.895
TEXTS = 72.5  # from the piece's left end to its list
STUD = 45.0
APART, FIRST = 450.0, 183.0  # mm in the wall, between steel studs and to the first one
LARGE = 3.5  # the mark over a piece

GROUPS = {
    "YV": "YTTERVÄGGAR - UPPSTÄLLNING",
    "IV": "INNERVÄGGAR - UPPSTÄLLNING",
    "V": "ÖVRIGA VÄGGAR - UPPSTÄLLNING",
    "G": "GOLV OCH BJÄLKLAG - UPPSTÄLLNING",
    "T": "YTTERTAK - UPPSTÄLLNING",
    "UT": "UNDERTAK - UPPSTÄLLNING",
}
LISTS = {"YV": "YTTERVÄGG", "IV": "INNERVÄGG", "V": "VÄGG", "G": "GOLV", "T": "YTTERTAK", "UT": "UNDERTAK"}
PART = {"YV": 42, "T": 41, "G": 44}  # building part in the sheet's number, else 43
FIRST_NUMBER = {"V": 51, "UT": 71}  # where a group starts within its building part, else 1


@dataclass
class Layer:
    name: str
    thickness: float  # mm; 0: a membrane that only stands in the list
    look: str  # one of LOOKS or ""
    colour: str = ""  # #rrggbb, "": white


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
    length: float = 0.0  # m of all of them together, walls only
    area: float = 0.0  # m2 of all of them together, openings taken away
    notes: list[str] = field(default_factory=list)

    @property
    def thickness(self) -> float:
        return sum(l.thickness for l in self.layers)


def number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".").replace(".", ",")


LOOKS = (  # the first that fits is used
    ("STEEL", r"(stål|steel|metal).*(regel|reglar|stud)|(regel|reglar|stud).*(stål|steel|metal)"),
    ("STUDS", r"regel|reglar|\bstud"),
    ("INSULATION", r"insul|isoler|mineralull|stenull|glasull|cellplast|\beps\b|\bxps\b"),
    ("GYPSUM", r"gips|gypsum|plaster|våtrumsskiva|brandskiva"),
    ("CONCRETE", r"concrete|betong"),
    ("BOARDS", r"plywood|osb"),
    ("WOOD", r"wood|\bträ|trä\b|parkett"),
)


def whole(value: float) -> str:
    """A thickness in whole millimetres, a half rounded up."""
    return f"{int(value + 0.5 + 1e-6)}"


def look_of(name: str, category: str) -> str:
    text = f"{name} {category}".lower()
    return next((look for look, words in LOOKS if re.search(words, text)), "")


def _colour(material, look: str, thickness: float) -> str:
    """What the layer is filled with: what somebody has chosen for the material, else as the standard has it."""
    if material is None:
        return ""
    chosen = ue.get_pset(material, layer_colours.MATERIAL_PSET, layer_colours.MATERIAL_PROP)
    if isinstance(chosen, str) and chosen:
        return chosen.lower() if re.fullmatch(r"#[0-9a-fA-F]{6}", chosen) else ""
    if look not in ("STEEL", "BOARDS"):
        return ""
    return drawing_standard.colour_of(f"{number(thickness)} {material.Name}") or ""


def _layers(element_type, occurrences, scale: float) -> list[Layer]:
    for source in (element_type, *occurrences[:1]):  # some programs give only the walls themselves their layers
        material = ue.get_material(source, should_skip_usage=True)
        if material is not None and material.is_a("IfcMaterialLayerSet"):
            out = []
            for layer in material.MaterialLayers:
                name = (layer.Material and layer.Material.Name) or getattr(layer, "Name", None) or "-"
                category = getattr(layer.Material, "Category", None) or "" if layer.Material else ""
                thickness, look = round(float(layer.LayerThickness or 0.0) * scale, 2), look_of(name, category)
                out.append(Layer(name, thickness, look, _colour(layer.Material, look, thickness)))
            if any(layer.thickness for layer in out):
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


def _measured(file, kind: str, occurrences) -> tuple[float, float]:
    """(m, m2) of them together: from their own quantities, else from their shapes. Nothing here is turned over in the
    model, so a shape may be measured in its own coordinates."""
    from bonsai.bim.module.cost_estimate import measure, read

    scale, length, area, unknown = ifcopenshell.util.unit.calculate_unit_scale(file), 0.0, 0.0, []
    square = ifcopenshell.util.unit.calculate_unit_scale(file, "AREAUNIT")
    for e in occurrences:
        told = ue.get_pset(e, "Qto_WallBaseQuantities") if kind == "WALLS" else None
        if told and told.get("Length") and told.get("NetSideArea"):
            length, area = length + told["Length"] * scale, area + told["NetSideArea"] * square
        else:
            unknown.append(e)
    meshes, rest = [], unknown
    if file is tool.Ifc.get():  # what Blender shows already need not be worked out again
        meshes, rest = [], []
        for e in unknown:
            obj = tool.Ifc.get_object(e)
            mesh = getattr(obj, "data", None)
            if not isinstance(mesh, bpy.types.Mesh) or not mesh.polygons or obj.mode == "EDIT":
                rest.append(e)
                continue
            verts = np.empty(len(mesh.vertices) * 3, np.float32)
            mesh.vertices.foreach_get("co", verts)
            faces = np.empty(len(mesh.loop_triangles) * 3, np.int32)
            mesh.loop_triangles.foreach_get("vertices", faces)
            meshes.append((verts.reshape(-1, 3).astype(float), faces.reshape(-1, 3)))
    for verts, faces in (*meshes, *read.shapes(file, rest).values()):
        if kind == "WALLS":
            long, _wide, _high = measure.box(verts)
            sides, _sure = measure.wall_area(verts, faces)
            length, area = length + long, area + sides
        else:
            area += measure.top_area(verts, faces)
    return length, area


def gather(sources: list[tuple], kind: str, measure: bool = False) -> tuple[list[Item], list[str]]:
    """(one item for each type mark, what is not shown). The same type in several files is one, its counts added up.
    measure: how long and how large they are too, which takes a while in a large project."""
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
            if measure:
                item.length, item.area = _measured(file, kind, occurrences)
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
        alike = [i for _s, i in members if _signature(i) == signature]
        shown.length, shown.area = sum(i.length for i in alike), sum(i.area for i in alike)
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
    """What stands under a piece: its mark with its thickness, then its layers in the order they are drawn."""
    lines = [f"{item.littera or item.name} ({whole(item.thickness)})"]
    lines += [f"{number(l.thickness)} mm - {l.name}" if l.thickness else l.name for l in item.layers]
    room = PITCH - TEXTS - 24.0
    return [part for line in lines for part in layout.wrap(line, room, lambda t: drawing.measure(t, font=LETTERS))]


def pages(items: list[Item], scale: float) -> list[list[tuple[Item, float, float]]]:
    """[[(item, x of the piece's left end, y of its upper side)] for each sheet]. Filled column by column, as the
    office's sheets are, with the rows level across the columns."""
    left, out = list(items), []
    need = lambda t: t.thickness / scale + UNDER + len(info(t)) * LINE
    while left:
        for rows in range(max(1, int((layout.AREA[1] - TOP) // 40.0)), 0, -1):  # no row is lower than 40
            some = left[: rows * PER_ROW]
            high = [max(need(t) for t in some[r::rows]) for r in range(min(rows, len(some)))]
            tops = [TOP + sum(max(ROW, h + AIR + 10.0) for h in high[:r]) for r in range(len(high))]
            if rows == 1 or tops[-1] + high[-1] <= layout.AREA[1]:
                break
        out.append([(t, LEFT + (n // rows) * PITCH, tops[n % rows]) for n, t in enumerate(some)])
        left = left[len(some) :]
    return out


def _diagonals(top: float, bottom: float, step: float) -> list:
    """Lines at 45 degrees in the strip, cut at the piece's ends, step apart along it. y is down."""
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
    n = max(1, round((right - left) / max(high * 0.35, 1.4)))
    xs = np.linspace(left, right, n + 1)
    points = [(x, top if i % 2 else bottom) for i, x in enumerate(xs)]
    return list(zip(points, points[1:]))


@functools.cache
def _speckled() -> np.ndarray:
    """(n, 2, 2): short strokes in three directions over a square as wide as a piece."""
    speck, along, apart = 0.34, 3.05, 1.02
    out = []
    for angle in np.radians((0.0, 60.0, -60.0)):
        way = np.array((np.cos(angle), np.sin(angle)))
        across = np.array((-way[1], way[0]))
        k, n = np.meshgrid(np.arange(-2 * PIECE // apart, 2 * PIECE // apart), np.arange(-100, 100), indexing="ij")
        at = (k * apart)[..., None] * across + (n * along + k * along * 0.381)[..., None] * way
        both = np.stack((at, at + speck * way), axis=2).reshape(-1, 2, 2)
        out.append(both[((both >= 0.0) & (both <= PIECE)).all(axis=(1, 2))])
    return np.concatenate(out)


def _specks(top: float, bottom: float) -> list:
    """Gypsum. The pattern runs on from layer to layer."""
    there = _speckled()
    inside = (there[:, :, 1] >= top) & (there[:, :, 1] <= bottom)
    return [(tuple(a), tuple(b)) for a, b in there[inside.all(axis=1)]]


def _steel_stud(top: float, bottom: float, x: float, scale: float) -> list:
    """A thin channel with its back to the left."""
    d = (bottom - top) * scale
    half = [(34, 6), (34, 0), (20, 0), (17, 3), (14, 0), (0, 0), (0, 10), (3, 13)]
    within = [(32.5, 6), (32.5, 1.5), (20.7, 1.5), (17, 5.1), (13.4, 1.5), (1.5, 1.5), (1.5, 9.4), (4.5, 12.4)]
    if d < 30.0:
        return []
    out = []
    for line in (half, within):
        points = [*line, *((a, d - b) for a, b in reversed(line))]
        out.append([(x + a / scale, top + b / scale) for a, b in points])
    lines = [pair for points in out for pair in zip(points, points[1:])]
    return [*lines, (out[0][0], out[1][0]), (out[0][-1], out[1][-1])]


def _fill(layer: Layer, top: float, bottom: float, scale: float, spacing: float) -> tuple[list, list]:
    """(thin lines, studs)"""
    if layer.look == "CONCRETE":
        return _diagonals(top, bottom, 3.0), []
    if layer.look == "INSULATION":
        return _batting(top, bottom, 0.0, PIECE), []
    if layer.look == "BOARDS":
        return _diagonals(top, bottom, 2.12), []
    if layer.look == "GYPSUM":
        return _specks(top, bottom), []
    if layer.look == "STEEL":
        studs = []
        for x in np.arange(FIRST, PIECE * scale - 40.0, spacing or APART):
            studs += _steel_stud(top, bottom, x / scale, scale)
        return _diagonals(top, bottom, 2.83) if layer.colour == FULL else [], studs
    if layer.look == "STUDS":
        soft = re.search(r"ull|isoler|insul", layer.name.lower())
        studs, thin, at = [], [], 0.0
        if spacing:
            wide = STUD / scale
            for x in np.arange(FIRST / scale, PIECE - wide, spacing / scale):
                studs += [((x, top), (x, bottom)), ((x + wide, top), (x + wide, bottom))]
                studs += [((x, top), (x + wide, bottom)), ((x, bottom), (x + wide, top))]
                thin += _batting(top, bottom, at, x) if soft else []
                at = x + wide
        return thin + (_batting(top, bottom, at, PIECE) if soft else []), studs
    if layer.look == "WOOD" and bottom - top > 2.0:
        return [((0.0, y), (PIECE, y)) for y in np.arange(top + 1.0, bottom - 0.4, 1.0)], []
    return [], []


FULL = "#ffff80"  # a stud layer that is full of insulation in the standard's colours
LETTERS = drawing.LETTERS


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
            if below - at < 0.01:
                continue
            if layer.colour and layer.colour != "#ffffff":
                corners = [(0.0, -at), (PIECE, -at), (PIECE, -below), (0.0, -below), (0.0, -at)]
                page.fill([corners], x, y, layer.colour)
            thin, studs = _fill(layer, at, below, scale, item.spacing)
            lines(thin, x, y, 0.12)
            lines(studs, x, y, drawing.THIN)
            inner.append(((0.0, below), (PIECE, below)))
            at = below
        lines(inner[:-1], x, y, drawing.THIN)
        corners = [(0.0, 0.0), (PIECE, 0.0), (PIECE, high), (0.0, high)]
        lines(list(zip(corners, [*corners[1:], corners[0]])), x, y, drawing.THIN)
        page.group("dimensions")
        page.dimension([-y - high, -y], x - 11.27, [whole(item.thickness)], True, [x] * 2)
        page.group("littera")
        colour = "#000000" if item.littera else drawing.RED
        mark = f"LITTERA: {item.littera}" if item.littera else "SAKNAR LITTERA"
        page.text(mark, x - 18.6, y - 3.4, "start", colour, size=LARGE)
        end = x - 17.7 + drawing.measure(mark, LARGE, LETTERS)
        page.lines([((x - 19.5, 0.0), (end, 0.0))], 0.0, y - 2.66, 0.35)
        rating = f"Brandklass: {item.fire or '-'} / Ljudklass: {item.sound or '-'}"
        page.text(rating, end + 4.9, y - 3.4, "start")
        page.group("info")
        for n, line in enumerate(info(item)):
            base = y + high + UNDER + n * LINE
            page.text(line, x + TEXTS, base, "start")
            if n == 0:
                wide = drawing.measure(line, font=LETTERS)
                page.lines([((x + TEXTS, 0.0), (x + TEXTS + wide, 0.0))], 0.0, base + 0.7, drawing.MEDIUM)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode")


# ---------------------------------------------------------------- how much there is of each

LIST_ROW, LIST_HEAD, LIST_WIDTH = 4.79, 10.58, 99.86  # mm on paper
LIST_LEFT, LIST_TOP, LIST_HIGHEST, LIST_BOTTOM = 731.0, 176.4, 52.0, 300.0  # on the sheet, in the column for notes


def quantities(items: list[Item], group: str) -> tuple[str, float]:
    """(the picture of the list, its height)"""
    walls = group in ("YV", "IV", "V")
    decimal = lambda v: f"{v:.1f}".replace(".", ",")
    headings = ["LITTERA", "ANTAL", *(["LÄNGD (m)"] if walls else []), "AREA (m²)"]
    total = Item("TOTAL:", "", [], "", "", group, sum(i.count for i in items))
    total.length, total.area = sum(i.length for i in items), sum(i.area for i in items)
    rows = [
        [i.littera or i.name, str(i.count), *([decimal(i.length)] if walls else []), decimal(i.area) + " m²"]
        for i in (*items, total)
    ]
    high = LIST_HEAD + LIST_ROW * (2 + len(rows))
    page, wide = drawing.Page((LIST_WIDTH, high)), LIST_WIDTH / len(headings)
    page.group("table")
    say = lambda text, x, base, anchor: page.text(text, x, base, anchor, font=drawing.FONT)
    say(LISTS[group], LIST_WIDTH / 2, LIST_HEAD / 2 + 1.25, "middle")
    for n, heading in enumerate(headings):
        say(heading, (n + 0.5) * wide, LIST_HEAD + 3.6, "middle")
    for r, row in enumerate(rows):
        for n, text in enumerate(row):
            while len(text) > 3 and drawing.measure(text) > wide - 1.6:
                text = text[:-2] + "…"
            say(text, n * wide + 1.1, LIST_HEAD + LIST_ROW * (r + 2) + 3.6, "start")
    levels = [LIST_HEAD + LIST_ROW * r for r in range(2 + len(rows))]
    page.lines([((0.0, -y), (LIST_WIDTH, -y)) for y in levels], 0.0, 0.0, drawing.MEDIUM)
    page.lines([((n * wide, -LIST_HEAD), (n * wide, -high)) for n in range(1, len(headings))], 0.0, 0.0, drawing.MEDIUM)
    corners = [(0.0, 0.0), (LIST_WIDTH, 0.0), (LIST_WIDTH, -high), (0.0, -high)]
    page.lines(list(zip(corners, [*corners[1:], corners[0]])), 0.0, 0.0, 0.35)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode"), high


def list_middle(high: float) -> tuple[float, float]:
    """Where the list stands on the sheet: as on the office's sheets, higher up when it is long."""
    top = max(LIST_HIGHEST, min(LIST_TOP, LIST_BOTTOM - high))
    return LIST_LEFT + LIST_WIDTH / 2, top + high / 2
