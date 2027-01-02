# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Apply the tool header's Height, Length and Slope as soon as the user enters a value.

Same rules as offset_live's Offset. The same fields hold the settings of the next new element, and Bonsai writes them
itself whenever something is selected. So a value counts as the user's only while an element is selected (the header
shows its Edit Tools then) and only when it differs from what the active element really has.
"""

from __future__ import annotations

from contextlib import contextmanager
from math import pi

import bpy
import ifcopenshell.util.representation
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.core.model as core
import bonsai.tool as tool
from bonsai.bim.module.model.offset_live import DEBOUNCE_S, _view3d_override, is_something_selected

TOLERANCE = 1e-5  # 0.01 mm, and for slopes 0.0006 degrees

_applying = False
_waiting: dict[str, int] = {}  # field -> the element it was typed for


@contextmanager
def by_bonsai():
    """Around every place where Bonsai writes these fields itself. Opening a file sets the slope back to 0, for one,
    and that must not flatten a roof that was selected when the file was saved."""
    global _applying
    before, _applying = _applying, True
    try:
        yield
    finally:
        _applying = before


def typed_level(props, flag: str) -> None:
    """Update callback of rl1 and rl2."""
    if not _applying and not getattr(props, flag):
        setattr(props, flag, True)


def _active():
    """(object, element, usage) that the header's Edit Tools are about, or None."""
    if not tool.Ifc.get() or tool.Geometry.get_geometry_props().mode == "ITEM":
        return None
    obj = tool.Blender.get_active_object()
    if (
        obj is None
        or obj.mode != "OBJECT"
        or not is_something_selected()
        or not tool.Model.get_selected_mesh_ifc_objects()
    ):
        return None
    element = tool.Ifc.get_entity(obj)
    if element is None or element.is_a("IfcTypeObject"):
        return None
    usage = tool.Model.get_usage_type(element)
    return (obj, element, usage) if usage in ("LAYER2", "LAYER3", "PROFILE") else None


def current(field: str) -> float | None:
    """What the active element has now, in metres or radians. None when the field says nothing about it."""
    if (found := _active()) is None:
        return None
    obj, element, usage = found
    if field == "length":
        if usage != "LAYER2":
            return None
        axis = tool.Model.get_wall_axis(obj)["reference"]
        return (axis[1] - axis[0]).length
    representation = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    extrusion = tool.Model.get_extrusion(representation) if representation else None
    if not extrusion:
        return None
    if field == "x_angle":
        if usage == "PROFILE":
            return None
        if usage == "LAYER3":
            slope = (tool.Model.get_existing_x_angle(extrusion) + pi / 2) % pi - pi / 2
            return 0.0 if tool.Cad.is_x(slope, 0, tolerance=0.001) else slope
        return _slope(extrusion)
    if usage == "LAYER3":
        return None
    depth = extrusion.Depth * ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return core.vertical_height_from_extrusion_depth(depth, _slope(extrusion)) if usage == "LAYER2" else depth


def _slope(extrusion) -> float:
    _, y, z = extrusion.ExtrudedDirection.DirectionRatios
    return Vector((0, 1)).angle_signed(Vector((y, z)))


def _is_user_edit(field: str) -> bool:
    now = current(field)
    return now is not None and abs(getattr(tool.Model.get_model_props(), field) - now) > TOLERANCE


def on_update(field: str) -> None:
    """Update callback of BIMModelProperties.extrusion_depth, length and x_angle."""
    if _applying or not _is_user_edit(field):
        return
    _waiting[field] = _active()[1].id()
    if bpy.app.timers.is_registered(_apply_later):
        bpy.app.timers.unregister(_apply_later)
    bpy.app.timers.register(_apply_later, first_interval=DEBOUNCE_S)


def _apply_later():
    global _applying
    typed = dict(_waiting)
    _waiting.clear()
    _applying = True
    try:
        for field in ("x_angle", "extrusion_depth", "length"):
            if field not in typed or not _is_user_edit(field) or _active()[1].id() != typed[field]:
                continue  # the selection or the value has changed while waiting
            value = getattr(tool.Model.get_model_props(), field)
            override = _view3d_override()
            if override:
                with bpy.context.temp_override(**override):
                    _apply(field, value)
            else:
                _apply(field, value)
    except RuntimeError as error:
        print(f"Tool header: could not apply ({error})")
    finally:
        _applying = False
    for window in bpy.context.window_manager.windows:  # the header does not redraw by itself after a timer
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
    return None


def _apply(field: str, value: float) -> None:
    # its own undo step, but never without a window: an undo push there crashes Blender
    how = ("EXEC_DEFAULT", not bpy.app.background)
    if field == "length":
        bpy.ops.bim.change_layer_length(*how, length=value)
    elif field == "x_angle":
        bpy.ops.bim.change_extrusion_x_angle(*how, x_angle=value)
    elif _active()[2] == "PROFILE":
        bpy.ops.bim.change_profile_depth(*how, depth=value)
    else:
        bpy.ops.bim.change_extrusion_depth(*how, depth=value)
