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
"""Railings of any kind: posts, rails, bars, glass, panels, mesh and handrails (fork, 2026-12-31).

logic.py: the shape, without Blender. rules.py: the Swedish building rules. builder.py: IFC. edges.py: the edges of floors and stairs. follow.py: railings that follow them. form.py: the window for
types. operator.py: drawing and changing. picture.py: the small pictures."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.railing import builder, follow, form, operator


class BIM_PT_fork_railing(bpy.types.Panel):
    bl_label = "Railing"
    bl_idname = "BIM_PT_fork_railing"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        railing = operator.active_railing(context)
        if railing is not None:
            element_type = builder.type_of(railing)
            layout.label(text=element_type.Name or "Railing", icon="MOD_BUILD")
            layout.operator("bim.fork_railing_type", text="Edit Type", icon="GREASEPENCIL").type_id = element_type.id()
            layout.operator("bim.fork_railing_rules", text=f"Building Rules: {operator.rules_words(railing)}")
            layout.operator("bim.fork_railing_edit")
            layout.operator("bim.fork_railing_stretch")
            layout.operator("bim.fork_handrail_extend")
            layout.operator("bim.fork_railing_gate_add")
            layout.operator("bim.fork_railing_draw", text="Redraw Its Line").again = True
            layout.operator("bim.fork_railing_flip")
            return
        if operator.active_gate(context) is not None:
            layout.operator("bim.fork_railing_gate")
            layout.operator("bim.fork_railing_gate_turn", text="Hinge Side").what = "hinge"
            layout.operator("bim.fork_railing_gate_turn", text="Opens Other Way").what = "opens"
            return
        if operator.active_extension(context) is not None:
            layout.operator("bim.fork_handrail_extension")
            layout.operator("bim.fork_railing_draw", text="Draw Its Line").extension = True
            return
        props = operator.settings()
        row = layout.row(align=True)
        row.prop(props, "railing_type", text="")
        if chosen := operator.wanted_type(0):
            row.operator("bim.fork_railing_type", text="", icon="GREASEPENCIL").type_id = chosen.id()
        row.operator("bim.fork_railing_type", text="", icon="ADD")
        col = layout.column()
        col.enabled = chosen is not None
        col.operator("bim.fork_railing_draw", icon="GREASEPENCIL")
        col.prop(props, "base")
        col.operator("bim.fork_railing_place_edges", icon="MOD_EDGESPLIT")
        col.prop(props, "from_edge")


classes = (*form.classes, *operator.classes, follow.RailingsFollow, BIM_PT_fork_railing)


def register():
    bpy.types.WindowManager.fork_railing = bpy.props.PointerProperty(type=operator.ForkRailingProperties)
    form.register()
    builder.install()
    follow.install()


def unregister():
    follow.uninstall()
    builder.uninstall()
    form.unregister()
    del bpy.types.WindowManager.fork_railing
