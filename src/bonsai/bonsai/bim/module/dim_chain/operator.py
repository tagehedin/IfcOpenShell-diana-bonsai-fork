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
import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.group
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.dim_chain import logic

PAPER_OFFSET_MM = 8.0
_job: dict = {}


def _active_plan(context):
    camera = context.scene.camera
    element = tool.Ifc.get_entity(camera) if camera else None
    if element is None or element.ObjectType != "DRAWING":
        return None
    if ifcopenshell.util.element.get_pset(element, "EPset_Drawing", "TargetView") != "PLAN_VIEW":
        return None
    return element


def _selected_walls(context) -> list:
    out = []
    for obj in context.selected_objects:
        e = tool.Ifc.get_entity(obj)
        if e is not None and e.is_a("IfcWall"):
            out.append(e)
    return out


def _scale_denominator(drawing) -> float:
    scale = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Scale") or "1/100"
    try:
        a, b = scale.split("/")
        return float(b) / float(a)
    except ValueError:
        return 100.0


class DimensionChainCreate(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_dimension_chain_create"
    bl_label = "Dimension Chain (Create)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        from bonsai.bim.module.rooms import rooms_core

        ifc_file = tool.Ifc.get()
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        drawing = ifc_file.by_id(_job["drawing"])
        walls = [ifc_file.by_id(i) for i in _job["walls"]]
        storeys = {rooms_core.get_storey(w) for w in walls} - {None}
        neighbours = [
            e
            for s in storeys
            for e in ifcopenshell.util.element.get_decomposition(s)
            if e.is_a("IfcWall") or e.is_a("IfcColumn") or e.is_a("IfcCurtainWall")
        ]
        openings = {w.id(): [r.RelatedOpeningElement for r in (w.HasOpenings or [])] for w in walls}
        shapes = rooms_core.build_shapes(
            ifc_file, set(neighbours) | set(walls) | {o for v in openings.values() for o in v}
        )
        polys = {}
        for eid, shape in shapes.items():
            polys[eid] = logic.footprint_all(shape)
        centre_pts = [p.centroid for p in polys.values() if p is not None]
        centre = (np.mean([c.x for c in centre_pts]), np.mean([c.y for c in centre_pts])) if centre_pts else (0.0, 0.0)
        offset = PAPER_OFFSET_MM / 1000.0 * _scale_denominator(drawing)
        context_ = tool.Drawing.get_annotation_context(
            "PLAN_VIEW", "DIMENSION"
        ) or tool.Drawing.create_annotation_context("PLAN_VIEW", "DIMENSION")
        builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
        group = tool.Drawing.get_drawing_group(drawing)
        made = 0
        for wall in walls:
            poly = polys.get(wall.id())
            if poly is None:
                continue
            m = ifcopenshell.util.placement.get_local_placement(wall.ObjectPlacement).copy()
            m[:3, 3] *= unit
            o, d = logic.axis_of(m)
            ts = logic.chain(
                poly,
                o,
                d,
                [polys.get(x.id()) for x in openings[wall.id()]],
                [p for e, p in polys.items() if e != wall.id() and e not in {x.id() for x in openings[wall.id()]}],
            )
            if len(ts) < 2:
                continue
            pts = logic.line_points(poly, o, d, ts, centre, offset)
            z = shapes[wall.id()]["bottom_z"]
            pm = np.eye(4)
            pm[2, 3] = z / unit
            dim = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcAnnotation", predefined_type="DIMENSION")
            dim.Name = f"Måttkedja {wall.Name or ''}".strip()
            curve = builder.polyline([(x / unit, y / unit) for x, y in pts])
            rep = ifc_file.createIfcShapeRepresentation(
                context_, "Annotation", "Annotation2D", [ifc_file.createIfcGeometricCurveSet([curve])]
            )
            ifcopenshell.api.geometry.assign_representation(ifc_file, product=dim, representation=rep)
            ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=dim, matrix=pm, is_si=False)
            ifcopenshell.api.group.assign_group(ifc_file, products=[dim], group=group)
            made += 1
        _job["made"] = made


class DimensionChain(bpy.types.Operator):
    bl_idname = "bim.fork_dimension_chain"
    bl_label = "Dimension Chain"
    bl_description = (
        "Dimension the selected walls in the active plan: wall ends, opening edges and meeting walls, as one chain "
        "per wall, outside the building"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or _active_plan(context) is None:
            cls.poll_message_set("Activate a plan drawing first.")
            return False
        if not _selected_walls(context):
            cls.poll_message_set("Select the walls to dimension.")
            return False
        return True

    def execute(self, context):
        drawing = _active_plan(context)
        _job.clear()
        _job.update(drawing=drawing.id(), walls=[w.id() for w in _selected_walls(context)])
        try:
            bpy.ops.bim.fork_dimension_chain_create()
            made = _job.get("made", 0)
            bpy.ops.bim.activate_drawing(drawing=drawing.id(), should_view_from_camera=False)
        finally:
            _job.clear()
        self.report({"INFO"} if made else {"WARNING"}, f"{made} dimension chains added.")
        return {"FINISHED"}
