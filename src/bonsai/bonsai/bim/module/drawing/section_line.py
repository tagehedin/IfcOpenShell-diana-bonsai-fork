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
"""A section follows its line (fork, 2027-01-01).

The line of a section in a plan was only a picture of it: moved with G, the section itself still cut where it did
before, and the line jumped back the next time the plan was opened. Now the section moves with its line. The last step
of every move by key asks here, so both are one undo step.
"""

from __future__ import annotations

import bpy
from mathutils import Vector

import bonsai.tool as tool

LEAST = 0.0005  # m: less is no move


def _was_at(obj) -> Vector | None:
    checksum = tool.Blender.get_object_bim_props(obj).location_checksum
    if not checksum:
        return None
    from bonsai.tool.ifc import _checksum_bytes

    return Vector([float(v) for v in tool.Blender.np_frombuffer_legacy(_checksum_bytes(checksum), 3)])


def moved_lines(context) -> list[tuple]:
    """(line, its section, metres the section has to go along the way it looks) of the selected section lines."""
    if tool.Ifc.get() is None:
        return []
    out = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcAnnotation") or element.ObjectType != "SECTION":
            continue
        section = tool.Drawing.get_assigned_product(element)
        camera = tool.Ifc.get_object(section) if section and section.is_a("IfcAnnotation") else None
        if camera is None or camera.type != "CAMERA" or camera in context.selected_objects:
            continue
        ahead = -camera.matrix_world.col[2].to_3d().normalized()
        if (before := _was_at(obj)) is not None:
            step = (obj.matrix_world.translation - before) @ ahead
        elif obj.type == "MESH" and len(obj.data.vertices):  # just drawn: then it stood where the section cuts
            step = (obj.matrix_world @ obj.data.vertices[0].co - camera.matrix_world.translation) @ ahead
        else:
            continue
        if abs(step) > LEAST:
            out.append((element, section, step))
    return out


class SectionFollows(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_section_follows"
    bl_label = "Move Section"
    bl_description = "The section goes where its line has been moved"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        names = []
        for line, section, step in moved_lines(context):
            camera = tool.Ifc.get_object(section)
            matrix = camera.matrix_world.copy()
            matrix.translation -= matrix.col[2].to_3d().normalized() * step
            camera.matrix_world = matrix
            context.view_layer.update()
            tool.Drawing.sync_object_placement(camera)
            # its line as it is drawn for the new place: whole, and where a new plan would have it
            tool.Drawing.sync_object_placement(tool.Ifc.get_object(line))
            plan = next((d for d in _drawings_of(line)), None)
            target = tool.Drawing.get_drawing_target_view(plan) if plan else None
            if target and (shown := tool.Drawing.get_annotation_context(target)):
                tool.Drawing.regenerate_reference_annotation(plan, line, section, shown)
            names.append(section.Name or "The section")
        if not names:
            return {"CANCELLED"}
        self.report({"INFO"}, f"{', '.join(names)} moved with its line")
        return {"FINISHED"}


def _drawings_of(line) -> list:
    """The drawing a line is in: they are in the same group."""
    out = []
    for rel in line.HasAssignments or []:
        group = getattr(rel, "RelatingGroup", None)
        if group is not None:
            out += [e for r in group.IsGroupedBy for e in r.RelatedObjects if e.is_a("IfcAnnotation") and e.ObjectType == "DRAWING"]  # fmt: skip
    return out


def after_move(context) -> str | None:
    """The last step of every move by key. What to tell."""
    try:
        moved = moved_lines(context)
        if not moved:
            return None
        bpy.ops.bim.fork_section_follows()
        return ", ".join(s.Name or "Section" for _, s, _ in moved) + " moved with its line"
    except Exception as error:  # the move itself must get its undo step
        print(f"[Section] could not follow its line: {error!r}")
        return None
