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
from bonsai.bim.module.painted_view import exploded, frame, painter, parts, shot


def _window_region(context):
    region = context.region
    if region is None or region.type != "WINDOW":
        region = next(r for r in context.area.regions if r.type == "WINDOW")
    return region


def _is_saved(cls, context) -> bool:
    if not (tool.Ifc.get_path() or bpy.data.filepath):
        cls.poll_message_set("Save the project first")
        return False
    return context.space_data is not None and context.space_data.type == "VIEW_3D"


def _camera(context, chosen: str = "") -> tuple:
    """(world to eye, projection, width, height, name) of the picture as it would be taken now."""
    props = context.window_manager.fork_painted_view
    region, view = _window_region(context), context.space_data.region_3d
    camera = bpy.data.objects.get(chosen) if chosen else None
    if camera is None and view.view_perspective == "CAMERA":
        camera = context.scene.camera
    if camera is not None:
        render = context.scene.render
        width, height = shot.fitted(props.size, render.resolution_x / render.resolution_y)
        projection = camera.calc_matrix_camera(context.evaluated_depsgraph_get(), x=width, y=height)
        return np.array(camera.matrix_world.normalized().inverted()), np.array(projection), width, height, camera.name
    if frame.is_open(context):
        width, height = shot.fitted(props.size, frame.shape(region))
        return np.array(view.view_matrix), frame.projection(region, view), width, height, "View"
    width, height = shot.fitted(props.size, region.width / region.height)
    return np.array(view.view_matrix), np.array(view.window_matrix), width, height, "View"


def _indoors(context, to_eye) -> bool:
    light = context.window_manager.fork_painted_view.light
    return light == "IN" or (light == "AUTO" and painter.is_indoors(context, np.linalg.inv(to_eye)[:3, 3]))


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
        return _is_saved(cls, context)

    def execute(self, context):
        started = time.perf_counter()
        props = context.window_manager.fork_painted_view
        to_eye, projection, width, height, name = _camera(context, self.camera)
        indoors = _indoors(context, to_eye)
        look = presentation.LOOKS[props.look]
        image = painter.paint(context, to_eye, projection, width, height, indoors, props.faded, props.sun, look)
        if image is None:
            self.report({"ERROR"}, "Nothing with faces is visible")
            return {"CANCELLED"}
        path = self.filepath or shot.new_path(name)
        hidden = shot.left_out(context)
        taken = shot.new(context, to_eye, projection, width, height, indoors, hidden, shape=props.shape)
        shot.save(image, path, taken)
        self.report({"INFO"}, f"Saved {path} ({time.perf_counter() - started:.0f} s)")
        return {"FINISHED"}


class PaintExploded(bpy.types.Operator):
    bl_idname = "bim.fork_paint_exploded"
    bl_label = "Paint Exploded View"
    bl_description = (
        "Save a picture of the building taken apart, seen from above at the corner you look from now. "
        "Trees and people are left out, and what you have hidden. It is put in the folder Views beside the project"
    )
    bl_options = {"REGISTER"}
    filepath: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return _is_saved(cls, context)

    def invoke(self, context, event):
        props = context.window_manager.fork_painted_view
        if props.apart_by == "PARTS" and not props.part_gap:
            props.part_gap = _usual_gap(context)
        return context.window_manager.invoke_props_dialog(self, width=380, confirm_text="Take the Picture")

    def draw(self, context):
        props, layout = context.window_manager.fork_painted_view, self.layout
        layout.use_property_split, layout.use_property_decorate = True, False
        draw_exploded(props, layout)
        layout.prop(props, "look")
        layout.prop(props, "sun")
        layout.prop(props, "size")

    def execute(self, context):
        props = context.window_manager.fork_painted_view
        by = props.apart_by
        gap = (props.gap if by == "STOREYS" else props.part_gap or _usual_gap(context)) / 1000
        view = np.array(context.space_data.region_3d.view_matrix)
        apart = {
            "by": by,
            "gap": gap,
            "around": props.around / 1000,
            "ahead": (-np.linalg.inv(view)[:3, 2]).round(6).tolist(),
        }
        found = exploded.gather(context, gap, apart["around"], by)
        if found is None:
            nothing = "No storeys with visible elements were found" if by == "STOREYS" else "Nothing visible to lift"
            self.report({"ERROR"}, nothing)
            return {"CANCELLED"}
        seen, corners = found
        to_eye, projection, shape = exploded.camera(corners, np.array(apart["ahead"]))
        width, height = shot.fitted(props.size, shape)
        look = presentation.LOOKS[props.look]
        image = painter.paint(context, to_eye, projection, width, height, False, False, props.sun, look, seen)
        path = self.filepath or shot.new_path("Exploded")
        hidden = shot.left_out(context)
        shot.save(
            image, path, shot.new(context, to_eye, projection, width, height, False, hidden, exploded=apart)
        )  # fmt: skip
        self.report({"INFO"}, f"Saved {path}")
        return {"FINISHED"}


