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

# This file was generated with the assistance of an AI coding tool.
"""BCF viewpoint Lines, drawn as a viewport overlay.

Bonsai drew them with the legacy annotation Grease Pencil (scene.grease_pencil), which Blender 5.x
no longer has, so opening any viewpoint with lines failed halfway. An overlay also leaves nothing
in the .blend: show() replaces the lines, clear() removes them (Close Viewpoint, opening another
viewpoint or another .blend). A line whose start and end are the same is drawn as a point, as the
BCF spec describes.
"""

from typing import Optional

import bpy

_handler = None
_segments: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
_points: list[tuple[float, float, float]] = []
_batches: Optional[tuple] = None

COLOUR = (1.0, 0.0, 0.0, 1.0)


def show(segments, points) -> None:
    """Show these lines (pairs of local Blender coordinates) and points; replaces any previous ones."""
    global _handler, _batches
    _segments[:] = [(tuple(a), tuple(b)) for a, b in segments]
    _points[:] = [tuple(p) for p in points]
    _batches = None
    if _handler is None and (_segments or _points):
        _handler = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")
    _redraw()


def clear() -> None:
    global _handler, _batches
    _segments.clear()
    _points.clear()
    _batches = None
    if _handler is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_handler, "WINDOW")
        except (ValueError, RuntimeError):
            pass
        _handler = None
        _redraw()


def count() -> int:
    return len(_segments) + len(_points)


def _redraw() -> None:
    wm = bpy.context.window_manager if bpy.context else None
    for window in wm.windows if wm else []:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _draw() -> None:
    global _batches
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader

        region = bpy.context.region
        if region is None:
            return
        line_shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        point_shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        if _batches is None:
            line_batch = None
            point_batch = None
            if _segments:
                coords = [c for segment in _segments for c in segment]
                line_batch = batch_for_shader(line_shader, "LINES", {"pos": coords})
            if _points:
                point_batch = batch_for_shader(point_shader, "POINTS", {"pos": _points})
            _batches = (line_batch, point_batch)
        line_batch, point_batch = _batches
        gpu.state.blend_set("ALPHA")
        if line_batch:
            line_shader.bind()
            line_shader.uniform_float("viewportSize", (region.width, region.height))
            line_shader.uniform_float("lineWidth", 3.0)
            line_shader.uniform_float("color", COLOUR)
            line_batch.draw(line_shader)
        if point_batch:
            gpu.state.point_size_set(8)
            point_shader.bind()
            point_shader.uniform_float("color", COLOUR)
            point_batch.draw(point_shader)
            gpu.state.point_size_set(1)
        gpu.state.blend_set("NONE")
    except Exception as e:  # a drawing error must never spam or break the viewport
        print(f"[BCF2] Viewpoint lines couldn't be drawn: {e!r}")
        # Not from inside the draw callback itself.
        bpy.app.timers.register(lambda: clear(), first_interval=0.0)
