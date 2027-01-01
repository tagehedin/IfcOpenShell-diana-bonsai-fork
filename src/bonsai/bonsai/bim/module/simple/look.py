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

"""The light view: true colours on white, with the grid. Every file gets it once, a new one as well as an old one; what
somebody changes after that in the view stays as they want it. Thin edges and shadows are added while the model is small:
measured on an old laptop they cost nothing in a house, and make a view of a large linked project four times as slow."""

import bpy

import bonsai.tool as tool
from bonsai.bim import fork_halo

from . import modes

MARK = "fork_light_view"  # on a screen: 1 it has been given this look, 0 somebody wants Blender's own
CALM = "fork_no_lines_to_parents"  # on a screen: a block no longer has a dashed line to each of its parts
RICH = "fork_light_view_rich"  # on a screen: edges and shadows are on
SMALL = 300_000  # faces, up to which there are edges and shadows
EVERY = 2.0  # s
WHITE, INK = (1.0, 1.0, 1.0, 1.0), (0.09, 0.10, 0.11, 1.0)  # of Bonsai's own lines and texts, against dark and light
SUN = (-0.35, -0.55, 0.75)

SHADING = {
    "light": "FLAT",
    "background_type": "VIEWPORT",
    "background_color": (1.0, 1.0, 1.0),
    "show_object_outline": True,
    "object_outline_color": (0.10, 0.11, 0.12),
    "show_cavity": True,
    "cavity_type": "WORLD",
    "cavity_ridge_factor": 0.0,
    "cavity_valley_factor": 1.0,
    "shadow_intensity": 0.25,
}
OVERLAY = {
    "show_floor": True,
    "show_axis_x": True,
    "show_axis_y": True,
    "wireframe_threshold": 0.0,
    "wireframe_opacity": 0.35,
}
USUAL = {
    "light": "STUDIO",
    "background_type": "THEME",
    "show_cavity": False,
    "show_shadows": False,
}
_counted: tuple = ()
_faces = 0


def _spaces(screen):
    return [s for area in screen.areas for s in area.spaces if s.type == "VIEW_3D"]


def _give(thing, values: dict) -> None:
    for key, value in values.items():
        setattr(thing, key, value)


def faces() -> int:
    """In the whole file. Counted again only when something has come or gone."""
    global _counted, _faces
    now = len(bpy.data.meshes), len(bpy.data.objects)
    if now != _counted:
        _counted, _faces = now, sum(len(m.polygons) * m.users for m in bpy.data.meshes)
    return _faces


def lighten(screen) -> None:
    for space in _spaces(screen):
        _give(space.shading, SHADING)
        _give(space.overlay, OVERLAY)
    screen[MARK] = 1
    _enrich(screen, faces() <= SMALL)


def _enrich(screen, on: bool) -> None:
    flat = any(modes.mode_of(w) == "DRAWINGS" and screen in w.screens[:] for w in bpy.data.workspaces)
    for space in _spaces(screen):
        space.overlay.show_wireframes = on
        space.shading.show_shadows = on and not flat  # across a plan they only disturb
    screen[RICH] = int(on)


def darken(screen) -> None:
    for space in _spaces(screen):
        _give(space.shading, USUAL)
        space.overlay.show_wireframes = False
    screen[MARK] = screen[RICH] = 0


def is_light(space) -> bool:
    shading = space.shading
    return shading.background_type == "VIEWPORT" and sum(shading.background_color) > 1.5


def _ink(window) -> None:
    """Bonsai's own lines and texts are white, and would not be seen. A colour that somebody chose is left alone."""
    views = [a for a in window.screen.areas if a.type == "VIEW_3D"]
    if not views or (prefs := tool.Blender.get_addon_preferences()) is None:
        return
    light = is_light(max(views, key=lambda a: a.width * a.height).spaces.active)
    border = bpy.context.preferences.themes[0].view_3d.clipping_border_3d
    if light and border[3] > 0:  # a view that is cut, as in Spaces, was painted dark grey all over
        border[3] = 0.0
    old, new = (WHITE, INK) if light else (INK, WHITE)
    fork_halo.light = light and sum(prefs.decorations_colour[:3]) < 1.5
    for name in ("decorations_colour", "decorator_color_unselected"):
        if all(abs(a - b) < 0.005 for a, b in zip(getattr(prefs, name), old)):
            setattr(prefs, name, new)
            fork_halo.light = light


def look() -> None:
    small = faces() <= SMALL
    for screen in bpy.data.screens:
        if MARK not in screen:
            lighten(screen)
        elif screen[MARK] and bool(screen.get(RICH)) != small:
            _enrich(screen, small)
        if CALM not in screen:
            for space in _spaces(screen):
                space.overlay.show_relationship_lines = False
            screen[CALM] = 1
    for scene in bpy.data.scenes:
        if MARK not in scene:
            scene.display.light_direction = SUN
            scene[MARK] = 1
    if windows := bpy.context.window_manager.windows:
        _ink(windows[0])


def _tick() -> float:
    try:
        look()
    except Exception as e:  # never leave a timer that fails for ever
        print(f"Light view: {e!r}")
    return EVERY


@bpy.app.handlers.persistent
def opened(*args) -> None:
    global _counted
    _counted = ()
    _tick()  # before it is seen


class LightView(bpy.types.Operator):
    bl_idname = "bim.fork_light_view"
    bl_label = "Light View"
    bl_description = "White background and true colours, or Blender's own dark view, in every tab of this file"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        space = context.space_data
        light = is_light(space) if space is not None and space.type == "VIEW_3D" else bool(context.screen.get(MARK))
        for screen in bpy.data.screens:
            (darken if light else lighten)(screen)
        _ink(context.window)
        return {"FINISHED"}


def register() -> None:
    if bpy.app.background:
        return
    bpy.app.handlers.load_post.append(opened)
    bpy.app.timers.register(_tick, first_interval=0.1, persistent=True)


def unregister() -> None:
    if opened in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(opened)
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
