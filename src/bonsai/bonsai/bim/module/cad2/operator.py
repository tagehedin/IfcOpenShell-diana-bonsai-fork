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
from bonsai.bim.module.cad2 import drawing_trim, drawing_view, void_symbols


class RefreshCad2DrawingLines(bpy.types.Operator):
    bl_idname = "bim.cad2_refresh_drawing_lines"
    bl_label = "Refresh Drawing Lines"
    bl_description = "Recompute the drawing lines, e.g. after the model has changed"
    bl_options = {"REGISTER"}

    def execute(self, context):
        context.scene.BIMCad2Properties.refresh_count += 1
        drawing_view.request_refresh()
        for area in context.screen.areas if context.screen else ():
            if area.type == "VIEW_3D":
                area.tag_redraw()
        return {"FINISHED"}


class ToggleDrawingWindowTrim(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.cad2_toggle_window_trim"
    bl_label = "Window Trim in Plan"
    bl_description = (
        "Show or hide the window trim (reveal linings, window board, architraves, flashing) in the active plan "
        "drawing. "
        "Sections and elevations always show it, because it is part of the window type. "
        "Stored on the drawing (AS_Ritning VisaFönstertillbehör)"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Activate a drawing first")
            return False
        drawing = tool.Ifc.get_entity(context.scene.camera)
        if drawing is None or not drawing_trim.is_plan(drawing):
            cls.poll_message_set("Only plans can hide the window trim; sections and elevations always show it")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        drawing_trim.set_shown(drawing, not drawing_trim.is_shown(drawing))
        bpy.ops.bim.activate_drawing(drawing=drawing.id())  # apply the filter now
        drawing_view.request_refresh()


class ToggleDrawingVoidCrosses(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.cad2_toggle_void_crosses"
    bl_label = "Voids and Lines Above Cut"
    bl_description = (
        "Draw a cross where the floor of this plan is open to the storey below. What lies above the cut is "
        "dash-dotted: the edges of the floor above, a cross in its openings and the rest of a cut stair. Found from the walls and slabs each time the drawing is created. "
        "Stored on the drawing (AS_Ritning VisaTomrum)"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        drawing = tool.Ifc.get_entity(context.scene.camera) if tool.Drawing.is_drawing_active() else None
        if drawing is None or not drawing_trim.is_plan(drawing):
            cls.poll_message_set("Activate a plan drawing first")
            return False
        return True

    def _execute(self, context):
        drawing = tool.Ifc.get_entity(context.scene.camera)
        shown = not void_symbols.is_shown(drawing)
        void_symbols.set_shown(drawing, shown)
        self.report({"INFO"}, f"Voids and lines above the cut {'on' if shown else 'off'}: create the drawing to see it")


class TogglePresentation(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.cad2_toggle_presentation"
    bl_label = "Presentation"
    bl_options = {"REGISTER", "UNDO"}

    style: bpy.props.EnumProperty(
        items=[
            ("PAINTED", "Painted", ""),
            ("COMPETITION", "Competition", ""),
            ("ENGRAVED", "Engraved", ""),
            ("WHITE_MODEL", "White Model", ""),
        ],
        options={"SKIP_SAVE"},
    )

    @classmethod
    def description(cls, context, properties):
        if properties.style == "COMPETITION":
            what = (
                "a pale model with black cuts. Only strong colours are kept, and the building shows through the trees"
            )
        elif properties.style == "ENGRAVED":
            what = "an engraved map of the 19th century: hatching, water lines and thin washes on old paper"
        elif properties.style == "WHITE_MODEL":
            what = "a model in white card that was cut open, under a soft sky. Only strong colours are kept"
        else:
            what = "sky, soft corners, paler with distance, trees with their leaves, light lines"
        return (
            f"Paint the drawing when it is created: {what}. Press again to leave it out. A view template can control it"
        )

    @classmethod
    def poll(cls, context):
        return ToggleSurfaceColours.poll.__func__(cls, context)

    def _execute(self, context):
        from bonsai.bim.module.cad2 import presentation

        drawing = tool.Ifc.get_entity(context.scene.camera)
        shown = presentation.look_of(drawing) != presentation.LOOKS[self.style]
        presentation.set_shown(tool.Ifc.get(), drawing, shown, self.style)
        self.report(
            {"INFO"},
            f"{self.style.replace('_', ' ').title()} {'on' if shown else 'off'}: create the drawing again to see it",
        )


class ToggleSurfaceColours(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.cad2_toggle_surface_colours"
    bl_label = "Coloured Surfaces"
    bl_description = (
        "Show the surfaces in their materials' colours under the drawing's lines when the drawing is created "
        "(Linework Mode CAD2). A view template can control it"
    )
    bl_options = {"REGISTER", "UNDO"}

    shadows: bpy.props.BoolProperty(name="Shadows", description="Switch the shadows instead", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Activate a drawing first")
            return False
        return True

    def _execute(self, context):
        from bonsai.bim.module.cad2 import surface_colours

        drawing = tool.Ifc.get_entity(context.scene.camera)
        shown, shadows = surface_colours.is_shown(drawing), surface_colours.has_shadows(drawing)
        if self.shadows:
            shadows = not shadows
        else:
            shown = not shown
        surface_colours.set_shown(tool.Ifc.get(), drawing, shown, shadows)
        if shown and tool.Drawing.get_camera_props(context.scene.camera).linework_mode != "CAD2":
            self.report({"WARNING"}, "Only Linework Mode CAD2 draws coloured surfaces (Active Drawing panel)")
        else:
            self.report({"INFO"}, "Create the drawing again to see the change")
        return {"FINISHED"}
