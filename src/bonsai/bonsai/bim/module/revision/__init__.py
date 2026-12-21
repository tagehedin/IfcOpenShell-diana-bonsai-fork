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
"""Utgåvor: drawing issues and per-sheet revision letters (fork, batch 7a-7)."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMRevisionSheetChoice,
    prop.BIMRevisionProperties,
    operator.NewIssue,
    operator.ChooseAll,
    operator.RemoveIssue,
    ui.BIM_PT_revisions,
)


def register():
    bpy.types.Scene.BIMRevisionProperties = bpy.props.PointerProperty(type=prop.BIMRevisionProperties)


def unregister():
    del bpy.types.Scene.BIMRevisionProperties
