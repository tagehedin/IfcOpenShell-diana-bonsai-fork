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

"""Line Weights: how heavy each kind of element is drawn, in one window (fork, 2027-01-02).

The choice was already there as "Layer Properties" (a list of 80 technical names with CAD colours). Here the same rows
are a table in plain words: what it is, its line where the drawing cuts it, and its line where it is seen beyond. The
choice is an office pen (plot_styles.OFFICE_PENS), because that is what decides both the PDF and the DXF. It holds for
every drawing in the project and is stored with the rest of the layer properties in the IFC file."""

from __future__ import annotations

import re
from typing import Optional

import bpy

import bonsai.tool as tool
from bonsai.bim.module.cad2 import fire_lines, plot_styles, room_lines, whole_stairs
from bonsai.bim.module.drawing import dimension_style

CUT, SEEN, ABOVE = "-cut", "-projection", "-above"
HIDDEN = "HIDDEN"
# the pens that are offered: black from thin to heavy, then grey
PENS = (4, 141, 1, 3, 192, 7, 6, 8, 9)
NAMES = {
    "IfcWallExternalLoadBearing": "Outer Walls That Carry",
    "IfcWallExternal": "Outer Walls",
    "IfcWallLoadBearing": "Inner Walls That Carry",
    "IfcWall": "Inner Walls",
    "IfcCurtainWall": "Glazed Walls",
    "IfcSlab": "Floors",
    "IfcRoof": "Roofs",
    "IfcColumn": "Columns",
    "IfcBeam": "Beams",
    "IfcMember": "Studs and Bars",
    "IfcPlate": "Plates",
    "IfcDoorExternal": "Outer Doors",
    "IfcDoor": "Doors",
    "IfcWindowExternal": "Outer Windows",
    "IfcWindow": "Windows",
    "IfcStair": "Stairs",
    "IfcStairFlight": "Stair Flights",
    "IfcRamp": "Ramps",
    "IfcRampFlight": "Ramp Flights",
    "IfcRailing": "Railings",
    "IfcTransportElement": "Lifts",
    "IfcCovering": "Ceilings and Finishes",
    "IfcSanitaryTerminal": "Sanitary",
    "IfcElectricAppliance": "Appliances",
    "IfcAudioVisualAppliance": "TV and Sound",
    "IfcFurniture": "Loose Furniture",
    "IfcFurnitureBuiltIn": "Cabinets and Built-in Furniture",
    "IfcFurnishingElement": "Loose Furniture (older files)",
    "IfcGeographicElement": "Trees and Plants",
    "IfcGeographicElementTerrain": "The Ground",
    "IfcClearanceZone": "Clear Floor Areas",
    "IfcBuildingElementProxy": "Other Things",
    "IfcSwitchingDevice": "Switches",
    "IfcLightFixture": "Lamps",
    "IfcPipeSegment": "Pipes",
    "IfcDuctSegment": "Ducts",
}
ORDER = {stem: i for i, stem in enumerate(NAMES)}


def name_of(stem: str) -> str:
    return NAMES.get(stem) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem.removeprefix("Ifc"))


def drawn_in(svg: Optional[str]) -> set[str]:
    """The layers ("IfcWall-cut") that a finished drawing has lines in."""
    found = set()
    for classes in re.findall(r'<g [^>]*class="([^"]*)"', svg or ""):
        words = classes.split()
        stem = next((w for w in words if w.startswith("Ifc") and w != "IfcAnnotation"), None)
        kind = next((k for k in (CUT, SEEN, ABOVE) if k[1:] in words), None)
        if stem and kind:
            found.add(stem + kind)
    return found


def _pen_items() -> list:
    out = []
    for i, aci in enumerate(PENS):
        colour, weight = plot_styles.resolve(aci, 0.25)
        name = f"{weight:.2f}" + {"#000000": "", "#808080": " grey"}.get(colour, " light grey")
        out.append((str(aci), name, f"{weight:.2f} mm on paper", i))
    out.append((HIDDEN, "Not drawn", "Leave these lines out of every drawing", len(out)))
    out.append(("OTHER", "Its own", "A colour or weight given in Layer Properties", len(out)))
    return out


_ITEMS = _pen_items()
_PLAIN_ITEMS = _ITEMS[:-1]


def _items(kind: str):
    """ "Its own" is only a choice for a line that has a colour of its own: for the others it would do nothing."""
    return lambda self, context: _ITEMS if kind in self.own else _PLAIN_ITEMS


def pen_of(style) -> str:
    if not style.visible:
        return HIDDEN
    return str(style.dxf_color) if style.dxf_color in PENS else "OTHER"


