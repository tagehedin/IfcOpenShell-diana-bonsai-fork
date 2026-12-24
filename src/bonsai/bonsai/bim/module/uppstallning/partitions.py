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
"""Curtain walls and glazed partitions on type sheets: one figure per design, every side of it unfolded. No bpy.

Our own are drawn from the settings they are built from, so every post, pane and door is exact. Those of other programs
have none: they are drawn from their shape, with the outer size only. Unlike doors, two designs with the same type
mark are both shown (a partition type is often used in many sizes) and the user is told.
A side is seen from where its doors open towards, else from the right of the line it was drawn along."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import numpy as np

from bonsai.bim.module.curtain_wall import logic as grid
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.uppstallning import drawing, layout
from bonsai.bim.module.uppstallning import gather as openings

KINDS = ("PARTITIONS",)
KIND = layout.Kind(160.0, 36.0, 8, 10.0)  # narrow cells: every figure takes as many as it needs
MM = 1.0 / layout.SCALE  # model mm -> mm on paper
NO_MARK = "Curtain walls without a type mark"
CUT = 1200.0  # the plan is cut here
BETWEEN = 24.0  # on paper, between two sides: room for the next one's heights
LEFT = 16.0  # and left of the first
AIR = 12.0  # between two figures
LINING, LEAF, BOTTOM = 40.0, 80.0, 150.0  # as curtain_wall.builder draws them
FRAME, FINE = drawing.MEDIUM, 0.09
WORDS = {
    "GLASS": "fält glas",
    "BLOCKS": "fält glasblock",
    "GRATING": "fält gallerdurk",
    "SOLID": "fält fyllning",
    "WINDOW": "fönster",
    "DOOR": "dörr",
    "SOLID_DOOR": "tät dörr",
    "DOUBLE_DOOR": "pardörr",
    "OPEN": "öppning",
}


@dataclass
class Side:
    """Millimetres in the model; x to the right as seen, up is positive. In plan the viewer stands below."""

    width: float
    height: float
    columns: list[float]
    rows: list[float]
    front: list = field(default_factory=list)
    fine: list = field(default_factory=list)
    plan: list = field(default_factory=list)


@dataclass
class Item:
    littera: str
    name: str
    sides: list[Side]
    signature: tuple
    contents: Counter
    psets: dict
    description: str = ""
    frame: str = ""
    count: int = 0
    walls: list = field(default_factory=list)

    @property
    def size(self) -> tuple[float, float]:
        return sum(s.width for s in self.sides), max(s.height for s in self.sides)


def _box(x0, z0, x1, z1) -> list:
    p = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
    return list(zip(p, p[1:] + p[:1]))


# ---------------------------------------------------------------- our own


def _leaves(part) -> list[tuple[float, float]]:
    lining = min(LINING, (part.s1 - part.s0) / 6)
    x0, x1 = part.s0 + lining, part.s1 - lining
    return [(x0, (x0 + x1) / 2), ((x0 + x1) / 2, x1)] if part.kind == "DOUBLE_DOOR" else [(x0, x1)]


def _door_front(part) -> list:
    lining = min(LINING, (part.s1 - part.s0) / 6)
    out = _box(part.s0 + lining, part.z0, part.s1 - lining, part.z1 - lining)
    for x0, x1 in _leaves(part):
        out += _box(x0, part.z0, x1, part.z1 - lining)
        if part.kind != "SOLID_DOOR":
            f, high = min(LEAF, (x1 - x0) / 4), part.z1 - lining - part.z0
            out += _box(x0 + f, part.z0 + min(BOTTOM, high / 4), x1 - f, part.z1 - lining - f)
    return out


def _swing(part, depth: float) -> list:
    """The open leaf and its arc. Which end has the hinges: as curtain_wall.builder._frame turns the door."""
    cell = part.cell or {}
    right = cell.get("side", "RIGHT") == "RIGHT"  # opens to the right of the line: down in plan
    y, way = (-depth / 2, -1.0) if right else (depth / 2, 1.0)
    leaves = _leaves(part)
    if len(leaves) == 2:
        hinges = [(leaves[0][0], 1.0, leaves[0]), (leaves[1][1], -1.0, leaves[1])]
    else:
        at_start = (cell.get("hand", "H") == "H") != right
        hinges = [(leaves[0][0], 1.0, leaves[0]) if at_start else (leaves[0][1], -1.0, leaves[0])]
    out = []
    for x, to, (x0, x1) in hinges:
        r = x1 - x0
        arc = [(x + to * r * math.sin(a), y + way * r * math.cos(a)) for a in np.linspace(0.0, math.pi / 2, 13)]
        out += [((x, y), arc[0]), *zip(arc, arc[1:])]
    return out


def _own_sides(lay: grid.Layout) -> list[Side]:
    out = []
    for seg, cols in enumerate(lay.cols):
        length = cols[-1]
        side = Side(length, lay.h, list(cols), list(lay.rows))
        origin, along = np.array(lay.pts[seg]), np.array(lay.dirs[seg])
        across = np.array((-along[1], along[0]))
        for part in lay.parts:
            corner = part.key.startswith("corner:")
            if corner:
                p = int(part.key.split(":")[1])
                n = len(lay.pts)
                if p == seg:
                    spans = [lay.post_range(seg, 0)]
                elif p == (seg + 1) % n:
                    spans = [lay.post_range(seg, len(cols) - 1)]
                else:
                    continue
            elif part.seg != seg:
                continue
            elif part.key.startswith("cell:"):
                spans = [(part.s0, part.s1)]
            else:
                spans = [(min(s), max(s)) for o in part.outlines if (s := [(np.array(q) - origin) @ along for q in o])]
            for s0, s1 in spans:
                if part.kind != "OPEN":
                    side.front += _box(s0, part.z0, s1, part.z1)
                if part.z0 <= CUT < part.z1 and part.kind != "OPEN" and part.kind not in grid.DOORS:
                    if corner:
                        flat = [(np.array(q) - origin) @ np.array((along, across)).T for q in part.outlines[0]]
                        side.plan += list(zip(flat, flat[1:] + flat[:1]))
                    else:
                        thin = part.kind in ("GLASS", "SOLID", "GRATING")
                        half = (min(lay.settings["glass_thickness"], lay.d) if thin else lay.d) / 2
                        side.plan += _box(s0, -half, s1, half)
            w, h = part.s1 - part.s0, part.z1 - part.z0
            if part.kind == "BLOCKS":
                blocks = grid.block_grid(w, h, lay.settings["block_size"], lay.settings["block_joint"])
                # one line per joint: two would be a blot in this scale
                half = lay.settings["block_joint"] / 2
                xs, zs = sorted({b[0] for b in blocks})[1:], sorted({b[1] for b in blocks})[1:]
                side.fine += [((part.s0 + x - half, part.z0), (part.s0 + x - half, part.z1)) for x in xs]
                side.fine += [((part.s0, part.z0 + z - half), (part.s1, part.z0 + z - half)) for z in zs]
            elif part.kind == "GRATING":
                bar = lay.settings["grating_bar"] / 2
                xs, zs = grid.grating_bars(w, h, lay.settings["grating_mesh"], lay.settings["grating_bar"])
                side.fine += [((part.s0 + x + bar, part.z0), (part.s0 + x + bar, part.z1)) for x in xs]
                side.fine += [((part.s0, part.z0 + z + bar), (part.s1, part.z0 + z + bar)) for z in zs]
            elif part.kind in grid.DOORS:
                side.front += _door_front(part)
                side.plan += _swing(part, lay.d)
            elif part.kind == "WINDOW":
                f = min(LINING, w / 6, h / 6)
                side.front += _box(part.s0 + f, part.z0 + f, part.s1 - f, part.z1 - f)
        out.append(side)
    return out


def _turned(side: Side) -> Side:
    """The same side seen from behind."""

    def flip(lines, y):
        return [tuple((side.width - p[0], y * p[1]) for p in line) for line in lines]

    columns = [side.width - c for c in reversed(side.columns)]
    return Side(
        side.width, side.height, columns, side.rows, flip(side.front, 1), flip(side.fine, 1), flip(side.plan, -1)
    )


def _own(wall, data: dict, mirror: bool) -> tuple[list[Side], Counter, str]:
    if mirror:
        from bonsai.bim.module.curtain_wall import mirrored

        data = mirrored.wall_data({**data, "cells": data.get("cells") or []})
    lay = grid.Layout(data["settings"], data["path"], bool(data.get("closed")), data.get("cells") or [])
    ways = Counter((p.cell or {}).get("side", "RIGHT") for p in lay.parts if p.kind in grid.DOORS)
    sides = _own_sides(lay)
    if ways["LEFT"] > ways["RIGHT"]:
        sides = [_turned(s) for s in reversed(sides)]
    contents = Counter(p.kind for p in lay.parts if p.key.startswith("cell:"))
    s = lay.settings
    return sides, contents, f"{s['frame_material']} {s['frame_width']:g} x {s['frame_depth']:g}"


# ---------------------------------------------------------------- from other programs


def _triangles(wall) -> np.ndarray:
    """The wall and all its parts in the wall's own frame, metres."""
    settings = ifcopenshell.geom.settings()
    scale = ifcopenshell.util.unit.calculate_unit_scale(wall.file)
    place = ifcopenshell.util.placement.get_local_placement(wall.ObjectPlacement)
    place[:3, 3] *= scale
    back = np.linalg.inv(place)
    out = []
    for element in (wall, *ue.get_decomposition(wall)):
        if not getattr(element, "Representation", None) or element.is_a("IfcOpeningElement"):
            continue
        try:
            shape = ifcopenshell.geom.create_shape(settings, element)
        except RuntimeError:
            continue
        points = np.array(shape.geometry.verts, float).reshape(-1, 3)
        faces = np.array(shape.geometry.faces, np.int64).reshape(-1, 3)
        matrix = back @ np.array(shape.transformation.matrix, float).reshape(4, 4, order="F")
        if len(faces):
            out.append((points @ matrix[:3, :3].T + matrix[:3, 3])[faces])
    return np.concatenate(out) if out else np.zeros((0, 3, 3))


