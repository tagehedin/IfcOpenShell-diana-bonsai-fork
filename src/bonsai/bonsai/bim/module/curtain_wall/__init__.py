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
"""Curtain wall / glasparti (fork): draw a line, get posts, rails and glass as one IfcCurtainWall per storey."""

import bpy

import bonsai.tool as tool

from . import builder as builder
from . import follow, operator, panels


class BIM_PT_fork_curtain_wall(bpy.types.Panel):
    bl_label = "Curtain Wall"
    bl_idname = "BIM_PT_fork_curtain_wall"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        from bonsai.bim.module.simple import build

        wall = operator.any_wall(context) if context.selected_objects else None
        if wall is not None and builder.is_old(wall):
            self.draw_old(wall)
        elif wall is not None:
            self.draw_wall(context, wall)
            if (
                build.current == "GLASS"
            ):  # Settings in the tool's row: what is drawn next too, not only what is selected
                self.layout.separator()
                self.layout.label(text="Next Wall")
                self.draw_new(context)
        else:
            self.draw_new(context)

    def draw_old(self, wall):
        self.layout.label(text=wall.Name or "Curtain Wall", icon="MOD_LATTICE")
        box = self.layout.box()
        box.label(text="Made of loose parts (older version)", icon="INFO")
        box.operator("bim.fork_curtain_wall_convert").every = False
        box.operator("bim.fork_curtain_wall_convert", text="Convert All in the Project").every = True

    def draw_new(self, context):
        props = operator.settings_of(context)
        self.layout.operator("bim.fork_curtain_wall_draw", icon="GREASEPENCIL")
        self.layout.prop(props, "wall_name")
        props.draw_settings(self.layout)
        self.layout.prop(props, "base_offset")
        self.layout.prop(props, "split")

    def draw_wall(self, context, wall):
        layout = self.layout
        row = layout.row(align=True)
        row.label(text=wall.Name or "Curtain Wall", icon="MOD_LATTICE")
        row.operator("bim.fork_curtain_wall_select", text="", icon="RESTRICT_SELECT_OFF")
        row.operator("bim.fork_curtain_wall_rebuild", text="", icon="FILE_REFRESH")
        row.operator("bim.fork_curtain_wall_remove", text="", icon="X")
        layout.operator("bim.fork_curtain_wall_edit", icon="GREASEPENCIL", text="Edit Size and Grid")

        text = "Done with Panels" if panels.is_running else "Edit Panels"
        layout.operator(
            "bim.fork_curtain_wall_panels", icon="RESTRICT_SELECT_OFF", text=text, depress=panels.is_running
        )

        chosen = operator.selected_panels(context)
        kinds = {p.kind for w, keys in chosen.values() for k in keys if (p := panels.layout_of(w).cell_part(k))}
        n = sum(len(keys) for _, keys in chosen.values())
        if n or panels.is_running:
            box = layout.box()
            box.label(text=f"{n} panel{'s' if n > 1 else ''} picked" if n else "Click a panel in the wall", icon="INFO")
        if n:
            grid = box.grid_flow(columns=2, align=True, even_columns=True)
            for kind, label, _ in operator.KIND_ITEMS:
                grid.operator("bim.fork_curtain_wall_panel", text=label, depress=kinds == {kind}).kind = kind
            row = box.row(align=True)
            row.operator("bim.fork_curtain_wall_merge", icon="FULLSCREEN_EXIT")
            row.operator("bim.fork_curtain_wall_split", icon="MESH_GRID")
            if kinds and kinds <= set(builder.OPENINGS):
                row = box.row(align=True)
                if "WINDOW" not in kinds:
                    row.operator("bim.fork_curtain_wall_flip", text="Flip Hinge Side").what = "HAND"
                row.operator("bim.fork_curtain_wall_flip", text="Flip Opening Side").what = "SIDE"
        layout.operator("bim.fork_curtain_wall_close", icon="MESH_PLANE")


classes = (
    operator.ForkCurtainWallProperties,
    operator.DrawCurtainWall,
    operator.EditCurtainWall,
    operator.SetPanelKind,
    operator.MergePanels,
    operator.SplitPanels,
    operator.FlipPanel,
    operator.CloseOpenPanels,
    operator.RebuildCurtainWall,
    operator.SelectCurtainWall,
    operator.RemoveCurtainWall,
    operator.ConvertCurtainWall,
    panels.EditPanels,
    BIM_PT_fork_curtain_wall,
)


def register():
    bpy.types.WindowManager.fork_curtain_wall = bpy.props.PointerProperty(type=operator.ForkCurtainWallProperties)
    follow.register()
    panels.register()


def unregister():
    panels.unregister()
    follow.unregister()
    del bpy.types.WindowManager.fork_curtain_wall
