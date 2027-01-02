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

"""Grid lines on paper: a thin dash-dotted line and a round bubble with the name, at the ends you choose
(fork, 2027-01-02).

A bubble used to sit on both ends, drawn with the pen of the notes. An office puts it at one end, where the line has
room beside the building: the lines across at the left, the others above or below. Which end is a matter of each line
in each drawing, so it is kept on the line's note ("EPset_Annotation".Bubbles), and it is asked for by where the end
is on paper, not by which end the axis was drawn from."""

from __future__ import annotations

import math
import re

import bpy
import ifcopenshell
import ifcopenshell.util.element

import bonsai.tool as tool

PSET, PROP = "EPset_Annotation", "Bubbles"
RADIUS = 6.0  # mm on paper
DASHES = "15.875, 4.7625, 6.35, 4.7625"  # mm on paper: long, gap, short, gap
LAYER = "IfcAnnotation-GRID"  # its row in Layer Properties, and its layer in the DXF
ACI = 4  # 0.13 black, unless Line Weights says otherwise
ENDS = {
    "BOTH": "At Both Ends",
    "FIRST": "At the Left or Top End",
    "LAST": "At the Right or Bottom End",
    "NONE": "No Bubbles",
}


def ends_of(element) -> str:
    wanted = ifcopenshell.util.element.get_pset(element, PSET, PROP)
    return wanted if wanted in ENDS else "BOTH"


def put(element, ends: str) -> bool:
    """Whether anything changed."""
    import ifcopenshell.api.pset

    if ends_of(element) == ends:
        return False
    file, found = tool.Ifc.get(), ifcopenshell.util.element.get_pset(element, PSET)
    pset = file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(file, product=element, name=PSET)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={PROP: ends})
    return True


def lines_of(drawing) -> dict[tuple, ifcopenshell.entity_instance]:
    """{(the grid, the name of the axis): its line in the drawing}"""
    group, out = tool.Drawing.get_drawing_group(drawing), {}
    for element in (tool.Drawing.get_group_elements(group) if group else None) or ():
        if element.is_a("IfcAnnotation") and element.ObjectType == "GRID":
            grid = tool.Drawing.get_assigned_product(element)
            out[grid.id() if grid else 0, element.Name] = element
    return out


def as_in(source, drawing) -> int:
    """The bubbles of another plan stand at the same ends. How many lines changed."""
    theirs = lines_of(drawing)
    return sum(put(theirs[key], ends_of(line)) for key, line in lines_of(source).items() if key in theirs)


def has_bubbles(ends: str, across: float, down: float) -> tuple[bool, bool]:
    """(at its start, at its end) for a line that runs this far to the right and this far down on paper."""
    if ends in ("BOTH", "NONE"):
        return (ends == "BOTH",) * 2
    forward = across > 0 if abs(across) >= abs(down) else down > 0  # it starts at the left, or at the top
    return (forward, not forward) if ends == "FIRST" else (not forward, forward)


def draw(svg, start, end, classes: str, tag: str, ends: str, pen: tuple[str, float], text_style: dict) -> None:
    """start, end: Vectors in mm on paper. The bubbles stand outside the ends."""
    colour, width = pen
    look = f"stroke: {colour}; stroke-width: {width:.3f}"
    line = svg.add(svg.line(start=tuple(start), end=tuple(end), class_=classes))
    line["stroke-dasharray"] = DASHES
    line["style"] = f"{look}; marker-start: none; marker-end: none"
    along = end - start
    if along.length < 1e-6:
        return
    along.normalize()
    for shown, at, out in zip(has_bubbles(ends, along.x, along.y), (start, end), (-along, along)):
        if shown:
            middle = at + out * RADIUS
            svg.add(
                svg.circle(
                    center=tuple(middle),
                    r=RADIUS,
                    class_=classes,
                    style=f"{look}; fill: white; stroke-dasharray: none",
                )
            )
            svg.add(svg.text(tag, insert=tuple(middle), class_="GRID", **text_style))


def family(element) -> list:
    """The grid lines of its drawing that run the same way and share its letters (A1, A2, A3 ...), itself first."""
    obj = tool.Ifc.get_object(element)
    group = next((r.RelatingGroup for r in element.HasAssignments or [] if r.is_a("IfcRelAssignsToGroup")), None)
    if obj is None or group is None:
        return [element]
    way, letters = _way(obj), _letters(element)
    found = [element]
    for other in tool.Drawing.get_group_elements(group) or []:
        if other == element or not other.is_a("IfcAnnotation") or other.ObjectType != "GRID":
            continue
        other_obj = tool.Ifc.get_object(other)
        if other_obj is None or _letters(other) != letters or (theirs := _way(other_obj)) is None or way is None:
            continue
        if abs(way.cross(theirs).length) < math.sin(math.radians(1)):
            found.append(other)
    return found


def _letters(element) -> str:
    return re.match(r"[^\d]*", element.Name or "").group(0)


def _way(obj):
    if obj.type != "MESH" or len(obj.data.vertices) < 2:
        return None
    a, b = (obj.matrix_world @ v.co for v in obj.data.vertices[:2])
    return (b - a).normalized() if (b - a).length > 1e-9 else None


class SetBubbles(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_grid_bubbles"
    bl_label = "Where the Bubbles Stand"
    bl_description = "The round mark with the name of a grid line, in this drawing"
    bl_options = {"REGISTER", "UNDO"}

    ends: bpy.props.EnumProperty(name="Bubbles", items=[(k, v, "") for k, v in ENDS.items()])
    beside: bpy.props.BoolProperty(
        name="The Lines beside It Too", description="Every line with the same letter that runs the same way"
    )

    @classmethod
    def poll(cls, context):
        element = tool.Ifc.get_entity(context.active_object) if context.active_object else None
        return bool(element and element.is_a("IfcAnnotation") and element.ObjectType == "GRID")

    def _execute(self, context):
        element = tool.Ifc.get_entity(context.active_object)
        for line in family(element) if self.beside else [element]:
            put(line, self.ends)
        for area in context.screen.areas if context.screen else ():
            area.tag_redraw()
        return {"FINISHED"}


class BubblesMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_grid_bubbles"
    bl_label = "Bubbles"

    def draw(self, context):
        element = tool.Ifc.get_entity(context.active_object) if context.active_object else None
        if element is None:
            return
        now, beside = ends_of(element), family(element)
        for ends, name in ENDS.items():
            op = self.layout.operator(SetBubbles.bl_idname, text=name, icon="CHECKMARK" if ends == now else "BLANK1")
            op.ends, op.beside = ends, False
        if len(beside) < 2:
            return
        names = sorted((e.Name or "-" for e in beside), key=lambda n: (len(n), n))
        self.layout.separator()
        self.layout.label(text=f"All of {names[0]} to {names[-1]}")
        for ends, name in ENDS.items():
            op = self.layout.operator(SetBubbles.bl_idname, text=name, icon="BLANK1")
            op.ends, op.beside = ends, True
