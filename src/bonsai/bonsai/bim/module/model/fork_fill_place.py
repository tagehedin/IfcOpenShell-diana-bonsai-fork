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

"""Where a door or window stands in the wall it is put in (fork, 2027-01-01).

An architect says "45 from the corner": from the face of the wall that crosses this one, on the side one stands on, to
the hole. Those are the two distances shown, and the one to the nearest corner can be typed. F hangs the door, or a
window that opens, on its other side before it is put in."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import ifcopenshell.util.element
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.tool as tool

if TYPE_CHECKING:
    from .fill_rehost import WallFrame

STEP = 0.01  # m, when it is only pointed at
STOPS = ("IfcWall", "IfcColumn", "IfcCurtainWall")  # what makes a corner; what is linked counts too
PASSED = 6  # furniture and the like between here and the corner

typed = ""  # mm, as typed so far


def hole(element_type, type_obj) -> tuple[float, float]:
    """From where to where the hole goes along the type's own X axis. Its casing lies outside that. No type: an opening
    without a door."""
    for pset in ("BBIM_Door", "BBIM_Window") if element_type is not None else ():
        if text := ifcopenshell.util.element.get_pset(element_type, pset, "Data"):
            if width := json.loads(text).get("overall_width"):
                return 0.0, width * ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    xs = [corner[0] for corner in type_obj.bound_box]
    return min(xs), max(xs)


def turned(frame: WallFrame, local: Vector) -> bool:
    """Is the far side pointed at? Then the door stands turned round, and goes towards the wall's start."""
    return abs(local.y - frame.base_y) > abs(local.y - frame.side_y)


def _corner(context, frame: WallFrame, start: Vector, sense: int, length: float) -> float | None:
    way = (frame.matrix.to_3x3() @ Vector((sense, 0.0, 0.0))).normalized()
    at, gone = frame.matrix @ start, 0.0
    depsgraph = context.evaluated_depsgraph_get()
    for _ in range(PASSED):
        hit, place, normal, _, obj, _ = tool.Raycast.visible_ray_cast(context, depsgraph, at, way)
        if not hit:
            return None
        gone += (place - at).length
        if gone > length:
            return None
        element = tool.Ifc.get_entity(obj.original)
        stops = element is None or any(element.is_a(kind) for kind in STOPS)
        if stops and obj.original != frame.obj and normal.dot(way) < -0.5:
            return gone
        at, gone = place + way * 0.001, gone + 0.001
    return None


def corners(context, frame: WallFrame, local: Vector) -> tuple[float, float]:
    """The corners, along the wall, to the left and right of the place pointed at, on the side pointed at."""
    face, other = (frame.side_y, frame.base_y) if turned(frame, local) else (frame.base_y, frame.side_y)
    x = min(max(local.x, frame.x0), frame.x1)
    start = Vector((x, face + (0.01 if face > other else -0.01), frame.z0 + min(1.0, (frame.z1 - frame.z0) / 2)))
    left = _corner(context, frame, start, -1, x - frame.x0)
    right = _corner(context, frame, start, 1, frame.x1 - x)
    return frame.x0 if left is None else x - left, frame.x1 if right is None else x + right


def _number() -> float | None:
    try:
        return float(typed.replace(",", ".")) / 1000
    except ValueError:
        return None


def place(context, frame: WallFrame, local: Vector, element_type, type_obj, within) -> tuple[float, tuple[str, ...]]:
    """X of the door's own corner in the wall's axes, and the words for the label. `within` keeps it in the wall."""
    low, high = hole(element_type, type_obj)
    low, high = (-high, -low) if turned(frame, local) else (low, high)
    left, right = corners(context, frame, local)
    at_left = local.x - left <= right - local.x
    if (wanted := _number()) is not None:  # as typed, also where it can't stand: then the label says so
        x = left + wanted - low if at_left else right - wanted - high
    else:
        x = local.x
        gap = x + low - left if at_left else right - x - high
        x += (round(gap / STEP) * STEP - gap) * (1 if at_left else -1)
        x = within(x, left, right)
    gaps = [x + low - left, right - x - high]
    words = [tool.Polyline.format_input_ui_units(round(gap, 5) + 0.0) for gap in gaps]  # no "-0 mm"
    if typed:
        words[0 if at_left else 1] = f"{typed}|"
    ends = (
        "To start" if left <= frame.x0 + 1e-4 else "To corner",
        "To end" if right >= frame.x1 - 1e-4 else "To corner",
    )
    text = [f"{end}: {word}" for end, word in zip(ends, words)]
    if x + low < frame.x0 - 1e-4 or x + high > frame.x1 + 1e-4:
        text.append("Outside the wall")
    return x, tuple(text)


def read(event) -> str:
    """Typing: "TYPED", "PLACE", "CLEARED", or "" when the event is for somebody else."""
    global typed
    if event.type in {"RET", "NUMPAD_ENTER", "ESC"} and typed:
        if event.value != "RELEASE":
            return "TYPED"
        if event.type != "ESC":
            return "PLACE"
        typed = ""
        return "CLEARED"
    if event.value != "PRESS" or event.ctrl or event.alt or event.oskey:
        return ""
    if event.type == "BACK_SPACE" and typed:
        typed = typed[:-1]
        return "TYPED"
    if event.ascii and (event.ascii.isdigit() or (event.ascii in ".," and typed and not {".", ","} & set(typed))):
        typed += event.ascii
        return "TYPED"
    if event.ascii == "-" and not typed:  # so far past the corner, into what makes it
        typed = "-"
        return "TYPED"
    return ""


def has_other_hand(element_type) -> bool:
    """Doors with hinges, and windows with a light that is hung on a side."""
    from . import door_hinge

    of_class = element_type.is_a() in ("IfcDoorType", "IfcDoorStyle", "IfcWindowType", "IfcWindowStyle")
    return of_class and door_hinge.turned(element_type) is not None


def other_hand(element_type):
    """The same door or window, hung on its other side: one that is there, or a new one. None: it has no such side."""
    from . import door_hinge

    if not has_other_hand(element_type):
        return None
    return door_hinge.find_twin(element_type) or door_hinge.make_twin(element_type)
