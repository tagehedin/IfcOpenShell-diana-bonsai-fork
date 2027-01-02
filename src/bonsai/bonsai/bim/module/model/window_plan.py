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

"""A-Sidan's plan symbol for windows (diana-bonsai-fork 2026-12-11).

Martin drew how a window looks in plan: the karm as one band through the wall (a line on each face), the karm
jambs and the mullions as rectangles across the band, and one glass line in each light. No båge: at 1:50/1:100
the sash only makes noise. Replaces Bonsai's plan representation (lining L-shapes + frame rectangles); the 3D
body is unchanged. Mullions are where Bonsai's 3D body puts them: FirstMullionOffset/SecondMullionOffset with
MullionThickness on each side. A light that opens gets a dashed leaf and its swing (window_leaves, 2027-01-02).
"""

from __future__ import annotations

from typing import Any

import ifcopenshell
import ifcopenshell.util.unit
from ifcopenshell.api.geometry.add_window_representation import DEFAULT_PANEL_SCHEMAS
from ifcopenshell.util.shape_builder import ShapeBuilder

from bonsai.bim.module.model import window_leaves


def representation(file: ifcopenshell.file, context: ifcopenshell.entity_instance, data: dict[str, Any]):
    """data: the representation_data window.py passes to add_window_representation (project units), and as "opening" a
    window_leaves.Opening, or None when the window was never told how it opens."""
    builder = ShapeBuilder(file)
    width = data["overall_width"]
    lining = data["lining_properties"]
    depth = lining["LiningDepth"]
    jamb = lining["LiningThickness"]
    y0 = lining.get("LiningOffset") or 0.0
    y1 = y0 + depth
    mullion = lining.get("MullionThickness") or 0.0
    rows = DEFAULT_PANEL_SCHEMAS[data["partition_type"]]
    columns = len(set(rows[-1]))
    offsets = [lining.get("FirstMullionOffset") or 0.0, lining.get("SecondMullionOffset") or 0.0]
    centres = offsets[: columns - 1]

    # posts across the band: (x0, x1) of each jamb and mullion, left to right
    posts = [(0.0, jamb)] + [(c - mullion, c + mullion) for c in centres if c] + [(width - jamb, width)]
    # glass line: in the middle of the karm band, as Martin draws it (the 3D sash may sit a little proud)
    glass_y = y0 + depth / 2

    items = [
        builder.polyline([(0.0, y0), (width, y0)]),
        builder.polyline([(0.0, y1), (width, y1)]),
    ]
    for x0, x1 in posts:
        items.append(builder.polyline([(x0, y0), (x0, y1)]))
        items.append(builder.polyline([(x1, y0), (x1, y1)]))
    for (_, a), (b, _) in zip(posts, posts[1:]):
        items.append(builder.polyline([(a, glass_y), (b, glass_y)]))
    # the lights that open, also those above the row that is cut: a dashed line may lie above
    dividers = [(c - mullion, c + mullion) for c in offsets[: len(rows[0]) - 1]]
    unit = ifcopenshell.util.unit.calculate_unit_scale(file)
    for line in window_leaves.plan_lines(
        data.get("opening"), data["partition_type"], width, jamb, dividers, y0, y1, unit
    ):
        items.append(builder.polyline(line))
    return builder.get_representation(context, items)
