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
"""What the house costs, early: building parts from the model, prices from a list, mark-ups, per m² (fork, 2026-12-31).

rules/: what belongs to a country, as data: prices, VAT, cost index, statistics, climate. words.py: the Swedish and English words
that are read from a model. prices.py: the tables. estimate.py: the sum. measure.py: sizes from triangles. These do not know
Blender. read.py: the model and its links. operator.py: the press, the answer, Excel.
The answer is kept in analysis/answer.py under COST. operator.card(element) is the line for the card of an object."""

import textwrap

import bpy

import bonsai.tool as tool
from bonsai.bim.module.analysis import answer
from bonsai.bim.module.cost_estimate import operator


class BIM_PT_fork_cost_estimate(bpy.types.Panel):
    bl_label = "Cost Estimate"
    bl_idname = "BIM_PT_fork_cost_estimate"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout = self.layout
        layout.operator("bim.fork_cost_estimate", icon="HOME")
        row = layout.row(align=True)
        row.operator("bim.fork_cost_estimate_prices", text="Price List", icon="FILE_TEXT")
        row.operator("bim.fork_cost_estimate_excel", text="Excel", icon="SPREADSHEET")
        if (found := operator.told()) is None:
            return
        if answer.stale("COST", operator.stamp()):
            layout.label(text="The model has changed since this was worked out", icon="ERROR")
        for line in textwrap.wrap(found.headline, 44):
            layout.label(text=line)
        group = None
        for r in found.rows:
            if r.group != group:
                group, box = r.group, layout.box().column(align=True)
                box.label(text=group)
            if not r.value:  # its note is what it says
                for line in textwrap.wrap(r.note, 48):
                    box.label(text=line)
                continue
            row = box.split(factor=0.47)
            row.label(text=r.name)
            row.label(text=r.value)
        box = layout.box().column(align=True)
        for text in found.rests_on[:2]:
            for line in textwrap.wrap(text, 48):
                box.label(text=line)


@bpy.app.handlers.persistent
def _opened(*_args) -> None:
    """The last project's estimate must not be written to Excel from this one."""
    operator.forget()


classes = (*operator.classes, BIM_PT_fork_cost_estimate)


def register():
    bpy.app.handlers.load_post.append(_opened)


def unregister():
    if _opened in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_opened)
