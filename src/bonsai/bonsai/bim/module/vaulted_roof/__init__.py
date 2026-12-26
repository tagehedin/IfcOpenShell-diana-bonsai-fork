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
"""Vaulted roofs (fork, 2026-12-26): roof lines with vaults between them in tiles, arches and columns with branches."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.vaulted_roof import draw, operator


class BIM_PT_fork_vaulted_roof(bpy.types.Panel):
    bl_label = "Vaulted Roof"
    bl_idname = "BIM_PT_fork_vaulted_roof"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_vaulted_roof
        for whats, names in (
            (
                ("LINE", "NEW"),
                ("start", "middle", "end", "rise", "curve", "thickness", "tile", "seam", "ribs", "mosaic"),
            ),
            (("ARCH",), ("arch_base", "arch_rise", "arch_depth")),
            (("TREE",), ("fork", "spread", "trunk", "branches", "tree_height")),
        ):
            col = layout.column(align=True)
            for name in names:
                col.prop(props, name)
            for what in whats:
                col.operator(
                    "bim.fork_vaulted_roof_draw", text=operator.THINGS[what][0], icon="GREASEPENCIL"
                ).what = what


classes = (
    operator.ForkVaultedRoofProperties,
    operator.DrawVaultedRoof,
    operator.ChangeVaultedRoof,
    BIM_PT_fork_vaulted_roof,
)


def register():
    bpy.types.WindowManager.fork_vaulted_roof = bpy.props.PointerProperty(type=operator.ForkVaultedRoofProperties)
    if not bpy.app.background:
        draw.add()


def unregister():
    draw.remove()
    del bpy.types.WindowManager.fork_vaulted_roof
