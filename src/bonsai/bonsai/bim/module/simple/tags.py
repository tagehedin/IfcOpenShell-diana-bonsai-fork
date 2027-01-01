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
"""The window of the Tags button: what the open drawing has tags for.

The ticks say how the drawing is, so ticking one off takes those tags away. A permit drawing wants its rooms, a working
drawing its doors, windows and walls too.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.module.drawing_tags import autotag

KINDS = (  # property, what autotag calls it
    ("doors", autotag.LITTERA),
    ("rooms", autotag.ROOM),
    ("walls", autotag.WALL),
    ("fire", autotag.FIRE),
)


def now_in(drawing) -> tuple[set[str], bool]:
    """The kinds of tags the drawing has, and whether doors have their own marks."""
    kinds, own = set(), False
    group = tool.Drawing.get_drawing_group(drawing)
    for annotation in tool.Drawing.get_group_elements(group) if group else ():
        if not annotation.is_a("IfcAnnotation") or annotation.ObjectType not in ("TEXT", "TEXT_LEADER"):
            continue
        if kind := autotag.tag_category(annotation):
            kinds.add(kind)
            if kind == autotag.LITTERA and not own:
                own = "{{Tag}}" in autotag.current_literals(annotation)
    return kinds, own


class Tags(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_tags"
    bl_label = "Tags in This Drawing"
    bl_description = "Mark doors, windows, rooms and walls with what the model says"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    doors: bpy.props.BoolProperty(
        name="Doors and Windows", description="What is written at every door and window", options={"SKIP_SAVE"}
    )
    own: bpy.props.BoolProperty(
        name="Each One's Own Mark", description="D9-1-2 instead of the type's D9-1", options={"SKIP_SAVE"}
    )
    rooms: bpy.props.BoolProperty(name="Rooms", description="Name, number and floor area", options={"SKIP_SAVE"})
    walls: bpy.props.BoolProperty(name="Wall Types", description="Only in plans", options={"SKIP_SAVE"})
    fire: bpy.props.BoolProperty(
        name="Fire Class", description="At walls, doors and windows that have one, e.g. EI60", options={"SKIP_SAVE"}
    )

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Open a drawing first")
            return False
        return True

    def invoke(self, context, event):
        kinds, own = now_in(tool.Ifc.get_entity(context.scene.camera))
        usual = context.scene.BIMDrawingTagsProperties
        for name, kind in KINDS:
            setattr(self, name, kind in kinds if kinds else getattr(usual, "littera" if name == "doors" else name))
        self.own = own if kinds else usual.own_marks
        return context.window_manager.invoke_props_dialog(self, width=300, confirm_text="Tag")

    def draw(self, context):
        column = self.layout.column()
        column.prop(self, "doors")
        row = column.row()
        row.separator(factor=2)
        row.active = self.doors
        row.prop(self, "own")
        for name in ("rooms", "walls", "fire"):
            column.prop(self, name)
        self.layout.label(text="Tags of a kind that is not ticked are taken away", icon="INFO")

    def _execute(self, context):
        usual = context.scene.BIMDrawingTagsProperties
        options = autotag.Options(
            littera=self.doors,
            rooms=self.rooms,
            walls=self.walls,
            fire=self.fire,
            own_marks=self.own,
            fill_type_marks=usual.fill_type_marks,
            calculate_room_areas=usual.calculate_room_areas,
            take_away=True,
        )
        report = autotag.tag_drawing(tool.Ifc.get_entity(context.scene.camera), options)
        self.report({"INFO"}, report.message())
        return {"FINISHED"}
