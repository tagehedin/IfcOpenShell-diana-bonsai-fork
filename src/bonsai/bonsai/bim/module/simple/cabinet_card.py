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
"""What a kitchen cabinet or a wardrobe is behind its front, on its card (fork)."""

import bpy

import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder, logic


def kind_of(_obj, element) -> str | None:
    """None for what is not one of these cabinets; then the card does not mention it."""
    data = builder.data_of(element)
    return logic.KINDS[data["kind"]][1] if data else None


class CabinetMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_cabinet"
    bl_label = "Change to"

    def draw(self, context):
        data = builder.data_of(tool.Ifc.get_entity(context.active_object))
        if data is None:
            return
        run = logic.KINDS[data["kind"]][0]
        for kind, (of_run, name, *_rest) in logic.KINDS.items():
            if of_run == run:
                self.layout.operator("bim.fork_cabinets_change", text=name).kind = kind


def choose() -> None:
    bpy.ops.wm.call_menu(name=CabinetMenu.bl_idname)
