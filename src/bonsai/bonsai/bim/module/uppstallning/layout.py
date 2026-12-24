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
"""Where everything sits on a door or window sheet, and what goes on which sheet. Pure functions, no bpy, no IFC.

The rules are the office's own, from its Revit tool (functional specification 2026-12-23): one figure per littera, a
sheet never mixes two groups, figures and table in the same order, the first floor line at the same height on every
sheet, and never anything on top of anything else: a tall figure moves the row down, or the row goes to the next sheet.
All lengths are millimetres on paper; y counts downwards from the top of the drawing area.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SCALE = 50.0
SHEET = (841.0, 594.0)
ORIGIN = (20.0, 10.0)  # the drawing area's corner on the sheet
AREA = (706.0, 544.0)  # up to the right column (title block, notes) and down to the scale bar
GRID_LEFT, GRID_WIDTH = 10.0, 700.0
TABLE_LEFT, TABLE_WIDTH = 15.0, 686.0
FIRST_FLOOR = 79.3  # the first row's floor line
AIR = 5.0
TOP_AIR = 0.5  # the area already starts 10 mm inside the frame's edge
PLAN_TOP = 18.0  # the highest thing in plan, under the floor line
LITTERA = 65.1  # the littera's middle over the floor line
LITTERA_OVER = 18.0  # and at least this much over the highest figure
TEXT = 2.5

GROUP_ORDER = (
    "YD YDS YDT YDA YPO YPOM YGP YGPA YGPS YGPT YJ YJR D DS DT DA FD PO POM GP GPA GPS GPT J JR VR VRM "
    "F FO FF FL TF LU LUI LUR LURT LUT LUB YLU YLUI GR YGR GF"
).split()
NO_LITTERA = "(utan littera)"
REMARKS = "Övrigt"  # the column that takes the room left over


@dataclass(frozen=True)
class Kind:
    pitch: float
    table: float  # the table's top under the floor line, at least
    per_row: int
    cell: float  # 0: after the widest figure


DOORS = Kind(204.0, 50.0, 10, 70.0)
WINDOWS = Kind(160.0, 36.0, 5, 0.0)


@dataclass
class Row:
    figures: list
    x: list[float]  # each figure's middle
    littera: float  # over the floor line
    plan: float  # the outside face of the wall in plan, under the floor line
    table: float  # the table's top, under the floor line
    floor: float = 0.0
    bottom: float = 0.0
    cells: list[tuple[float, float]] = field(default_factory=list)


def natural_key(text: str) -> tuple:
    """D2, D9, D10"""
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", text or "") if p)


def group_of(littera: str) -> str:
    """The BIP code: one drawing for each (Martin 2026-12-23). All letters before the first digit, since the longest
    known code would turn BD10 into B."""
    letters = re.match(r"[^\W\d_]+", littera or "")
    if not letters:
        return NO_LITTERA
    return letters.group().upper()


def group_key(group: str) -> tuple:
    if group == NO_LITTERA:
        return 3, 0, ""
    return (0, GROUP_ORDER.index(group), "") if group in GROUP_ORDER else (2, 0, group)


def cell_width(kind: Kind, widths: list[float]) -> float:
    if kind.cell:
        return kind.cell
    return max(5.0 * -(-(max(widths, default=0.0) + 20.0) // 5.0), 40.0)


def split_rows(kind: Kind, widths: list[float]) -> list[list[tuple[int, float, float]]]:
    """[[(figure, left edge, width of its cells)] per row]. A figure wider than its cell takes two, three ..."""
    cell = min(cell_width(kind, widths), GRID_WIDTH)
    columns = max(1, int(GRID_WIDTH / cell + 1e-6))
    rows, used = [[]], 0
    for i, width in enumerate(widths):
        need = min(columns, max(1, int(-(-(width + 4.0) // cell))))
        if rows[-1] and (used + need > columns or len(rows[-1]) >= kind.per_row):
            rows.append([])
            used = 0
        rows[-1].append((i, GRID_LEFT + used * cell, need * cell))
        used += need
    return rows if rows[-1] else []


def arrange(kind: Kind, figures: list, table_height) -> list[list[Row]]:
    """The rows on each sheet. A figure has width, top (over the floor line), plan_up and plan_down (from the wall's
    outside face). table_height(figures) -> mm."""
    sheets, bottom = [[]], None
    for cells in split_rows(kind, [f.width for f in figures]):
        mine = [figures[i] for i, _x, _w in cells]
        littera = max(LITTERA, max(f.top for f in mine) + LITTERA_OVER)
        plan = PLAN_TOP + max(f.plan_up for f in mine)
        table = max(kind.table, plan + max(f.plan_down for f in mine) + AIR)
        row = Row(mine, [x + w / 2 for _i, x, w in cells], littera, plan, table)
        row.cells = [(x, w) for _i, x, w in cells]
        height = table + table_height(mine)
        over = littera + TEXT

        def floor():
            if not sheets[-1]:
                return max(FIRST_FLOOR, TOP_AIR + over)
            return max(sheets[-1][-1].floor + kind.pitch, sheets[-1][-1].bottom + AIR + over)

        row.floor = floor()
        if sheets[-1] and row.floor + height > AREA[1]:
            sheets.append([])
            row.floor = floor()
        row.bottom = row.floor + height
        sheets[-1].append(row)
    return [s for s in sheets if s]


def column_widths(columns: list[tuple[str, float]], cells: list[list[str]], measure) -> list[float]:
    """Widths that fill the table. No column is narrower than its longest word, the last one takes the difference."""
    need = []
    for i, (heading, _w) in enumerate(columns):
        words = [w for text in (heading, *(row[i] for row in cells)) for w in text.split()] or [""]
        need.append(max(measure(w) for w in words) + 2.0)
    widths = [max(w, n) for (_h, w), n in zip(columns, need)]
    if columns[-1][0] != REMARKS and sum(widths) < TABLE_WIDTH:  # the user's own table: every column gets its share
        return [w * TABLE_WIDTH / sum(widths) for w in widths]
    rest = TABLE_WIDTH - sum(widths[:-1])
    if rest < need[-1]:  # take it from the columns that have more than they need
        spare = [w - n for w, n in zip(widths[:-1], need)]
        short = need[-1] - rest
        share = min(1.0, short / sum(spare)) if sum(spare) > 0 else 0.0
        widths[:-1] = [w - s * share for w, s in zip(widths[:-1], spare)]
        rest = max(need[-1], TABLE_WIDTH - sum(widths[:-1]))
    widths[-1] = rest
    return widths


def wrap(text: str, width: float, measure) -> list[str]:
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and measure(longer) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines
