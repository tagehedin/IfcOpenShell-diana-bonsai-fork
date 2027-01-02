"""One press dimensions the grid of a plan: from line to line, and the whole beyond it, between the building and the
circles. Pressed again it takes its own dimensions away and makes them as the grid is now. They only tell the distances:
typing another one doesn't move an axis, since the walls and columns on it would stay (fork, Martin 2026-12-30)."""

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.axis_grid import builder

from . import references
from .operator import add_dimension

PSET, NAME = "AS_Dimension", "Measures"
OF_THE_GRID = "GRID"
WHOLE, EACH = 10.0, 18.0  # mm on paper from the circles to the whole, and to the dimensions from line to line
SAME = 0.001  # m
BUILDING = ("IfcWall", "IfcColumn", "IfcSlab", "IfcCurtainWall", "IfcRoof")


def lines(drawing) -> list[list[np.ndarray]]:
    """The axes as the drawing shows them, (2, 2) each on the paper in metres, in groups that are parallel."""
    groups: list[tuple[np.ndarray, list[np.ndarray]]] = []
    for grid in tool.Ifc.get().by_type("IfcGrid"):
        mine: list[tuple[np.ndarray, list[np.ndarray]]] = []  # two grids are not measured to each other
        for axis in builder.all_of(grid):
            if tool.Ifc.get_object(axis) is None or not builder.is_straight(axis):
                continue
            if not (points := tool.Drawing.generate_grid_axis_reference_points(drawing, axis)):
                continue
            line = np.array([tuple(points[0])[:2], tuple(points[-1])[:2]], float)
            way = line[1] - line[0]
            if (length := np.linalg.norm(way)) < SAME:
                continue
            way = way / length
            for other, found in mine:
                if abs(way[0] * other[1] - way[1] * other[0]) < 1e-3:
                    found.append(line if way @ other > 0 else line[::-1])
                    break
            else:
                mine.append((way, [line]))
        groups += mine
    return [found for _way, found in groups if len(found) > 1]


def building(camera) -> np.ndarray:
    """The corners of the building on the paper."""
    out, inverse = [np.zeros((0, 2))], np.array(camera.matrix_world.inverted())
    for of_class in BUILDING:
        for element in tool.Ifc.get().by_type(of_class):
            obj = tool.Ifc.get_object(element)
            if obj is not None and obj.type == "MESH" and obj.visible_get():
                box = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
                out.append((box @ inverse[:3, :3].T + inverse[:3, 3])[:, :2])
    return np.concatenate(out)


def lay_out(group: list[np.ndarray], corners: np.ndarray, scale: float) -> tuple[list[np.ndarray], bool]:
    """(the points of each dimension, is there room for them beside the building)"""
    way = group[0][1] - group[0][0]
    way = way / np.linalg.norm(way)
    across = np.array((-way[1], way[0]))
    if across[0] < -1e-6 or (abs(across[0]) <= 1e-6 and across[1] < 0):
        across = -across  # read from below or from the right
    places: list[float] = []
    for place in sorted(float(line.mean(axis=0) @ across) for line in group):
        if not places or place - places[-1] > SAME:
            places.append(place)
    if len(places) < 2:
        return [], True
    # the axes can be of different length: where all of them still are
    ends = [(max(float(l[0] @ way) for l in group), -1), (min(float(l[1] @ way) for l in group), 1)]
    along = corners @ way if len(corners) else np.array([line.mean(axis=0) @ way for line in group])
    room = [max(float(along.min()) - ends[0][0], 0.0), max(ends[1][0] - float(along.max()), 0.0)]
    # at the top and at the left, unless there is clearly more room at the other end
    first = int(way[1] > 0.5 or (abs(way[1]) <= 0.5 and way[0] < 0))
    side = first if room[first] > room[1 - first] - 0.1 or room[first] > (EACH + 6) * scale / 1000 else 1 - first
    end, sign = ends[side]
    enough = room[side] >= (EACH + 4) * scale / 1000
    part = 1.0 if enough or room[side] < 0.3 else room[side] / ((EACH + 4) * scale / 1000)
    out = []
    for inwards, found in ((EACH, places), (WHOLE, [places[0], places[-1]])):
        if inwards == WHOLE and len(places) == 2:
            continue  # it would say the same again
        height = end - sign * inwards * part * scale / 1000
        out.append(np.array([across * p + way * height for p in found]))
    return out, room[side] >= 0.3


def own(drawing) -> list:
    group = tool.Drawing.get_drawing_group(drawing)
    return [
        e
        for e in (tool.Drawing.get_group_elements(group) if group else ())
        if e.is_a("IfcAnnotation")
        and ifcopenshell.util.element.get_predefined_type(e) == "DIMENSION"
        and ifcopenshell.util.element.get_pset(e, PSET, NAME) == OF_THE_GRID
    ]


class DimensionGrid(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_dimension_grid"
    bl_label = "Dimension the Grid"
    bl_description = "Dimension the grid of this plan, outside the building. Press again when the grid has changed"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or references.active_camera() is None:
            cls.poll_message_set("Open the plan to dimension first")
            return False
        return context.mode == "OBJECT"

    def _execute(self, context):
        camera = references.active_camera()
        drawing = tool.Ifc.get_entity(camera)
        if tool.Drawing.get_drawing_target_view(drawing) not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
            self.report({"WARNING"}, "The grid is dimensioned in plans. Open a plan first")
            return {"CANCELLED"}
        if not (groups := lines(drawing)):
            some = tool.Ifc.get().by_type("IfcGridAxis")
            self.report({"WARNING"}, "This plan shows no parallel axes" if some else "This project has no grid yet")
            return {"CANCELLED"}
        before = own(drawing)
        for element in before:
            if obj := tool.Ifc.get_object(element):
                tool.Geometry.delete_ifc_object(obj)
        corners, made, fits = building(camera), 0, True
        for group in groups:
            found, room = lay_out(group, corners, _scale(drawing))
            fits = fits and room
            for points in found:
                world = [camera.matrix_world @ Vector((*p, 0.0)) for p in points]
                obj = add_dimension(context, camera, world, None)
                element = tool.Ifc.get_entity(obj)
                element.Name = "Stomlinjemått"
                pset = ifcopenshell.api.pset.add_pset(tool.Ifc.get(), product=element, name=PSET)
                ifcopenshell.api.pset.edit_pset(tool.Ifc.get(), pset=pset, properties={NAME: OF_THE_GRID})
                made += 1
        for obj in context.selected_objects:
            obj.select_set(False)
        said = f"{made} dimensions {'made again' if before else 'made'}"
        if fits:
            self.report({"INFO"}, said)
        else:
            self.report({"WARNING"}, f"{said}. The axes end at the building, so they lie over it: make the axes longer")
        return {"FINISHED"}


def _scale(drawing) -> float:
    from bonsai.bim.module.dim_chain.operator import _scale_denominator

    return _scale_denominator(drawing)
