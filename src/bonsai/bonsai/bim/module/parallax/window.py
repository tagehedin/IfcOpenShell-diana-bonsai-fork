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

"""The screen as a pane of glass with the model behind it: the view does not turn, only the eye moves, and the picture is
sheared so that everything at the depth of the focus stands still. What is behind it slides one way, what is in front of
it the other way.

With two-point perspective the pane stands upright, as windows do, also when one looks down through it: then what is vertical is vertical on the
screen and stays so (Martin 2026-12-29: with a pane that leans with the view, Z leaned when the head moved sideways; he then chose three points as the usual one, and this as a choice). It
is the perspective of a camera with a shift lens. Looking steeply down that would be a distorted picture, so there it
goes over, little by little, to a view that turns: see `share_of_turn`.

Blender's ordinary view cannot be sheared, a camera can (its lens shift). So a camera of our own stands exactly where the
eye is, only for this one view; the camera of the scene is not touched. It is in no scene: moving an object that is in one makes Blender go
through every linked model again (0.3 s in a large project), and nothing of it is saved. Its frame is made so large that it is outside
the view. Much of Bonsai takes a camera view for a drawing, so the camera is only used while one looks: `Listener` goes
back to the ordinary view before a press reaches a button or a tool.

While one orbits, pans or walks, Blender's operator works in the ordinary view, which is the view the head's movement is
laid on. Blender hears events, runs timers and then draws: our timer puts the camera in place, and `after_draw` takes it
away again, so the operator never meets it (it refuses to orbit in a camera view)."""

import math
import time

import bpy
from mathutils import Matrix, Quaternion, Vector

NAME = "Parallax Eye"
LARGE = 4.0  # times as large as the view: the frame of the camera
SENSOR = 36.0  # what Blender counts with in its ordinary views
CAMERA_ZOOM = (math.sqrt(2 * LARGE) - math.sqrt(2)) * 50
UPRIGHT, STEEP = math.radians(35), math.radians(60)  # below the horizon: the pane is upright, it is a turn
LISTENS = 30.0  # seconds; then it begins again, so that Blender can save its recovery file in between
SILENT = {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "WINDOW_DEACTIVATE", "NONE"}
SILENT |= {side + key for side in ("LEFT_", "RIGHT_") for key in ("SHIFT", "CTRL", "ALT")} | {"OSKEY"}
MOVES = ("WHEEL", "TRACKPAD", "NDOF")

pressed = 0.0  # when something was last pressed
_again = 0.0
_handler = None
_keys: set = set()  # (type, shift, ctrl, alt, oskey) that start a navigation
NAVIGATION = (
    "view3d.rotate",
    "view3d.move",
    "view3d.zoom",
    "view3d.dolly",
    "view3d.walk",
    "view3d.fly",
    "view3d.navigate",
)


def eye():
    obj = bpy.data.objects.get(NAME)
    return obj if obj is not None and obj.type == "CAMERA" and obj.library is None else None


def _make():
    if (obj := eye()) is None:
        obj = bpy.data.objects.new(NAME, bpy.data.cameras.new(NAME))
        obj.hide_select = obj.hide_render = True
        obj.data.show_passepartout = False
        obj.data.display_size = 0.01
    return obj


def remove() -> None:
    if (obj := eye()) is not None:
        data = obj.data
        bpy.data.objects.remove(obj)
        if not data.users:
            bpy.data.cameras.remove(data)


def is_through(space) -> bool:
    return space.region_3d.view_perspective == "CAMERA" and space.camera is not None and space.camera == eye()


def looks_down(rotation) -> float:
    """Radians below the horizon; negative when looking up."""
    return math.asin(max(-1.0, min(1.0, (rotation @ Vector((0, 0, 1))).z)))


def share_of_turn(rotation) -> float:
    """0: only a window, 1: only a turn."""
    if (rotation @ Vector((0, 1, 0))).z < -1e-4:  # upside down
        return 1.0
    part = (abs(looks_down(rotation)) - UPRIGHT) / (STEEP - UPRIGHT)
    part = max(0.0, min(1.0, part))
    return part * part * (3 - 2 * part)


