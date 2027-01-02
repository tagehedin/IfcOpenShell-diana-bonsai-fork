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
    "IfcValve",
)
LIGHTS = ("IfcLightFixture",)
OLD_TYPES = ("IfcSanitaryTerminalType", "IfcElectricApplianceType")  # IFC2X3 says it on the type only
TAPS = ("FAUCET", "MIXING")  # of the valves, what is seen in a room
LOOSE = {"CHAIR", "TABLE", "BED", "DESK", "SOFA", "PLANT", "RUG"}
NEAR = 4.0  # metres from an element's own point to its middle, at most

# what is not a property. The headings are on the drawing, so in Swedish
KNOWN = {
    "#nr": ("Littera", "Letters in the views"),
    "#littera": ("Typ", "Type mark"),
    "#namn": ("Benämning", "Name of the type"),
    "#antal": ("Antal", "Count"),
    "#text": ("Anmärkning", "Description"),
    "#fil": ("Fil", "Linked model"),
}
DEFAULT = [
    ["Littera", "#nr"],
    ["Benämning", "#namn"],
    ["Antal", "#antal"],
    ["Fabrikat", "Manufacturer"],
    ["Material", "Material"],
    ["Anmärkning", "#text"],
]
WIDEST = 60.0  # mm for one column
COLUMN = 92.0  # mm, the texts to the right on a sheet


LAUNDRY = 400.0  # mm: a worktop, not a shelf, from this depth

# the letters the office writes on its views, by what a piece is: our own kinds, then the IFC's
CODES = {
    "WC": "WC", "BASIN": "TS", "SHOWER_CORNER": "DV", "SHOWER_MIXER": "DB", "MIRROR_CABINET": "SS", "TOWEL_RAIL": "HT",
    "PAPER_HOLDER": "TP", "COAT_SHELF": "KH", "WALL_SHELF": "HY", "TV": "TV", "TV_STAND": "TV",
}  # fmt: skip
IFC_CODES = {
    "TOILETPAN": "WC", "WCSEAT": "WC", "WASHHANDBASIN": "TS", "SHOWER": "DU", "BATH": "BK", "BIDET": "BI", "SINK": "HO",
    "URINAL": "UR", "MIRROR": "SP", "WASHINGMACHINE": "TM", "TUMBLEDRYER": "TT", "DISHWASHER": "DM", "FREEZER": "F",
    "REFRIGERATOR": "K", "FRIDGE_FREEZER": "K/F", "MICROWAVE": "M", "ELECTRICCOOKER": "SP", "HANDDRYER": "HA",
    "GRABRAIL": "AS", "SOAPDISPENSER": "TA", "WASTEBIN": "PK",
}  # fmt: skip


@dataclass
class Piece:
    element: object
    source: str
    verts: np.ndarray  # in the 3D view
    faces: np.ndarray
    back: np.ndarray | None = None  # the way to the wall it is made to stand against, for the office's own pieces
    matrix: np.ndarray | None = None  # its own axes in the 3D view
    code: str = ""

    @property
    def base(self) -> float:
        """The height of its own point."""
        return float(self.matrix[2, 3])

    @property
    def loose(self) -> bool:
        return (ue.get_predefined_type(self.element) or "").upper() in LOOSE

    @property
    def middle(self) -> np.ndarray:
        return (self.verts.min(0) + self.verts.max(0)) / 2

    @property
    def type(self):
        return ue.get_type(self.element) or self.element

    @property
    def data(self) -> dict:
        """What our own tools know about it, "" when somebody else has made it."""
        from bonsai.bim.module.cabinets import builder as cabinets
        from bonsai.bim.module.furniture import builder as furniture

        return furniture.data_of(self.type) or cabinets.data_of(self.type) or {}


@dataclass
class Row:
    code: str
    values: list[str]
    pieces: list[Piece] = field(default_factory=list)


