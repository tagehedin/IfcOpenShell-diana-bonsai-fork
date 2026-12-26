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

"""Pictures as underlays: a scanned map or plan, scaled by two points whose distance is known (fork, 2026-12-26).

A picture is an image Empty in the collection of the underlays. Like them it lives in the .blend and never in the IFC,
and it cannot be selected by mistake while one draws on it."""

import math
import os

import bpy
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.pool.operator import DrawOutline
from bonsai.bim.module.town import reach
from bonsai.bim.module.underlag import operator

PROP = "fork_underlay_picture"
KINDS = "*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.webp"
BELOW = 2.0  # metres under the zero level, so that what is drawn on it is not in it


def pictures() -> list:
    """In this scene, the last one first."""
    return sorted((o for o in bpy.context.scene.objects if o.get(PROP)), key=lambda o: -o[PROP])


def _show(self, context) -> None:
    for obj in pictures()[:1]:
        obj.empty_image_depth, obj.color[3] = self.depth, self.strength / 100


class ForkPictureProperties(bpy.types.PropertyGroup):
    length: bpy.props.FloatProperty(
        name="Real Length (mm)",
        default=100000,
        min=1,
        precision=0,
        step=100000,
        description="Between the two points that are clicked for the scale",
    )
    level: bpy.props.EnumProperty(
        name="Turn",
        items=[
            ("KEEP", "Do Not Turn", "Only the scale changes"),
            ("LEVEL", "Make It Level", "The line between the two points becomes horizontal, or upright"),
        ],
    )
    depth: bpy.props.EnumProperty(
        name="Show",
        items=[("BACK", "Behind", "Behind the model"), ("FRONT", "On Top", "In front of the model, to draw after")],
        update=_show,
    )
    strength: bpy.props.FloatProperty(name="Strength (%)", default=60, min=5, max=100, precision=0, update=_show)


class AddPicture(bpy.types.Operator):
    bl_idname = "bim.fork_underlay_picture"
    bl_label = "Add Picture"
    bl_description = "Lay a picture, such as a scanned map, under the model. Then set its scale with two points"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default=KINDS, options={"HIDDEN"})
    width: bpy.props.FloatProperty(
        name="Width (mm)",
        default=0,
        min=0,
        precision=0,
        description="Of the whole picture in reality. 0: fill the view, and set the scale afterwards",
    )

    def invoke(self, context, event):
        self.filepath = bpy.path.abspath("//")  # not the name of the .blend
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        path = bpy.path.abspath(self.filepath)
        if not os.path.isfile(path) or "*" + os.path.splitext(path)[1].lower() not in KINDS.split(";"):
            self.report({"ERROR"}, "Choose a picture (png, jpg, tif, bmp or webp)")
            return {"CANCELLED"}
        try:
            image = bpy.data.images.load(path, check_existing=True)
        except RuntimeError as error:
            self.report({"ERROR"}, f"The picture could not be read: {error}")
            return {"CANCELLED"}
        if not min(image.size):
            self.report({"ERROR"}, "The picture could not be read")
            return {"CANCELLED"}
        region = context.region_data
        width = self.width / 1000 or (region.view_distance if region else 50.0)
        obj = bpy.data.objects.new("Underlay: " + os.path.basename(path), None)
        obj.empty_display_type, obj.data = "IMAGE", image
        obj.empty_display_size = 1.0  # Blender allows 1000 m at most, so the size is in the scale
        size = width * max(1.0, image.size[1] / image.size[0])  # its longer side
        middle = (
            region.view_location if region and not _is_empty() else Vector()
        )  # what is drawn first stands near zero
        obj.matrix_world = Matrix.Translation((middle.x, middle.y, -BELOW)) @ Matrix.Diagonal((size, size, 1.0, 1.0))
        obj[PROP] = max((o[PROP] for o in bpy.data.objects if o.get(PROP)), default=0) + 1
        obj.use_empty_image_alpha = True
        obj.hide_select = True
        operator._collection().objects.link(obj)
        _show(context.window_manager.fork_picture, context)
        self.report({"INFO"}, "Now set its scale: two points and the length between them")
        return {"FINISHED"}


