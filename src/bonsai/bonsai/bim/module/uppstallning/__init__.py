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
"""Uppställningar: door/window schedules with elevations for sheets (fork)."""

import bpy

from . import choices, marks, operator, sheets

classes = (
    operator.PlaceUppstallning,
    sheets.MakeTypeSheets,
    sheets.GiveTypeMark,
    sheets.RemoveLeftBehind,
    marks.MarkRow,
    marks.MarkCurtainWalls,
    *choices.classes,
)


def register():
    choices.register()
    bpy.app.handlers.load_post.append(sheets.forget)


def unregister():
    choices.unregister()
    bpy.app.handlers.load_post.remove(sheets.forget)