class ForkLineWeight(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty()
    stem: bpy.props.StringProperty()
    has: bpy.props.StringProperty()  # the kinds it is drawn in: "-cut-projection"
    own: bpy.props.StringProperty()  # the kinds with a pen that is none of these
    cut: bpy.props.EnumProperty(name="Cut", description="Its line where the drawing cuts it", items=_items(CUT))
    seen: bpy.props.EnumProperty(
        name="Seen", description="Its line where it is seen beyond the cut", items=_items(SEEN)
    )
    above: bpy.props.EnumProperty(name="Above", description="Its line where it lies above the cut", items=_items(ABOVE))


def is_hidden(layer: str) -> bool:
    return any(s.name == layer and not s.visible for s in tool.Drawing.get_document_props().layer_styles)


def pen_of_layer(layer: str, usual: int) -> tuple[str, float]:
    """(colour, mm on paper) of a kind of note: as chosen in Line Weights, else this office pen."""
    for style in tool.Drawing.get_document_props().layer_styles:
        if style.name == layer:
            return plot_styles.resolve(style.dxf_color, style.line_weight)
    return plot_styles.resolve(usual, 0.25)


KINDS = ((CUT, "cut", "Cut"), (SEEN, "seen", "Beyond"), (ABOVE, "above", "Above the Cut"))


class BIM_UL_fork_line_weights(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        split = layout.split(factor=0.4)
        split.label(text=item.name)
        row = split.row(align=True)
        for kind, prop, _title in KINDS:
            if kind == ABOVE and not data.any_above:
                continue
            cell = row.row()
            if kind in item.has:
                cell.prop(item, prop, text="")
            else:
                cell.label(text="")


class LineWeights(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_line_weights"
    bl_label = "Lines and Dimensions"
    bl_description = (
        "How heavy walls, doors, furniture and the rest are drawn, where the drawing cuts them and where they are seen "
        "beyond. Holds for every drawing in the project"
    )
    bl_options = {"REGISTER", "UNDO"}

    rows: bpy.props.CollectionProperty(type=ForkLineWeight, options={"SKIP_SAVE", "HIDDEN"})
    chosen: bpy.props.IntProperty(options={"SKIP_SAVE", "HIDDEN"})
    grid: bpy.props.EnumProperty(name="Grid Lines", items=_PLAIN_ITEMS, options={"SKIP_SAVE"})
    dimensions: bpy.props.EnumProperty(
        name="Dimensions", items=[(k, n, "") for k, n in dimension_style.NAMES.items()], options={"SKIP_SAVE"}
    )
    fire: bpy.props.EnumProperty(
        name="Fire Boundaries",
        items=[(f"{w:.2f}", f"{w:.2f} mm", "") for w in fire_lines.WEIGHTS],
        options={"SKIP_SAVE"},
    )
    fire_past: bpy.props.BoolProperty(
        name="Past the Facade",
        description="The lines go on 10 mm on paper outside the house, so that they are seen beside the facade",
        options={"SKIP_SAVE"},
    )
    rooms: bpy.props.BoolProperty(
        name="Dashed Grey Line",
        description="Where one room goes over into the next without a wall, as between an open kitchen and a hall",
        options={"SKIP_SAVE"},
    )
    stairs: bpy.props.BoolProperty(
        name="Whole in Plans",
        description="Both flights with an arrow on each, from the floor to the next one. Otherwise the stair ends in a "
        "break line where the plan cuts it, and what is above is dash-dotted",
        options={"SKIP_SAVE"},
    )
    any_above: bpy.props.BoolProperty(options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    @staticmethod
    def _styles() -> dict:
        return {s.name: s for s in tool.Drawing.get_document_props().layer_styles}

    def _layers(self, context) -> set[str]:
        """What the open drawing has lines in, else everything in the model and its links."""
        from bonsai.bim.module.cad2.layer_colours import LayerColours
        from bonsai.bim.module.drawing.operator import _model_element_classes
        from bonsai.bim.module.drawing_publish import publish

        drawing = LayerColours._drawing(context)
        svg = publish.drawing_svg(drawing) if drawing is not None else None
        if svg and svg.exists() and (found := drawn_in(svg.read_text(encoding="utf-8", errors="replace"))):
            return found
        stems = _model_element_classes()
        if "IfcWall" in stems or "IfcWallStandardCase" in stems:
            stems |= {"IfcWall", "IfcWallExternal", "IfcWallLoadBearing", "IfcWallExternalLoadBearing"}
        stems |= {f"{c}External" for c in ("IfcDoor", "IfcWindow") if c in stems}
        stems |= {"IfcFurnitureBuiltIn"} if "IfcFurniture" in stems else set()
        return {stem + kind for stem in stems for kind in (CUT, SEEN)}

    def invoke(self, context, event):
        from bonsai.bim.module.axis_grid import bubbles
        from bonsai.bim.module.drawing.operator import layer_style

        styles = self._styles()
        kinds: dict[str, list[str]] = {}
        for layer in self._layers(context):
            stem, _, kind = layer.rpartition("-")
            kinds.setdefault(stem, []).append(f"-{kind}")
        self.rows.clear()
        for stem in sorted(kinds, key=lambda s: (ORDER.get(s, len(ORDER)), name_of(s))):
            row = self.rows.add()
            row.name, row.stem, row.has = name_of(stem), stem, "".join(kinds[stem])
            for kind, prop, _title in KINDS:
                if kind in kinds[stem]:
                    pen = pen_of(layer_style(stem + kind, styles))
                    row.own += kind if pen == "OTHER" else ""
                    setattr(row, prop, pen)
        grid = styles.get(bubbles.LAYER)
        self.grid = str(grid.dxf_color if grid and grid.dxf_color in PENS else bubbles.ACI)
        self.dimensions = dimension_style.now()
        self.rooms = room_lines.shown()
        self.stairs = whole_stairs.shown()
        weight, self.fire_past = fire_lines.looks()
        self.fire = f"{min(fire_lines.WEIGHTS, key=lambda w: abs(w - weight)):.2f}"
        self.any_above = any(ABOVE in row.has for row in self.rows)
        return context.window_manager.invoke_props_dialog(self, width=520, confirm_text="Use These Lines")

    def draw(self, context):
        layout = self.layout
        layout.label(text="Millimetres on paper. Holds for every drawing in the project.")
        head = layout.split(factor=0.4)
        head.label(text="")
        row = head.row()
        for kind, _prop, title in KINDS:
            if kind != ABOVE or self.any_above:
                row.label(text=title)
        layout.template_list(
            BIM_UL_fork_line_weights.__name__, "", self, "rows", self, "chosen", rows=min(20, max(3, len(self.rows)))
        )
        split = layout.split(factor=0.4)
        split.label(text="Grid Lines")
        split.prop(self, "grid", text="")
        split = layout.split(factor=0.4)
        split.label(text="Dimensions")
        split.prop(self, "dimensions", text="")
        split = layout.split(factor=0.4)
        split.label(text="Fire Boundaries")
        row = split.row()
        row.prop(self, "fire", text="")
        row.prop(self, "fire_past")
        split = layout.split(factor=0.4)
        split.label(text="Between Open Rooms")
        split.prop(self, "rooms")
        split = layout.split(factor=0.4)
        split.label(text="Stairs")
        split.prop(self, "stairs")

    def _execute(self, context):
        from bonsai.bim.module.axis_grid import bubbles
        from bonsai.bim.module.cad2.layer_colours import LayerColours
        from bonsai.bim.module.drawing.operator import _apply_layer_defaults, layer_style

        props, changed = tool.Drawing.get_document_props(), 0
        chosen = [
            (row.stem + kind, getattr(row, prop)) for row in self.rows for kind, prop, _t in KINDS if kind in row.has
        ]
        if self.properties.is_property_set("grid"):
            chosen.append((bubbles.LAYER, self.grid))
        for layer, wanted in chosen:
            styles = self._styles()
            if wanted in ("OTHER", pen_of(layer_style(layer, styles))):
                continue
            if (style := styles.get(layer)) is None:
                style = props.layer_styles.add()
                style.name = layer
                _apply_layer_defaults(style)
            changed += 1
            style.visible = wanted != HIDDEN
            if wanted != HIDDEN:
                style.dxf_color = int(wanted)
                style.svg_color, style.line_weight = plot_styles.resolve(int(wanted), style.line_weight)
        if changed:
            bpy.ops.bim.save_layer_styles_to_ifc()
        if self.properties.is_property_set("dimensions") and self.dimensions != dimension_style.now():
            dimension_style.set_style(self.dimensions)
            changed += 1
        given = self.properties.is_property_set
        if given("fire") or given("fire_past"):
            was = fire_lines.looks()
            looks = (float(self.fire) if given("fire") else was[0], self.fire_past if given("fire_past") else was[1])
            if looks != was:
                fire_lines.set_looks(*looks)
                changed += 1
        if given("rooms") and self.rooms != room_lines.shown():
            room_lines.set_shown(self.rooms)
            changed += 1
        if given("stairs") and self.stairs != whole_stairs.shown():
            whole_stairs.set_shown(self.stairs)
            changed += 1
        if not changed:
            return {"FINISHED"}
        if (drawing := LayerColours._drawing(context)) is not None:
            from bonsai.bim.module.drawing_publish import publish

            if error := publish.rebuild_drawing(context, drawing):
                self.report({"ERROR"}, f"{drawing.Name} could not be drawn: {error}")
        return {"FINISHED"}


CLASSES_TO_REGISTER = (ForkLineWeight, BIM_UL_fork_line_weights, LineWeights)