def _wanted(element, loose: bool) -> bool:
    if not loose and (ue.get_predefined_type(element) or "").upper() in LOOSE:
        return False
    return not element.is_a("IfcValve") or (ue.get_predefined_type(element) or "").upper() in TAPS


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
    is_near = lambda x, y: np.any((x > reach[:, 0] - NEAR) & (y > reach[:, 1] - NEAR) & (x < reach[:, 2] + NEAR) & (y < reach[:, 3] + NEAR))  # fmt: skip
    file = tool.Ifc.get()
    scale = ifcopenshell.util.unit.calculate_unit_scale(file)
    near = {}
    for e in _elements(file, loose, lights):
        obj = tool.Ifc.get_object(e)
        if obj is not None and e.ObjectPlacement is not None and is_near(*obj.matrix_world.translation[:2]):
            near[e.id()] = e, np.array(obj.matrix_world)
    # from the IFC and not from Blender, where an open plan shows them as flat symbols
    shapes = rooms_core.build_shapes(file, [e for e, _m in near.values()])
    for i, (e, world) in near.items():
        if (shape := shapes.get(i)) is None:
            continue
        own = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement).astype(float)
        own[:3, 3] *= scale
        to_view = world @ np.linalg.inv(own)
        out.append(_piece(e, "", shape, to_view, world))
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
            own = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement).astype(float)
            own[:3, 3] *= scale
            world = to_view @ own
            if is_near(*world[:2, 3]):
                near.append((e, world))
        shapes = rooms_core.build_shapes(file, [e for e, _w in near])
        for e, world in near:
            if (shape := shapes.get(e.id())) is not None:
                out.append(_piece(e, place.name, shape, to_view, world))
    return out, problems


@dataclass
class Door:
    element: object
    source: str
    matrix: np.ndarray  # its own axes in the 3D view: along the wall, to the side it opens to, up
    width: float
    faces: tuple[float, float]  # of its wall, along the second axis

    @property
    def has_mark(self) -> bool:
        return bool(littera_logic.littera_of(ue.get_type(self.element) or self.element))


def doors(boxes: list[tuple], with_links: bool) -> list[Door]:
    """The doors in or near the rooms."""
    files = [(tool.Ifc.get(), "", None)]
    for place in linked.placements() if with_links else ():
        try:
            file = linked.open_file(place.path, "IFCDOOR|IFCDOORSTANDARDCASE")
        except (OSError, RuntimeError):
            continue  # said already, when the furniture was read
        if file is not None:
            files.append((file, place.name, linked.to_view(place, file)))
    reach = np.array(boxes, float)
    out = []
    for file, source, to_view in files:
        scale = ifcopenshell.util.unit.calculate_unit_scale(file)
        for e in file.by_type("IfcDoor"):
            if e.ObjectPlacement is None:
                continue
            obj = tool.Ifc.get_object(e) if to_view is None else None
            if to_view is None and obj is None:
                continue
            m = ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement).astype(float)
            m[:3, 3] *= scale
            m = np.array(obj.matrix_world) if obj is not None else to_view @ m
            x, y = m[:2, 3]
            if np.any((x > reach[:, 0] - 2) & (y > reach[:, 1] - 2) & (x < reach[:, 2] + 2) & (y < reach[:, 3] + 2)):
                out.append(Door(e, source, m, (e.OverallWidth or 900.0 / 1000 / scale) * scale, _faces(e, m)))
    return out


def _faces(door, matrix: np.ndarray) -> tuple[float, float]:
    wall = ue.get_voided_element(filled) if (filled := ue.get_filled_void(door)) else None
    obj = tool.Ifc.get_object(wall) if wall is not None and wall.file == tool.Ifc.get() else None
    if obj is None or not len(obj.bound_box):
        return 0.0, 0.1
    corners = np.array([(*obj.matrix_world @ Vector(c), 1.0) for c in obj.bound_box]) @ np.linalg.inv(matrix).T
    low, high = float(corners[:, 1].min()), float(corners[:, 1].max())
    return (low, high) if high - low < 0.8 else (0.0, 0.1)  # a wall that isn't straight says nothing


def _piece(element, source: str, shape: dict, to_view: np.ndarray, world: np.ndarray) -> Piece:
    verts = shape["verts"] @ to_view[:3, :3].T + to_view[:3, 3]
    piece = Piece(element, source, verts, np.asarray(shape["faces"]), matrix=world)
    if piece.data:
        piece.back = world[:2, 1] / max(float(np.linalg.norm(world[:2, 1])), 1e-9)
    return piece


