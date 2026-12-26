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
"""The frame a picture is composed in: what lies outside it is dimmed, and one goes on turning, walking and zooming the
view as usual (fork, 2026-12-26). Its proportions stay whatever the window is like."""

from __future__ import annotations

import bpy
import numpy as np
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector

SHAPES = {  # width / height
    "VIEW": ("As the Window", 0.0),
    "3:2": ("3:2", 1.5),
    "16:9": ("16:9", 16 / 9),
    "2:1": ("2:1", 2.0),
    "3:1": ("3:1", 3.0),
    "1:1": ("Square", 1.0),
    "4:5": ("4:5, Upright", 0.8),
    "SHEET": ("Whole A Sheet", 841 / 594),
}
LENSES = ((18, "Very Wide"), (24, "Wide"), (35, "Usual"), (50, "Narrow"), (85, "From Afar"))  # mm
EYE = 1.65  # m above what one stands on
AROUND, BELOW = 40, 150  # pixels kept free at the sides, and above and below for the bars

fixed = 0.0  # width / height while a picture on a sheet is changed
_shown_in = ""  # the workspace it was opened in
_handle = None


def is_open(context) -> bool:
    return bool(_shown_in) and context.workspace is not None and context.workspace.name == _shown_in


def open_in(context) -> None:
    global _shown_in, _handle
    _shown_in = context.workspace.name
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_PIXEL")


def close() -> None:
    global _shown_in, _handle
    _shown_in = ""
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None


def shape(region) -> float:
    return fixed or SHAPES[bpy.context.window_manager.fork_painted_view.shape][1] or region.width / region.height


def rectangle(region) -> tuple[float, float, float, float]:
    """Left, bottom, right, top in the region's pixels, round its middle."""
    u, wanted = bpy.context.preferences.system.ui_scale, shape(region)
    wide, high = max(region.width - 2 * AROUND * u, 50), max(region.height - 2 * BELOW * u, 50)
    wide, high = min(wide, high * wanted), min(high, wide / wanted)
    x, y = region.width / 2, region.height / 2
    return x - wide / 2, y - high / 2, x + wide / 2, y + high / 2


def projection(region, view) -> np.ndarray:
    """The view's own, cut down to the frame."""
    x0, y0, x1, y1 = rectangle(region)
    out = np.array(view.window_matrix, float)
    out[0] *= region.width / (x1 - x0)
    out[1] *= region.height / (y1 - y0)
    return out


def _draw() -> None:
    import gpu
    from gpu_extras.batch import batch_for_shader

    context = bpy.context
    region = context.region
    if not is_open(context) or context.area is None or context.region_data is None:
        return
    x0, y0, x1, y1 = rectangle(region)
    w, h = region.width, region.height
    outside = ((0, 0, w, y0), (0, y1, w, h), (0, y0, x0, y1), (x1, y0, w, y1))
    corners = [p for a, b, c, d in outside for p in ((a, b), (c, b), (c, d), (a, b), (c, d), (a, d))]
    gpu.state.blend_set("ALPHA")
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.uniform_float("color", (0.05, 0.05, 0.05, 0.45))
    batch_for_shader(shader, "TRIS", {"pos": corners}).draw(shader)
    shader.uniform_float("color", (1.0, 1.0, 1.0, 0.9))
    edge = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    batch_for_shader(shader, "LINE_STRIP", {"pos": edge}).draw(shader)
    gpu.state.blend_set("NONE")


# --- where one stands --------------------------------------------------------------------------------------------


def stand(view, at: Vector) -> None:
    """At eye level over this point, looking straight ahead the same way as now, so that walls stay upright."""
    ahead = view.view_rotation @ Vector((0, 0, -1))
    if ahead.xy.length < 0.05:  # straight down: up on the screen is ahead
        ahead = view.view_rotation @ Vector((0, 1, 0))
    ahead = Vector((ahead.x, ahead.y, 0)).normalized()
    look(view, Vector((at.x, at.y, at.z + EYE)), ahead)


def look(view, eye: Vector, ahead: Vector) -> None:
    """The view turns round a point just ahead, nearly as when one turns the head."""
    view.view_perspective = "PERSP"
    view.view_rotation = ahead.to_track_quat("-Z", "Y")
    view.view_distance = 1.0
    view.view_location = eye + ahead
    view.update()


def upright(view) -> None:
    """Straight ahead from where one is."""
    eye = Matrix(view.view_matrix).inverted().translation
    view_down = Vector((0, 0, -EYE))
    stand(view, eye + view_down)


def go_to(space, region, shot: dict, to_eye: np.ndarray) -> None:
    """The view as it was when the picture was taken, whatever size the window has now."""
    props = bpy.context.window_manager.fork_painted_view
    props.shape = shot.get("shape", "VIEW") if shot.get("shape") in SHAPES else "VIEW"
    view, wanted = space.region_3d, np.array(shot["projection"], float)
    eye = np.linalg.inv(to_eye)
    if wanted[3, 3] != 0:  # a parallel view
        view.view_perspective = "ORTHO"
        view.view_rotation = Matrix(eye.tolist()).to_quaternion()
        view.view_location = Vector(eye[:3, 3]) - Vector(eye[:3, 2]) * 100
    else:
        look(view, Vector(eye[:3, 3]), -Vector(eye[:3, 2]))
        view.view_rotation = Matrix(eye.tolist()).to_quaternion()
    for _ in range(3):  # Blender rounds, and the lens and the frame hang together
        view.update()
        now = projection(region, view)[0, 0]
        if wanted[3, 3] != 0:
            view.view_distance *= now / wanted[0, 0]
        else:
            space.lens = min(max(space.lens * wanted[0, 0] / now, 1), 250)
    view.update()


def ground_under(context, region, view, xy) -> Vector | None:
    """What the pointer is on in the model."""
    from bonsai.bim.module.painted_view import painter

    origin = view3d_utils.region_2d_to_origin_3d(region, view, xy)
    way = view3d_utils.region_2d_to_vector_3d(region, view, xy)
    graph = context.evaluated_depsgraph_get()
    for _ in range(20):
        hit, at, _normal, _index, obj, _matrix = context.scene.ray_cast(graph, origin, way)
        if not hit:
            return None
        if not obj.name.startswith(painter.NEVER):
            return at
        origin = at + way * 0.001
    return None
