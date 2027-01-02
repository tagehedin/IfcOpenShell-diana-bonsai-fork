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

"""Walls and slopes (fork, 2027-01-02): a wall that stands on a slope, and one that is cut by it.

Bonsai makes a wall as high as the roof. Here it ends down against it: the side of a dormer, a wall above a lower roof. A
wall that stands beside a slope, as the side of a dormer does, goes down to the underside, so that the roof closes against
it; one that stands over the slope goes down to its upper side. And a wall that goes up through a slope is cut off at the
underside and keeps its height, as an inner wall that is under the slope only at one end.
Every wall finds its own slopes among those that are selected."""

from __future__ import annotations

import bpy
import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.shape
import ifcopenshell.util.unit
import numpy as np
import shapely

import bonsai.tool as tool

BOTTOM = "BOTTOM"  # Description of the relation from the roof to a wall that stands on it, as Bonsai's own TOP
CUT = "CUT"  # .. and to one that is cut off by it
NEAR = 0.5  # m in plan between a wall and its slope: what is farther off is another roof
OVER = 0.5  # of the wall's own plan over the slope: then it stands on the upper side


def stands_on(wall: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    """The relations to the roofs a wall stands on or is cut by."""
    return [r for r in wall.ConnectedFrom if r.is_a() == "IfcRelConnectsElements" and r.Description in (BOTTOM, CUT)]


def _footprint(obj: bpy.types.Object):
    world = obj.matrix_world
    return shapely.MultiPoint([(world @ v.co).to_2d().to_tuple() for v in obj.data.vertices]).convex_hull


def _planes(obj: bpy.types.Object):
    """((point, normal) of the largest upper side, (point, normal) of the largest under side), normals up; or None."""
    world, turn, found = obj.matrix_world, obj.matrix_world.to_3x3(), {}
    for face in obj.data.polygons:
        normal = (turn @ face.normal).normalized()
        if abs(normal.z) < 0.1:
            continue
        up = normal if normal.z > 0 else -normal
        key = (normal.z > 0, *(round(c, 3) for c in up), round(up.dot(world @ face.center), 3))
        area, _point, _up = found.get(key, (0.0, None, None))
        found[key] = (area + face.area, world @ face.center, up)
    sides = []
    for above in (True, False):
        largest = max((v for k, v in found.items() if k[0] is above), key=lambda v: v[0], default=None)
        if largest is None:
            return None
        sides.append(largest[1:])
    return tuple(sides)


def roof_of(wall: bpy.types.Object, roofs: list):
    """(roof, whether the wall stands over it) among [(object, footprint)]; (None, False) when none is near."""
    own = _footprint(wall)
    if not roofs or own.area <= 0:
        return None, False

    def nearness(roof):
        area = own.intersection(roof[1]).area / own.area
        return -round(area, 2), round(own.distance(roof[1]), 3), -own.buffer(0.1).intersection(roof[1]).area

    best = min(roofs, key=nearness)
    if own.distance(best[1]) > NEAR:
        return None, False
    return best[0], own.intersection(best[1]).area / own.area > OVER


def _name_shape(wall: ifcopenshell.entity_instance) -> None:
    """A wall that is cut is "Clipping" in IFC, one that is not is "SweptSolid"."""
    body = tool.Geometry.get_body_representation(wall)
    if body and (kind := ifcopenshell.util.representation.guess_type(body.Items)):
        body.RepresentationType = kind


def _remove(relation: ifcopenshell.entity_instance) -> None:
    history = relation.OwnerHistory
    tool.Ifc.get().remove(relation)
    if history is not None:
        ifcopenshell.util.element.remove_deep2(tool.Ifc.get(), history)


def let_go(wall: ifcopenshell.entity_instance) -> bool:
    """The wall has its own base and top again. Returns whether there was anything to take away."""
    relations = stands_on(wall)
    for relation in relations:
        _remove(relation)
    if relations:
        _shape(wall)
    return bool(relations)


def roof_deleted(roof: ifcopenshell.entity_instance, going: set[int]) -> None:
    """The walls of a roof are no longer cut by it when it is deleted. going: ids of what is deleted at the same time."""
    freed = []
    for relation in roof.ConnectedTo:
        wall = relation.RelatedElement
        if relation.is_a() == "IfcRelConnectsElements" and relation.Description in (BOTTOM, CUT):
            _remove(relation)
            if wall.id() not in going and (obj := tool.Ifc.get_object(wall)) is not None:
                _shape(wall)
                freed.append(obj)
    if freed:
        tool.Model.reload_body_representation(freed)


def _half_space(wall: ifcopenshell.entity_instance, roof_obj: bpy.types.Object, side: tuple, below: bool):
    """Everything below (or above) one side of a roof, in the wall's own directions and the project's unit."""
    ifc_file, (point, normal) = tool.Ifc.get(), side
    back = np.linalg.inv(ifcopenshell.util.placement.get_placement(wall.ObjectPlacement))
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    offset = tool.Surveyor.get_absolute_matrix(roof_obj) @ np.linalg.inv(np.array(roof_obj.matrix_world))
    place = (offset @ np.array((*point, 1.0)))[:3] / scale
    at = (back @ np.array((*place, 1.0)))[:3]
    axis = back[:3, :3] @ offset[:3, :3] @ np.array(normal)
    axis /= np.linalg.norm(axis)
    along = np.cross((0.0, 1.0, 0.0) if abs(axis[1]) < 0.9 else (1.0, 0.0, 0.0), axis)
    along /= np.linalg.norm(along)
    plane = ifc_file.create_entity(
        "IfcPlane",
        ifc_file.create_entity(
            "IfcAxis2Placement3D",
            ifc_file.create_entity("IfcCartesianPoint", [float(c) for c in at]),
            ifc_file.create_entity("IfcDirection", [float(c) for c in axis]),
            ifc_file.create_entity("IfcDirection", [float(c) for c in along]),
        ),
    )
    return ifc_file.create_entity("IfcHalfSpaceSolid", plane, below)  # True: the side the axis points away from


def _shape(wall: ifcopenshell.entity_instance) -> None:
    """Cut the wall by the roofs it is related to, and by no others."""
    for boolean in tool.Model.get_manual_booleans(wall):
        if (cutter := boolean.SecondOperand) is not None and cutter.is_a() == "IfcHalfSpaceSolid":
            tool.Geometry.remove_representation_item(cutter, wall)
    own = _footprint(tool.Ifc.get_object(wall))
    booleans = []
    for relation in stands_on(wall):
        roof = tool.Ifc.get_object(relation.RelatingElement)
        sides = _planes(roof) if roof is not None else None
        if sides is None:
            continue
        below = relation.Description == BOTTOM
        over = below and own.intersection(_footprint(roof)).area / own.area > OVER
        for extrusion in ifcopenshell.util.shape.get_base_extrusions(wall) or []:
            cutter = _half_space(wall, roof, sides[0 if over else 1], below)
            booleans += ifcopenshell.api.geometry.add_boolean(
                tool.Ifc.get(), first_item=extrusion, second_items=[cutter]
            )
    if booleans:
        tool.Model.mark_manual_booleans(wall, booleans)
    _name_shape(wall)


def _reaches(wall: bpy.types.Object, side: tuple, above: bool) -> bool:
    """Whether some of the wall is above (or below) one side of a roof."""
    point, normal = side
    heights = [normal.dot(wall.matrix_world @ v.co - point) for v in wall.data.vertices]
    return max(heights) > 0.001 if above else min(heights) < -0.001


def relate(wall_obj: bpy.types.Object, roofs: list[bpy.types.Object], kind: str) -> None:
    """The wall stands on, or is cut by, these roofs, instead of those it stood on or was cut by before."""
    wall = tool.Ifc.get_entity(wall_obj)
    if tool.Ifc.is_moved(wall_obj):
        tool.Geometry.run_edit_object_placement(obj=wall_obj)
    for relation in stands_on(wall):
        if relation.Description == kind:
            _remove(relation)
    for roof in roofs:
        ifcopenshell.api.geometry.connect_element(
            tool.Ifc.get(), relating_element=tool.Ifc.get_entity(roof), related_element=wall, description=kind
        )
    _shape(wall)


def _selected(context) -> tuple[list, list]:
    """(walls, roofs) of what is selected."""
    walls, roofs = [], []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is None or obj.type != "MESH":
            continue
        if tool.Model.get_usage_type(element) == "LAYER2":
            walls.append(obj)
        elif element.is_a("IfcSlab") or element.is_a("IfcRoof") or element.is_a("IfcCovering"):
            roofs.append(obj)
    return walls, roofs


class _WallsAndRoofs:
    bl_options = {"REGISTER", "UNDO"}
    kind = BOTTOM

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not context.selected_objects:
            cls.poll_message_set("Select walls and a roof first")
            return False
        return True

    def _execute(self, context):
        walls, roofs = _selected(context)
        walls = [w for w in walls if ifcopenshell.util.shape.get_base_extrusions(tool.Ifc.get_entity(w))]
        places = [(r, _footprint(r)) for r in roofs if _planes(r) is not None]
        if not walls or not places:
            self.report({"WARNING"}, "Select walls and at least one roof slope")
            return {"CANCELLED"}
        done, left = [], 0
        for wall in walls:
            if found := self.roofs_of(wall, places):
                relate(wall, found, self.kind)
                done.append(wall)
            else:
                left += 1
        words = []
        if done:
            tool.Model.reload_body_representation(done)
            words.append(f"{len(done)} {self.many if len(done) > 1 else self.one}")
        if left:
            words.append(f"{left} {self.others}")
        self.report({"INFO"} if done else {"WARNING"}, ". ".join(words))
        return {"FINISHED"}


class WallsStandOnRoof(_WallsAndRoofs, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_walls_on_roof"
    bl_label = "Walls Stand on It"
    bl_description = (
        "Select walls and one or more roof slopes. Each wall ends down against the slope that is nearest: the side of a "
        "dormer, or a wall above a lower roof"
    )
    one, many = "wall stands on the roof", "walls stand on the roof"
    others = "left as before: no selected slope beside them, or wholly below it"

    def roofs_of(self, wall, places) -> list:
        roof, over = roof_of(wall, places)
        return [roof] if roof is not None and _reaches(wall, _planes(roof)[0 if over else 1], above=True) else []


class WallsCutByRoof(_WallsAndRoofs, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_walls_cut_by_roof"
    bl_label = "Walls Cut by It"
    bl_description = (
        "Select walls and one or more roof slopes. What goes up through a slope is taken away, and the walls keep their "
        "height where there is room for it"
    )
    kind = CUT
    one, many = "wall is cut by the roof", "walls are cut by the roof"
    others = "left as before: they don't go up through a selected slope"

    def roofs_of(self, wall, places) -> list:
        own, before = _footprint(wall), {r.RelatingElement for r in stands_on(tool.Ifc.get_entity(wall))}
        found = []
        for roof, area in places:
            if own.intersection(area).area < 0.01:
                continue
            side = _planes(roof)[1]
            # all of it above: it stands on the roof, and is not under it
            if tool.Ifc.get_entity(roof) in before or _reaches(wall, side, True) and _reaches(wall, side, False):
                found.append(roof)
        return found


class WallsLetGoOfRoof(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_walls_off_roof"
    bl_label = "Let Go of the Roof"
    bl_description = (
        "The selected walls have their own base and top again, as before they stood on a roof or were cut by it"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(tool.Ifc.get() and context.selected_objects)

    def _execute(self, context):
        freed = [o for o in _selected(context)[0] if let_go(tool.Ifc.get_entity(o))]
        if not freed:
            self.report({"INFO"}, "None of the walls stands on a roof or is cut by one")
            return {"CANCELLED"}
        tool.Model.reload_body_representation(freed)
        return {"FINISHED"}