def level_of(piece: Piece, floor: float) -> float | None:
    """How high it hangs, metres over the floor, measured where the office measures it: the rim of a basin, the upper
    side of a worktop, the middle of a paper holder and a mixer, else its underside. None when it stands on the floor."""
    low, high = float(piece.verts[:, 2].min()) - floor, float(piece.verts[:, 2].max()) - floor
    if low < 0.06:
        return None
    data = piece.data
    kind = data.get("kind") or (ue.get_predefined_type(piece.element) or "").upper()
    if kind == "BASIN":
        return piece.base - floor + data["height"] / 1000
    if kind == "WASHHANDBASIN" or (kind in ("WALL_SHELF", "SHELF") and _depth(piece) >= LAUNDRY / 1000):
        return high
    if kind == "SHOWER_MIXER":
        return low + 0.03
    if kind in ("PAPER_HOLDER", "PAPERHOLDER"):
        return (low + high) / 2
    return low


def part_of(piece: Piece) -> str:
    """Which part of a row of cabinets it is: BASE, WALL, TALL, WORKTOP, or "" when it is none."""
    from bonsai.bim.module.cabinets import builder, logic

    if kind := logic.KINDS.get(piece.data.get("kind")):
        return {"WARDROBE": "TALL"}.get(kind[0], kind[0])
    loose = ue.get_pset(piece.element, builder.PSET, builder.PART)
    if loose == "FILLER":
        return "TALL" if np.ptp(piece.verts[:, 2]) > 1.5 else "BASE"
    return "WORKTOP" if loose == "WORKTOP" else ""


def _depth(piece: Piece) -> float:
    return piece.data.get("depth", 1000 * min(np.ptp(piece.verts[:, :2], axis=0))) / 1000


def _own_code(piece: Piece) -> str:
    """Typed on its card, else its type mark, else what the office calls such a thing."""
    from bonsai.bim.module.cabinets import logic as cabinets
    from bonsai.bim.module.furniture import logic as furniture

    data = piece.data
    kind, wide = data.get("kind", ""), round(data.get("width", 0.0) / 100)
    is_cabinet = kind in cabinets.KINDS
    if data and (letter := (cabinets if is_cabinet else furniture).letter_of(data)):
        return letter
    if mark := littera_logic.littera_of(piece.type):
        return mark
    if is_cabinet:
        fronts = max(len(cabinets.KINDS[kind][3]) - 1, 0)
        doors = 2 if kind in ("WALL_DOUBLE", "SINK_BOWLS") else 1
        usual = {
            "ABOVE_FRIDGE": "ÖS",
            "HOOD": "FL",
            "OVEN_HOB": "BU",
            "BASE_OVEN": "BU",
            "SINK": f"DB{wide}",
            "SINK_BOWLS": f"DB{wide}",
        }
        return usual.get(kind) or {"BASE": f"B{wide}{fronts}", "WALL": f"V{wide}{doors}", "TALL": f"H{wide}"}.get(cabinets.KINDS[kind][0], "")  # fmt: skip
    if part_of(piece) in ("BASE", "TALL"):  # of the loose pieces, a filler; a thin panel has no letter
        return "P" if float(np.ptp(piece.verts[:, :2] @ piece.matrix[:2, 0])) > 0.04 else ""
    if kind == "WALL_SHELF" and data["depth"] >= LAUNDRY:
        return "BS"
    if kind == "HOOKS":
        return f"HK{max(2, round(data['width'] / 65))}"
    return CODES.get(kind) or IFC_CODES.get((ue.get_predefined_type(piece.element) or "").upper(), "")


