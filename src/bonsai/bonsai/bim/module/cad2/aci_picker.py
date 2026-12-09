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
"""AutoCAD-style colour selector for DXF colours (ACI 1-255), Martin 2026-12-09: "instead of ACI
colours as numbers, can we get a swatch selector?". A button showing the current colour opens the
palette laid out like AutoCAD's Select Color > Index Color: the 24 hues in two blocks (full colours
and dark shades on top, pastels below), then the 9 standard colours and the 6 greys.

Used for a layer's DXF colour and for a link's print colour. Swatches are small generated preview
icons (bpy.utils.previews), made once at register.
"""

from __future__ import annotations

import bpy
import bpy.utils.previews

import bonsai.tool as tool

_icons = None
STANDARD_NAMES = {1: "red", 2: "yellow", 3: "green", 4: "cyan", 5: "blue", 6: "magenta", 7: "white"}


def _rgb(aci: int) -> tuple[float, float, float]:
    from ezdxf.colors import aci2rgb

    return tuple(c / 255 for c in aci2rgb(aci))


def register_icons() -> None:
    global _icons
    if _icons is not None:
        return
    _icons = bpy.utils.previews.new()
    size = 16
    for aci in range(1, 256):
        r, g, b = _rgb(aci)
        preview = _icons.new(f"aci{aci}")
        preview.icon_size = (size, size)
        preview.icon_pixels_float = [r, g, b, 1.0] * (size * size)


def unregister_icons() -> None:
    global _icons
    if _icons is not None:
        bpy.utils.previews.remove(_icons)
        _icons = None


def icon(aci: int) -> int:
    if _icons is None or not 1 <= aci <= 255:
        return 0
    return _icons[f"aci{aci}"].icon_id


def label(aci: int) -> str:
    if aci == 0:
        return "ByLayer"
    if aci == 256:
        return "ByLayer"
    return f"{aci} {STANDARD_NAMES[aci]}" if aci in STANDARD_NAMES else str(aci)


def _target(context, target: str, index: int):
    """(owner, property name) of the colour being picked."""
    if target == "LAYER":
        styles = tool.Drawing.get_document_props().layer_styles
        return (styles[index], "dxf_color") if 0 <= index < len(styles) else (None, "")
    if target == "LINK":
        links = tool.Project.get_project_props().links
        return (links[index], "drawing_color") if 0 <= index < len(links) else (None, "")
    return None, ""


def draw_button(layout, target: str, index: int, aci: int, text_prefix: str = "") -> None:
    """The swatch button that opens the palette."""
    shown = aci if 1 <= aci <= 255 else 0
    text = f"{text_prefix}{label(aci)}"
    # Martin 2026-12-09: arrows left of the swatch, to step 3 -> 4 without opening the palette.
    row = layout.row(align=True)
    for delta, arrow in ((-1, "TRIA_LEFT"), (1, "TRIA_RIGHT")):
        step = row.operator("bim.cad2_step_aci", text="", icon=arrow)
        step.target, step.index, step.delta = target, index, delta
    layout = row
    if shown:
        op = layout.operator("bim.cad2_aci_picker", text=text, icon_value=icon(shown))
    else:
        op = layout.operator("bim.cad2_aci_picker", text=text, icon="LAYER_USED")
    op.target = target
    op.index = index


class Cad2AciPicker(bpy.types.Operator):
    bl_idname = "bim.cad2_aci_picker"
    bl_label = "Select Colour"
    bl_description = "Pick a DXF colour (AutoCAD Color Index)"
    target: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    index: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=520)

    def execute(self, context):
        return {"FINISHED"}

    def _swatch(self, layout, aci: int, current: int) -> None:
        cell = layout.row(align=True)
        cell.scale_x = 0.9
        cell.alert = aci == current  # the current colour is outlined in red
        op = cell.operator("bim.cad2_set_aci", text="", icon_value=icon(aci), emboss=aci == current)
        op.target, op.index, op.aci = self.target, self.index, aci

    def draw(self, context):
        owner, prop_name = _target(context, self.target, self.index)
        if owner is None:
            self.layout.label(text="Nothing to colour")
            return
        current = getattr(owner, prop_name)
        layout = self.layout
        layout.label(text="AutoCAD Color Index (ACI)")
        # Hue colours 10-249: 24 hues; the last digit is the shade. Top block: dark (8) to full (0),
        # bottom block: pastel (1) to dark pastel (9), as in AutoCAD's dialog.
        for shades in ((8, 6, 4, 2, 0), (1, 3, 5, 7, 9)):
            col = layout.column(align=True)
            for shade in shades:
                row = col.row(align=True)
                for hue in range(10, 250, 10):
                    self._swatch(row, hue + shade, current)
            layout.separator(factor=0.5)
        row = layout.row(align=True)
        for aci in range(1, 10):
            self._swatch(row, aci, current)
        row.separator()
        for aci in range(250, 256):
            self._swatch(row, aci, current)
        row = layout.row(align=True)
        if self.target == "LINK":
            op = row.operator("bim.cad2_set_aci", text="ByLayer (layer colours)", depress=current == 0)
            op.target, op.index, op.aci = self.target, self.index, 0
        else:
            op = row.operator("bim.cad2_set_aci", text="ByLayer", depress=current == 256)
            op.target, op.index, op.aci = self.target, self.index, 256
        from bonsai.bim.module.cad2 import plot_styles

        layer_weight = getattr(owner, "line_weight", 0.25)
        row.label(text=f"{label(current)}  -  prints {plot_styles.describe(current or 7, layer_weight)}")


class Cad2SetAci(bpy.types.Operator):
    bl_idname = "bim.cad2_set_aci"
    bl_label = "Set Colour"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    target: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    index: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    aci: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        from bonsai.bim.module.cad2 import plot_styles

        if properties.aci in (0, 256):
            return "ByLayer"
        return f"ACI {label(properties.aci)} - prints {plot_styles.describe(properties.aci, 0.25)}"

    def execute(self, context):
        owner, prop_name = _target(context, self.target, self.index)
        if owner is None:
            return {"CANCELLED"}
        setattr(owner, prop_name, self.aci)
        for area in context.screen.areas:
            area.tag_redraw()
        return {"FINISHED"}


class Cad2StepAci(bpy.types.Operator):
    bl_idname = "bim.cad2_step_aci"
    bl_label = "Previous / Next Colour"
    bl_description = "Step to the previous or next DXF colour number"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    target: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    index: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    delta: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        owner, prop_name = _target(context, self.target, self.index)
        if owner is None:
            return {"CANCELLED"}
        current = getattr(owner, prop_name)
        # A link may step down to 0 (ByLayer = its layers' colours); a layer stays within 1-255.
        lowest = 0 if self.target == "LINK" else 1
        if current in (0, 256):
            current = 0
        setattr(owner, prop_name, max(lowest, min(255, current + self.delta)))
        for area in context.screen.areas:
            area.tag_redraw()
        return {"FINISHED"}
