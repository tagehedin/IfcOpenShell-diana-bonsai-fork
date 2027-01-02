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

from bonsai.bim.module.drawing import drawing_font
from bonsai.bim.module.uppstallning import figure, gather, layout, looks

BOLD = 1.08  # wider than the same text in regular
THIN, MEDIUM, THICK = 0.13, 0.18, 0.5
DIMENSION, TICK, PAST = 0.25, 0.88, 2.0  # pen, half a tick, how far the lines go past each other
RED = "#e00000"
LINE = 4.05  # between the lines of a wrapped cell, for capitals of 2.5 mm
CELL = 0.37  # over and under a cell's text
DASH, GAP = 3.0, 0.75  # of the opening round a frame
WAY, WAY_GAP = 1.5, 0.75  # of the lines that show how it opens


def measure(text: str, size: float = layout.TEXT) -> float:
    """The text's width in the font it is drawn in; a careful guess without fonts. size: of a capital."""
    from bonsai.bim.module.sheet_view import display

    size = drawing_font.size(size)
    try:
        found = display.font_for(drawing_font.CSS)
        return sum(found.glyph(c)[1] for c in text) * size
    except Exception:
        return 0.6 * size * len(text)


def dashes(a, b, dash: float, gap: float) -> list:
    """Real pieces of line, so that the view, the PDF and the DXF show the same without knowing any kind of line."""
    a, b = np.array(a, float), np.array(b, float)
    length = float(np.hypot(*(b - a)))
    if length <= dash:
        return [(a, b)]
    way, at, out = (b - a) / length, 0.0, []
    while at < length - 0.1:
        out.append((a + way * at, a + way * min(at + dash, length)))
        at += dash + gap
    return out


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

    def fill(self, rings, x: float, y: float, colour: str) -> None:
        d = "".join("M" + "L".join(f"{x + p[0]:.2f},{y - p[1]:.2f}" for p in ring[:-1]) + "Z" for ring in rings)
        ET.SubElement(self.at, "path", d=d, style=f"fill:{colour};fill-rule:evenodd;stroke:none")

    def circle(self, x: float, y: float, radius: float, colour: str, width: float) -> None:
        """Drawn as a polygon: the view, the PDF and the DXF read it the same."""
        way = np.linspace(0.0, 2 * np.pi, 25)
        ring = np.column_stack([np.cos(way), np.sin(way)]) * radius
        self.fill([ring], x, y, colour)
        self.lines(list(zip(ring, ring[1:])), x, y, width)

    def text(
        self,
        text: str,
        x: float,
        y: float,
        anchor="middle",
        colour="#000000",
        turn=False,
        bold=False,
        size=layout.TEXT,
        slanted=False,
    ) -> None:
        """y: the baseline"""
        style = f"font-family:{drawing_font.CSS};font-size:{drawing_font.size(size):.3f}px;fill:{colour};text-anchor:{anchor}"
        el = ET.SubElement(self.at, "text", x=f"{x:.2f}", y=f"{y:.2f}", style=style + (";font-weight:bold" * bold))
        if turn:
            el.set("transform", f"rotate(-90 {x:.2f} {y:.2f})")
        elif slanted:
            el.set("transform", f"matrix(1 0 {-SLANT} 1 {SLANT * y:.3f} 0)")
        el.text = text

    def dimension(
        self, stops: list[float], at: float, texts: list[str], vertical: bool, things: list[float] | None = None
    ) -> None:
        """A chain between the stops; at: the chain's own line; things: what each stop measures to, for the lines from
        there to the chain."""
        ends = [np.array((at, s) if vertical else (s, at)) for s in stops]
        along = np.array((0.0, PAST) if vertical else (PAST, 0.0))
        up = 1.0 if ends[-1][1 if vertical else 0] >= ends[0][1 if vertical else 0] else -1.0
        self.lines([(ends[0] - along * up, ends[-1] + along * up)], 0, 0, DIMENSION)
        self.lines([(p - TICK, p + TICK) for p in ends], 0, 0, DIMENSION)
        for stop, thing in zip(stops, things or ()):
            way = 1.0 if at >= thing else -1.0
            a, b = thing + way * PAST, at + way * PAST
            if (b - a) * way > 0:
                self.lines([((a, stop), (b, stop)) if vertical else ((stop, a), (stop, b))], 0, 0, DIMENSION)
        for a, b, text in zip(ends, ends[1:], texts):
            x, y = (a + b) / 2
            if vertical and abs(b[1] - a[1]) < measure(text) - 1.0:  # no room along the line: beside it
                self.text(text, x - 1.4, -y + 0.7, "end")
                continue
            self.text(text, x - 0.9 if vertical else x, -y if vertical else -y - 0.9, turn=vertical)


SLANT = 0.268  # tan 15 degrees


