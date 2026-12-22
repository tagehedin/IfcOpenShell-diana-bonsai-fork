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
"""Utsnitt: a detail callout from a plan (fork, batch 7c, 2026-12-22).

Select what the detail should show in an active plan drawing and run Utsnitt: Bonsai's own Duplicate Drawing makes
a copy of the plan (same storey, cut height and styles), named "Utsnitt N", at 1:20, its camera framed on the
selection (+ margin). Back in the plan, a dashed rectangle around the area and a text that shows the detail
drawing's name (a ``{{Name}}`` text assigned to the detail drawing, so a rename follows) are added to the plan's
annotations. Everything is one undo step.
Not done: the sheet number in the label (Bonsai shows sheet numbers only in its automatic section/elevation marks).
"""

import bpy
import ifcopenshell.api.drawing
import ifcopenshell.api.geometry
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np
from mathutils import Vector

import bonsai.core.drawing as drawing_core
import bonsai.core.geometry
import bonsai.tool as tool

MARGIN_M = 0.3
MIN_SIDE_M = 1.5
_job: dict = {}


def _active_plan(context):
    camera = context.scene.camera
    element = tool.Ifc.get_entity(camera) if camera else None
    if element is None or element.ObjectType != "DRAWING":
        return None
    if ifcopenshell.util.element.get_pset(element, "EPset_Drawing", "TargetView") not in (
        "PLAN_VIEW",
        "REFLECTED_PLAN_VIEW",
    ):
        return None
    return element


def _selection_box(context):
    pts = [o.matrix_world @ Vector(c) for o in context.selected_objects if o.type != "CAMERA" for c in o.bound_box]
    if not pts:
        return None
    xs, ys, zs = [p.x for p in pts], [p.y for p in pts], [p.z for p in pts]
    box = [min(xs) - MARGIN_M, min(ys) - MARGIN_M, max(xs) + MARGIN_M, max(ys) + MARGIN_M]
    for lo, hi in ((0, 2), (1, 3)):  # at least MIN_SIDE_M, so a detail shows some surroundings
        if box[hi] - box[lo] < MIN_SIDE_M:
            mid = (box[lo] + box[hi]) / 2
            box[lo], box[hi] = mid - MIN_SIDE_M / 2, mid + MIN_SIDE_M / 2
    return (*box, min(zs))


def _next_name(ifc_file) -> str:
    names = {a.Name for a in ifc_file.by_type("IfcAnnotation") if a.ObjectType == "DRAWING"}
    n = 1
    while f"UTSNITT {n}" in names:
        n += 1
    return f"UTSNITT {n}"