def _foreign(wall, mirror: bool) -> list[Side]:
    from bonsai.bim.module.cad2 import drawing_view
    from bonsai.bim.module.uppstallning import figure

    triangles = _triangles(wall)
    if not len(triangles):
        return []
    flat = triangles.reshape(-1, 3)
    # its long direction becomes x
    middle = flat[:, :2].mean(0)
    _u, _s, axes = np.linalg.svd(np.cov((flat[:, :2] - middle).T))
    x = axes[0] * (1.0 if axes[0][0] + 1e-6 * axes[0][1] >= 0 else -1.0)
    turn = np.array(((x[0], x[1], 0.0), (-x[1], x[0], 0.0), (0.0, 0.0, 1.0)))
    flat = flat @ turn.T
    if mirror:
        flat = flat * (1.0, -1.0, 1.0)
    low, high = flat.min(0), flat.max(0)
    flat = flat - (low[0], (low[1] + high[1]) / 2, low[2])
    points, index = np.unique(flat.round(5), axis=0, return_inverse=True)
    faces = index.reshape(-1, 3)
    faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])]
    if mirror:
        faces = faces[:, ::-1]
    edges, _e = drawing_view.feature_edges(points, faces, np.zeros(len(faces), np.int64), np.array((0.0, 1.0, 0.0)))
    seen = figure._Depth(points[faces]).visible_parts(edges)[:, :, (0, 2)] * 1000.0
    width, height = (high[0] - low[0]) * 1000.0, (high[2] - low[2]) * 1000.0
    deep = (high[1] - low[1]) * 500.0
    side = Side(width, height, [0.0, width], [0.0, height], list(seen))
    side.plan = _box(0.0, -deep, width, deep)
    return [side]