def table_height(rows: list[list[list[str]]], size: float = layout.TEXT) -> float:
    k = size / layout.TEXT
    return k * sum(max(len(c) for c in row) * LINE + 2 * CELL for row in rows)


def wrapped(columns: list[tuple[str, float]], cells: list[list[str]], size=layout.TEXT, total=layout.TABLE_WIDTH):
    """(the width of each column, [[[line] of each cell] of each row]), the headings first."""

    def wide(text: str) -> float:
        return measure(text, size)

    headings = [h for h, _w in columns]
    # a bold heading is wider than it is measured
    sized = [(h, max(w, 1.0 + BOLD * max(map(wide, h.split() or [""])))) for h, w in columns]
    widths = layout.column_widths(sized, cells, wide, total)
    rows = [[layout.wrap(h, w - 0.6, lambda t: BOLD * wide(t)) for h, w in zip(headings, widths)]]
    rows += [[layout.wrap(t, w - 1.8, wide) for t, w in zip(row, widths)] for row in cells]
    return widths, rows


def _rows(look: looks.Look, items: list) -> tuple[list[float], list[list[list[str]]]]:
    from bonsai.bim.module.uppstallning import choices

    columns = gather.columns(look.table)
    standard = choices.columns(look.table) == looks.TABLES[look.table]
    total = min(layout.TABLE_WIDTH, sum(w for _h, w in columns)) if standard else layout.TABLE_WIDTH
    return wrapped(columns, [gather.values(i, look.table) for i in items], look.text, total)


def table(
    page: Page,
    top: float,
    widths: list[float],
    rows: list[list[list[str]]],
    left=layout.TABLE_LEFT,
    size=layout.TEXT,
) -> None:
    k = size / layout.TEXT
    edges = np.cumsum([left, *widths])
    y, across = top, [top]
    for n, row in enumerate(rows):
        for x, width, lines in zip(edges, widths, row):
            for i, line in enumerate(lines):
                at = (x + width / 2, "middle") if n == 0 else (x + 0.9, "start")
                base = y + k * (CELL + LINE * (i + 0.72))
                page.text(line, at[0], base, at[1], bold=n == 0, size=size)
        y += table_height([row], size)
        across.append(y)
    page.lines([((edges[0], -v), (edges[-1], -v)) for v in across[1:-1]], 0, 0, MEDIUM)
    page.lines([((x, -top), (x, -y)) for x in edges[1:-1]], 0, 0, MEDIUM)
    corners = [(edges[0], -top), (edges[-1], -top), (edges[-1], -y), (edges[0], -y)]
    page.lines(list(zip(corners, [*corners[1:], corners[0]])), 0, 0, 0.35)


def _rails(f) -> list[float]:
    """The lower edge of each bar between two panes over each other."""
    found = set()
    for a in f.panes:
        for b in f.panes:
            if abs(a[0] - b[0]) < 0.4 and abs(a[2] - b[2]) < 0.4 and 0.1 < b[1] - a[3] < 5.0:
                found.add(round(a[3], 2))
    return sorted(found)


def _beside(page: Page, stops: list[float], edge: float, size: str, what: str = "") -> None:
    """A short height to the right of the figure, its text along the line however short that is."""
    at = edge + 7.3
    page.dimension(stops, at, [""], True, [edge] * 2)
    page.text(size, at - 0.9, -sum(stops) / 2, turn=True)
    if what:
        page.text(what, at + 2.6, -sum(stops) / 2 + layout.TEXT / 2, "start")


def _sizes(page: Page, f, x: float, floor: float, outside: bool) -> None:
    """The opening's size, and the frame's where it is smaller. A window has them closer than a door."""
    m = f.item.shown
    half, top = f.opening / 2, f.sill + f.clear
    left = min(-half, float(f.front[:, :, 0].min()) if len(f.front) else 0.0)
    over, aside = (8.0, 12.0) if outside else (10.5, 10.5)
    at = f.top + over - floor
    page.dimension([x - half, x + half], at, [f"{m.width:.0f}"], False, [f.top - floor] * 2)
    if f.equal:
        page.dimension([x - half, x, x + half], f.top + 4.0 - floor, ["a", "a"], False)
    if f.frame:
        x0, x1, y0, y1 = f.frame
        if outside:
            size = f"{(x1 - x0) * layout.SCALE:.0f}"
            page.dimension([x + x0, x + x1], f.top + 3.5 - floor, [size], False, [f.top - floor] * 2)
            size = f"{(y1 - y0) * layout.SCALE:.0f}"
            page.dimension([y0 - floor, y1 - floor], x + left - 6.4, [size], True, [x + left] * 2)
    stops, texts = [f.sill, top], [f"{f.clear * layout.SCALE:.0f}"]
    if m.sill >= 1.0:
        stops, texts = [0.0, *stops], [f"{m.sill:.0f}", *texts]
    page.dimension([s - floor for s in stops], x + left - aside, texts, True, [x + left] * len(stops))
    if f.kicks:
        upper = max(k[3] for k in f.kicks)
        size = f"{(upper - f.sill) * layout.SCALE:.0f}"
        _beside(page, [f.sill - floor, upper - floor], x + half, size)
    if f.cover:
        edge = f.sill + f.height
        _beside(page, [edge - f.cover - floor, edge - floor], x + half, f"{f.cover * layout.SCALE:.0f}", "Täckplåt")
    if outside:
        bottom = f.frame[2] if f.frame else f.sill
        for rail in _rails(f):
            size = f"{(rail - bottom) * layout.SCALE:.0f}"
            page.dimension([bottom - floor, rail - floor], x + left - 2.2, [size], True)


