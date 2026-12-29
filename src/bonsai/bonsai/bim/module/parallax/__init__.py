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

"""Parallax: the web camera sees where your head is, and the view turns with it, so that the model stands behind the
screen as behind a window (fork, 2026-12-29; an experiment)."""

import time

import bpy

from . import follow, parts, settings, window


class ForkParallaxProperties(bpy.types.PropertyGroup):
    mode: bpy.props.EnumProperty(
        name="Mode",
        items=(
            ("CAMERA", "Camera", "The view moves around the focus as your head moves"),
            (
                "PARALLAX",
                "Parallax",
                "The screen is a window: the view does not turn, and what is behind and in front of the focus slides "
                "apart. When you press something it is an ordinary view for a moment",
            ),
        ),
        update=settings.keep,
        default="PARALLAX",
    )
    points: bpy.props.EnumProperty(
        name="Perspective",
        items=(
            ("THREE", "3-Point", "As Blender's ordinary view. Looking down, verticals lean when your head moves"),
            ("TWO", "2-Point", "Verticals stay vertical, as with a shift lens. Steep views turn instead"),
        ),
        update=settings.keep,
        default="THREE",
    )
    strength: bpy.props.FloatProperty(
        name="Sensitivity",
        update=settings.keep,
        description="1 turns the view as much as you really move around the point. More gives more depth for less movement",
        default=1.5,
        min=0.1,
        soft_max=4.0,
        max=8.0,
    )
    zoom: bpy.props.FloatProperty(
        name="Zoom",
        update=settings.keep,
        description="1 zooms as much as you really move towards the screen. 0 does not zoom",
        default=1.0,
        min=0.0,
        max=4.0,
    )
    smoothness: bpy.props.FloatProperty(
        name="Smoothness",
        update=settings.keep,
        description="Seconds the view takes to come after your head. More is calmer, less is quicker",
        default=0.3,
        min=0.05,
        max=1.5,
    )
    threshold: bpy.props.FloatProperty(
        name="Still Threshold (mm)",
        update=settings.keep,
        description="When your head is nearly still the view stops, until you have moved farther than this. "
        "Towards the screen it is twice as much. 0 never stops",
        default=20.0,
        min=0.0,
        max=100.0,
        precision=0,
        step=100,
    )
    rate: bpy.props.IntProperty(
        name="Max Frame Rate",
        description="Pictures per second when your head moves. Each one draws the whole model: lower it if the computer "
        "works too hard",
        update=settings.keep,
        default=30,
        min=5,
        max=60,
    )
    camera: bpy.props.StringProperty(
        name="Web Camera",
        update=settings.keep,
        description="A part of its name, when there are several. Empty: the first real one, not one that a program like "
        "OBS pretends to be. Used the next time Parallax starts",
    )


class Parallax(bpy.types.Operator):
    bl_idname = "bim.fork_parallax"
    bl_label = "Parallax"
    bl_description = (
        "The view follows your head, seen by the web camera, and turns around the point Blender orbits around. "
        "No pictures are stored or sent. Press again to turn it off"
    )

    def invoke(self, context, event):
        if follow.running or parts.there() or parts.wheel() is None:
            return self.execute(context)
        if why := follow.missing(context.window_manager.fork_parallax.camera.strip()):
            follow.stop(why)
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Fetch and Start")

    def draw(self, context):
        self.layout.label(text="Parallax uses the web camera to see where your head is.")
        self.layout.label(text="The pictures stay in the memory of this computer. None is stored or sent.")
        self.layout.label(text=f"The first time, OpenCV is fetched from pypi.org ({parts.wheel()[2]} MB)")
        self.layout.label(text="and a face finder from github.com (0.2 MB).")

    def execute(self, context):
        if follow.running:
            follow.stop()
            return {"FINISHED"}
        if not parts.there():
            if parts.wheel() is None:
                self.report({"ERROR"}, "There is no camera library for this kind of computer")
                return {"CANCELLED"}
            if not bpy.app.online_access:
                self.report({"ERROR"}, "Allow Online Access in Preferences > System first: a library has to be fetched")
                return {"CANCELLED"}
        follow.start(context.window_manager.fork_parallax.camera.strip())
        return {"FINISHED"}


class ParallaxCentre(bpy.types.Operator):
    bl_idname = "bim.fork_parallax_centre"
    bl_label = "This Is Straight Ahead"
    bl_description = "Sit as you usually do and press: here the view is as you set it"

    @classmethod
    def poll(cls, context):
        return follow.running

    def execute(self, context):
        follow.centre()
        return {"FINISHED"}


def draw_button(layout) -> None:
    """In the header of the 3D view, beside Simple. What went wrong stands there for a while."""
    text = follow.state if follow.running and parts.busy() else "Parallax"
    row = layout.row(align=True)
    row.operator("bim.fork_parallax", text=text, icon="CAMERA_DATA", depress=follow.running)
    row.popover(panel="BIM_PT_fork_parallax", text="")
    when, why = follow.trouble
    if why and time.time() - when < 30:
        red = layout.row()
        red.alert = True
        red.label(text=why.split(". ")[0], icon="ERROR")


def draw_settings(layout, context) -> None:
    props = context.window_manager.fork_parallax
    layout.operator(
        "bim.fork_parallax",
        text="Stop Parallax" if follow.running else "Start Parallax",
        icon="CAMERA_DATA",
        depress=follow.running,
    )
    why = "" if follow.running else follow.trouble[1]
    if why:
        first, *rest = why.split(". ")
        red = layout.row()
        red.alert = True
        red.label(text=first, icon="ERROR")
        for text in rest:
            layout.label(text=text)
    elif follow.state:
        layout.label(text=follow.state)
    layout.row(align=True).prop(props, "mode", expand=True)
    if props.mode == "PARALLAX":
        layout.row(align=True).prop(props, "points", expand=True)
    column = layout.column(align=True)
    for name in ("strength", "zoom", "smoothness", "threshold", "rate"):
        column.prop(props, name)
    layout.operator("bim.fork_parallax_centre")
    layout.prop(props, "camera", icon="CAMERA_DATA", placeholder=follow.camera or "The first real one")
    layout.operator("bim.fork_parallax_defaults")


class ParallaxDefaults(bpy.types.Operator):
    bl_idname = "bim.fork_parallax_defaults"
    bl_label = "Default Settings"
    bl_description = "Sensitivity, zoom, smoothness and threshold as they were from the beginning"

    def execute(self, context):
        for name in ("mode", "points", "strength", "zoom", "smoothness", "threshold", "rate"):
            context.window_manager.fork_parallax.property_unset(name)
        settings.keep()
        return {"FINISHED"}


class ParallaxSettings(bpy.types.Operator):
    bl_idname = "bim.fork_parallax_settings"
    bl_label = "Parallax Settings"
    bl_description = "How much the view turns, and where straight ahead is"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=300)

    def draw(self, context):
        draw_settings(self.layout, context)

    def execute(self, context):
        return {"FINISHED"}


class BIM_PT_fork_parallax(bpy.types.Panel):
    bl_label = "Parallax"
    bl_idname = "BIM_PT_fork_parallax"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        draw_settings(self.layout, context)


classes = (
    ForkParallaxProperties,
    Parallax,
    ParallaxCentre,
    ParallaxDefaults,
    ParallaxSettings,
    window.Listener,
    BIM_PT_fork_parallax,
)


def register():
    bpy.types.WindowManager.fork_parallax = bpy.props.PointerProperty(type=ForkParallaxProperties)
    settings.register()
    follow.register()


def unregister():
    follow.unregister()
    settings.unregister()
    del bpy.types.WindowManager.fork_parallax
