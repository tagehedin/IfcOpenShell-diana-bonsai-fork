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
"""Changes: change memos (ändrings-PM), revision clouds, the letters they give the sheets, and the drawing list (fork).

core.py        the memos and the letters, in IFC       cloud.py       what a cloud looks like
clouds.py      which clouds belong to a memo and show  draw_cloud.py  the tools that draw them
pages.py       the memo and the drawing list as sheets operator.py    New PM, Issue, Take Back ..."""

import bpy

from . import clouds, draw_cloud, operator, prop, ui
from . import data as data

classes = (
    prop.BIMRevisionSheetChoice,
    prop.BIMRevisionProperties,
    operator.NewMemo,
    operator.EditMemo,
    operator.IssueMemo,
    operator.TakeBackMemo,
    operator.DeleteMemo,
    operator.ShowClouds,
    operator.MakePages,
    operator.NewIssue,
    operator.ChooseAll,
    operator.RemoveIssue,
    draw_cloud.MakeCloud,
    draw_cloud.DrawCloud,
    draw_cloud.DrawCloudOnSheet,
    draw_cloud.CloudWords,
    ui.BIM_UL_revision_sheets,
    ui.BIM_PT_revisions,
)


@bpy.app.handlers.persistent
def _another_project(*_args) -> None:
    clouds.looked_at = 0
    clouds.forget()


def register():
    bpy.types.Scene.BIMRevisionProperties = bpy.props.PointerProperty(type=prop.BIMRevisionProperties)
    bpy.app.handlers.load_post.append(_another_project)


def unregister():
    bpy.app.handlers.load_post.remove(_another_project)
    del bpy.types.Scene.BIMRevisionProperties
