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

import bonsai.core.drawing
import bonsai.tool as tool

MARGIN = 1.0  # metres around the building: room for grid bubbles and dimensions
PAPER_MARGIN = 0.028  # a plan's margin is at least this on paper: a sheet number fits beside a section line's end
LEVEL_MARGIN = 0.038  # m on paper beside a section or elevation: the level lines stop 15 mm short, their text is 20 mm
renew_marks = False  # True: section lines get their full length again, also those shortened by hand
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


def _paper_ratio(camera: bpy.types.Object) -> float:
    scale = tool.Drawing.get_diagram_scale(camera)
    return tool.Drawing.get_scale_ratio(scale["Scale"]) if scale else 0


def frame(camera: bpy.types.Object, target_view: str, location_hint) -> bool:
    """Move and size a new camera; True when its depth was set too. Does nothing for a 3D view, or when the model is empty."""
    if target_view not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW", "SECTION_VIEW", "ELEVATION_VIEW"):
        return False
    storey = tool.Ifc.get().by_id(location_hint) if isinstance(location_hint, int) and location_hint else None
    points = _corners(storey)
    if points is None and storey is not None:
        points = _corners(None)
    if points is None:
        return False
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
    margin = MARGIN
    if target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW") and (ratio := _paper_ratio(camera)):
        margin = max(margin, PAPER_MARGIN / ratio)
    sides = margin
    if target_view in ("SECTION_VIEW", "ELEVATION_VIEW") and (ratio := _paper_ratio(camera)):
        sides = max(margin, LEVEL_MARGIN / ratio)  # the levels are written beside the building, not on it
    width, height = (math.ceil(round((s + 2 * m) / STEP, 6)) * STEP for s, m in zip((high - low)[:2], (sides, margin)))
    props = tool.Drawing.get_camera_props(camera.data)
    props.width, props.height = width, height
    if depth is not None:
        camera.data.clip_end = float(depth)
    return depth is not None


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
    fit(drawing)  # the margin is measured on paper
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    ifcopenshell.api.pset.edit_pset(
        tool.Ifc.get(),
        pset=tool.Ifc.get().by_id(pset["id"]),
        properties={"Scale": ratio, "HumanScale": human_scale},
    )


def fit(drawing) -> None:
    """Frame an existing view again, after the building has grown or the scale has changed."""
    camera = tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)
    target_view = tool.Drawing.get_drawing_target_view(drawing)
    storey = None
    if target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
        # The storey it cuts through: the highest one that starts below the cut.
        cut = camera.matrix_world.translation.z
        storeys = [(o.matrix_world.translation.z, e.id()) for e in tool.Ifc.get().by_type("IfcBuildingStorey") if (o := tool.Ifc.get_object(e))]  # fmt: skip
        up = target_view == "REFLECTED_PLAN_VIEW"
        below = [s for s in storeys if s[0] <= cut + (0 if up else 1e-4)]
        storey = max(below)[1] if below else None
    deep = frame(camera, target_view, storey)
    # The view's own property set wins when the camera is read again, and only the active camera writes to it by itself
    props = tool.Drawing.get_camera_props(camera.data)
    size = {"Width": props.width, "Height": props.height, **({"Depth": camera.data.clip_end} if deep else {})}
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    if pset:
        ifcopenshell.api.pset.edit_pset(tool.Ifc.get(), pset=tool.Ifc.get().by_id(pset["id"]), properties=size)


class FitDrawingToModel(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_fit_drawing"
    bl_label = "Fit View to Model"
    bl_description = (
        "Frame the view on its storey (plans) or the whole building (sections and elevations) again, with room for "
        "section marks. Section lines get their full length again. Create the drawing again afterwards.\n\nSHIFT+CLICK for all checked drawings"
    )
    bl_options = {"REGISTER", "UNDO"}

    all_checked: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def poll(cls, context):
        if not tool.Drawing.get_active_drawing_item():
            cls.poll_message_set("No drawing selected.")
            return False
        return True

    def invoke(self, context, event):
        self.all_checked = event.type == "LEFTMOUSE" and event.shift
        return self.execute(context)

    def _execute(self, context):
        props = tool.Drawing.get_document_props()
        if self.all_checked:
            ids = [d.ifc_definition_id for d in props.drawings if d.is_drawing and d.is_selected]
        else:
            ids = [tool.Drawing.get_active_drawing_item().ifc_definition_id]
        done = 0
        for drawing in map(tool.Ifc.get().by_id, ids):
            if tool.Drawing.get_drawing_target_view(drawing) == "MODEL_VIEW":
                continue
            fit(drawing)
            camera = tool.Ifc.get_object(drawing)
            tool.Drawing.sync_object_placement(camera)
            bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
            global renew_marks
            renew_marks = True
            try:
                bonsai.core.drawing.sync_references(tool.Ifc, tool.Collector, tool.Drawing, drawing=drawing)
            finally:
                renew_marks = False
            done += 1
        self.report({"INFO"}, f"{done} view{'' if done == 1 else 's'} fitted. Create the drawings again")


def inside_border(camera: bpy.types.Object, points: list[Vector]) -> list[Vector]:
    """A section line in a view ends on the view's border, where its arrow and text would be cut away. Such an end moves
    in along the line. An end inside the view stays."""
    a, b = points[0].copy(), points[-1].copy()
    props = tool.Drawing.get_camera_props(camera.data)
    length = (b - a).length
    # Up the paper the text stands a little above the line's end; across, it lies beside the line.
    paper = 0.008 if abs((b - a).y) > abs((b - a).x) else 0.002
    ratio = _paper_ratio(camera)
    room = paper / ratio if ratio else 0
    if not room or length < 3 * room:
        return points
    along = (b - a) / length

    def at_border(p):
        return abs(p.x) > props.width / 2 - room or abs(p.y) > props.height / 2 - room

    return [a + along * room if at_border(a) else a, b - along * room if at_border(b) else b]