def _usual_gap(context) -> float:
    return round(exploded.usual_gap(context.visible_objects) * 2) * 500.0  # mm, to the nearest half metre


def draw_exploded(props, layout) -> None:
    layout.row().prop(props, "apart_by", expand=True)
    layout.prop(props, "gap" if props.apart_by == "STOREYS" else "part_gap")
    layout.prop(props, "around")


class PictureFrame(bpy.types.Operator):
    bl_idname = "bim.fork_picture_frame"
    bl_label = "Frame a Picture"
    bl_description = "Show the frame of the picture in the view, or take the frame away"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return _is_saved(cls, context)

    def execute(self, context):
        frame.close() if frame.is_open(context) else frame.open_in(context)
        context.area.tag_redraw()
        return {"FINISHED"}


class StandHere(bpy.types.Operator):
    bl_idname = "bim.fork_picture_stand"
    bl_label = "Stand Here"
    bl_description = "Click where you want to stand. The view goes there, at eye level and with upright walls"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def invoke(self, context, event):
        self.area, self.region, self.view = context.area, _window_region(context), context.space_data.region_3d
        context.window.cursor_modal_set("CROSSHAIR")
        context.workspace.status_text_set("Click on a floor or on the ground where you want to stand    Esc: cancel")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)

    def modal(self, context, event):
        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        inside = 0 <= x < self.region.width and 0 <= y < self.region.height
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self.cancel(context)
            return {"CANCELLED"}
        if event.type != "LEFTMOUSE" or event.value != "PRESS" or not inside:
            return {"PASS_THROUGH"} if event.type != "LEFTMOUSE" or not inside else {"RUNNING_MODAL"}
        at = frame.ground_under(context, self.region, self.view, (x, y))
        if at is None:
            context.workspace.status_text_set("There is nothing to stand on. Click on a floor or on the ground")
            return {"RUNNING_MODAL"}
        frame.stand(self.view, at)
        self.area.tag_redraw()
        self.cancel(context)
        return {"FINISHED"}


class Upright(bpy.types.Operator):
    bl_idname = "bim.fork_picture_upright"
    bl_label = "Look Straight Ahead"
    bl_description = "Level the view, so that upright walls are upright in the picture"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def execute(self, context):
        frame.upright(context.space_data.region_3d)
        return {"FINISHED"}


class SetLens(bpy.types.Operator):
    bl_idname = "bim.fork_picture_lens"
    bl_label = "Lens"
    bl_description = "How much the picture takes in from the same place"
    bl_options = {"REGISTER", "INTERNAL"}

    lens: bpy.props.IntProperty(min=5, max=250, options={"HIDDEN"})

    def execute(self, context):
        context.space_data.lens = self.lens
        return {"FINISHED"}


