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

"""Where a drawing is white: a text is put where it covers as little as possible of what is drawn.

Read from the drawing's own SVG, so lines, furniture, dimensions and texts count, whoever drew them. Places are in mm
on the paper, x to the right and y down."""

from __future__ import annotations

import math
import os
from collections.abc import Iterable

import numpy as np
from lxml import etree

CELL = 0.5  # mm
TEXT, NOTE, LINE, LIGHT = 8.0, 3.0, 1.0, 0.25  # how bad it is to cover it, per cell
CABINET = 0.25  # m from the letter of a cabinet or a machine to its edge: another text there is read as its own
SVG = "{http://www.w3.org/2000/svg}"


class Paper:
    def __init__(self, width: float, height: float, cabinet: float = 0.0):
        """cabinet: mm from the letter of one to its edge"""
        self.cabinet = cabinet
        self.shape = (int(height / CELL) + 2, int(width / CELL) + 2)
        self.ink = np.zeros(self.shape, np.float32)
        self.texts = np.zeros(self.shape, bool)
        self.boxes: list[tuple] = []  # the texts: middle, width, height, angle

    @classmethod
    def of(cls, path: str, width: float, height: float, skip: Iterable[str] = (), cabinet: float = 0.0) -> Paper:
        """skip: GlobalIds of notes that are to get a new place."""
        paper = cls(width, height, cabinet)
        if path and os.path.isfile(path):
            paper._read(etree.parse(path, etree.XMLParser(huge_tree=True)).getroot(), set(skip))
        return paper

    def _read(self, root, skip: set) -> None:
        from bonsai.bim.module.cad2.dxf_annotations import parse_path, parse_transform

        ids = {e.get("id"): e for e in root.iter() if isinstance(e.tag, str) and e.get("id")}

        found: dict[float, list] = {}  # the lines by how bad it is to cover them: all at once is much faster

        def line(points, weight: float) -> None:
            if len(points) > 1:
                found.setdefault(weight, []).append(np.asarray(points, float))

        def walk(el, m, weight: float, in_text: bool = False) -> None:
            if not isinstance(el.tag, str):
                return
            tag, words = el.tag.replace(SVG, ""), (el.get("class") or "").split()
            if tag in ("defs", "style", "marker", "pattern", "clipPath", "mask", "image", "symbol", "title", "desc"):
                return
            if "cut-fill" in words:
                return
            if tag == "text":  # the note's own GlobalId stands at its lines
                words += [w for c in el for w in (c.get("class") or "").split()]
            if any(w.startswith("GlobalId-") and w[9:] in skip for w in words):
                return
            if "IfcAnnotation" in words or "annotation" in words:
                weight = NOTE
            if "FLOORPATTERN" in (el.get("data-layer") or "") or any("FLOORPATTERN" in w for w in words):
                weight = LIGHT
            if "IfcCovering" in words:  # the joints between tiles
                weight = LIGHT
            m = m @ parse_transform(el.get("transform"))

            def number(name: str) -> float:
                return float(el.get(name, 0) or 0)

            if tag in ("svg", "g", "a"):
                for child in el:
                    walk(child, m, weight)
            elif tag == "use":
                ref = ids.get((el.get("{http://www.w3.org/1999/xlink}href") or el.get("href") or "").lstrip("#"))
                if ref is not None:
                    at = np.eye(3)
                    at[0, 2], at[1, 2] = number("x"), number("y")
                    for child in ref if ref.tag in (f"{SVG}symbol", f"{SVG}g") else [ref]:
                        walk(child, m @ at, weight)
            elif tag == "line":
                line(_moved(m, [(number("x1"), number("y1")), (number("x2"), number("y2"))]), weight)
            elif tag == "path":
                for points, closed in parse_path(el.get("d", "")):
                    line(_moved(m, [*points, points[0]] if closed and points else points), weight)
            elif tag in ("polyline", "polygon"):
                v = [float(n) for n in el.get("points", "").replace(",", " ").split()]
                points = list(zip(v[0::2], v[1::2]))
                line(_moved(m, [*points, points[0]] if tag == "polygon" and points else points), weight)
            elif tag == "circle":
                turn = np.linspace(0, 2 * math.pi, 13)
                ring = [(number("cx") + number("r") * math.cos(a), number("cy") + number("r") * math.sin(a)) for a in turn]  # fmt: skip
                line(_moved(m, ring), weight)
            elif tag == "text":
                self._read_text(el, m, {"IfcAnnotation", "DIMENSION"}.isdisjoint(words))

        walk(root, np.eye(3), LINE)
        for weight, lines in found.items():
            self._lines(np.concatenate([p[:-1] for p in lines]), np.concatenate([p[1:] for p in lines]), weight)

    def _read_text(self, el, m, is_letter: bool = False) -> None:
        spans = el.findall(f"{SVG}tspan") or [el]
        x, y = float(el.get("x", 0) or 0), float(el.get("y", 0) or 0)
        style = dict(part.split(":", 1) for part in (el.get("style") or "").replace(" ", "").split(";") if ":" in part)
        anchor = style.get("text-anchor") or el.get("text-anchor") or "start"
        baseline = style.get("dominant-baseline") or el.get("dominant-baseline") or ""
        turn = math.atan2(m[1, 0], m[0, 0])
        for i, span in enumerate(spans):
            words = "".join(span.itertext()).strip()
            if not words:
                continue
            classes = f"{span.get('class', '')} {el.get('class', '')}".split()
            size = 1.8 if "small" in classes else 5.0 if {"header", "GRID"} & set(classes) else 2.5
            w = text_width(words, size)
            dx = {"middle": 0.0, "end": -w / 2}.get(anchor, w / 2)
            dy = {"middle": 0.0, "central": 0.0, "hanging": size / 2}.get(baseline, -size / 2) + i * size * 1.65
            (cx, cy) = _moved(m, [(x + dx, y + dy)])[0]
            if is_letter and self.cabinet and len(words) < 4:
                row, column, _outside = self._cells(cx, cy, 2 * self.cabinet, 2 * self.cabinet, turn)
                self.ink[row, column] = np.maximum(self.ink[row, column], 2 * LIGHT)
            self.take(cx, cy, w, size, turn)

    def line(self, points, weight: float) -> None:
        p = np.asarray(points, float).reshape(-1, 2)
        if len(p) > 1:
            self._lines(p[:-1], p[1:], weight)

    def _lines(self, a: np.ndarray, b: np.ndarray, weight: float) -> None:
        """Strokes from a to b, (n, 2) each."""
        n = np.maximum(2, (np.hypot(*(b - a).T) / (CELL * 0.8)).astype(int) + 1)
        for part in np.array_split(np.arange(len(a)), max(1, int(n.sum() // 2_000_000))):
            which = np.repeat(part, n[part])
            first = np.repeat(np.cumsum(n[part]) - n[part], n[part])
            t = ((np.arange(len(which)) - first) / (n[which] - 1))[:, None]
            column, row = ((a[which] + (b[which] - a[which]) * t) / CELL).astype(int).T
            ok = (row >= 0) & (column >= 0) & (row < self.shape[0]) & (column < self.shape[1])
            np.maximum.at(self.ink, (row[ok], column[ok]), np.float32(weight))

    def _cells(self, cx: float, cy: float, w: float, h: float, angle: float):
        u, v = np.meshgrid(np.arange(-w / 2, w / 2 + CELL / 2, CELL), np.arange(-h / 2, h / 2 + CELL / 2, CELL))
        c, s = math.cos(angle), math.sin(angle)
        row, column = ((cy + u * s + v * c) / CELL).astype(int), ((cx + u * c - v * s) / CELL).astype(int)
        ok = (row >= 0) & (column >= 0) & (row < self.shape[0]) & (column < self.shape[1])
        return row[ok], column[ok], ok.size - int(ok.sum())

    def take(self, cx: float, cy: float, w: float, h: float, angle: float = 0.0) -> None:
        """A text stands there now."""
        self.boxes.append((cx, cy, w, h, angle))
        row, column, _outside = self._cells(cx, cy, w, h, angle)
        self.ink[row, column] = TEXT
        self.texts[row, column] = True

    def covers(self, cx: float, cy: float, w: float, h: float, angle: float = 0.0) -> float:
        """How much a text there would cover. Outside the paper is worst."""
        row, column, outside = self._cells(cx, cy, w, h, angle)
        return float(self.ink[row, column].sum()) + outside * TEXT

    def sums(self, cx, cy, w: float, h: float):
        """covers() of many lying texts of one size at once."""
        r0 = np.clip(((cy - h / 2) / CELL).astype(int), 0, self.shape[0] - 1)
        r1 = np.clip(((cy + h / 2) / CELL).astype(int) + 1, 0, self.shape[0])
        c0 = np.clip(((cx - w / 2) / CELL).astype(int), 0, self.shape[1] - 1)
        c1 = np.clip(((cx + w / 2) / CELL).astype(int) + 1, 0, self.shape[1])
        top, left = int(r0.min()), int(c0.min())
        part = self.ink[top : int(r1.max()), left : int(c1.max())].astype(np.float64)
        total = np.pad(part.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        r0, r1, c0, c1 = r0 - top, r1 - top, c0 - left, c1 - left
        return total[r1, c1] - total[r0, c1] - total[r1, c0] + total[r0, c0]

    def crosses(self, a, b) -> float:
        """How much text a line there would go through."""
        n = max(2, int(math.dist(a, b) / CELL) + 1)
        t = np.linspace(0.0, 1.0, n)
        row, column = ((a[1] + (b[1] - a[1]) * t) / CELL).astype(int), ((a[0] + (b[0] - a[0]) * t) / CELL).astype(int)
        ok = (row >= 0) & (column >= 0) & (row < self.shape[0]) & (column < self.shape[1])
        return float(self.texts[row[ok], column[ok]].sum()) * TEXT


def text_width(text: str, size: float = 2.5) -> float:
    """mm on paper, of its longest line."""
    from bonsai.bim.module.drawing import drawing_font

    return drawing_font.text_width(text, size)


def _moved(m, points) -> list[tuple[float, float]]:
    if not points:
        return []
    p = np.asarray(points, float)
    return [tuple(v) for v in p @ m[:2, :2].T + m[:2, 2]]
