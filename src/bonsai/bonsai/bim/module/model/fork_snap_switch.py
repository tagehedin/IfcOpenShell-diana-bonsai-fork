# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork contributors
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

"""Snapping to objects while drawing and measuring is switched with Ctrl: one press turns it on, the next turns it off,
and it stays so for the next tool. The top left corner of the view says which. Ctrl together with another key (Ctrl Z)
switches nothing."""

import blf
import bpy

on = False  # SNAP ON or SNAP OFF, for every tool that draws or measures with points
_fresh = False  # Ctrl is down and has just switched; a key pressed with it takes that back
_handle = None
_area = 0

BLUE = (0.25, 0.62, 1.0, 1.0)
RED = (1.0, 0.27, 0.22, 1.0)
WITH_CTRL = {"LEFTMOUSE", "W", "M", "LEFT_SHIFT", "RIGHT_SHIFT"}  # these belong to drawing and take nothing back


def follow(event: bpy.types.Event) -> bool:
    """True when the switch has changed."""
    global on, _fresh
    if event.type in {"LEFT_CTRL", "RIGHT_CTRL"}:
        if event.value == "PRESS" and not getattr(event, "is_repeat", False) and not event.alt:
            on, _fresh = not on, True
            return True
        _fresh = False
        return False
    if not event.ctrl:
        _fresh = False
    elif _fresh and event.value == "PRESS" and event.type not in WITH_CTRL:
        on, _fresh = not on, False
        return True
    return False


def show(context: bpy.types.Context) -> None:
    global _handle, _area
    _area = context.area.as_pointer() if context.area else 0
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_PIXEL")
        redraw(context)


def hide(context: bpy.types.Context) -> None:
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
        redraw(context)


def redraw(context: bpy.types.Context) -> None:
    if context.area:
        context.area.tag_redraw()


def _draw() -> None:
    context = bpy.context
    area, region = context.area, context.region
    if area is None or area.as_pointer() != _area:
        return
    from bonsai.bim.module.simple import overlay

    scale = context.preferences.system.ui_scale
    left, top = 0, region.height
    for other in area.regions:  # Blender's bars lie on top of the view
        if other.type in {"HEADER", "TOOL_HEADER"} and other.height > 1 and other.y > region.y + region.height / 2:
            top = min(top, other.y - region.y)
        elif other.type == "TOOLS" and other.width > 1:
            left = max(left, other.x + other.width - region.x)
    text = "SNAP ON" if on else "SNAP OFF"
    font, size = 0, 13 * scale
    blf.size(font, size)
    wide, high = blf.dimensions(font, text)
    x, y = left + 14 * scale, top - 14 * scale - high
    space = context.space_data
    if space.overlay.show_overlays and (space.overlay.show_text or space.overlay.show_stats):
        y -= 44 * scale  # below the name of the view and of the object
    for _ in range(40):  # below the buttons of Simple
        if not overlay.covers(context, x, y - 4, x + wide, y + high + 4):
            break
        y -= 8 * scale
    blf.enable(font, blf.SHADOW)
    blf.shadow(font, 5, 0, 0, 0, 0.9)
    blf.color(font, *(BLUE if on else RED))
    blf.position(font, x, y, 0)
    blf.draw(font, text)
    blf.disable(font, blf.SHADOW)
