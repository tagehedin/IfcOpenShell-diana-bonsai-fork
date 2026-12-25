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

"""Pools, and holes in floors (fork, 2026-12-25): basin, water and the hole in the floor from one outline."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.pool import builder as builder
from bonsai.bim.module.pool import operator


class BIM_PT_fork_pool(bpy.types.Panel):
    bl_label = "Pool"
    bl_idname = "BIM_PT_fork_pool"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_pool
        for name in (*operator.LENGTHS, "basin"):
            layout.prop(props, name)
        layout.operator("bim.fork_draw_pool", icon="GREASEPENCIL")
        layout.operator("bim.fork_cut_hole", icon="SELECT_SUBTRACT")


classes = (
    operator.ForkPoolProperties,
    operator.DrawPool,
    operator.ChangePool,
    operator.CutHole,
    operator.FillHoles,
    BIM_PT_fork_pool,
)


def register():
    bpy.types.WindowManager.fork_pool = bpy.props.PointerProperty(type=operator.ForkPoolProperties)


def unregister():
    del bpy.types.WindowManager.fork_pool