# ---------------------------------------------------------------- which there are


def _signature(sides: list[Side], frame: str) -> tuple:
    def lines(all_):
        return tuple(sorted(tuple(round(float(v)) for p in line for v in p) for line in all_))

    return (frame, *((round(s.width), round(s.height), lines(s.front), lines(s.fine), lines(s.plan)) for s in sides))


def _in_use(file) -> list:
    from bonsai.bim.module.status import status

    cache: dict = {}
    out = []
    for wall in file.by_type("IfcCurtainWall"):
        whole = ue.get_aggregate(wall)
        if whole is not None and whole.is_a("IfcCurtainWall"):
            continue
        if status.effective_status(wall, cache) != "DEMOLISH":
            out.append(wall)
    return out


def unmarked_note(items: list[Item]) -> str:
    return f"{NO_MARK}: " + ", ".join(i.name for i in items[:3]) + (" ..." if len(items) > 3 else "")


def gather(sources: list[tuple]) -> tuple[list[Item], list[str]]:
    """([one per design], what the user should know). sources as for doors: (name, file, mirrored)"""
    import json

    items: dict[tuple, Item] = {}
    notes: list[str] = []
    empty: Counter = Counter()
    for source, file, *mirrored in sources:
        mirror = any(mirrored)
        for wall in _in_use(file):
            element_type = ue.get_type(wall)
            data = ue.get_pset(wall, "AS_Glasparti", "Data")
            contents, frame = Counter(), ""
            try:
                data = json.loads(data) if data else None
                if data and data.get("path"):
                    sides, contents, frame = _own(wall, data, mirror)
                else:
                    sides = _foreign(wall, mirror)
            except (grid.LayoutError, ValueError, KeyError, TypeError) as e:
                notes.append(f"{wall.Name or 'Curtain wall'} in {source} could not be read: {e}")
                continue
            if not sides:
                empty[source] += 1
                continue
            marks = (littera_logic.littera_of(e) for e in (element_type, wall) if e is not None)
            littera = next((m for m in marks if m), "")
            key = littera, _signature(sides, frame)
            if key not in items:
                psets = {**ue.get_psets(wall)}
                for name, values in (ue.get_psets(element_type) if element_type else {}).items():
                    psets[name] = {**values, **psets.get(name, {})}
                name = (element_type.Name if element_type else None) or wall.Name or "-"
                described = (element_type.Description if element_type else None) or wall.Description or ""
                items[key] = Item(littera, name, sides, key[1], contents, psets, described, frame)
            items[key].count += 1
            items[key].walls.append(wall)
    notes += [f"Curtain walls without a shape in {s}, not shown: {n}" for s, n in empty.items()]
    for littera, n in Counter(i.littera for i in items.values()).items():
        if littera and n > 1:
            notes.append(f"{littera}: {n} different designs have this type mark, all are shown")
    if without := [i for i in items.values() if not i.littera]:
        notes.append(unmarked_note(without))
    order = sorted(items.values(), key=lambda i: (layout.natural_key(i.littera or "~"), i.name, -i.size[0]))
    return order, notes


