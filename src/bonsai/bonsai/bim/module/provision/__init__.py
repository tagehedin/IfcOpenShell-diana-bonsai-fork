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
"""Håltagning: provisions for voids from MEP crossings (fork)."""

import bpy

import bonsai.tool as tool

from . import operator


class BIM_PT_provisions(bpy.types.Panel):
    bl_label = "Provisions for Voids"
    bl_idname = "BIM_PT_provisions"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        self.layout.operator("bim.fork_provisions_create", icon="MOD_BOOLEAN")
        if tool.Ifc.get_path():
            self.layout.label(text=operator.os.path.basename(operator.output_path()), icon="LINKED")


classes = (operator.CreateProvisions, BIM_PT_provisions)


def register():
    pass


def unregister():
    pass