def _figure(page: Page, f, x: float, row: layout.Row, room: float) -> None:
    look, floor = f.look, row.floor
    pen = MEDIUM if look.outside else THIN
    half, top = f.opening / 2, f.sill + f.clear
    page.group("figure")
    for colour, rings in f.fills:
        page.fill(rings, x, floor, colour)
    page.lines(f.front, x, floor, pen)
    for x0, y0, x1, y1 in f.kicks:
        ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        page.fill([ring], x, floor, figure.KICK)
        page.lines(list(zip(ring, ring[1:])), x, floor, THIN)
    for lock_x, lock_y, radius in f.locks:
        page.circle(x + lock_x, floor - lock_y, radius, figure.METAL, THIN)
    if f.frame:
        corners = [(-half, f.sill), (half, f.sill), (half, top), (-half, top)]
        edges = zip(corners, [*corners[1:], corners[0]])
        page.lines([d for a, b in edges for d in dashes(a, b, DASH, GAP)], x, floor, pen)
    page.lines([d for a, b in f.ways for d in dashes(a, b, WAY, WAY_GAP)], x, floor, MEDIUM)
    page.group("plan")
    page.lines(f.plan, x, floor + row.plan, MEDIUM)
    page.lines(f.wall, x, floor + row.plan, 0.12)
    page.lines(f.hole, x, floor + row.plan, 0.25)
    page.group("dimensions")
    _sizes(page, f, x, floor, look.outside)
    if f.mark and f.panes:
        page.group("glass")
        for x0, y0, _x1, _y1 in f.panes:
            page.text(f.mark, x + x0 + 0.6, floor - y0 - 0.8, "start")
    page.group("littera")
    if not f.item.littera:
        page.text("SAKNAR LITTERA", x, floor - row.littera + layout.TEXT / 2, colour=RED)
    elif look.mark:
        for i, heading in enumerate(reversed(f.headings)):
            base = floor - row.littera + look.mark / 2 - i * layout.MARK_STEP
            page.text(heading, x, base, size=look.mark)
    if gather.is_door(f.item.shown.type) and not look.outside:
        lines = looks.tag_lines(f.item.littera, gather.codes_of(f.item.shown), gather.fire_of(f.item.shown))
        for i, line in enumerate(lines):
            page.text(line, x, floor + 24.0 + i * 4.9)
    if look.tell:
        heading = gather.description_of(f.item)
        lines = layout.wrap(heading.upper(), room - 4.0, measure)
        for i, line in enumerate(lines[:2]):  # the plan stands under it
            page.text(line, x, floor + 8.8 + i * LINE, slanted=True)


def sheet(rows: list[layout.Row]) -> str:
    """One page of types that are drawn alike."""
    page = Page()
    for row in rows:
        look = row.figures[0].look
        for f, x, (_left, room) in zip(row.figures, row.x, row.cells):
            _figure(page, f, x, row, room)
        page.group("floor")
        if look.floor:
            first, last = row.figures[0], row.figures[-1]
            x0, x1 = layout.TABLE_LEFT, sum(row.cells[-1])
            if look.outside:  # a window has its own piece of floor
                x0, x1 = row.x[0] - first.opening / 2 - 18.0, row.x[-1] + last.opening / 2 + 10.4
            page.lines([((x0, 0.0), (x1, 0.0))], 0, row.floor, THICK)
        page.group("table")
        items = [i for f in row.figures for i in f.items]
        table(page, row.floor + row.table, *_rows(look, items), size=look.text)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode")


def pages(figures: list) -> list[list[layout.Row]]:
    """The rows on each sheet of one group."""
    look = figures[0].look if figures else looks.LOOKS["DOORS"]
    which = layout.WINDOWS if look.outside else layout.DOORS if look.mark else layout.OUTER_DOORS
    return layout.arrange(
        which, figures, lambda mine: table_height(_rows(look, [i for f in mine for i in f.items])[1], look.text)
    )
