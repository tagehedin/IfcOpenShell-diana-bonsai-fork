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
WHOLE_OFFSET_MM = 14.0  # the whole length, outside the chain of an outer wall
CHAIN = "Måttkedja"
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


def _dimensions(group) -> list:
    """The dimensions of the open drawing and their points in plan."""
    out = []
    for element in tool.Drawing.get_group_elements(group):
        if element.is_a("IfcAnnotation") and ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION":
            obj = tool.Ifc.get_object(element)
            if isinstance(obj, bpy.types.Object) and isinstance(obj.data, bpy.types.Curve):
                points = [tuple((obj.matrix_world @ p.co.xyz).xy) for s in obj.data.splines for p in s.points]
                if len(points) > 1 and points[0] != points[-1]:
                    out.append((element, points))
    return out


def _delete(annotation) -> None:
    obj = tool.Ifc.get_object(annotation)
    tool.Geometry.delete_ifc_object(obj)
    try:
        bpy.data.objects.remove(obj)
    except ReferenceError:
        pass


class DimensionChainCreate(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_dimension_chain_create"
    bl_label = "Dimension Chain (Create)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        from bonsai.bim.module.frame import builder as frames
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
        neighbours = frames.without_frames(set(neighbours))  # the studs inside the walls are not dimensioned
        openings = {w.id(): [r.RelatedOpeningElement for r in (w.HasOpenings or [])] for w in walls}
        of_openings = {o.id() for v in openings.values() for o in v}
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
        rows, lengths = [], []  # (name, points, z)
        for wall in walls:
            poly = polys.get(wall.id())
            if poly is None:
                continue
            m = ifcopenshell.util.placement.get_local_placement(wall.ObjectPlacement).copy()
            m[:3, 3] *= unit
            o, d = logic.axis_of(m)
            own = {x.id() for x in openings[wall.id()]}
            others = [p for e, p in polys.items() if e != wall.id() and e not in own and e not in of_openings]
            ts = logic.chain(poly, o, d, [polys.get(x) for x in own], others)
            if len(ts) < 2:
                continue
            z = shapes[wall.id()]["bottom_z"]
            rows.append((f"{CHAIN} {wall.Name or ''}", logic.line_points(poly, o, d, ts, centre, offset), z))
            if len(ts) > 3 and ifcopenshell.util.element.get_pset(wall, "Pset_WallCommon", "IsExternal"):
                away = offset * WHOLE_OFFSET_MM / PAPER_OFFSET_MM
                along = logic.whole(poly, o, d, others)
                lengths.append((f"Helmått {wall.Name or ''}", logic.line_points(poly, o, d, along, centre, away), z))
            made += 1
        # Once is enough for a length of the building: below it and to the left of it, if it is the same on both sides
        old = _dimensions(group)
        there = [points for _, points in old if len(points) == 2]
        for row in sorted(lengths, key=lambda r: np.sum(r[1])):
            if not any(logic.same_length(row[1], points) for points in there):
                rows.append(row)
                there.append(row[1])
        for name, points, z in rows:
            for again in [i for i in old if (i[0].Name or "").startswith(CHAIN) and logic.same_line(points, i[1])]:
                old.remove(again)
                _delete(again[0])
            pm = np.eye(4)
            pm[2, 3] = z / unit
            dim = ifcopenshell.api.root.create_entity(
                ifc_file, ifc_class="IfcAnnotation", predefined_type="DIMENSION", name=name.strip()
            )
            curve = builder.polyline([(x / unit, y / unit) for x, y in points])
            rep = ifc_file.createIfcShapeRepresentation(
                context_, "Annotation", "Annotation2D", [ifc_file.createIfcGeometricCurveSet([curve])]
            )
            ifcopenshell.api.geometry.assign_representation(ifc_file, product=dim, representation=rep)
            ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=dim, matrix=pm, is_si=False)
            ifcopenshell.api.group.assign_group(ifc_file, products=[dim], group=group)
        _job["made"] = made
        # Opening the drawing again, as before, hid them: Blender did not count them to the view yet
        tool.Drawing.import_annotations_in_group(group)


class DimensionChain(bpy.types.Operator):
    bl_idname = "bim.fork_dimension_chain"
    bl_label = "Dimension Chain"
    bl_description = (
        "Dimension the selected walls in the active plan: wall ends, opening edges and meeting walls, as one chain "
        "per wall, outside the building. An outer wall gets the building's whole length too, once if it is the same on both sides. "
        "Press again after changes: the chain of the same wall is replaced"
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
        finally:
            _job.clear()
        self.report({"INFO"} if made else {"WARNING"}, f"{made} dimension chains added.")
        return {"FINISHED"}
