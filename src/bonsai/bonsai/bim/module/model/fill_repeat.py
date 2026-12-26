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
"""Repeat a window or door along its wall at an even distance, as far as there is room (fork, 2026-12-26)."""

import bpy
import ifcopenshell.util.element
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.model import fill_rehost
from bonsai.bim.module.window_trim import karm_box  # the box without a window type's trim

CLEAR = 0.1  # metres left to the end of the wall and to what is in the wall already


def _box(obj: bpy.types.Object, frame) -> tuple[float, float, float, float]:
    """(from, to, bottom, top) in the wall's own frame"""
    points = [frame.to_local(obj.matrix_world @ c) for c in karm_box.local_corners(obj)]
    return min(p.x for p in points), max(p.x for p in points), min(p.z for p in points), max(p.z for p in points)


def _others(obj: bpy.types.Object, frame) -> list[tuple[bpy.types.Object, tuple]]:
    out = []
    for rel in getattr(tool.Ifc.get_entity(frame.obj), "HasOpenings", None) or ():
        opening = rel.RelatedOpeningElement
        fillings = [r.RelatedBuildingElement for r in opening.HasFillings or ()]
        for element in fillings or [opening]:
            other = tool.Ifc.get_object(element)
            if other is not None and other != obj and other.data is not None:
                out.append((other, _box(other, frame)))
    return out


def spacing(obj: bpy.types.Object) -> float | None:
    """To the nearest one of the same type in the wall, middle to middle, in metres. 0: it is the only one."""
    frame = fill_rehost.hosted_frame(obj)
    if frame is None:
        return None
    kind = ifcopenshell.util.element.get_type(tool.Ifc.get_entity(obj))
    x0, x1, _z0, _z1 = _box(obj, frame)
    found = [
        abs((box[0] + box[1] - x0 - x1) / 2)
        for other, box in _others(obj, frame)
        if kind is not None and ifcopenshell.util.element.get_type(tool.Ifc.get_entity(other)) == kind
    ]
    return min((f for f in found if f > 0.001), default=0.0)


def places(obj: bpy.types.Object, frame, distance: float) -> list[float]:
    """How far along the wall the new ones stand from this one."""
    x0, x1, z0, z1 = _box(obj, frame)
    taken = [box for _other, box in _others(obj, frame)]
    out = []
    for way in (-1, 1):
        step = 1
        while frame.x0 + CLEAR <= x0 + way * step * distance and x1 + way * step * distance <= frame.x1 - CLEAR:
            a, b = x0 + way * step * distance, x1 + way * step * distance
            if not any(a < t[1] + CLEAR and t[0] - CLEAR < b and z0 < t[3] and t[2] < z1 for t in taken):
                out.append(way * step * distance)
            step += 1
    return sorted(out)


class RepeatFilling(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_repeat_filling"
    bl_label = "Repeat Along Wall"
    bl_description = "Fill the wall with more of the selected window or door, as far as there is room"
    bl_options = {"REGISTER", "UNDO"}

    distance: bpy.props.FloatProperty(name="Distance (mm)", default=3000, min=1, precision=0, step=10000)

    def _execute(self, context):
        obj, distance = context.active_object, self.distance / 1000
        group, frame, reason = fill_rehost.slide_group([obj] if obj else [])
        if not group:
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        x0, x1, _z0, _z1 = _box(obj, frame)
        if distance < x1 - x0 + 0.001:
            self.report({"WARNING"}, f"It is {(x1 - x0) * 1000:.0f} mm wide itself. Type a longer distance")
            return {"CANCELLED"}
        found = places(obj, frame, distance)
        if not found:
            self.report({"INFO"}, "There is no room for more in this wall")
            return {"CANCELLED"}
        along, was = frame.matrix.to_3x3() @ Vector((1.0, 0.0, 0.0)), obj.matrix_world.copy()
        with tool.Geometry.batch_host_recut():
            for far in found:
                new, _active = tool.Geometry.duplicate_ifc_objects([obj])
                new_obj = tool.Ifc.get_object(next(iter(new.values()))[0])
                error = fill_rehost.rehost(new_obj, frame.obj, Matrix.Translation(along * far) @ was)
                if error:
                    self.report({"WARNING"}, error)
                    break
        for other in context.selected_objects:
            other.select_set(False)
        tool.Blender.set_active_object(obj)
        self.report({"INFO"}, f"{len(found)} more in the wall")
        return {"FINISHED"}
