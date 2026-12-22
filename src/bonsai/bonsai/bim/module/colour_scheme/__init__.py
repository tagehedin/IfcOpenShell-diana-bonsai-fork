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
"""Färgschema: rooms coloured by a property on drawings, with a legend (fork, batch 7b-19)."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMColourSchemeRow,
    prop.BIMColourSchemeProperties,
    operator.ReadScheme,
    operator.CollectValues,
    operator.SaveScheme,
    operator.RemoveScheme,
    ui.BIM_PT_colour_scheme,
)


def register():
    bpy.types.Scene.BIMColourSchemeProperties = bpy.props.PointerProperty(type=prop.BIMColourSchemeProperties)


def unregister():
    del bpy.types.Scene.BIMColourSchemeProperties
