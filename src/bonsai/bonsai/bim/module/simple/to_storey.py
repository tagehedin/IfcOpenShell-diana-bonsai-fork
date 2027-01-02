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

"""Storey on the card: move what is selected to another storey. Its base keeps its height above the storey, so the object
goes up or down by as much as the storeys differ, with the doors, windows and parts that belong to it."""

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit

import bonsai.core.spatial
import bonsai.tool as tool
from bonsai.bim.module.spatial import storey_order

from . import card, storeys


def storey_of(element):
    """The storey it stands on, also when it is in a room. None: on no storey."""
    place = ifcopenshell.util.element.get_container(element)
    while place is not None and not place.is_a("IfcBuildingStorey"):
        place = ifcopenshell.util.element.get_aggregate(place)
    return place


def name(obj, element) -> str | None:
    """For the card. What sits in a wall or is part of something goes where that goes."""
    if getattr(element, "FillsVoids", None) or ifcopenshell.util.element.get_aggregate(element):
        return None
    if not hasattr(element, "ContainedInStructure"):
        return None
    storey = storey_of(element)
    return (storey.Name or "Unnamed") if storey else "None"


def leading(found) -> list:
    """Of several selected (object, element): those that don't go along with another one of them. A door goes with its
    wall, and a part with the whole."""
    chosen = {element for _obj, element in found}

    def goes_along(element) -> bool:
        fills = getattr(element, "FillsVoids", None)
        wall = tool.Spatial.get_host_element(element) if fills else None
        return wall in chosen or ifcopenshell.util.element.get_aggregate(element) in chosen

    return [(obj, element) for obj, element in found if not goes_along(element)] or list(found)


def choose() -> None:
    """The storeys as in the ladder, the highest first."""
    now = {storey_of(e) for _o, e in leading(card.subjects(bpy.context))}
    now = now.pop().id() if len(now) == 1 and None not in now else 0

    def draw(menu, context):
        for storey, its_name, height, _active, _shown in storeys.rows():
            icon = "CHECKMARK" if storey == now else "BLANK1"
            op = menu.layout.operator(ToStorey.bl_idname, text=f"{its_name}   {height}", icon=icon)
            op.storey = storey

    bpy.context.window_manager.popup_menu(draw, title="Move to Storey")


def _belongs(element) -> list:
    """The element and everything that is placed on it: openings, their doors and windows, parts. Parents first."""
    found, todo = {element.id(): element}, [element]
    while todo:
        one = todo.pop(0)
        after = list(ifcopenshell.util.element.get_decomposition(one))
        if one.ObjectPlacement is not None:
            for placement in one.ObjectPlacement.ReferencedByPlacements:
                after += placement.PlacesObject
        for other in after:
            if other.id() not in found and other.is_a("IfcProduct"):
                found[other.id()] = other
                todo.append(other)
    return list(found.values())


def _heights(element) -> tuple[float, float] | None:
    obj = tool.Ifc.get_object(element)
    if obj is None:
        return None
    heights = [(obj.matrix_world @ card.Vector(c)).z for c in obj.bound_box]
    return min(heights), max(heights)


def _let_go(rises: dict) -> int:
    """Undo joins with walls and slabs that stay behind and no longer touch. rises: {element: metres}"""
    pairs = set()
    for element, rise in rises.items():
        rels = (*(getattr(element, "ConnectedTo", None) or ()), *(getattr(element, "ConnectedFrom", None) or ()))
        for rel in rels:
            other = rel.RelatedElement if rel.RelatingElement == element else rel.RelatingElement
            top = rel.is_a() == "IfcRelConnectsElements" and rel.Description == "TOP"
            if (
                other in rises
                and abs(rises[other] - rise) < 1e-6
                or not (rel.is_a("IfcRelConnectsPathElements") or top)
            ):
                continue
            mine, others = _heights(element), _heights(other)
            if not top and mine and others and min(mine[1] + rise, others[1]) - max(mine[0] + rise, others[0]) > 0.01:
                continue  # still beside each other
            pairs.add((element.GlobalId, other.GlobalId))
    for a, b in pairs:
        bpy.ops.bim.disconnect_elements("EXEC_DEFAULT", element_a_guid=a, element_b_guid=b)
    return len(pairs)


def _lift(context, elements: list, rise: float, unit: float) -> None:
    ifc_file = tool.Ifc.get()
    placed = [e for e in elements if e.ObjectPlacement is not None and e.ObjectPlacement.is_a("IfcLocalPlacement")]
    matrices = [ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement) for e in placed]
    objects = [(obj, obj.matrix_world.copy()) for e in elements if (obj := tool.Ifc.get_object(e))]
    for element, matrix in zip(placed, matrices):
        matrix[2][3] += rise / unit
        ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=element, matrix=matrix, is_si=False)
    for obj, matrix in objects:
        matrix.translation.z += rise
        if obj.parent:
            context.view_layer.update()
        obj.matrix_world = matrix
    context.view_layer.update()
    for obj, _matrix in objects:
        tool.Geometry.record_object_position(obj)


class ToStorey(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_to_storey"
    bl_label = "Move to Storey"
    bl_description = "Move it to this storey. Its base keeps the same height above the storey"
    bl_options = {"REGISTER", "UNDO"}

    storey: bpy.props.IntProperty(options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return bool(card.subjects(context))

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        storey = next((s for s in ifc_file.by_type("IfcBuildingStorey") if s.id() == self.storey), None)
        if storey is None:
            self.report({"ERROR"}, "This storey is no longer in the project")
            return {"CANCELLED"}
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        storey_order.sorted_storeys(ifc_file)
        rises = {}
        for obj, element in card.subjects(context):
            before = storey_of(element)
            if name(obj, element) is None or before == storey:
                continue
            tool.Geometry.commit_placement_if_moved(obj)
            rises[element] = (storey_order.elevation(storey) - storey_order.elevation(before)) * unit if before else 0.0
        if not rises:
            return {"FINISHED"}
        apart = _let_go(rises)
        for element, rise in rises.items():
            all_of_it = _belongs(element)
            contained = [e for e in all_of_it if getattr(e, "ContainedInStructure", None) or e == element]
            objects = [obj for e in contained if (obj := tool.Ifc.get_object(e))]
            bonsai.core.spatial.assign_container(tool.Ifc, tool.Collector, tool.Spatial, container=storey, objs=objects)
            if abs(rise) > 1e-9:
                _lift(context, all_of_it, rise, unit)
        card.forget()
        tool.Blender.update_viewport()
        what = f"{len(rises)} objects are" if len(rises) > 1 else "It is"
        col = storeys._collection(storey)
        notes = [" That storey is hidden now: click it in the ladder"] if col and not col.bim_storey_is_visible else []
        notes += [" Joins with walls or floors that stayed behind are undone"] if apart else []
        self.report({"INFO"}, f"{what} on {storey.Name or 'the storey'} now.{'.'.join(notes)}")
        return {"FINISHED"}
