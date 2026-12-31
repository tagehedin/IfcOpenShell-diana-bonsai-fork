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
"""Frames of timber or concrete for walls, floors and roofs: worked out, drawn and priced (fork, 2026-12-31).

loads.py, statics.py: BFS 2024:6 and beams. timber.py, concrete.py: Eurocode 5 and 2. prices.py: the price list.
wall.py, deck.py: the frame of a wall and of a floor. read.py: the model. stability.py: the wind on the whole house.
builder.py: IFC. follow.py: frames that follow. operator.py: the window. A draft for an engineer to check."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.frame import builder, follow, operator
from bonsai.bim.module.project import visibility_why


class BIM_PT_fork_frame(bpy.types.Panel):
    bl_label = "Frame"
    bl_idname = "BIM_PT_fork_frame"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        layout.operator("bim.fork_frame", text="Frame of Selected", icon="MOD_BUILD")
        layout.operator("bim.fork_frame", text="Frame of Whole Building", icon="HOME").whole = True
        layout.operator("bim.fork_frame_prices", icon="FILE_TEXT")
        found = [builder.data_of(a) for a in builder.all_frames()]
        if not found:
            return
        box = layout.box().column()
        box.label(text=f"{len(found)} frames: {operator.kronor(sum(d['price'] for d in found))}")
        guessed = sum(d["guessed"] for d in found)
        if guessed:
            box.label(text=f"Estimated prices: {operator.kronor(guessed)}")
        alone = context.window_manager.fork_frame_alone
        layout.operator("bim.fork_frame_show", text="Show Building Again" if alone else "Show Frames", icon="HIDE_OFF")
        if not alone:
            layout.operator("bim.fork_frame_show", text="Show Frames by Use", icon="COLOR").use = True
        layout.operator("bim.fork_frame_remove", icon="X")


classes = (*operator.classes, follow.FramesFollow, BIM_PT_fork_frame)


def register():
    bpy.types.WindowManager.fork_frame_alone = bpy.props.BoolProperty(options={"SKIP_SAVE"})
    follow.install()
    visibility_why.register_checker("frames", operator.why_not_seen)


def unregister():
    follow.uninstall()
    del bpy.types.WindowManager.fork_frame_alone
