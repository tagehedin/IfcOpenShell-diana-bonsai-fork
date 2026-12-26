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
"""Underlägg: DXF references under the model, outside the IFC (fork)."""

import os

import bpy

from . import operator, picture


class BIM_PT_underlag(bpy.types.Panel):
    bl_label = "Underlays"
    bl_idname = "BIM_PT_underlag"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        row = self.layout.row(align=True)
        row.operator("bim.fork_underlay_add", icon="IMPORT")
        row.operator("bim.fork_underlay_reload", icon="FILE_REFRESH", text="").name = ""
        props, pictures = context.window_manager.fork_picture, picture.pictures()
        row = self.layout.row(align=True)
        row.operator("bim.fork_underlay_picture", icon="IMAGE_DATA")
        if pictures:
            col = self.layout.column(align=True)
            col.prop(props, "length")
            col.prop(props, "level", text="")
            col.operator("bim.fork_underlay_scale", icon="DRIVER_DISTANCE")
            col.prop(props, "strength")
            col.prop(props, "depth", text="")
        for obj in pictures:
            row = self.layout.box().row(align=True)
            row.label(text=obj.name.removeprefix("Underlay: "), icon="IMAGE_DATA")
            row.prop(obj, "hide_viewport", text="", emboss=False)
            if obj == pictures[0]:
                row.operator("bim.fork_underlay_remove_picture", icon="X", text="")
        for obj in operator.underlays():
            box = self.layout.box()
            row = box.row(align=True)
            stale = operator.is_stale(obj)
            row.label(text=os.path.basename(obj.get("underlay_path", "")), icon="ERROR" if stale else "FILE")
            row.prop(obj, "hide_viewport", text="", emboss=False)
            op = row.operator("bim.fork_underlay_reload", icon="FILE_REFRESH", text="", depress=stale)
            op.name = obj.name
            row.operator("bim.fork_underlay_remove", icon="X", text="").name = obj.name
            if stale:
                box.label(text="The file has changed: reload")


classes = (*picture.classes, operator.AddUnderlay, operator.ReloadUnderlay, operator.RemoveUnderlay, BIM_PT_underlag)


def register():
    bpy.types.WindowManager.fork_picture = bpy.props.PointerProperty(type=picture.ForkPictureProperties)


def unregister():
    del bpy.types.WindowManager.fork_picture
