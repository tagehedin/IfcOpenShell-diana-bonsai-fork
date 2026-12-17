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

# This file was generated with the assistance of an AI coding tool.
"""Window trim (fönstertillbehör) in the window type, with type variants per wall (diana-bonsai-fork,
2026-12-16). A bolt-on module; see logic.py for the design."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMWindowTrimProperties,
    operator.FitWindowTrim,
    operator.CreateWindowTrimVariant,
    operator.FlipWindowTrimSide,
    operator.TurnWindowForTrim,
    operator.ToggleWindowTrimPart,
    operator.RebuildWindowTrim,
    operator.AddWindowTrimToType,
    operator.SelectMismatchedWindows,
    operator.UpgradeWindowTrim,
    ui.BIM_PT_window_trim,
)


def register():
    bpy.types.Scene.BIMWindowTrimProperties = bpy.props.PointerProperty(type=prop.BIMWindowTrimProperties)


def unregister():
    del bpy.types.Scene.BIMWindowTrimProperties
