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
"""Shows which line of the selected vaulted roof its card is about."""

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

import bonsai.tool as tool

_handle = None
_seen = (None, None)


def _line(context):
    global _seen
    obj = context.active_object
    if obj is None or context.mode != "OBJECT" or not obj.select_get() or not obj.name.startswith("IfcRoof"):
        return None
    element = tool.Ifc.get_entity(obj)
    if element is None:
        return None
    from bonsai.bim.module.vaulted_roof import builder, logic

    at = context.window_manager.fork_vaulted_roof.line
    key = (element.id(), obj.data and obj.data.name, at, tuple(map(tuple, obj.matrix_world)))
    if _seen[0] != key:
        data, points = builder.data_of(element), None
        if data and data["role"] == "ROOF" and data["lines"]:
            line = data["lines"][min(at, len(data["lines"]) - 1)]
            m = np.array(obj.matrix_world)
            curve = logic.curve(line, 60) + (0, 0, 0.25)
            points = (curve @ m[:3, :3].T + m[:3, 3]).astype(np.float32)
        _seen = (key, points)
    return _seen[1]


def _draw() -> None:
    try:
        points = _line(bpy.context)
        if points is None:
            return
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        batch = batch_for_shader(shader, "LINE_STRIP", {"pos": points.tolist()})
        gpu.state.blend_set("ALPHA")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 5.0)
        shader.uniform_float("color", (1.0, 0.55, 0.1, 0.9))
        batch.draw(shader)
        gpu.state.blend_set("NONE")
    except Exception as error:  # a drawing error must not repeat itself for ever
        print(f"Vaulted roof: its line can't be shown: {error!r}")
        remove()


def add() -> None:
    global _handle
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")


def remove() -> None:
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
