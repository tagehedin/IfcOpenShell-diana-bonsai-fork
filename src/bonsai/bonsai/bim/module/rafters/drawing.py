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
"""Rafters in drawings (fork): a cross where one is cut straight across, as timber is drawn, and a dashed outline where they
lie over the cut of a plan, or under the roof in a plan of the roof that asks for them."""

from __future__ import annotations

import ifcopenshell.util.element
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.rafters import builder

DRAWING_PSET, DASHED = "AS_Ritning", "VisaSparrar"
ACROSS = 1.5  # times its own section: a cut that is larger goes along the timber, and gets no cross


def is_ours(element) -> bool:
    return element is not None and element.is_a("IfcMember") and builder.group_of(element) is not None


def shows_hidden(drawing) -> bool:
    return drawing is not None and ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, DASHED) is True


def set_hidden(drawing, shown: bool) -> None:
    builder.shared._set_pset(tool.Ifc.get(), drawing, DRAWING_PSET, {DASHED: shown})


def cross(element, lines: np.ndarray, point, axis_x, axis_y) -> np.ndarray:
    """From corner to corner of a cut (S, 2, 3). Nothing for one that is cut along, or at a slant."""
    import shapely

    nothing = np.empty((0, 2, 3))
    if not len(lines):
        return nothing
    both = np.stack((axis_x, axis_y), axis=1)
    hull = shapely.convex_hull(shapely.multipoints((lines.reshape(-1, 3) - point) @ both)).simplify(1e-4)
    if hull.geom_type != "Polygon" or len(hull.exterior.coords) != 5:
        return nothing
    data = builder.data_of(builder.group_of(element))
    size = data["settings"]["width"] * data["settings"]["height"] / 1e6
    if hull.area > ACROSS * size:
        return nothing
    a, b, c, d = (point + np.array(p) @ both.T for p in hull.exterior.coords[:4])
    return np.array(((a, c), (b, d)))
