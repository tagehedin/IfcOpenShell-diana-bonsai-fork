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

"""Shows, before the second click, on which side of the line the cabinets will stand and where their fronts are."""

from __future__ import annotations

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

_handle = None
_lines: list[tuple[Vector, Vector]] = []
_fronts: list[tuple[Vector, Vector]] = []
_faces: list[Vector] = []

BODY = (0.15, 0.55, 1.0, 0.18)
EDGE = (0.15, 0.55, 1.0, 0.9)
FRONT = (1.0, 0.55, 0.05, 1.0)


def show(start: Vector, finish: Vector, room: Vector, depth: float, low: float, high: float, joints: list) -> None:
    """room: direction the fronts face. joints: where one cabinet meets the next, in metres from the start."""
    global _handle
    along = (finish - start).normalized()
    out = room * depth
    up = Vector((0.0, 0.0, 1.0))
    a, b = start + up * low, finish + up * low
    tall = up * (high - low)
    _lines[:] = [(a, b), (a + tall, b + tall)]
    for x in [0.0, *joints, (finish - start).length]:
        p = a + along * x
        _lines.extend([(p + tall, p + out + tall), (p, p + out)])
    _fronts[:] = [(a + out, b + out), (a + out + tall, b + out + tall), (a + out, a + out + tall)]
    _fronts.append((b + out, b + out + tall))
    middle = (a + b) / 2 + out + tall  # an arrow out into the room, seen from above as well
    tip = middle + room * 0.35
    side = along * 0.1
    _fronts.extend([(middle, tip), (tip, tip - room * 0.12 + side), (tip, tip - room * 0.12 - side)])
    _faces[:] = [a + tall, b + tall, b + out + tall, a + tall, b + out + tall, a + out + tall]
    if _handle is None and not bpy.app.background:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")


def hide() -> None:
    global _handle
    _lines.clear(), _fronts.clear(), _faces.clear()
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None


def _draw() -> None:
    if not _faces:
        return
    gpu.state.blend_set("ALPHA")
    try:
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        shader.uniform_float("color", BODY)
        batch_for_shader(shader, "TRIS", {"pos": _faces}).draw(shader)
        thick = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        thick.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        for color, width, lines in ((EDGE, 1.5, _lines), (FRONT, 4.0, _fronts)):
            thick.uniform_float("color", color)
            thick.uniform_float("lineWidth", width)
            batch_for_shader(thick, "LINES", {"pos": [p for line in lines for p in line]}).draw(thick)
    finally:
        gpu.state.blend_set("NONE")
