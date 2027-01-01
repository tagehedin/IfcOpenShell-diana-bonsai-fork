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
"""Where an elevation's mark stands in the plans (fork, 2027-01-01).

In front of its facade, outside the dimensions there, and it goes along when the elevation is framed again. A mark the
user has moved stays where it was put: the place we chose is remembered on the mark, and when it stands somewhere else it
is not ours any more.
"""

from __future__ import annotations

import json
import time

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix

import bonsai.bim.module.drawing.view_framing as view_framing
import bonsai.core.geometry
import bonsai.tool as tool

FRONT = 0.026  # m on paper from the facade: a dimension chain stands 8 mm from it, the whole length 6 mm further out
TIP = 0.0071  # m on paper from the mark's middle to the tip of its arrow
SAME = 0.001  # m


def never_framed(elevation) -> bool:
    """Made before there was a building and not opened since: its camera still stands where the cursor was."""
    if not ifcopenshell.util.element.get_pset(elevation, view_framing.PART, "MadeEmpty"):
        return False
    if view_framing.crop_of(elevation) or view_framing.part_of(elevation):
        return False
    size = ifcopenshell.util.element.get_pset(elevation, "EPset_Drawing") or {}
    return (round(size.get("Width") or 50, 3), round(size.get("Height") or 50, 3)) == (50.0, 50.0)


def seen_from(elevation, matrix: Matrix) -> Matrix:
    """The elevation's place in the scene; matrix is its place in the file, which a false origin sets apart."""
    obj = tool.Ifc.get_object(elevation)
    return obj.matrix_world.normalized() if obj is not None else matrix


_box: tuple = (None, 0.0, None)  # of which model, when, what


def _building():
    """The corners of everything built. Each mark asks for it, and in a large model it takes a while."""
    global _box
    model = (id(tool.Ifc.get()), len(bpy.data.objects))
    if _box[0] != model or time.monotonic() - _box[1] > 2.0:
        _box = (model, time.monotonic(), view_framing._corners(None))
    return _box[2]


def _indoors(at: Matrix, points) -> bool:
    """An elevation of a room, its camera put there by hand: the mark stays where it is seen from."""
    x, y = at.translation.xy
    low, high = points[:, :2].min(0), points[:, :2].max(0)
    return low[0] < x < high[0] and low[1] < y < high[1]


def wanted(camera, elevation, matrix: Matrix) -> Matrix:
    """The mark's place in the plan of this camera. matrix: the elevation's own."""
    at = seen_from(elevation, matrix).copy()
    points = _building()
    if points is not None and never_framed(elevation):
        axes = np.array(at.to_3x3()).T
        along = points @ axes.T
        low, high = along.min(0), along.max(0)
        x, y = (low[:2] + high[:2]) / 2
        at.translation = x * axes[0] + y * axes[1] + (high[2] + view_framing.OUTSIDE) * axes[2]
    ratio = view_framing._paper_ratio(camera)
    if ratio and points is not None and not _indoors(at, points):
        at.translation += at.col[2].to_3d().normalized() * max(0.0, FRONT / ratio - view_framing.OUTSIDE)
    return view_framing.clear_spot(camera, tool.Drawing.get_default_annotation_matrix(camera, matrix_world=at))


def _in_file(mark) -> list[float]:
    """Where the mark stands by the file, in metres: the same whatever false origin the session has."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    place = ifcopenshell.util.placement.get_local_placement(mark.ObjectPlacement)
    return [round(float(v) * unit, 4) for v in place[:2, 3]]


def _remembered(mark) -> list[float] | None:
    try:
        placed = json.loads(ifcopenshell.util.element.get_pset(mark, view_framing.PART, "Placed") or "null")
    except ValueError:
        return None
    return placed if isinstance(placed, list) and len(placed) == 2 else None


def remember(mark) -> None:
    """Call it when the mark has been placed."""
    if _remembered(mark) == (here := _in_file(mark)):
        return  # opening a plan does not change the file
    file = tool.Ifc.get()
    pset = ifcopenshell.util.element.get_pset(mark, view_framing.PART)
    pset = (
        file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(file, product=mark, name=view_framing.PART)
    )
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={"Placed": json.dumps(here)})


def _is_ours(mark, here: Matrix, camera, matrix: Matrix, width: float) -> bool:
    if placed := _remembered(mark):
        return max(abs(a - b) for a, b in zip(placed, _in_file(mark))) < SAME
    # From before this was remembered: one that stands well in front of its facade is left alone.
    ratio = view_framing._paper_ratio(camera)
    at = matrix.inverted() @ here.translation
    return not (at.z > (TIP / ratio if ratio else 0) - view_framing.OUTSIDE and abs(at.x) < max(width, 1.0) / 2)


def renew(camera, mark, elevation, matrix: Matrix) -> None:
    """Put the mark right, unless the user has moved it. When its elevation is turned it always follows."""
    if obj := tool.Ifc.get_object(mark):
        here = obj.matrix_world.copy()
    else:
        here = Matrix(ifcopenshell.util.placement.get_local_placement(mark.ObjectPlacement))
        here.translation *= ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    matrix = seen_from(elevation, matrix)
    turned = not np.allclose(np.array(matrix.to_3x3()), np.array(here.to_3x3()), atol=1e-4)
    width = ifcopenshell.util.element.get_pset(elevation, "EPset_Drawing", "Width") or 0
    if not turned and not _is_ours(mark, here, camera, matrix, width):
        return
    to = wanted(camera, elevation, matrix)
    if turned or (to.translation - here.translation).xy.length > SAME:
        place(mark, to)
    remember(mark)


def place(mark, matrix: Matrix) -> None:
    if obj := tool.Ifc.get_object(mark):
        obj.matrix_world = matrix
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    else:
        ifcopenshell.api.geometry.edit_object_placement(tool.Ifc.get(), product=mark, matrix=np.array(matrix))
