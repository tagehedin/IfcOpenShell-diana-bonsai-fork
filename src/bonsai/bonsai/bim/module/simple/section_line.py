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
"""New Section, before the second click: the line it cuts along, right through the view, with arrows the way it will look.
The tool's own line runs from click to pointer and shows neither (fork)."""

import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

COLOR = (1.0, 0.3, 0.12, 1.0)
APART, LONG, HEAD = 160, 34, 11  # px: between arrows, their length and head

_handle = None
_shown: tuple[int, Vector, Vector] | None = None  # (the region, where it cuts, the way it looks)


def show(context: bpy.types.Context, cut: Vector, looks: Vector) -> None:
    global _handle, _shown
    now = context.region.as_pointer(), cut.copy(), looks.copy()
    if now == _shown:
        return
    _shown = now
    if _handle is None and not bpy.app.background:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_PIXEL")
    context.region.tag_redraw()


def hide() -> None:
    global _handle, _shown
    _shown = None
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None


def lines(place, beside, ahead, size: tuple[int, int], scale: float = 1.0) -> list[Vector]:
    """Ends of the lines, two and two, in pixels. The three points: on the cut, along it, and the way it looks."""
    along, way = beside - place, ahead - place
    if along.length < 1e-3 or way.length < 1e-3:
        return []  # seen from the side
    along, way = along.normalized(), way.normalized()
    reach = size[0] + size[1] + abs(place.x) + abs(place.y)
    out = [place - along * reach, place + along * reach]
    step, long, head = APART * scale, LONG * scale, HEAD * scale
    for i in range(-int(reach / step), int(reach / step) + 1):
        foot = place + along * step * i
        if not (0 <= foot.x <= size[0] and 0 <= foot.y <= size[1]):
            continue
        tip = foot + way * long
        for side in (along, -along):
            out += [tip, tip - way * head + side * head * 0.7]
        out += [foot, tip]
    return out


def _draw() -> None:
    context = bpy.context
    if _shown is None or context.region.as_pointer() != _shown[0]:
        return
    _, cut, looks = _shown
    across = Vector((-looks.y, looks.x, 0.0))
    points = [
        location_3d_to_region_2d(context.region, context.region_data, p) for p in (cut, cut + across, cut + looks)
    ]
    if None in points:
        return
    scale = context.preferences.system.ui_scale
    found = lines(*points, (context.region.width, context.region.height), scale)
    if not found:
        return
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    shader.uniform_float("lineWidth", 2.5 * scale)
    shader.uniform_float("color", COLOR)
    gpu.state.blend_set("ALPHA")
    batch_for_shader(shader, "LINES", {"pos": [(p.x, p.y, 0.0) for p in found]}).draw(shader)
    gpu.state.blend_set("NONE")