def give_codes(found: list[Piece], wet: set[int], known: dict[str, str]) -> dict[str, str]:
    """Writes each piece's letters. Two types that would get the same ones are told apart: TS, TS2. known: {type:
    letters} that the project's sheets have already, which stay; returned with the new ones. wet: which pieces stand in a
    wet room, where a wall cabinet is VS, as on the office's sheets."""
    known, usual = dict(known), {}
    for i, p in enumerate(found):
        p.code = _own_code(p)
        typed = "letter" in p.data or bool(littera_logic.littera_of(p.type))
        if i in wet and p.data.get("kind") in ("WALL", "WALL_DOUBLE") and not typed:
            p.code = "VS"
        if p.code and not typed:
            usual.setdefault(p.code, {}).setdefault(getattr(p.type, "GlobalId", str(p.type.id())), []).append(p)
    for code, types in usual.items():
        dash = "-" if code[-1].isdigit() else ""  # V61-2, and not V612
        mine = re.compile(re.escape(code) + (rf"({dash}\d+)?" if dash else r"\d*"))
        taken = {v for v in known.values() if mine.fullmatch(v)}
        # the widest first, the first time
        for key, pieces in sorted(
            types.items(), key=lambda t: (-t[1][0].data.get("width", 0.0), _name(t[1][0].element))
        ):
            there = known.get(key, "")
            if not mine.fullmatch(there):
                there = next(c for n in range(1, 10000) if (c := code + (f"{dash}{n}" if n > 1 else "")) not in taken)
                known[key] = there
                taken.add(there)
            for p in pieces:
                p.code = there
    return known


def _back_of_row(piece: Piece, cabinets: list[Piece]) -> np.ndarray | None:
    """A worktop, a filler and an end panel have no back of their own: they belong to the cabinets they touch."""
    low, high = piece.verts.min(0) - 0.03, piece.verts.max(0) + 0.03
    votes: list[list] = []  # [back, how much they touch]
    for c in cabinets:
        shared = np.minimum(high, c.verts.max(0)) - np.maximum(low, c.verts.min(0))
        if shared.min() <= 0:
            continue
        for v in votes:
            if float(v[0] @ c.back) > 0.99:
                v[1] += float(np.sort(shared)[1:].prod())
                break
        else:
            votes.append([c.back, float(np.sort(shared)[1:].prod())])
    return max(votes, key=lambda v: v[1])[0] if votes else None


def in_room(room: dict, found: list[Piece]) -> list[Piece]:
    from bonsai.bim.module.cabinets import builder

    inside = _inside(room, found)
    cabinets = [p for p in inside if p.back is not None and part_of(p)]
    for p in inside:
        if p.back is None and ue.get_pset(p.element, builder.PSET, builder.PART):
            p.back = _back_of_row(p, cabinets)
    return inside


def _inside(room: dict, found: list[Piece]) -> list[Piece]:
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
        what = piece.code, _name(piece.element)
        groups.setdefault((what, key), []).append(piece)
    out = []
    order = sorted(
        groups, key=lambda k: (k[0][0] == "", layout.natural_key(k[0][0]), layout.natural_key(k[0][1]), k[1])
    )
    for group in order:
        special = {"#nr": group[0][0], "#antal": str(len(groups[group]))}
        values = [special.get(source, v) for (_h, source), v in zip(columns, group[1])]
        out.append(Row(group[0][0], values, groups[group]))
    return out


def letters(found: list[Piece]) -> dict[str, str]:
    """{letters: what they stand for}, for the list on the sheet."""
    out = {}
    for piece in found:
        if piece.code:
            said = getattr(piece.type, "Description", None) or piece.element.Description or ""
            out.setdefault(piece.code, said.strip() or _name(piece.element))
    return out


def letters_list(found: dict[str, str]) -> tuple[str, tuple[float, float]]:
    """What the letters in the views stand for, as in the column of texts on the office's sheets: (SVG, its size)."""
    size, font, line = layout.TEXT, drawing.LETTERS, 4.9
    wide = lambda text: drawing.measure(text, size, font)
    at = max(10.0, max(map(wide, found), default=0.0) + 2.5)
    lines = [
        (code if n == 0 else "", words)
        for code, text in sorted(found.items(), key=lambda f: layout.natural_key(f[0]))
        for n, words in enumerate(layout.wrap(text, COLUMN - at, wide))
    ]
    high = 15.0 + line * len(lines)
    page = drawing.Page((COLUMN, high))
    page.group("text")
    page.text("INREDNING, LITTERA", 0.0, 5.6, "start", size=5.0, font=font)
    for n, (code, words) in enumerate(lines):
        if code:
            page.text(code, 0.0, 16.0 + line * n, "start", size=size, font=font)
        page.text(words, at, 16.0 + line * n, "start", size=size, font=font)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode"), (COLUMN, high)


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
