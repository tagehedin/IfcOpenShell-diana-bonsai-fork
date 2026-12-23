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
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.
"""Rumsuppställning: room plan + wall views per room, packed on sheets (fork)."""

import bpy

from . import operator, ui

classes = (operator.BuildViews, operator.PlaceOnSheets, *ui.classes)


def register():
    bpy.types.Scene.BIMRoomSheetProperties = bpy.props.PointerProperty(type=ui.RoomSheetProperties)
    bpy.types.VIEW3D_MT_object_context_menu.append(ui.menu)
    bpy.app.handlers.load_post.append(ui.forget)


def unregister():
    bpy.app.handlers.load_post.remove(ui.forget)
    bpy.types.VIEW3D_MT_object_context_menu.remove(ui.menu)
    del bpy.types.Scene.BIMRoomSheetProperties
