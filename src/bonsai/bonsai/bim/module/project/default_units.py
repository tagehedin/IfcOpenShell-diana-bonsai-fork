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

"""A new project is proposed in millimetres. Blender's own new scene is in metres, and the wizard took that over."""

import bpy

import bonsai.tool as tool


def propose_millimetres() -> None:
    """Only in Blender's untouched new scene: a unit chosen by the user, or in their startup file, is kept."""
    if tool.Ifc.get() or bpy.data.filepath or not tool.Blender.is_default_scene():
        return
    units = bpy.context.scene.unit_settings
    if units.system == "METRIC" and units.length_unit == "METERS":
        units.length_unit = "MILLIMETERS"


def at_start() -> None:
    """Once, when Blender has opened its first scene. Scripts without a window keep Blender's own unit."""
    propose_millimetres()


def register() -> None:
    if not bpy.app.background:
        bpy.app.timers.register(at_start, first_interval=0.5)


def unregister() -> None:
    if bpy.app.timers.is_registered(at_start):
        bpy.app.timers.unregister(at_start)
