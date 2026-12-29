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

# This file was generated with the assistance of an AI coding tool.
"""The window's own box, without the trim its type carries (diana-bonsai-fork, 2026-12-17, review R1/R3).

Since the trim is part of the window type, a window's Blender mesh (and so obj.bound_box) also holds the fönsterbänk
(20 mm into the room, ears 66 mm past the sides), the foder and the bleck (35 mm past the façade, 40 mm below the
sill). Tools that place a window by its box must not count those parts: Flip Fill and the 180° turn would move the
window to another position in the wall, and the slide limits and Superglue would stop at the bänk ears instead of
the karm. They use this box instead: the bounds of the type's body items that are not in a trim shape aspect (karm,
båge, glas). Elements without trim get their ordinary bound_box, so nothing changes for them.
Doors whose type has wall-following foder (door_trim) get their karm box the same way."""

from __future__ import annotations

import contextlib
from typing import Optional

import bpy
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.window_trim import logic


def _trimmed_type(element):
    if element is None or not element.is_a("IfcWindow"):
        return None
    element_type = ifcopenshell.util.element.get_type(element)
    if element_type is None or not logic._pset(element_type, logic.TRIM_PSET):
        return None
    if not logic.trim_parts_present(element_type):
        return None
    return element_type


def local_bounds(obj: bpy.types.Object) -> Optional[tuple[Vector, Vector]]:
    """(min, max) in the object's local axes (metres) of the window without its type's trim, or None when the
    object has no trim (then its bound_box is already right)."""
    try:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcDoor"):  # door foder in the type (door_trim, 2026-12-17)
            from bonsai.bim.module.door_trim import logic as door_trim

            element_type = ifcopenshell.util.element.get_type(element)
            bounds = door_trim.karm_box(element_type) if element_type is not None else None
        else:
            element_type = _trimmed_type(element)
            if element_type is None:
                return None
            bounds = logic._body_bounds(element_type)
    except Exception as error:  # a box must never break a move
        print(f"Window frame box: {error!r}")
        return None
    if bounds is None:
        return None
    k = logic.unit_scale(element.file)
    x0, x1, y0, y1, z0, z1 = (float(v) * k for v in bounds)
    return Vector((x0, y0, z0)), Vector((x1, y1, z1))


def is_plan_symbol(obj: bpy.types.Object) -> bool:
    """In a plan drawing a door or window is shown as a flat symbol, without height."""
    return max(c[2] for c in obj.bound_box) - min(c[2] for c in obj.bound_box) < 0.001


def local_corners(obj: bpy.types.Object) -> list[Vector]:
    """The 8 corners of the object's box in its local axes, in Blender's bound_box order, without the trim."""
    bounds = local_bounds(obj)
    if bounds is None:
        corners = [Vector(c) for c in obj.bound_box]
        if is_plan_symbol(obj):  # the leaf stands open in it, far out in the room: the door itself is on its line
            for c in corners:
                c.y = 0.0
        return corners
    lo, hi = bounds
    return [
        Vector((lo.x, lo.y, lo.z)),
        Vector((lo.x, lo.y, hi.z)),
        Vector((lo.x, hi.y, hi.z)),
        Vector((lo.x, hi.y, lo.z)),
        Vector((hi.x, lo.y, lo.z)),
        Vector((hi.x, lo.y, hi.z)),
        Vector((hi.x, hi.y, hi.z)),
        Vector((hi.x, hi.y, lo.z)),
    ]


def bounding_box(obj: bpy.types.Object) -> dict:
    """tool.Blender.get_object_bounding_box, but without the window's trim."""
    corners = local_corners(obj)
    min_pt, max_pt = corners[0], corners[6]
    return {
        "min_x": min_pt.x,
        "max_x": max_pt.x,
        "min_y": min_pt.y,
        "max_y": max_pt.y,
        "min_z": min_pt.z,
        "max_z": max_pt.z,
        "min_point": min_pt,
        "max_point": max_pt,
        "center": (max_pt + min_pt) / 2,
        "dimensions": (max_pt.x - min_pt.x, max_pt.y - min_pt.y, max_pt.z - min_pt.z),
    }


@contextlib.contextmanager
def trimless_bounds(objs):
    """While upstream code runs (Bonsai's Flip Fill and Geometry.flip_object), tool.Blender.get_object_bounding_box
    gives these objects their box without trim. Other objects, and everything after the block, are unchanged."""
    targets = {o.name for o in objs or () if o is not None and local_bounds(o) is not None}
    if not targets:
        yield
        return
    blender_class = tool.Blender
    original = blender_class.__dict__["get_object_bounding_box"]
    original_function = original.__func__

    def patched(cls, obj):
        if obj is not None and obj.name in targets:
            return bounding_box(obj)
        return original_function(cls, obj)

    blender_class.get_object_bounding_box = classmethod(patched)
    try:
        yield
    finally:
        blender_class.get_object_bounding_box = original


def insets(objs) -> dict:
    """{object name: Inset (m)} of the fillings among objs, before Bonsai's Flip Fill."""
    from bonsai.bim.module.model import fill_inset

    out = {}
    for obj in objs or ():
        try:
            value = fill_inset.measure_inset(obj)
        except Exception:
            value = None
        if value is not None:
            out[obj.name] = value
    return out


def finish_flip(objs, before: dict) -> None:
    """After Bonsai's Flip Fill (diana-bonsai-fork, review R1, 2026-12-17):

    - Flip keeps the Inset (Martin 2026-12-14: Inset is measured from the face the window faces, Revit's flip-facing
      logic). Upstream moves the filling by a box rule that keeps it only when the window sits nearer the face it
      faces; a window deeper in the wall (e.g. after R 180) ended elsewhere. Any difference is moved back here.
    - Upstream writes the filling's placement before turning it, so the IFC kept the unturned window until the next
      save, and the fork's move rules (fill_autoregen) then redid the turn. The final placement is written now and
      the opening follows (Bonsai's Regen)."""
    import bonsai.core.geometry
    from bonsai.bim.module.model import fill_inset

    regen = []
    for obj in objs or ():
        element = tool.Ifc.get_entity(obj) if obj is not None else None
        if element is None or not getattr(element, "FillsVoids", None):
            continue
        bpy.context.view_layer.update()
        if obj.name in before and fill_inset.set_inset(obj, before[obj.name]):
            regen.append(obj)
            bpy.context.view_layer.update()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    if regen:
        with bpy.context.temp_override(selected_objects=regen, active_object=regen[0], object=regen[0]):
            bpy.ops.bim.recalculate_fill()
