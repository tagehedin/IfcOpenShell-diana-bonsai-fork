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

"""Flip Side (diana-bonsai-fork): a wall is turned over to the other side of the line it was drawn along, as in Revit.
A wall that was drawn along its middle stays where it is, and its layers change places. Bonsai's own Flip Wall leaves
every wall in place and moves the line instead."""

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix

import bonsai.bim.handler
import bonsai.tool as tool


def _usage(element):
    if element is None or not element.is_a("IfcWall"):
        return None
    usage = ifcopenshell.util.element.get_material(element)
    if usage is None or not usage.is_a("IfcMaterialLayerSetUsage") or usage.LayerSetDirection != "AXIS2":
        return None
    return usage


def flip(element) -> None:
    """Mirror the layers in the line; what is in the wall goes with it, without being turned round."""
    from bonsai.bim.module.model import curved_wall

    usage = _usage(element)
    thickness = sum(layer.LayerThickness for layer in usage.ForLayerSet.MaterialLayers)
    offset = usage.OffsetFromReferenceLine or 0.0
    sense = 1 if usage.DirectionSense == "POSITIVE" else -1
    usage.OffsetFromReferenceLine = -offset
    usage.DirectionSense = "NEGATIVE" if sense > 0 else "POSITIVE"
    across = -(2 * offset + sense * thickness)  # from the old middle of the wall to the new one
    if abs(across) < 1e-9:
        return
    ifc_file = tool.Ifc.get()
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    arc = curved_wall.arc_of(element)
    wall = ifcopenshell.util.placement.get_placement(element.ObjectPlacement)
    for rel in element.HasOpenings or ():
        opening = rel.RelatedOpeningElement
        matrix = ifcopenshell.util.placement.get_placement(opening.ObjectPlacement)
        direction = wall[:3, 1]
        if arc:
            local = Matrix((np.linalg.inv(wall) @ matrix).tolist())
            x, _ = curved_wall._flat(arc, local.translation * unit)
            direction = wall[:3, :3] @ np.array(curved_wall._frame(arc, x).col[1][:3])
        matrix[:3, 3] += direction * across
        ifcopenshell.api.geometry.edit_object_placement(
            ifc_file, product=opening, matrix=matrix, is_si=False, should_transform_children=True
        )
        for filling in (r.RelatedBuildingElement for r in opening.HasFillings or ()):
            if obj := tool.Ifc.get_object(filling):
                place = ifcopenshell.util.placement.get_placement(filling.ObjectPlacement, should_return_si=True)
                obj.matrix_world = tool.Loader.apply_blender_offset_to_matrix_world(obj, place)
                tool.Geometry.record_object_position(obj)


class FlipAcross(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_flip_wall"
    bl_label = "Flip Side"
    bl_description = "Turn the wall over to the other side of the line it was drawn along"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if any(_usage(tool.Ifc.get_entity(o)) for o in context.selected_objects):
            return True
        cls.poll_message_set("Select a wall with layers")
        return False

    def _execute(self, context):
        from bonsai.bim.module.model import curved_wall, wall

        wall._commit_pending_wall_edits_for_selection(context)
        found = [(e, o) for o in context.selected_objects if _usage(e := tool.Ifc.get_entity(o))]
        done = []
        for element, obj in found:
            if tool.Parametric.is_fillet_corner_wall(element):  # it is laid in line with its walls again and again
                if len(found) == 1:
                    self.report({"ERROR"}, "A rounded corner follows the walls it joins. Flip those walls instead")
                continue
            tool.Geometry.commit_placement_if_moved(obj)
            for rel in element.HasOpenings or ():
                for filling in (r.RelatedBuildingElement for r in rel.RelatedOpeningElement.HasFillings or ()):
                    if door := tool.Ifc.get_object(filling):
                        tool.Geometry.commit_placement_if_moved(door)
            if (arc := curved_wall.arc_of(element)) and not curved_wall.fits(
                arc, tuple(-y for y in curved_wall.faces_y(element))
            ):
                self.report({"ERROR"}, f"There is no room for {element.Name or 'the wall'} on the inside of its curve")
                continue
            flip(element)
            done.append(obj)
        if done:
            tool.Model.recalculate_walls(done)  # with the walls they are joined to
            for obj in done:
                if tool.Model.has_underside_connection(tool.Ifc.get_entity(obj)):
                    tool.Model.regenerate_wall(obj)
            wall._resync_walls_after_mutation(done)
            bonsai.bim.handler.refresh_ui_data()
