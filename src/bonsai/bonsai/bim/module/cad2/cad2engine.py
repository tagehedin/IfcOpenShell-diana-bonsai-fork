# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

# This file was generated with the assistance of an AI coding tool.
"""CAD2 engine: draw many lines and points fast by packing them into a few cached GPU batches.

Why: a decorator that calls batch_for_shader + draw once per line, on every redraw, costs ~0.19 ms
per line in Python. Measured 2026-12-09 (Linux laptop): 5,000 lines took 930 ms per redraw that way,
1 ms as one batch rebuilt per redraw, and 0.04 ms as one cached batch.

How: a Cad2Canvas collects content into style groups (lines of one width, points of one size, in a
draw order). Each group becomes ONE batch with a colour per vertex (built-in POLYLINE_FLAT_COLOR /
FLAT_COLOR shaders, so no custom GPUShader, which failed on Windows before). Batches are built lazily
on the first draw after a change and then reused until the content changes again.

Use it in a decorator's POST_VIEW draw method:

    canvas = Cad2Canvas()
    if canvas.needs_rebuild(fingerprint):   # fingerprint: anything that changes when the content does
        canvas.clear()
        canvas.add_segments([...], color, width=2.0)
        canvas.add_points([...], color, size=8)
    canvas.draw(context)

Boundary (CAD2 rule): the engine only displays. Content that must be kept (CAD annotations) lives in
the IFC model; the engine draws it, it never stores it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

Color = tuple[float, float, float, float]
Point = Sequence[float]

_LINES = "LINES"
_POINTS = "POINTS"


class Cad2Canvas:
    """One set of lines and points, drawn from cached GPU batches.

    Groups are drawn in ascending `order`; within one order, lines before points. Use `order` to keep
    a decorator's existing look (what is drawn on top of what), since depth testing is usually off
    for overlays."""

    def __init__(self) -> None:
        # (order, kind, size) -> (positions, colours)
        self._groups: dict[tuple[int, str, float], tuple[list[tuple], list[Color]]] = {}
        self._batches: list[tuple[str, float, gpu.types.GPUBatch]] | None = None
        self._fingerprint: tuple = ()

    # --- content -------------------------------------------------------------------------------

    def clear(self) -> None:
        self._groups.clear()
        self._batches = None

    def needs_rebuild(self, fingerprint: tuple) -> bool:
        """True (and remembers the fingerprint) when it differs from the last one. Compare objects by
        identity inside the fingerprint (keep a reference, not id(): a freed object's id can be reused)."""
        old = self._fingerprint
        same = len(old) == len(fingerprint) and all(a is b or a == b for a, b in zip(old, fingerprint))
        if same and self._batches is not None:
            return False
        self._fingerprint = fingerprint
        return True

    def is_empty(self) -> bool:
        return not any(pos for pos, _col in self._groups.values())

    def _group(self, kind: str, size: float, order: int) -> tuple[list[tuple], list[Color]]:
        self._batches = None
        return self._groups.setdefault((order, kind, float(size)), ([], []))

    def add_segments(self, points: Iterable[Point], color: Color, width: float = 1.0, order: int = 0) -> None:
        """Separate line segments: points are endpoint pairs (a0, b0, a1, b1, ...)."""
        pts = [tuple(p) for p in points]
        if len(pts) % 2:
            pts.pop()
        if not pts:
            return
        pos, col = self._group(_LINES, width, order)
        pos.extend(pts)
        col.extend([color] * len(pts))

    def add_polyline(
        self, points: Iterable[Point], color: Color, width: float = 1.0, closed: bool = False, order: int = 0
    ) -> None:
        pts = [tuple(p) for p in points]
        if len(pts) < 2:
            return
        segments = []
        for a, b in zip(pts, pts[1:]):
            segments += (a, b)
        if closed and len(pts) > 2:
            segments += (pts[-1], pts[0])
        self.add_segments(segments, color, width, order)

    def add_points(self, points: Iterable[Point], color: Color, size: float = 8.0, order: int = 0) -> None:
        pts = [tuple(p) for p in points]
        if not pts:
            return
        pos, col = self._group(_POINTS, size, order)
        pos.extend(pts)
        col.extend([color] * len(pts))

    # --- drawing -------------------------------------------------------------------------------

    def _build(self) -> None:
        batches = []
        # Lines before points within one order ("LINES" < "POINTS").
        for (order, kind, size), (pos, col) in sorted(self._groups.items()):
            if not pos:
                continue
            shader = gpu.shader.from_builtin("POLYLINE_FLAT_COLOR" if kind == _LINES else "FLAT_COLOR")
            batches.append((kind, size, batch_for_shader(shader, kind, {"pos": pos, "color": col})))
        self._batches = batches

    def draw(self, context: bpy.types.Context) -> None:
        """Draw all groups. Call from a POST_VIEW handler; the caller sets blend/depth state."""
        if self._batches is None:
            self._build()
        if not self._batches:
            return
        line_shader = gpu.shader.from_builtin("POLYLINE_FLAT_COLOR")
        point_shader = gpu.shader.from_builtin("FLAT_COLOR")
        viewport = (context.region.width, context.region.height)
        for kind, size, batch in self._batches:
            if kind == _LINES:
                line_shader.bind()
                line_shader.uniform_float("viewportSize", viewport)
                line_shader.uniform_float("lineWidth", size)
                batch.draw(line_shader)
            else:
                gpu.state.point_size_set(size)
                point_shader.bind()
                batch.draw(point_shader)
