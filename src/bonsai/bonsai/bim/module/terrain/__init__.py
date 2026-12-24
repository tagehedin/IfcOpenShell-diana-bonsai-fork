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
"""Terrain and nature (fork, 2026-12-24): ground from height lines, streams with waterfalls, plants strewn on it."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.terrain import builder, operator

DRAWN = (
    ("lines", "Height Line", "IPO_LINEAR"),
    ("areas", "Level Ground", "MESH_PLANE"),
    ("streams", "Stream", "MOD_OCEAN"),
)


class BIM_PT_fork_terrain(bpy.types.Panel):
    bl_label = "Terrain"
    bl_idname = "BIM_PT_fork_terrain"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_terrain
        terrain = operator.active_terrain(context)
        layout.prop(props, "height")
        if terrain is None:
            layout.prop(props, "cell")
            layout.operator("bim.fork_terrain_draw", text="New Ground", icon="GREASEPENCIL").what = "GROUND"
            if builder.terrains():
                layout.label(text="Select a terrain to change it", icon="INFO")
            return
        row = layout.row(align=True)
        row.prop(props, "sloping")
        if props.sloping:
            row.prop(props, "height_end", text="End")
        layout.operator("bim.fork_terrain_draw", text="Height Line", icon="IPO_LINEAR").what = "LINE"
        row = layout.row(align=True)
        row.operator("bim.fork_terrain_draw", text="Level Ground", icon="MESH_PLANE").what = "AREA"
        row.prop(props, "material", text="")
        col = layout.column(align=True)
        col.operator("bim.fork_terrain_draw", text="Stream", icon="MOD_OCEAN").what = "STREAM"
        row = col.row(align=True)
        row.prop(props, "width", text="Width")
        row.prop(props, "width_end", text="End")
        col.prop(props, "depth")
        layout.operator("bim.fork_terrain_fit", icon="HOME")

        data = builder.data_of(terrain)
        drawn = sum(len(data[g]) for g, _, _ in DRAWN)
        layout.prop(props, "show_drawn", text=f"What Is Drawn ({drawn})", emboss=False,
                    icon="DOWNARROW_HLT" if props.show_drawn else "RIGHTARROW")  # fmt: skip
        if props.show_drawn:
            col = layout.column(align=True)
            for group, name, icon in DRAWN:
                for i, part in enumerate(data[group]):
                    if group == "areas":
                        text = f"{name} {part['level']:.0f}, {part.get('material') or data['ground']}"
                    else:
                        a, b = part["points"][0][2], part["points"][-1][2]
                        text = f"{name} {a:.0f}" + (f" to {b:.0f}" if a != b else "")
                    op = col.operator("bim.fork_terrain_part", text=text, icon=icon)
                    op.group, op.index = group, i


class BIM_PT_fork_terrain_look(bpy.types.Panel):
    bl_label = "Surface"
    bl_parent_id = "BIM_PT_fork_terrain"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return operator.active_terrain(context) is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_terrain
        if props.settings_of != operator.active_terrain(context).GlobalId:
            layout.operator("bim.fork_terrain_read", text="Show Its Settings", icon="EYEDROPPER")
            return
        for names in (
            ("cell", "roughness", "ledges", "steep"),
            ("ground", "cover", "patches"),
            ("rock", "bed"),
            ("contours",),
        ):
            col = layout.column(align=True)
            for name in names:
                col.prop(props, name)
        row = layout.row(align=True)
        row.operator("bim.fork_terrain_apply")
        row.operator("bim.fork_terrain_read", text="", icon="EYEDROPPER")


class BIM_PT_fork_nature(bpy.types.Panel):
    bl_label = "Nature"
    bl_parent_id = "BIM_PT_fork_terrain"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return operator.active_terrain(context) is not None

    def draw(self, context):
        layout, props = self.layout, context.window_manager.fork_nature
        layout.prop(props, "kind")
        for names in (("width", "height", "spread", "material"), ("count", "spacing"),
                      ("where", "steepest", "clear_of", "open_views", "seed")):  # fmt: skip
            col = layout.column(align=True)
            for name in names:
                col.prop(props, name)
        row = layout.row(align=True)
        row.operator("bim.fork_terrain_strew", icon="OUTLINER_OB_POINTCLOUD")
        row.operator("bim.fork_terrain_clear", icon="TRASH")
        layout.operator("bim.fork_terrain_settle", icon="TRIA_DOWN_BAR")


classes = (
    operator.ForkTerrainProperties,
    operator.ForkNatureProperties,
    operator.DrawTerrain,
    operator.ApplyTerrain,
    operator.ReadTerrain,
    operator.EditTerrainPart,
    operator.FitTerrain,
    operator.StrewNature,
    operator.ClearNature,
    operator.SettleOnTerrain,
    BIM_PT_fork_terrain,
    BIM_PT_fork_terrain_look,
    BIM_PT_fork_nature,
)


def register():
    bpy.types.WindowManager.fork_terrain = bpy.props.PointerProperty(type=operator.ForkTerrainProperties)
    bpy.types.WindowManager.fork_nature = bpy.props.PointerProperty(type=operator.ForkNatureProperties)


def unregister():
    del bpy.types.WindowManager.fork_nature
    del bpy.types.WindowManager.fork_terrain
