# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026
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
#
# This file was generated with the assistance of an AI coding tool.

"""diana-bonsai-fork (perf 2026-12-16): GPU batches of the drawing cut decorator, built once per assembly.

CutDecorator (decoration.py) keeps the cut lines and fills of every element that is not selected in
DecoratorData.cut_assembled and rebuilds that tuple only when the camera moves or the visible/selected set
changes. Upstream still made a new GPU batch for every fill piece of every element (about 1,200 on Plan 11)
plus the line and point batches on every frame, also while orbiting in model view. This module turns one
assembly into one LINES batch, one POINTS batch and one TRIS batch per fill colour, and keeps them until the
assembly object changes (identity check: CutDecorator always makes a new tuple when it rebuilds).

Same pixels as before: colours are drawn in the same order; pieces of one colour are opaque (alpha 1) and the
same colour, so merging them into one batch cannot change what is drawn.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from gpu_extras.batch import batch_for_shader


@dataclass
class CutBatches:
    source: Any = None  # the (vertices, edges, fills) lists the batches were made from
    lines: Any = None
    points: Any = None
    fill_batches: dict = field(default_factory=dict)  # colour -> TRIS batch, in the fills' colour order


_cache = CutBatches()


def clear() -> None:
    global _cache
    _cache = CutBatches()


def _merge_fill(pieces_per_element: list) -> tuple[list, list]:
    verts: list = []
    tris: list = []
    for verts_tris in pieces_per_element:
        for piece_verts, piece_tris in verts_tris:
            # the same check as tool.Blender.validate_shader_batch_data, per piece as upstream drew them
            if not len(piece_verts) or not len(piece_tris):
                continue
            offset = len(verts)
            verts.extend(piece_verts)
            tris.extend([[i + offset for i in tri] for tri in piece_tris])
    return verts, tris


def get(line_shader, shader, vertices: list, edges: list, fills: dict) -> CutBatches:
    """Batches for this assembly; built on the first call after the assembly changed."""
    global _cache
    if _cache.source is not None and _cache.source[0] is vertices and _cache.source[2] is fills:
        return _cache
    new = CutBatches(source=(vertices, edges, fills))
    if len(vertices):
        if len(edges):
            new.lines = batch_for_shader(line_shader, "LINES", {"pos": vertices}, indices=edges)
        new.points = batch_for_shader(shader, "POINTS", {"pos": vertices})
    for colour, pieces in fills.items():
        verts, tris = _merge_fill(pieces)
        if verts and tris:
            new.fill_batches[colour] = batch_for_shader(shader, "TRIS", {"pos": verts}, indices=tris)
    _cache = new
    return new
