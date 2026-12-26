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
import os
import time

import bpy
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import presentation
from bonsai.bim.module.painted_view import exploded, painter


class PaintView(bpy.types.Operator):
    bl_idname = "bim.fork_paint_view"
    bl_label = "Paint View"
    bl_description = (
        "Save what the view shows as a picture for presentation: sun and shadows, sky, stone and leaves. "
        "It is put in the folder Views beside the project. Look through a camera to use its frame"
    )
    bl_options = {"REGISTER"}
    filepath: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    camera: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if not (tool.Ifc.get_path() or bpy.data.filepath):
            cls.poll_message_set("Save the project first")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def execute(self, context):
        started = time.perf_counter()
        props = context.window_manager.fork_painted_view
        region, view = context.region, context.space_data.region_3d
        if region.type != "WINDOW":
            region = next(r for r in context.area.regions if r.type == "WINDOW")
        camera = bpy.data.objects.get(self.camera) if self.camera else None
        if camera is None and view.view_perspective == "CAMERA":
            camera = context.scene.camera
        if camera is not None:
            render = context.scene.render
            shape = render.resolution_x / render.resolution_y
            width, height = self._size(props.size, shape)
            to_eye = np.array(camera.matrix_world.normalized().inverted())
            projection = camera.calc_matrix_camera(context.evaluated_depsgraph_get(), x=width, y=height)
        else:
            width, height = self._size(props.size, region.width / region.height)
            to_eye, projection = np.array(view.view_matrix), view.window_matrix
        eye = np.linalg.inv(to_eye)[:3, 3]
        image = painter.paint(
            context,
            to_eye,
            np.array(projection),
            width,
            height,
            painter.is_indoors(context, eye),
            props.faded,
            props.sun,
            presentation.LOOKS[props.look],
        )
        if image is None:
            self.report({"ERROR"}, "Nothing with faces is visible")
            return {"CANCELLED"}
        path = self.filepath or self._new_path(camera.name if camera else "View")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        image.save(path, dpi=(300, 300))
        self.report({"INFO"}, f"Saved {path} ({time.perf_counter() - started:.0f} s)")
        return {"FINISHED"}

    @staticmethod
    def _size(longest: int, shape: float) -> tuple[int, int]:
        return (longest, max(2, round(longest / shape))) if shape >= 1 else (max(2, round(longest * shape)), longest)

    @staticmethod
    def _new_path(name: str) -> str:
        folder = os.path.join(os.path.dirname(tool.Ifc.get_path() or bpy.data.filepath), "Views")
        name = bpy.path.clean_name(name)
        number = 1
        while os.path.exists(path := os.path.join(folder, f"{name} {number:02d}.png")):
            number += 1
        return path


class PaintExploded(bpy.types.Operator):
    bl_idname = "bim.fork_paint_exploded"
    bl_label = "Paint Exploded View"
    bl_description = (
        "Save a picture of the storeys lifted apart, seen from above at the corner you look from now. "
        "Trees are left out. It is put in the folder Views beside the project"
    )
    bl_options = {"REGISTER"}
    filepath: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return PaintView.poll.__func__(cls, context)

    def execute(self, context):
        props = context.window_manager.fork_painted_view
        found = exploded.gather(context, props.gap / 1000, props.around / 1000)
        if found is None:
            self.report({"ERROR"}, "No storeys with visible elements were found")
            return {"CANCELLED"}
        seen, frame = found
        view = np.array(context.space_data.region_3d.view_matrix)
        to_eye, projection, shape = exploded.camera(frame, -np.linalg.inv(view)[:3, 2])
        width, height = PaintView._size(props.size, shape)
        look = presentation.LOOKS[props.look]
        image = painter.paint(context, to_eye, projection, width, height, False, False, props.sun, look, seen)
        path = self.filepath or PaintView._new_path("Exploded")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        image.save(path, dpi=(300, 300))
        self.report({"INFO"}, f"Saved {path}")
        return {"FINISHED"}


class ForkPaintedViewProperties(bpy.types.PropertyGroup):
    look: bpy.props.EnumProperty(
        name="Look",
        items=[
            ("PAINTED", "Painted", "Sky, stone, leaves and water in their colours"),
            (
                "COMPETITION",
                "Competition",
                "A pale model: only strong colours are kept, and the building shows through the trees",
            ),
            ("ENGRAVED", "Engraved", "Hatching, water lines and thin washes on old paper"),
            ("WHITE_MODEL", "White Model", "A model in white card under a soft sky: only strong colours are kept"),
        ],
    )
    gap: bpy.props.FloatProperty(
        name="Between Storeys (mm)", default=4000, min=0, max=50000, precision=0, description="How far they are lifted"
    )
    around: bpy.props.FloatProperty(
        name="Ground Around (mm)", default=5000, min=0, max=100000, precision=0, description="Outside the building"
    )
    size: bpy.props.IntProperty(
        name="Longest Side (px)", default=2400, min=400, max=4096, description="The longer side of the picture"
    )
    sun: bpy.props.EnumProperty(
        name="Sun From",
        items=[
            ("LEFT", "The Left", "Over your left shoulder"),
            ("RIGHT", "The Right", "Over your right shoulder"),
            ("BEHIND", "Behind", "From behind you: few shadows"),
            ("AHEAD", "Ahead", "Against the light"),
        ],
    )
    faded: bpy.props.BoolProperty(
        name="Fade the Edges", default=False, description="Let the picture melt into the paper"
    )