# ---------------------------------------------------------------- the paper


@dataclass
class Figure:
    """What layout.arrange needs to know, mm on paper."""

    item: Item
    width: float
    top: float
    plan_up: float
    plan_down: float


def figure_of(item: Item) -> Figure:
    width = LEFT + sum(s.width * MM for s in item.sides) + BETWEEN * (len(item.sides) - 1)
    ys = [p[1] * MM for s in item.sides for line in s.plan for p in line] or [0.0]
    # the whole figure is centred with its heights, so nothing reaches into the next one
    return Figure(item, width + AIR, item.size[1] * MM + 8.0, max(0.0, max(ys)), max(0.0, -min(ys)))


COLUMNS = (
    ("Type", 90.0, ()),
    ("Littera", 20.0, ()),
    ("Antal", 14.0, ()),
    ("Bredd", 18.0, ()),
    ("Höjd", 16.0, ()),
    ("Stomme", 44.0, ("Stomme",)),
    ("Innehåll", 80.0, ("Innehåll",)),
    ("Glas", 50.0, ("Glas", "GlazingType")),
    ("U-värde", 18.0, ("U-värde", "ThermalTransmittance")),
    ("Ljudklass", 26.0, ("Ljudklass", "AcousticRating")),
    ("Brandklass", 26.0, ("Brandklass", "FireRating")),
    ("Skyddsklass", 26.0, ("Skyddsklass", "SecurityRating")),
    ("Övrigt", 90.0, ("Övrigt",)),
)


