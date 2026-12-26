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
"""Pictures of the model for presentation (fork, 2026-12-24)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.painted_view import frame, operator


class BIM_PT_fork_painted_view(bpy.types.Panel):
    bl_label = "Paint View"
    bl_idname = "BIM_PT_fork_painted_view"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        props = context.window_manager.fork_painted_view
        self.layout.prop(props, "look")
        self.layout.prop(props, "size")
        self.layout.prop(props, "sun")
        self.layout.prop(props, "faded")
        self.layout.prop(props, "light")
        self.layout.operator("bim.fork_picture_frame", icon="IMAGE_DATA", depress=frame.is_open(context))
        self.layout.prop(props, "shape")
        self.layout.operator("bim.fork_paint_view", icon="BRUSH_DATA")
        self.layout.operator("bim.fork_picture_steps", icon="PRESET")
        col = self.layout.column(align=True)
        operator.draw_exploded(props, col)
        col.operator("bim.fork_paint_exploded", icon="MOD_EXPLODE")


classes = (
    operator.ForkPaintedViewProperties,
    operator.PaintView,
    operator.PaintExploded,
    operator.PictureFrame,
    operator.StandHere,
    operator.Upright,
    operator.SetLens,
    operator.PictureSteps,
    operator.PictureAgain,
    BIM_PT_fork_painted_view,
)


def register():
    bpy.types.WindowManager.fork_painted_view = bpy.props.PointerProperty(type=operator.ForkPaintedViewProperties)


def unregister():
    frame.close()
    del bpy.types.WindowManager.fork_painted_view
