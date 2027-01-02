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
"""Grids that are clicked out, turned any way, and changed axis by axis (fork, 2026-12-26)."""

import bpy

from bonsai.bim.module.axis_grid import bubbles, operator

classes = (
    operator.ForkGridProperties,
    operator.DrawGrid,
    operator.RenameAxis,
    operator.ChangeAxis,
    operator.RemoveGrid,
    operator.ColumnsOnGrid,
    bubbles.SetBubbles,
    bubbles.BubblesMenu,
)


def register():
    bpy.types.WindowManager.fork_grid = bpy.props.PointerProperty(type=operator.ForkGridProperties)


def unregister():
    operator.stop_showing()
    del bpy.types.WindowManager.fork_grid
