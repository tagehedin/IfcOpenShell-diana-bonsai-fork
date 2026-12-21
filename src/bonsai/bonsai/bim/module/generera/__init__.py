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

"""Generera (fork, batch 7a-5): one button that brings every computed value up to date before an issue -
rooms that follow walls, numbers for new rooms, room data, door and window data, BIP - with a check first."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMGenereraRow,
    prop.BIMGenereraProperties,
    operator.GenereraCheck,
    operator.Generera,
    operator.GenereraSelect,
    ui.BIM_UL_generera_rows,
    ui.BIM_PT_generera,
)


def register():
    bpy.types.Scene.BIMGenereraProperties = bpy.props.PointerProperty(type=prop.BIMGenereraProperties)


def unregister():
    del bpy.types.Scene.BIMGenereraProperties
