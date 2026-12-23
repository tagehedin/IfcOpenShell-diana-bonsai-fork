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
"""Frame a new drawing view on the model (diana-bonsai-fork).

Bonsai makes every new view 50 x 50 m around the 3D cursor, so each one had to be moved and cropped by hand before it
could go on a sheet. A new plan now frames its storey, a section or an elevation the whole building.
"""

import math

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from mathutils import Vector

import bonsai.tool as tool

MARGIN = 1.0  # metres around the building: room for grid bubbles and dimensions
STEP = 0.1  # the frame's size is a whole number of these


def _corners(storey) -> np.ndarray | None:
    """World corners of the boxes around the storey's elements, or around the building's when storey is None."""
    points = []
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        element = tool.Ifc.get_entity(obj)
        # Not the terrain and trees (they can be far larger than the house), nor holes.
        if (
            element is None
            or not element.is_a("IfcElement")
            or element.is_a("IfcFeatureElement")
            or element.is_a("IfcGeographicElement")
        ):
            continue
        if (
            storey is not None
            and ifcopenshell.util.element.get_container(element, ifc_class="IfcBuildingStorey") != storey
        ):
            continue
        points.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
    return np.array(points) if points else None


def frame(camera: bpy.types.Object, target_view: str, location_hint) -> None:
    """Move and size a new camera. Does nothing for a 3D view, or when the model is empty."""
    if target_view not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW", "SECTION_VIEW", "ELEVATION_VIEW"):
        return
    storey = tool.Ifc.get().by_id(location_hint) if isinstance(location_hint, int) and location_hint else None
    points = _corners(storey)
    if points is None and storey is not None:
        points = _corners(None)
    if points is None:
        return
    matrix = camera.matrix_world.copy()
    axes = np.array(matrix.to_3x3()).T  # right, up, and back towards the viewer
    along = points @ axes.T
    low, high = along.min(0), along.max(0)
    middle = (low + high) / 2
    back = float(np.array(matrix.translation) @ axes[2])
    depth = None
    if target_view == "SECTION_VIEW":
        if not low[2] < back < high[2]:
            back = middle[2]  # the cursor is beside the building: cut through its middle instead of missing it
        depth = back - low[2] + 0.5
    elif target_view == "ELEVATION_VIEW":
        back = high[2] + 1.0
        depth = back - low[2] + 0.5
    elif target_view == "PLAN_VIEW" and storey is not None and back > low[2]:
        depth = back - low[2]  # down to the storey's own lowest part: no doors and lamps of the storeys below
    matrix.translation = Vector(middle[0] * axes[0] + middle[1] * axes[1] + back * axes[2])
    camera.matrix_world = matrix
    width, height = (math.ceil(round((s + 2 * MARGIN) / STEP, 6)) * STEP for s in (high - low)[:2])
    props = tool.Drawing.get_camera_props(camera.data)
    props.width, props.height = width, height
    if depth is not None:
        camera.data.clip_end = float(depth)


def set_scale(drawing, scale: str) -> None:
    """scale as in Bonsai's own list: "1:50|1/50"."""
    camera = tool.Ifc.get_object(drawing)
    human_scale, ratio = scale.split("|")
    props = tool.Drawing.get_camera_props(camera.data)
    try:
        props.diagram_scale = scale
    except TypeError:  # not in Bonsai's list
        props.diagram_scale = "CUSTOM"
        props.custom_scale_numerator, props.custom_scale_denominator = human_scale.split(":")
    props.update_camera_resolution()
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    ifcopenshell.api.pset.edit_pset(
        tool.Ifc.get(),
        pset=tool.Ifc.get().by_id(pset["id"]),
        properties={"Scale": ratio, "HumanScale": human_scale},
    )


def inside_border(camera: bpy.types.Object, points: list[Vector], paper: float = 0.008) -> list[Vector]:
    """A section line in a plan ends on the view's border, where half of its 10 mm circles would be cut away. Such an
    end moves in along the line by this many metres on paper. An end inside the view stays."""
    a, b = points[0].copy(), points[-1].copy()
    props = tool.Drawing.get_camera_props(camera.data)
    scale = tool.Drawing.get_diagram_scale(camera)
    room = paper / tool.Drawing.get_scale_ratio(scale["Scale"]) if scale else 0
    length = (b - a).length
    if not room or length < 3 * room:
        return points
    along = (b - a) / length

    def at_border(p):
        return abs(p.x) > props.width / 2 - room or abs(p.y) > props.height / 2 - room

    return [a + along * room if at_border(a) else a, b - along * room if at_border(b) else b]