def look(space, rotation, distance: float, right: float, up: float, upright: float = 1.0, focus=None) -> None:
    """`right`, `up`: how far the eye is from the middle, as angles seen from the focus. `upright`: 1 with an upright
    pane, 0 with one that leans with the view."""
    lean = looks_down(rotation) * upright
    rotation = rotation @ Quaternion((1, 0, 0), lean)
    high = distance * math.sin(lean)  # the eye above the focus, along the pane
    distance = distance * math.cos(lean)  # and from the pane
    obj, region = _make(), space.region_3d
    data = obj.data
    lens = space.lens / LARGE * math.cos(lean)  # the focus as large as in the ordinary view
    aside = distance * math.tan(right), high + distance * math.tan(up)
    for name, value in (
        ("sensor_fit", "AUTO"), ("sensor_width", SENSOR), ("lens", lens),
        ("clip_start", space.clip_start), ("clip_end", space.clip_end),
        ("shift_x", -aside[0] / distance * lens / SENSOR), ("shift_y", -aside[1] / distance * lens / SENSOR),
    ):  # fmt: skip
        if getattr(data, name) != value:
            setattr(data, name, value)
    place = (region.view_location if focus is None else focus) + rotation @ Vector((*aside, distance))
    obj.matrix_world = Matrix.LocRotScale(place, rotation, None)
    if not is_through(space):
        space.use_local_camera = True
        space.camera = obj
        region.view_perspective = "CAMERA"
        region.view_camera_zoom, region.view_camera_offset = CAMERA_ZOOM, (0.0, 0.0)


def leave(space) -> None:
    """The ordinary view, that has kept its own place all the time."""
    if is_through(space):
        space.region_3d.view_perspective = "PERSP"
    if space.use_local_camera and space.camera == eye():
        space.use_local_camera = False


def after_draw() -> None:
    from . import follow

    space = bpy.context.space_data
    if follow.is_navigating(space):
        view = bpy.context.region_data
        view.view_perspective, view.view_rotation = "PERSP", follow.own_rotation()
        view.update()  # walking starts each step from the matrices, not from the place


def begin() -> None:
    global _handler, pressed
    pressed = 0.0
    if _handler is None:
        _handler = bpy.types.SpaceView3D.draw_handler_add(after_draw, (), "WINDOW", "POST_PIXEL")
    _keys.clear()
    for keymap in bpy.context.window_manager.keyconfigs.user.keymaps:
        if keymap.name == "3D View":
            for item in keymap.keymap_items:
                if item.active and item.idname in NAVIGATION:
                    _keys.add((item.type, bool(item.shift), bool(item.ctrl), bool(item.alt), bool(item.oskey)))


def end() -> None:
    global _handler
    if _handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handler, "WINDOW")
        _handler = None


def listen() -> None:
    """One listener in each window."""
    if time.perf_counter() < _again:
        return
    for window in bpy.context.window_manager.windows:
        if any(o is not None and o.bl_idname == "BIM_OT_fork_parallax_listener" for o in window.modal_operators):
            continue
        if area := next((a for a in window.screen.areas if a.type == "VIEW_3D"), None):
            region = next(r for r in area.regions if r.type == "WINDOW")
            with bpy.context.temp_override(window=window, area=area, region=region):
                bpy.ops.bim.fork_parallax_listener("INVOKE_DEFAULT")


class Listener(bpy.types.Operator):
    """Hears a press before buttons and tools do. Every event goes on unchanged."""

    bl_idname = "bim.fork_parallax_listener"
    bl_label = "Parallax (listener)"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        self.started = time.perf_counter()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        global pressed, _again
        from . import follow

        now = time.perf_counter()
        if not follow.running or now - self.started > LISTENS:
            _again = now + 0.2
            return {"FINISHED", "PASS_THROUGH"}
        if event.type.startswith(MOVES) or (event.value == "PRESS" and event.type not in SILENT):
            if not event.type.startswith("TIMER"):
                try:
                    keys = (event.type, event.shift, event.ctrl, event.alt, event.oskey)
                    if event.type.startswith(MOVES) or keys in _keys:
                        follow.give_back()
                    else:
                        pressed = now
                        follow.step_aside()
                except Exception as error:
                    print("Parallax:", error)
        return {"PASS_THROUGH"}
