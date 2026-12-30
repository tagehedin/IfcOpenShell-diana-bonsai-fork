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

"""The one place where the clipping of a 3D view is switched on (fork).

Blender keeps a box beside the clipping planes, and only its own Clipping Region makes that box. With
use_clip_planes switched on from Python in a view that never had one, Blender crashes in the first picture after
going into Edit Mode (ED_view3d_clipping_local reads the box; seen on Windows 2026-12-30, the same in plain Blender).
The box can only be made in a view that is on the screen. The others wait, without a cut, until they are seen."""

import contextlib

import bpy
from bpy.app.handlers import persistent

_waiting: dict[int, list[tuple]] = {}  # view: the planes it gets once it is on the screen
_handler = None


def _on_screen(view):
    """(window, area, region) of a view that is shown now and has a size."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D" and area.spaces.active.region_3d == view:
                for region in area.regions:
                    if region.type == "WINDOW" and region.data == view and region.width > 1 and region.height > 1:
                        return window, area, region
    return None


def _make_box(place, view, planes) -> None:
    window, area, region = place
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.view3d.clip_border(xmin=0, ymin=0, xmax=region.width, ymax=region.height)
        view.clip_planes = planes
        view.use_clip_planes = True
        with contextlib.suppress(RuntimeError, ReferenceError):
            view.update()
    region.tag_redraw()


def turn_on(view, planes, is_drawing: bool = False) -> None:
    """planes: six of them. is_drawing: called while Blender draws, when no operator may run."""
    planes = [tuple(p) for p in planes]
    key = view.as_pointer()
    if view.use_clip_planes:  # then it has its box
        view.clip_planes = planes
        _waiting.pop(key, None)
        return
    if not is_drawing and (place := _on_screen(view)):
        _waiting.pop(key, None)
        _make_box(place, view, planes)
        return
    _waiting[key] = planes
    if is_drawing:
        _soon()


def turn_off(view) -> None:
    _waiting.pop(view.as_pointer(), None)
    if view.use_clip_planes:
        view.use_clip_planes = False


def _soon() -> None:
    if not bpy.app.timers.is_registered(_cut_the_waiting):
        bpy.app.timers.register(_cut_the_waiting, first_interval=0.0)


def _cut_the_waiting() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            view = area.spaces.active.region_3d
            if (planes := _waiting.get(view.as_pointer())) is None or not (place := _on_screen(view)):
                continue
            del _waiting[view.as_pointer()]
            if not view.use_clip_planes:  # somebody else has done it meanwhile
                _make_box(place, view, planes)


def _seen() -> None:
    """Before every picture: a view that waited is on the screen now."""
    if _waiting and (view := bpy.context.region_data) is not None and view.as_pointer() in _waiting:
        _soon()


@persistent
def _opened(*_) -> None:
    """Files saved between 2026-12-27 and 2026-12-30 can have views that are cut without a box, and nothing tells which.
    All of them get a new one, before the first picture."""
    _waiting.clear()
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type != "VIEW_3D" or not (view := space.region_3d) or not view.use_clip_planes:
                    continue
                _waiting[view.as_pointer()] = [tuple(p) for p in view.clip_planes]
                view.use_clip_planes = False


def register() -> None:
    global _handler
    if _opened not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.insert(0, _opened)
    if _handler is None:
        _handler = bpy.types.SpaceView3D.draw_handler_add(_seen, (), "WINDOW", "PRE_VIEW")


def unregister() -> None:
    global _handler
    if _opened in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_opened)
    if _handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handler, "WINDOW")
        _handler = None
    if bpy.app.timers.is_registered(_cut_the_waiting):
        bpy.app.timers.unregister(_cut_the_waiting)
    _waiting.clear()
