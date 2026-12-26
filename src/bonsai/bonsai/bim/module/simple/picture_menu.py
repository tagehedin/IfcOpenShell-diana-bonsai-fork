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
"""Pictures for sheets: the line above the bar in Drawings while a picture is framed, and what can be done with a
picture on a sheet that was taken here (fork, 2026-12-26)."""

import os

import bpy

import bonsai.tool as tool
from bonsai.bim.module.painted_view import frame, shot

from . import menus, new_view
from .menus import Tile

LOOKS = {"PAINTED": "Painted", "COMPETITION": "Competition", "ENGRAVED": "Engraved", "WHITE_MODEL": "White Model"}
SIZES = ((1200, "Quick, to try"), (2400, "Half a sheet"), (4096, "A whole sheet"))
_instead = ""  # the file of the picture on a sheet whose view is being changed


def _props():
    return bpy.context.window_manager.fork_painted_view


def start(context, operator) -> None:
    """Picture from Here."""
    from . import modes

    menus.show("DRAWINGS", "")
    modes.look_freely(context)
    if not frame.is_open(context):
        frame.open_in(context)
    context.area.tag_redraw()


def stop() -> None:
    global _instead
    _instead = ""
    frame.fixed = 0.0
    frame.close()


def explode(context, operator) -> None:
    from . import modes

    menus.show("DRAWINGS", "")
    modes.look_freely(context)
    bpy.ops.bim.fork_paint_exploded("INVOKE_DEFAULT")


def _run(name: str):
    return lambda context, operator: getattr(bpy.ops.bim, name)("INVOKE_DEFAULT")


def _menu(name: str):
    return lambda context, operator: bpy.ops.wm.call_menu(name=name)


def _lens(context) -> str:
    now = context.space_data.lens if context.space_data and context.space_data.type == "VIEW_3D" else 50
    return min(frame.LENSES, key=lambda lens: abs(lens[0] - now))[1]


def tiles(context) -> list[Tile]:
    if _instead:
        name = os.path.splitext(os.path.basename(_instead))[0]
        out = [Tile(f"Replace {name}", _replace, "The picture on the sheet is taken again from here", True)]
    else:
        out = [Tile("Take the Picture", _take, "What is in the frame, for a sheet. It is put in Views", True)]
        out.append(Tile("Step by Step", _run("fork_picture_steps"), "Several pictures, one building part more in each"))
        now = frame.SHAPES[_props().shape][0]
        out.append(Tile(f"Shape: {now}", _menu(ShapeMenu.bl_idname), "The proportions of the picture"))
    parallel = context.region_data is not None and context.region_data.view_perspective == "ORTHO"
    out.append(Tile("Stand Here", _run("fork_picture_stand"), "Click where you want to stand, at eye level"))
    if not parallel:
        out.append(Tile("Upright", _run("fork_picture_upright"), "Look straight ahead, so that walls are upright"))
        out.append(Tile(f"Lens: {_lens(context)}", _menu(LensMenu.bl_idname), "How much one sees from here"))
    out.append(Tile(LOOKS[_props().look], _menu(PictureLookMenu.bl_idname), "How it is painted, the sun and the size"))
    out.append(Tile("Close", lambda c, o: stop(), "Take the frame away"))
    return out


def _take(context, operator) -> None:
    if bpy.ops.bim.fork_paint_view("EXEC_DEFAULT") == {"FINISHED"}:
        operator.report({"INFO"}, "The picture is in Views. Add Picture in Sheets finds it there")


def _replace(context, operator) -> None:
    path, name = _instead, os.path.basename(_instead)
    if bpy.ops.bim.fork_paint_view("EXEC_DEFAULT", filepath=path) == {"FINISHED"}:
        stop()
        bpy.ops.bim.fork_simple_mode("EXEC_DEFAULT", mode="SHEETS")
        operator.report({"INFO"}, f"{name} is changed")


class ShapeMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_picture_shape"
    bl_label = "Proportions"

    def draw(self, context):
        for key, (name, _shape) in frame.SHAPES.items():
            self.layout.prop_enum(_props(), "shape", key, text=name)


class LensMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_picture_lens"
    bl_label = "Lens"

    def draw(self, context):
        now = _lens(context)
        for lens, name in frame.LENSES:
            icon = "CHECKMARK" if name == now else "BLANK1"
            self.layout.operator("bim.fork_picture_lens", text=f"{name}  ({lens} mm)", icon=icon).lens = lens


class PictureLookMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_picture_look"
    bl_label = "Look"

    def draw(self, context):
        layout, props = self.layout, _props()
        for key, name in LOOKS.items():
            layout.prop_enum(props, "look", key, text=name)
        layout.separator()
        for item in type(props).bl_rna.properties["sun"].enum_items:
            layout.prop_enum(props, "sun", item.identifier, text=f"Sun from {item.name.replace('The', 'the')}")
        layout.separator()
        for item in type(props).bl_rna.properties["light"].enum_items:
            layout.prop_enum(props, "light", item.identifier)
        layout.separator()
        for size, about in SIZES:
            icon = "CHECKMARK" if props.size == size else "BLANK1"
            layout.operator("bim.fork_picture_size", text=f"{size} pixels: {about}", icon=icon).size = size
        layout.prop(props, "faded")


class PictureSize(bpy.types.Operator):
    bl_idname = "bim.fork_picture_size"
    bl_label = "Size"
    bl_description = "The longer side of the picture. A large one takes longer"
    bl_options = {"INTERNAL"}

    size: bpy.props.IntProperty(options={"HIDDEN"})

    def execute(self, context):
        _props().size = self.size
        return {"FINISHED"}


# --- a picture on a sheet -----------------------------------------------------------------------------------------


def _chosen(context) -> list[str]:
    """The files of the chosen pictures that were taken here."""
    from bonsai.bim.module.sheet_view import pictures

    files = {pictures.absolute(o[pictures.FILE]) for o in pictures.objects() if o.select_get()}
    return sorted(f for f in files if shot.read(f) is not None)


def can_be_taken_again(context) -> bool:
    return bool(_chosen(context))


class SheetPicturesAgain(bpy.types.Operator):
    bl_idname = "bim.fork_simple_pictures_again"
    bl_label = "Take Again"
    bl_description = "The same picture of the model as it is now. For all the chosen ones"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and can_be_taken_again(context)

    def execute(self, context):
        from bonsai.bim.module.sheet_view import display

        context.window.cursor_set("WAIT")
        try:
            files = _chosen(context)
            done = [bpy.ops.bim.fork_picture_again("EXEC_DEFAULT", path=f) == {"FINISHED"} for f in files]
        except RuntimeError as error:
            self.report({"ERROR"}, str(error).strip().removeprefix("Error: "))
            return {"CANCELLED"}
        finally:
            context.window.cursor_set("DEFAULT")
            display.load()
            display.redraw()
        self.report({"INFO"}, f"{sum(done)} picture{'' if sum(done) == 1 else 's'} taken again")
        return {"FINISHED"}


class ChangePictureView(bpy.types.Operator):
    bl_idname = "bim.fork_simple_picture_view"
    bl_label = "Change the View"
    bl_description = "Go to where the picture was taken from, to take it from somewhere else or in another light"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return len(_chosen(context)) == 1 and new_view.is_saved(cls)

    def execute(self, context):
        from . import modes

        path = _chosen(context)[0]
        if "exploded" in shot.read(path):
            self.report({"INFO"}, "An exploded view is taken anew with Exploded View in Drawings")
            return {"CANCELLED"}
        window = context.window
        bpy.ops.bim.fork_simple_mode("EXEC_DEFAULT", mode="DRAWINGS")

        def arrived():
            if modes._making is not None:
                return 0.1
            _go(window, path)
            return None

        bpy.app.timers.register(arrived, first_interval=0.2)
        return {"FINISHED"}


def _go(window, path: str) -> None:
    global _instead
    taken = shot.read(path)
    area = max((a for a in window.screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width, default=None)
    if taken is None or area is None:
        return
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window, area=area, region=region):
        start(bpy.context, None)
        _instead = path
        props = _props()
        props.look, props.sun, props.faded = taken["look"], taken["sun"], taken["faded"]
        props.size = max(taken["width"], taken["height"])
        frame.fixed = taken["width"] / taken["height"]  # as it is on the sheet, or it would be squeezed there
        frame.go_to(area.spaces.active, region, taken, shot.to_eye_now(taken))
    area.tag_redraw()


CLASSES = (ShapeMenu, LensMenu, PictureLookMenu, PictureSize, SheetPicturesAgain, ChangePictureView)
