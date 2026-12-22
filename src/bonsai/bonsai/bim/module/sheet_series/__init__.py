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
"""Plan sheet series: one plan sheet per storey from a model sheet (fork, batch 7c)."""

import bpy

import bonsai.tool as tool

from . import logic, operator


class BIM_PT_sheet_series(bpy.types.Panel):
    bl_label = "Plan Sheet Series"
    bl_idname = "BIM_PT_sheet_series"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_sheets"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        self.layout.operator("bim.fork_sheet_series", icon="DOCUMENTS")
        for model, members in logic.series(tool.Ifc.get()).items():
            self.layout.label(text=f"{model}: {len(members)} sheets", icon="FILE")


classes = (operator.SeriesStorey, operator.SheetSeries, BIM_PT_sheet_series)


def register():
    pass


def unregister():
    pass
