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
"""Type-first modelling (diana-bonsai-fork, proposal 20): Make Type, New Type from This Copy, Edit Type Shape,
Type Links check/repair and Match Properties. A bolt-on module: no upstream file is changed."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMTypeToolsPset,
    prop.BIMTypeLinkFinding,
    prop.BIMTypeToolsProperties,
    operator.MakeType,
    operator.TypeFromCopy,
    operator.EditTypeShape,
    operator.CheckTypeLinks,
    operator.RepairTypeLinks,
    operator.SelectTypeLinkFinding,
    operator.MatchProperties,
    operator.MatchPropertiesPaint,
    operator.ApplyMatchedProperties,
    ui.BIM_PT_type_tools,
    ui.BIM_UL_type_link_findings,
    ui.BIM_PT_type_links,
    ui.BIM_MT_type_tools,
)


def register():
    bpy.types.Scene.BIMTypeToolsProperties = bpy.props.PointerProperty(type=prop.BIMTypeToolsProperties)
    bpy.types.VIEW3D_HT_header.append(ui.draw_edit_banner)
    bpy.types.VIEW3D_MT_object_context_menu.append(ui.object_menu)


def unregister():
    bpy.types.VIEW3D_MT_object_context_menu.remove(ui.object_menu)
    bpy.types.VIEW3D_HT_header.remove(ui.draw_edit_banner)
    del bpy.types.Scene.BIMTypeToolsProperties