class PictureSteps(bpy.types.Operator):
    bl_idname = "bim.fork_picture_steps"
    bl_label = "Step by Step"
    bl_description = (
        "Several pictures from the same place that show how the building is put together, one part more in each"
    )
    bl_options = {"REGISTER"}

    __annotations__ = {
        key: bpy.props.IntProperty(name=part[0], default=part[2], min=0, max=9, description="0: in none of them")
        for key, part in parts.PARTS.items()
    }

    @classmethod
    def poll(cls, context):
        return _is_saved(cls, context)

    def invoke(self, context, event):
        PictureSteps.there = parts.present(context.visible_objects)
        if not self.there:
            self.report({"ERROR"}, "Nothing of the model is visible")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=360, confirm_text="Take the Pictures")

    def _steps(self, there) -> list[list[str]]:
        """What is seen in each picture."""
        comes = {key: getattr(self, key) for key in there if getattr(self, key) > 0}
        return [[k for k, n in comes.items() if n <= step] for step in sorted(set(comes.values()))]

    def draw(self, context):
        layout = self.layout
        layout.label(text="In which picture each part comes. 0: in none of them")
        col = layout.column(align=True)
        for key in self.there:
            col.prop(self, key)
        count = len(self._steps(self.there))
        layout.label(text="One picture" if count == 1 else f"{count} pictures", icon="IMAGE_DATA")

    def execute(self, context):
        props = context.window_manager.fork_painted_view
        there = parts.present(context.visible_objects)
        steps = self._steps(there)
        if not steps:
            self.report({"ERROR"}, "No part is in any of the pictures")
            return {"CANCELLED"}
        to_eye, projection, width, height, _name = _camera(context)
        indoors, hidden = _indoors(context, to_eye), shot.left_out(context)
        look, made = presentation.LOOKS[props.look], []
        context.window.cursor_set("WAIT")
        try:
            for shown in steps:
                objects = [obj for key in shown for obj in there[key]]
                image = painter.paint(
                    context, to_eye, projection, width, height, indoors, props.faded, props.sun, look, objects=objects
                )
                if image is None:
                    continue
                path = shot.new_path("Step")
                more = {"parts": shown, "shape": props.shape}
                shot.save(image, path, shot.new(context, to_eye, projection, width, height, indoors, hidden, **more))
                made.append(path)
        finally:
            context.window.cursor_set("DEFAULT")
        if not made:
            self.report({"ERROR"}, "Nothing with faces is visible")
            return {"CANCELLED"}
        names = os.path.basename(made[0]), os.path.basename(made[-1])
        self.report({"INFO"}, f"Saved {len(made)} pictures in Views: {names[0]} to {names[1]}")
        return {"FINISHED"}


class PictureAgain(bpy.types.Operator):
    bl_idname = "bim.fork_picture_again"
    bl_label = "Take Again"
    bl_description = "Take the same picture of the model as it is now, from the same place and in the same light"
    bl_options = {"REGISTER"}

    path: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        taken = shot.read(self.path)
        if taken is None:
            self.report({"ERROR"}, "This picture was not taken here, so it can't be taken again")
            return {"CANCELLED"}
        image = shot.paint(context, taken)
        if image is None:
            self.report({"ERROR"}, "Nothing of what was in the picture is left in the model")
            return {"CANCELLED"}
        try:
            shot.save(image, self.path, taken)
        except OSError as e:
            self.report({"ERROR"}, f"{os.path.basename(self.path)}: {e.strerror or e}. The old picture is still there")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{os.path.basename(self.path)} is taken again")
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
    apart_by: bpy.props.EnumProperty(
        name="Taken Apart",
        items=[
            ("STOREYS", "Storeys", "One storey above the other"),
            ("PARTS", "Building Parts", "Floors, walls, columns and beams, roofs"),
        ],
    )
    part_gap: bpy.props.FloatProperty(
        name="Between Parts (mm)", default=0, min=0, max=200000, precision=0, description="0: what suits the building"
    )
    shape: bpy.props.EnumProperty(name="Proportions", items=[(k, v[0], "") for k, v in frame.SHAPES.items()])
    light: bpy.props.EnumProperty(
        name="Light",
        items=[
            ("AUTO", "Outdoors or Indoors by Itself", "Indoors when there is a roof over you"),
            ("OUT", "Outdoors", "Sky and sun"),
            ("IN", "Indoors", "Brighter, and a white background"),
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
