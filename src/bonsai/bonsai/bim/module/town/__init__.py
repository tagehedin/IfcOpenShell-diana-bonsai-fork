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

"""Town plans (fork, 2026-12-26): blocks in a grid, roads that cut through them, parks, the sea and an old town."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.town import operator


class BIM_PT_fork_town(bpy.types.Panel):
    bl_label = "Town"
    bl_idname = "BIM_PT_fork_town"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_town
        for what, names in (
            ("BLOCKS", ("block", "street", "corner", "height", "depth", "pattern", "edge")),
            ("ROAD", ("width", "trees")),
            ("RAILWAY", ("track",)),
            ("OLD", ("quarter", "lane", "seed")),
            ("PARK", ()),
            ("SEA", ()),
            ("LAND", ()),
        ):
            col = layout.column(align=True)
            for name in names:
                col.prop(props, name)
            col.operator("bim.fork_town_draw", text=operator.THINGS[what][0], icon="GREASEPENCIL").what = what


classes = (operator.ForkTownProperties, operator.DrawTown, operator.ChangeBlocks, operator.RoadWidth, BIM_PT_fork_town)


def register():
    bpy.types.WindowManager.fork_town = bpy.props.PointerProperty(type=operator.ForkTownProperties)


def unregister():
    del bpy.types.WindowManager.fork_town
