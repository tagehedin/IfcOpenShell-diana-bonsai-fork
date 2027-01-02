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
"""The opening in the file: an IfcOpeningElement that voids the wall and that nothing fills."""

from __future__ import annotations

from typing import Optional

import bpy
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.root
import ifcopenshell.util.representation
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.model import curved_wall, fill_rehost, opening

NAME = "Öppning"
BEYOND = 0.1  # m outside both faces of the wall, so that plaster that is added later is cut too


def place_of(
    wall_obj: bpy.types.Object, middle: Vector, width: float, level: float
) -> Optional[tuple[Matrix, float, float]]:
    """(matrix, near side, far side): X along the wall from the middle of the opening, Y through it, Z from its foot.
    middle: a place on the wall, in the world. level: above the storey. None when the wall is neither straight nor an arc."""
    z = opening.get_filling_z(wall_obj, level, typed=True)
    if (frame := fill_rehost.wall_frame(wall_obj)) is not None:
        local = frame.to_local(middle)
        matrix = frame.matrix @ Matrix.Translation((local.x, 0.0, 0.0))
        near, far = frame.y_min, frame.y_max
    elif (matrix := curved_wall.aimed_matrix(wall_obj, middle, Vector())) is not None:
        base, side = curved_wall.faces_y(tool.Ifc.get_entity(wall_obj))
        thick = abs(side - base) + width / 2  # the ends of a wide one reach out of the curve
        near, far = -thick, thick
    else:
        return None
    matrix.translation.z = z
    return matrix, near - BEYOND, far + BEYOND


def fits(wall_obj: bpy.types.Object, matrix: Matrix, width: float, height: float) -> bool:
    """Is any of the wall where the opening comes?"""
    corners = [wall_obj.matrix_world @ Vector(c) for c in wall_obj.bound_box]
    low, high = min(c.z for c in corners), max(c.z for c in corners)
    if matrix.translation.z + height <= low + 1e-4 or matrix.translation.z >= high - 1e-4:
        return False
    if (frame := fill_rehost.wall_frame(wall_obj)) is None:
        return True
    x = frame.to_local(matrix.translation).x
    return x + width / 2 > frame.x0 + 1e-4 and x - width / 2 < frame.x1 - 1e-4


def cut(wall_obj: bpy.types.Object, matrix: Matrix, near: float, far: float, width: float, height: float):
    """Make the opening, in metres, and show it in the wall."""
    ifc_file, wall = tool.Ifc.get(), tool.Ifc.get_entity(wall_obj)
    if tool.Ifc.is_moved(wall_obj):
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=wall_obj)
    element = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class="IfcOpeningElement", predefined_type="OPENING", name=NAME
    )
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    shapes = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
    outline = shapes.rectangle(size=Vector((width, far - near)) / unit, position=Vector((-width / 2, near)) / unit)
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    shape = shapes.get_representation(body, [shapes.extrude(shapes.profile(outline), magnitude=height / unit)])
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=element, representation=shape)
    ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=element, matrix=np.array(matrix), is_si=True)
    ifcopenshell.api.feature.add_feature(ifc_file, feature=element, element=wall)
    for one in (wall, *tool.Aggregate.get_parts_recursively(wall)):
        obj = tool.Ifc.get_object(one)
        if obj is not None and obj.data and (shown := tool.Geometry.get_active_representation(obj)):
            tool.Geometry.recut_host(obj, shown)
    return element


def own_openings(wall) -> list:
    """Those without a door that were made here, the latest last."""
    found = [rel.RelatedOpeningElement for rel in getattr(wall, "HasOpenings", None) or ()]
    return sorted((o for o in found if o.Name == NAME and not o.HasFillings), key=lambda o: o.id())
