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
"""The drawing area of a door or window sheet as SVG, in millimetres on paper."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import numpy as np

from bonsai.bim.module.uppstallning import gather, layout

FONT = "Arial, sans-serif"
THIN, MEDIUM, THICK = 0.13, 0.18, 0.5
RED = "#e00000"
LINE = 4.2  # between the lines of a wrapped cell
CELL = 1.2  # over and under a cell's text


def measure(text: str, size: float = layout.TEXT) -> float:
    """The text's width in the font it is drawn in; a careful guess without fonts."""
    from bonsai.bim.module.sheet_view import display

    try:
        font = display.font_for(FONT)
        return sum(font.glyph(c)[1] for c in text) * size
    except Exception:
        return 0.6 * size * len(text)


class Page:
    def __init__(self, size: tuple[float, float] = layout.AREA):
        w, h = size
        self.root = ET.Element(
            "svg",
            xmlns="http://www.w3.org/2000/svg",
            width=f"{w:g}mm",
            height=f"{h:g}mm",
            viewBox=f"0 0 {w:g} {h:g}",
        )
        self.at = ET.SubElement(self.root, "g")

    def group(self, name: str) -> None:
        self.at = ET.SubElement(self.root, "g", {"class": name})

    def lines(self, segments, x: float, y: float, width: float) -> None:
        if len(segments):
            d = "".join(f"M{x + a[0]:.2f},{y - a[1]:.2f}L{x + b[0]:.2f},{y - b[1]:.2f}" for a, b in segments)
            style = f"fill:none;stroke:#000000;stroke-width:{width};stroke-linecap:round"
            ET.SubElement(self.at, "path", d=d, style=style)

    def text(self, text: str, x: float, y: float, anchor="middle", colour="#000000", turn=False, bold=False) -> None:
        """y: the baseline"""
        style = f"font-family:{FONT};font-size:{layout.TEXT}px;fill:{colour};text-anchor:{anchor}"
        el = ET.SubElement(self.at, "text", x=f"{x:.2f}", y=f"{y:.2f}", style=style + (";font-weight:bold" * bold))
        if turn:
            el.set("transform", f"rotate(-90 {x:.2f} {y:.2f})")
        el.text = text

    def dimension(self, stops: list[float], at: float, texts: list[str], vertical: bool) -> None:
        """A chain between the stops; at: the chain's own line."""
        ends = [np.array((at, s) if vertical else (s, at)) for s in stops]
        self.lines([(ends[0], ends[-1])], 0, 0, THIN)
        self.lines([(p - 0.8, p + 0.8) for p in ends], 0, 0, 0.25)
        for a, b, text in zip(ends, ends[1:], texts):
            x, y = (a + b) / 2
            if vertical and abs(b[1] - a[1]) < measure(text) + 1.0:  # no room along the line: beside it
                self.text(text, x - 1.4, -y + 0.7, "end")
                continue
            self.text(text, x - 0.9 if vertical else x, -y if vertical else -y - 0.9, turn=vertical)


def table_height(rows: list[list[list[str]]]) -> float:
    return sum(max(len(c) for c in row) * LINE + 2 * CELL for row in rows)


def _rows(kind: str, items: list) -> tuple[list[float], list[list[list[str]]]]:
    columns = gather.columns(kind)
    cells = [gather.values(i, kind) for i in items]
    widths = layout.column_widths(columns, cells, measure)
    rows = [[h for h, _w in columns], *cells]
    return widths, [[layout.wrap(t, w - 1.9, measure) for t, w in zip(row, widths)] for row in rows]


def table(page: Page, top: float, widths: list[float], rows: list[list[list[str]]], left=layout.TABLE_LEFT) -> None:
    edges = np.cumsum([left, *widths])
    y, across = top, [top]
    for n, row in enumerate(rows):
        for x, lines in zip(edges, row):
            for i, line in enumerate(lines):
                page.text(line, x + 0.9, y + CELL + LINE * (i + 0.75), "start", bold=n == 0)
        y += table_height([row])
        across.append(y)
    page.lines([((edges[0], -v), (edges[-1], -v)) for v in across], 0, 0, THIN)
    page.lines([((x, -top), (x, -y)) for x in edges], 0, 0, THIN)


def _figure(page: Page, f, x: float, row: layout.Row, kind: str) -> None:
    floor = row.floor
    page.group("figure")
    page.lines(f.front, x, floor, MEDIUM)
    page.lines(f.plan, x, floor + row.plan, MEDIUM)
    page.lines(f.wall, x, floor + row.plan, 0.25)
    m = f.item.shown
    half = m.width / layout.SCALE / 2
    top = f.sill + f.height
    page.group("dimensions")
    over = f.top + 7.6
    page.dimension([x - half, x + half], over - floor, [f"{m.width:.0f}"], False)
    if f.equal:
        page.dimension([x - half, x, x + half], f.top + 3.2 - floor, ["a", "a"], False)
    left = min(-half, float(f.front[:, :, 0].min()) if len(f.front) else 0.0)
    if f.frame:
        x0, x1, y0, y1 = f.frame
        page.dimension([x + x0, x + x1], f.top + 3.2 - floor, [f"{(x1 - x0) * layout.SCALE:.0f}"], False)
        page.dimension([y0 - floor, y1 - floor], x + left - 2.4, [f"{(y1 - y0) * layout.SCALE:.0f}"], True)
    stops, texts = [0.0, top], [f"{m.height:.0f}"]
    if m.sill >= 1.0:
        stops, texts = [0.0, f.sill, top], [f"{m.sill:.0f}", f"{m.height:.0f}"]
    page.dimension([s - floor for s in stops], x + left - 7.0, texts, True)
    if f.mark and f.panes:
        page.group("glass")
        for px, py in f.panes:
            page.text(f.mark, x + px + 0.5, floor - py - 4.4 + 0.72 * layout.TEXT, "start")
    page.group("littera")
    middle = floor - row.littera + 0.36 * layout.TEXT
    if f.item.littera:
        page.text(f.item.littera, x, middle)
    else:
        page.text("SAKNAR LITTERA", x, middle, colour=RED)


def sheet(kind: str, rows: list[layout.Row]) -> str:
    page = Page()
    for row in rows:
        for f, x in zip(row.figures, row.x):
            _figure(page, f, x, row, kind)
        page.group("floor")
        if not all(f.item.littera.startswith("Y") for f in row.figures):
            x0, x1 = row.cells[0][0], sum(row.cells[-1])
            page.lines([((x0, 0.0), (x1, 0.0))], 0, row.floor, THICK)
        page.group("table")
        table(page, row.floor + row.table, *_rows(kind, [f.item for f in row.figures]))
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode")


def pages(kind: str, figures: list) -> list[list[layout.Row]]:
    """The rows on each sheet of one group."""
    which = layout.DOORS if kind == "DOORS" else layout.WINDOWS
    return layout.arrange(which, figures, lambda mine: table_height(_rows(kind, [f.item for f in mine])[1]))