def values(item: Item) -> list[str]:
    parts = [f"{n} {WORDS.get(k, k.lower())}" for k, n in sorted(item.contents.items(), key=lambda kv: -kv[1])]
    known = {
        "Type": item.name,
        "Littera": item.littera,
        "Antal": str(item.count),
        "Bredd": " + ".join(f"{s.width:.0f}" for s in item.sides),
        "Höjd": f"{item.size[1]:.0f}",
        "Stomme": item.frame,
        "Innehåll": ", ".join(parts),
        "Övrigt": item.description,
    }
    from bonsai.bim.module.uppstallning import choices

    out = []
    for heading, _w, names in choices.columns("PARTITIONS"):
        found = (openings.text_of(p[n]) for n in names for p in item.psets.values() if p.get(n) not in (None, ""))
        out.append(next(found, "") or known.get(heading, ""))
    return out


def _rows(items: list[Item]) -> tuple[list[float], list[list[list[str]]]]:
    cells = [values(i) for i in items]
    from bonsai.bim.module.uppstallning import choices

    columns = [(h, w) for h, w, _n in choices.columns("PARTITIONS")]
    widths = layout.column_widths(columns, cells, drawing.measure)
    rows = [[h for h, _w in columns], *cells]
    return widths, [[layout.wrap(t, w - 1.9, drawing.measure) for t, w in zip(row, widths)] for row in rows]


def pages(figures: list[Figure]) -> list[list[layout.Row]]:
    return layout.arrange(KIND, figures, lambda mine: drawing.table_height(_rows([f.item for f in mine])[1]))


def _scaled(lines) -> list:
    return [((a[0] * MM, a[1] * MM), (b[0] * MM, b[1] * MM)) for a, b in lines]


def _chain(page, stops: list[float], x: float, y: float, vertical: bool) -> None:
    """Sizes between the lines of the grid. y: up. A bay too narrow for its number gets it on end."""
    paper = [s * MM for s in stops]
    texts = [f"{b - a:.0f}" for a, b in zip(stops, stops[1:])]
    if vertical:
        page.dimension([y + p for p in paper], x, texts, True)
        return
    fits = [drawing.measure(t) + 0.6 <= b - a for t, a, b in zip(texts, paper, paper[1:])]
    page.dimension([x + p for p in paper], y, [t if ok else "" for t, ok in zip(texts, fits)], False)
    for text, ok, a, b in zip(texts, fits, paper, paper[1:]):
        if not ok and b - a > layout.TEXT * 0.8:
            page.text(text, x + (a + b) / 2 + 0.9, -y - 0.9, "start", turn=True)


def _figure(page, f: Figure, middle: float, row: layout.Row) -> None:
    item, floor = f.item, row.floor
    x = middle - (f.width - AIR) / 2 + LEFT
    for side in item.sides:
        page.group("figure")
        page.lines(_scaled(side.fine), x, floor, FINE)
        page.lines(_scaled(side.front), x, floor, FRAME)
        page.lines(_scaled(side.plan), x, floor + row.plan, FRAME)
        page.group("dimensions")
        high = side.height * MM - floor
        if len(side.columns) > 2:
            _chain(page, side.columns, x, high + 3.2, False)
        _chain(page, [0.0, side.width], x, high + 8.4, False)
        if len(side.rows) > 2:
            _chain(page, side.rows, x - 4.0, -floor, True)
        _chain(page, [0.0, side.height], x - 9.0, -floor, True)
        x += side.width * MM + BETWEEN
    page.group("littera")
    text = item.littera or "SAKNAR LITTERA"
    colour = "#000000" if item.littera else drawing.RED
    page.text(text, middle + LEFT / 2, floor - row.littera + 0.36 * layout.TEXT, colour=colour)


def sheet(rows: list[layout.Row]) -> str:
    page = drawing.Page()
    for row in rows:
        for f, x in zip(row.figures, row.x):
            _figure(page, f, x, row)
        page.group("floor")
        x0, x1 = row.cells[0][0], sum(row.cells[-1])
        page.lines([((x0, 0.0), (x1, 0.0))], 0, row.floor, drawing.THICK)
        page.group("table")
        drawing.table(page, row.floor + row.table, *_rows([f.item for f in row.figures]))
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode")
