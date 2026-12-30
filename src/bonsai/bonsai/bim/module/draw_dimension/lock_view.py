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

"""The padlocks on the dimensions of the open drawing, in Simple. Closed ones are always seen, open ones when the dimension
or something it measures is selected. Only on the screen, never on paper."""

from __future__ import annotations

import time

import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.tool as tool

from . import locks, references

RED = (0.86, 0.16, 0.16, 1.0)
CLOSED = [[(5, 11), (19, 11), (19, 21), (5, 21), (5, 11)], [(8, 11), (8, 7), (10, 4), (14, 4), (16, 7), (16, 11)]]
OPEN = [[(5, 11), (19, 11), (19, 21), (5, 21), (5, 11)], [(8, 11), (8, 6), (10, 3), (14, 3), (16, 6)]]
EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))
_followers: tuple = (None, ())


def forget() -> None:
    global _followers
    _followers = (None, ())


def _selected(context) -> tuple[set[str], set[int]]:
    """GlobalIds, and the ids of the dimensions."""
    guids, dimensions = set(), set()
    for obj in context.selected_objects if context.mode == "OBJECT" else ():
        if (element := tool.Ifc.get_entity(obj)) is not None and hasattr(element, "GlobalId"):
            if element.is_a("IfcAnnotation"):
                dimensions.add(element.id())
            else:
                guids.add(element.GlobalId)
    return guids, dimensions


def shown(context, u: float) -> list[tuple]:
    """(annotation, part, its lock or None, middle on the screen, the way beside the line)"""
    if not (measured := references.of_drawing()):
        return []
    guids, dimensions = _selected(context)
    now = {}
    for annotation_id in measured:
        if annotation_id in locks.of_file():
            points, those = locks.of_file()[annotation_id]
            for one in those:
                lock = locks.Lock((annotation_id, *one[:2]), points, one)
                if lock.lives and one[1] == one[0] + 1:
                    now[annotation_id, one[0]] = lock
    out = []
    for annotation_id, points in measured.items():
        chosen = annotation_id in dimensions
        parts = [i for i in range(len(points) - 1) if (annotation_id, i) in now]
        if chosen or guids:
            for i in range(len(points) - 1):
                pair = [p[0] if p else None for p in points[i : i + 2]]
                if i not in parts and pair[0] != pair[1] and (chosen or guids & set(pair)):
                    parts.append(i)
        if not parts or (line := references.line(annotation_id)) is None or len(line[1]) != len(points):
            continue
        for i in parts:
            a, b = (
                location_3d_to_region_2d(context.region, context.region_data, Vector(p)) for p in line[1][i : i + 2]
            )
            if a is None or b is None or (b - a).length < 1:
                continue
            way, middle = (b - a).normalized(), (a + b) / 2
            if 0 < middle.x < context.region.width and 0 < middle.y < context.region.height:
                out.append((annotation_id, i, now.get((annotation_id, i)), middle, Vector((way.y, -way.x))))
    return out


def _outlines(context, u: float) -> None:
    """What would move along with what is selected."""
    global _followers
    guids, _dimensions = _selected(context)
    if not guids or not locks.of_file():
        return
    if _followers[0] != (key := (references._state(), frozenset(guids))):
        _followers = key, tuple(locks.followers(guids))
    lines = []
    for guid in _followers[1]:
        element = references._element(guid)
        if element is None or (obj := tool.Ifc.get_object(element)) is None or not obj.visible_get():
            continue
        corners = [
            location_3d_to_region_2d(context.region, context.region_data, obj.matrix_world @ Vector(c))
            for c in obj.bound_box
        ]
        if None not in corners:
            lines += [(*corners[i], 0) for edge in EDGES for i in edge]
    if lines:
        gpu.state.blend_set("ALPHA")
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 1.5 * u)
        shader.uniform_float("color", (0.95, 0.31, 0.12, 0.8))
        batch_for_shader(shader, "LINES", {"pos": lines}).draw(shader)


def draw(s, context, typed: dict[tuple, float]) -> None:
    """typed: {(annotation, part): half the width of the button with its number}"""
    from bonsai.bim.module.simple import overlay as o

    u, (until, those, why) = s.u, locks.lit
    burning = time.time() < until
    _outlines(context, u)
    for annotation_id, part, lock, middle, beside in shown(context, u):
        at = middle + beside * 18 * u
        x = at.x + (typed[annotation_id, part] + 15 * u if (annotation_id, part) in typed else 0)
        box = (x - 11 * u, at.y - 11 * u, x + 11 * u, at.y + 11 * u)
        wrong = lock is not None and not lock.fits()
        lit = burning and lock is not None and lock.key in those
        back = RED if wrong else o.HOT if lit else o.LIGHT if lock else None
        o._card(box[0] - 2 * u, box[1] - 2 * u, box[2] + 2 * u, box[3] + 2 * u, o.CARD, 6 * u)
        s.button(*box, ("padlock", annotation_id, part), back)
        colour = o.TEXT if wrong else o.DARK if lock else o.OFF
        o._icon(CLOSED if lock else OPEN, x - 7 * u, at.y + 7 * u, 14 * u, colour)
        if wrong:
            words, size = f"{lock.now() * 1000:.0f}, should be {lock.distance * 1000:.0f}", 12 * u
            x0 = box[2] + 6 * u
            x1 = x0 + o._width(words, size) + 14 * u
            o._card(x0 - 2 * u, box[1] - 2 * u, x1 + 2 * u, box[3] + 2 * u, o.CARD, 6 * u)
            s.button(x0, box[1], x1, box[3], ("lock_fit", annotation_id, part), RED)
            o._write(words, x0 + 7 * u, at.y - 4 * u, size, o.TEXT)
    if burning and why:
        size = 12 * u
        wide = o._width(why, size) + 24 * u
        x0, y0 = (s.left + s.right - wide) / 2, s.top - 82 * u
        o._card(x0, y0, x0 + wide, y0 + 28 * u, o.HOT, 8 * u)
        o._write(why, x0 + 12 * u, y0 + 10 * u, size, o.DARK)


def about(action: tuple) -> str:
    if action[0] == "lock_fit":
        return "It does not fit the lock. Select what should move, and click here: it moves to the locked distance"
    if locks.is_locked(*action[1:3]):
        return "Locked: when one of the two moves, the other follows. Click to open the lock"
    return "Lock this distance: when one of the two moves, the other follows"


def press(context, action: tuple, operator) -> None:
    from . import values

    what, annotation_id, part = action
    if what == "padlock":
        bpy.ops.bim.fork_lock_dimension("EXEC_DEFAULT", True, annotation=annotation_id, part=part)
    elif not any(p[:2] == (annotation_id, part) for p in values.parts(context)):
        operator.report({"WARNING"}, "Select what should move first: the wall or the door at one end of the dimension")
    else:
        lock = next(k for k in locks.of_file()[annotation_id][1] if k[:2] == [part, part + 1])
        bpy.ops.bim.fork_move_to_distance(
            "EXEC_DEFAULT", True, annotation=annotation_id, part=part, distance=lock[2] * 1000
        )