class CalloutCreate(bpy.types.Operator, tool.Ifc.Operator):
    """Step 1: the detail drawing (duplicate of the plan) and the callout in the plan, in IFC."""

    bl_idname = "bim.fork_callout_create"
    bl_label = "Callout (create)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        parent = ifc_file.by_id(_job["parent"])
        detail = drawing_core.duplicate_drawing(
            tool.Ifc, tool.Blender, tool.Drawing, tool.Geometry, drawing=parent, should_duplicate_annotations=False
        )
        name = _next_name(ifc_file)
        detail.Name = name
        group = tool.Drawing.get_drawing_group(detail)
        group.Name = name
        reference = tool.Drawing.get_drawing_reference(detail)
        if reference is not None:
            reference.Location = tool.Drawing.get_default_drawing_path(name)
            information = tool.Drawing.get_reference_document(reference)
            if information is not None:
                information.Name = name
        pset = ifcopenshell.util.element.get_pset(detail, "EPset_Drawing")
        ifcopenshell.api.pset.edit_pset(
            ifc_file, pset=ifc_file.by_id(pset["id"]), properties={"Scale": "1/20", "HumanScale": "1:20"}
        )
        _job["detail"] = detail.id()
        self._callout(ifc_file, parent, detail)

    def _callout(self, ifc_file, parent, detail):
        x0, y0, x1, y1, z = _job["box"]
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        context = tool.Drawing.get_annotation_context(
            "PLAN_VIEW", "LINEWORK"
        ) or tool.Drawing.create_annotation_context("PLAN_VIEW", "LINEWORK")
        builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
        group = tool.Drawing.get_drawing_group(parent)
        # fork review 12-22: the box is in Blender coordinates; the placement goes through the false origin (offset and
        # rotation) to project coordinates, the shapes stay relative to it (was: world coordinates written as is).
        from bonsai.bim.module.provision.operator import _to_project

        world = np.eye(4)
        world[:3, 3] = (x0, y0, z)
        m = np.array(_to_project(world), dtype=float)
        m[:3, 3] /= unit

        line = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcAnnotation", predefined_type="LINEWORK")
        line.Name = f"{detail.Name} ram"
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        curve = builder.polyline([((x - x0) / unit, (y - y0) / unit) for x, y in corners], closed=True)
        rep = builder.get_representation(context, [curve])
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=line, representation=rep)
        ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=line, matrix=m, is_si=False)

        text = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcAnnotation", predefined_type="TEXT")
        text.Name = f"{detail.Name} etikett"
        literal = ifc_file.createIfcTextLiteralWithExtent(
            "{{Name}} 1:20",
            ifc_file.createIfcAxis2Placement3D(ifc_file.createIfcCartesianPoint((0.0, (y1 - y0 + 0.1) / unit, 0.0))),
            "RIGHT",
            ifc_file.createIfcPlanarExtent(0.0, 0.0),
            "bottom-left",
        )
        rep = ifc_file.createIfcShapeRepresentation(context, "Annotation", "Annotation2D", [literal])
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=text, representation=rep)
        ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=text, matrix=m, is_si=False)
        ifcopenshell.api.drawing.assign_product(ifc_file, relating_product=detail, related_object=text)
        ifcopenshell.api.drawing.assign_product(ifc_file, relating_product=detail, related_object=line)
        ifcopenshell.api.group.assign_group(ifc_file, products=[line, text], group=group)


class CalloutFrame(bpy.types.Operator, tool.Ifc.Operator):
    """Step 2, with the detail drawing active: frame its camera on the area."""

    bl_idname = "bim.fork_callout_frame"
    bl_label = "Callout (frame)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        x0, y0, x1, y1, _z = _job["box"]
        camera = context.scene.camera
        camera.location.x = (x0 + x1) / 2
        camera.location.y = (y0 + y1) / 2
        context.view_layer.update()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, camera)
        props = tool.Drawing.get_camera_props(camera)
        props.width = x1 - x0
        props.height = y1 - y0
        props.diagram_scale = "1:20|1/20"


class Callout(bpy.types.Operator):
    bl_idname = "bim.fork_callout"
    bl_label = "Callout"
    bl_description = (
        "Make a 1:20 detail drawing of the selected objects' area from the active plan, with a callout frame and "
        "label in the plan"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or _active_plan(context) is None:
            cls.poll_message_set("Activate a plan drawing first.")
            return False
        if _selection_box(context) is None:
            cls.poll_message_set("Select what the detail should show.")
            return False
        return True

    def execute(self, context):
        parent = _active_plan(context)
        _job.clear()
        _job.update(parent=parent.id(), box=_selection_box(context))
        try:
            bpy.ops.bim.fork_callout_create()
            bpy.ops.bim.load_drawings()
            bpy.ops.bim.activate_drawing(drawing=_job["detail"], should_view_from_camera=False)
            bpy.ops.bim.fork_callout_frame()
            bpy.ops.bim.activate_drawing(drawing=parent.id(), should_view_from_camera=False)
            name = tool.Ifc.get().by_id(_job["detail"]).Name
        finally:
            _job.clear()
        self.report({"INFO"}, f"{name} made (1:20); its frame and label are in this plan.")
        return {"FINISHED"}