class ScalePicture(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_underlay_scale"
    bl_label = "Scale Picture"
    rounds = False  # on a small picture that would be a large error
    bl_description = "Click two points on the picture. The length between them becomes the one that was typed"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not pictures():
            cls.poll_message_set("Add a picture first")
            return False
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def _modal(self, context, event):
        result = super()._modal(context, event)
        if result == {"RUNNING_MODAL"} and len(self._points()) >= 2:
            return self._finish(context)
        return result

    def _finish(self, context):
        points = self._points()
        if len(points) < 2:
            self.report({"INFO"}, "Click two points")
            return {"RUNNING_MODAL"}
        self.tool_state.plane_method = None
        self.cleanup(context)
        return self.build(context, points)

    def build(self, context, points):
        props = context.window_manager.fork_picture
        obj, region = pictures()[0], context.region_data
        before = obj.matrix_world.copy()
        fit(obj, *points[:2], props.length / 1000, props.level == "LEVEL", _is_empty())
        if region:  # what was seen of the picture is still seen
            change = obj.matrix_world @ before.inverted()
            region.view_location = change @ region.view_location
            region.view_distance *= change.to_scale().x
        reach.see(max(obj.matrix_world.to_scale()))
        return {"FINISHED"}


def _is_empty() -> bool:
    """Nothing has been drawn yet that the picture has to fit."""
    return tool.Ifc.get() is not None and not tool.Ifc.get().by_type("IfcElement")


def fit(obj, a, b, length: float, level: bool = False, in_place: bool = False) -> None:
    """Scale the picture about the first point, or its own middle, so that the points are this far (metres) apart."""
    along = Vector(b) - Vector(a)
    factor, turn = length / along.length, 0.0
    if level:
        angle = math.atan2(along.y, along.x)
        turn = round(angle / (math.pi / 2)) * math.pi / 2 - angle
    at = Vector((*(obj.matrix_world.translation.xy if in_place else a), 0.0))
    move = Matrix.Translation(at) @ Matrix.Rotation(turn, 4, "Z") @ Matrix.Diagonal((factor, factor, 1.0, 1.0))
    obj.matrix_world = move @ Matrix.Translation(-at) @ obj.matrix_world


class RemovePicture(bpy.types.Operator):
    bl_idname = "bim.fork_underlay_remove_picture"
    bl_label = "Remove Picture"
    bl_description = "Take away the picture that was added last. The file is not touched"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(pictures())

    def execute(self, context):
        bpy.data.objects.remove(pictures()[0])
        return {"FINISHED"}


class StartUnderlay(bpy.types.Operator):
    bl_idname = "bim.fork_underlay_start"
    bl_label = "Underlay"
    bl_description = "Something to draw after: a picture or a DXF"
    bl_options = {"INTERNAL"}

    what: bpy.props.EnumProperty(
        items=[
            ("PICTURE", "Picture", "bim.fork_underlay_picture"),
            ("SCALE", "Set Scale", "bim.fork_underlay_scale"),
            ("DXF", "DXF Drawing", "bim.fork_underlay_add"),
            ("REMOVE", "Remove Picture", "bim.fork_underlay_remove_picture"),
        ]
    )

    def invoke(self, context, event):
        run = {
            "PICTURE": bpy.ops.bim.fork_underlay_picture,
            "SCALE": bpy.ops.bim.fork_underlay_scale,
            "DXF": bpy.ops.bim.fork_underlay_add,
            "REMOVE": bpy.ops.bim.fork_underlay_remove_picture,
        }[self.what]
        if not run.poll():
            self.report({"INFO"}, "Add a picture first")
            return {"CANCELLED"}
        run("INVOKE_DEFAULT")
        return {"FINISHED"}


classes = (ForkPictureProperties, AddPicture, ScalePicture, RemovePicture, StartUnderlay)
