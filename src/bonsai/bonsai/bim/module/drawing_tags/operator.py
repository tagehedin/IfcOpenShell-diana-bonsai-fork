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

# This file was generated with the assistance of an AI coding tool.
import bpy

import bonsai.tool as tool
from bonsai.bim.module.drawing_tags import autotag


class TagDrawing(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.tag_drawing"
    bl_label = "Tag Drawing"
    bl_description = (
        "Tag the active drawing: door and window type marks, rooms, wall types and fire classes, as chosen "
        "below. Run it again after changing the model: new elements get tags, tags of deleted elements "
        "go, tags you moved by hand stay. The text always shows the element's current data"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or create an IFC project first.")
            return False
        if not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Activate a drawing first (Drawings list, camera icon).")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        if drawing is None:
            self.report({"ERROR"}, "The active camera is not a drawing. Activate a drawing and try again.")
            return {"CANCELLED"}
        props = context.scene.BIMDrawingTagsProperties
        options = autotag.Options(
            littera=props.littera,
            rooms=props.rooms,
            walls=props.walls,
            fire=props.fire,
            fill_type_marks=props.fill_type_marks,
            own_marks=props.own_marks,
            calculate_room_areas=props.calculate_room_areas,
            linked=props.linked,
        )
        if not (options.littera or options.rooms or options.walls or options.fire):
            self.report({"WARNING"}, "Nothing to tag: tick at least one kind of tag.")
            return {"CANCELLED"}
        report = autotag.tag_drawing(drawing, options)
        from bonsai.bim.module.readable import operator as readable

        self.report({"INFO"}, f"{report.message()} {readable.arrange(drawing)}".strip())
        return {"FINISHED"}
