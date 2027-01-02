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
"""The layers that a plan or a section cuts, filled with a colour of their material's own (fork, 2027-01-02).

An office drawing tells insulation from studs and plywood by colour where a wall or a floor is cut. The colour belongs
to the material (so every wall, floor and ceiling with it agrees) and has nothing to do with how the material looks from
outside. It is filled under the lines, in the picture that is printed and as solid hatches in the DXF.

A wall without layers, a column or a beam is filled whole when its one material has a colour. Nothing is filled until a
material has been given a colour, so drawings made earlier do not change. Limit: the project's own elements only."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np
from lxml import etree

import bonsai.tool as tool
from bonsai.bim.module.cad2 import strength
from bonsai.bim.module.surface_pattern import core as stored

MATERIAL_PSET, MATERIAL_PROP = "AS_Snittfärg", "Färg"
DRAWING_PSET, DRAWING_PROP = "AS_Ritning", "VisaSkiktfärger"
NONE = "-"  # somebody has said that it is not filled, although the standard look would
LAYER = "CUT-FILL"
SVG_NS = "http://www.w3.org/2000/svg"
CLASSES = (
    "IfcWall",
    "IfcSlab",
    "IfcRoof",
    "IfcCovering",
    "IfcColumn",
    "IfcBeam",
    "IfcMember",
    "IfcPlate",
    "IfcFooting",
    "IfcPile",
    "IfcRamp",
    "IfcRampFlight",
    "IfcStairFlight",
    "IfcBuildingElementProxy",
)
# what is offered for a material that has none, by the words in its name
USUAL = (
    (("isoler", "mineralull", "stenull", "glasull", "insul", "wool", "cellplast"), "#ffff80"),
    (("betong", "concrete"), "#c8c8c8"),
    (("tegel", "brick"), "#e8b49a"),
    (("plywood", "osb", "vindskydd"), "#b8e0a8"),
    (("stål", "steel", "alu"), "#c0c0c0"),
    (("trä", "wood", "timber", "regel", "stud"), "#fdefde"),
)
STEP = 0.002  # m: how finely a curved wall is looked at where a section cuts it


def colours(file) -> dict[int, str]:
    """{id of the material: #rrggbb}"""
    from bonsai.bim.module.cad2 import drawing_standard

    out, standard = {}, drawing_standard.is_on(file)
    for material in file.by_type("IfcMaterial"):
        value = ifcopenshell.util.element.get_pset(material, MATERIAL_PSET, MATERIAL_PROP)
        if isinstance(value, str) and len(value) == 7 and value[0] == "#":
            out[material.id()] = value.lower()
        elif standard and value != NONE and (usual_one := drawing_standard.colour_of(material.Name)):
            out[material.id()] = usual_one
    return out


def set_colour(file, material, colour: str | None) -> None:
    stored._edit(file, material, MATERIAL_PSET, {MATERIAL_PROP: colour} if colour else None)


def is_shown(drawing) -> bool:
    return drawing is None or ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, DRAWING_PROP) is not False


def set_shown(file, drawing, shown: bool) -> None:
    stored._edit(file, drawing, DRAWING_PSET, {DRAWING_PROP: bool(shown)})


def usual(name: str) -> str:
    from bonsai.bim.module.cad2 import drawing_standard

    if ours := drawing_standard.colour_of(name):
        return ours
    name = name.casefold()
    return next((colour for words, colour in USUAL if any(w in name for w in words)), "#e0e0e0")


def layers_of(element, unit: float) -> tuple[int, list[tuple[float, float, int]]]:
    """(1: across a wall, 2: upwards; [(from, to, id of the material)] in metres in the element's own coordinates).
    One layer without an end when it is all of one material."""
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=False)
    if material is None:
        return 2, []
    axis, at, sense = (1 if element.is_a("IfcWall") else 2), 0.0, 1.0
    if material.is_a("IfcMaterialLayerSetUsage"):
        axis = {"AXIS1": 0, "AXIS2": 1, "AXIS3": 2}[material.LayerSetDirection]
        at, sense = (
            (material.OffsetFromReferenceLine or 0.0) * unit,
            1.0 if material.DirectionSense == "POSITIVE" else -1.0,
        )
        material = material.ForLayerSet
    if material.is_a("IfcMaterialLayerSet"):
        out = []
        for layer in material.MaterialLayers:
            to = at + sense * (layer.LayerThickness or 0.0) * unit
            out.append((min(at, to), max(at, to), layer.Material.id() if layer.Material else 0))
            at = to
        return axis, out
    found = {m.id() for m in ifcopenshell.util.element.get_materials(element)}
    return axis, [(-np.inf, np.inf, found.pop())] if len(found) == 1 else []


class Fills:
    """What one drawing fills: {colour: areas in the coordinates of the cut plane}."""

    def __init__(self, drawing, point, normal, axis_x, axis_y):
        file = tool.Ifc.get()
        self.colours = colours(file) if file and is_shown(drawing) else {}
        self.plane = tuple(np.array(v, np.float64) for v in (point, normal, axis_x, axis_y))
        self.areas: dict[str, list] = {}
        self.inside: dict[str, list] = {}  # of what lies inside a layer, as rafters in a roof: over the layer's own
        self.unit = ifcopenshell.util.unit.calculate_unit_scale(file) if self.colours else 1.0

    def add(self, entity, segments: np.ndarray, matrix: np.ndarray, inside: bool = False) -> None:
        """segments (S,2,3): the outline of the cut, in the world. inside: it lies in a layer of something else."""
        if not self.colours or entity is None or not len(segments) or not any(entity.is_a(c) for c in CLASSES):
            return
        axis, layers = layers_of(entity, self.unit)
        if not any(m in self.colours for *_, m in layers):
            return
        import shapely

        point, normal, ax, ay = self.plane
        flat = (segments.reshape(-1, 3) - point) @ np.stack((ax, ay), axis=1)
        lines = shapely.set_precision(shapely.linestrings(flat.reshape(-1, 2, 2)), 1e-4)
        area = shapely.build_area(shapely.union_all(lines))
        if area.is_empty:
            return
        if len(layers) == 1 and np.isinf(layers[0][0]):
            self._keep(self.colours[layers[0][2]], area, self.inside if inside else None)
            return
        inv = np.linalg.inv(matrix)
        for low, high, material in layers:
            if material in self.colours and high - low > 1e-6:
                self._keep(
                    self.colours[material], area.intersection(self._band(entity, area, inv, matrix, axis, low, high))
                )

    def _keep(self, colour: str, area, among: dict | None = None) -> None:
        if not area.is_empty and area.area > 1e-8:
            (self.areas if among is None else among).setdefault(colour, []).append(area)

    def _band(self, entity, area, inv, matrix, axis: int, low: float, high: float):
        """The part of the cut plane that lies between two faces of a layer."""
        import shapely

        from bonsai.bim.module.model.curved_wall import arc_of

        point, normal, ax, ay = self.plane
        if axis == 1 and (arc := arc_of(entity)):
            return self._curved(arc, area, inv, matrix, low, high)
        across = inv[axis, :3]
        start, du, dv = float(across @ point + inv[axis, 3]), float(across @ ax), float(across @ ay)
        steep = float(np.hypot(du, dv))
        if steep < 1e-6:  # the cut lies along the layers: a plan through a floor
            return area if low - 1e-6 <= start < high - 1e-6 else shapely.Polygon()
        u0, v0, u1, v1 = area.bounds
        long = float(np.hypot(u1 - u0, v1 - v0)) + 1.0
        middle = np.array(((u0 + u1) / 2, (v0 + v1) / 2))
        up, along = np.array((du, dv)) / steep, np.array((-dv, du)) / steep
        here = start + middle @ np.array((du, dv))
        a, b = (middle + up * (at - here) / steep for at in (low, high))
        return shapely.Polygon((a - along * long, a + along * long, b + along * long, b - along * long))

    def _curved(self, arc, area, inv, matrix, low: float, high: float):
        import shapely

        from bonsai.bim.module.model.curved_wall import curve_line

        point, normal, ax, ay = self.plane
        both = np.stack((ax, ay), axis=1)
        if abs(float(inv[2, :3] @ normal)) > 0.999:  # a plan
            edge = np.array(area.segmentize(0.05).convex_hull.exterior.coords) @ both.T + point
            xs = arc.to_flat((edge @ inv[:3, :3].T + inv[:3, 3])[:, :2])[:, 0]
            rows = []
            for y in (low, high):
                seg = curve_line(arc, max(float(xs.min()), 0.0), min(float(xs.max()), arc.length), y)
                line = np.concatenate((seg[:, 0], seg[-1:, 1]))
                line = np.column_stack((line, np.zeros(len(line)))) @ matrix[:3, :3].T + matrix[:3, 3]
                rows.append((line - point) @ both)
            return shapely.make_valid(shapely.Polygon(np.concatenate((rows[0], rows[1][::-1]))))
        u0, v0, u1, v1 = area.bounds  # a section: upright strips
        us = np.linspace(u0, u1, max(2, int((u1 - u0) / STEP) + 1))
        spots = np.outer(us, ax) + ((v0 + v1) / 2) * ay + point
        y = arc.to_flat((spots @ inv[:3, :3].T + inv[:3, 3])[:, :2])[:, 1]
        inside = np.concatenate(([False], (y >= low) & (y <= high), [False]))
        turns = np.flatnonzero(inside[1:] != inside[:-1])
        return shapely.union_all(
            [shapely.box(us[i], v0, us[min(j, len(us) - 1)], v1) for i, j in zip(turns[::2], turns[1::2])]
        )

    def write(self, group, to_paper) -> int:
        """Under the lines of the group. Returns how many areas."""
        import shapely

        from bonsai.bim.module.colour_scheme.fills import _d

        if not self.areas and not self.inside:
            return 0
        point, _normal, ax, ay = self.plane
        g = etree.Element(f"{{{SVG_NS}}}g")
        g.set("class", "cut-fill")
        g.set("data-layer", LAYER)
        n = 0
        for colour, areas in (*sorted(self.areas.items()), *sorted(self.inside.items())):
            whole = shapely.union_all([shapely.set_precision(a, 1e-4) for a in areas])
            for part in getattr(whole, "geoms", [whole]):
                if part.geom_type != "Polygon" or part.area < 1e-7:
                    continue
                part = shapely.transform(part, lambda uv: to_paper(uv[:, :1] * ax + uv[:, 1:] * ay + point))
                path = etree.SubElement(g, f"{{{SVG_NS}}}path")
                path.set("d", _d(part))
                path.set("style", f"fill: {colour}; fill-opacity: 1; fill-rule: evenodd; stroke: none")
                path.set("data-fill", colour)
                n += 1
        group.insert(0, g)
        return n


# ---------------------------------------------------------------- the window


def _hex(colour) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02x}" for c in colour)


def _rgb(text: str) -> tuple:
    return tuple(int(text[i : i + 2], 16) / 255 for i in (1, 3, 5))


_filling = False


def _picked(self, context) -> None:
    if not _filling:
        self.on = True  # whoever picks a colour wants to see it


class ForkLayerColour(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty()
    material: bpy.props.IntProperty()
    on: bpy.props.BoolProperty(name="Filled", description="Fill this material with its colour where it is cut")
    colour: bpy.props.FloatVectorProperty(
        name="Colour", subtype="COLOR_GAMMA", size=3, min=0, max=1, default=(1, 1, 1), update=_picked
    )
    strength: bpy.props.IntProperty(
        name="Strength",
        description="Where two elements meet in a drawing, the material with the higher number goes on and the other "
        "one stops. The same material on both sides becomes one",
        min=0,
        max=strength.MOST,
    )


class BIM_UL_fork_layer_colours(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property, index):
        row = layout.row(align=True)
        row.prop(item, "on", text="")
        row.label(text=item.name)
        sub = row.row()
        sub.scale_x = 0.5
        sub.prop(item, "colour", text="")
        sub = row.row()
        sub.scale_x = 0.55
        sub.prop(item, "strength", text="")


def in_layers(file) -> list:
    """The materials that walls, floors, ceilings and the rest of the structure are made of."""
    found = {layer.Material.id() for layer in file.by_type("IfcMaterialLayer") if layer.Material}
    for rel in file.by_type("IfcRelAssociatesMaterial"):
        material = rel.RelatingMaterial
        if material.is_a("IfcMaterial") and any(
            o.is_a(c) or o.is_a(f"{c}Type")
            for o in rel.RelatedObjects
            for c in CLASSES
            if o.is_a("IfcObjectDefinition")
        ):
            found.add(material.id())
    return [file.by_id(i) for i in found]


class LayerColours(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_layer_colours"
    bl_label = "Layer Colours and Strength"
    bl_description = (
        "What plans and sections do with the materials that they cut: the colour they are filled with, and which one "
        "goes on where two walls meet. Both belong to the material, so every wall and floor with it gets the same"
    )
    bl_options = {"REGISTER", "UNDO"}

    rows: bpy.props.CollectionProperty(type=ForkLayerColour, options={"SKIP_SAVE", "HIDDEN"})
    chosen: bpy.props.IntProperty(options={"SKIP_SAVE", "HIDDEN"})
    shown: bpy.props.BoolProperty(
        name="Show Them in This Drawing", default=True, description="Off: this drawing has lines only"
    )

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        global _filling
        file = tool.Ifc.get()
        now = colours(file)
        self.rows.clear()
        _filling = True
        for material in sorted(in_layers(file), key=lambda m: (m.id() not in now, (m.Name or "").casefold())):
            row = self.rows.add()
            row.name, row.material = material.Name or "Unnamed", material.id()
            row.colour = _rgb(now.get(material.id()) or usual(row.name))
            row.on = material.id() in now
            row.strength = strength.of(material)
        _filling = False
        self.shown = is_shown(self._drawing(context))
        if not len(self.rows):
            self.report({"INFO"}, "No wall or floor has a material yet")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=440, confirm_text="Use These")

    @staticmethod
    def _drawing(context):
        camera = context.scene.camera
        drawing = tool.Ifc.get_entity(camera) if camera else None
        return drawing if drawing is not None and drawing.ObjectType == "DRAWING" else None

    def draw(self, context):
        layout = self.layout
        layout.label(text="Tick what is filled where it is cut.")
        layout.label(text="Where two walls meet, the higher number goes on and the lower one stops.")
        layout.template_list(
            "BIM_UL_fork_layer_colours", "", self, "rows", self, "chosen", rows=min(14, len(self.rows))
        )
        if self._drawing(context) is not None:
            layout.prop(self, "shown")

    def _execute(self, context):
        from bonsai.bim.module.cad2 import drawing_standard

        file, now, drawing = tool.Ifc.get(), colours(tool.Ifc.get()), self._drawing(context)
        for row in self.rows:
            wanted = _hex(row.colour) if row.on else None
            if wanted != now.get(row.material):
                material = file.by_id(row.material)
                white = NONE if drawing_standard.is_on(file) and drawing_standard.colour_of(material.Name) else None
                set_colour(file, material, wanted or white)
            if row.strength != strength.of(material := file.by_id(row.material)):
                usual_one = row.strength == strength.usual(material.Name)
                strength.write(file, material, None if usual_one else row.strength)
        if drawing is not None and is_shown(drawing) != self.shown:
            set_shown(file, drawing, self.shown)
        if drawing is not None:
            from bonsai.bim.module.drawing_publish import publish

            if error := publish.rebuild_drawing(context, drawing):
                self.report({"ERROR"}, f"{drawing.Name} could not be drawn: {error}")
        return {"FINISHED"}


CLASSES_TO_REGISTER = (ForkLayerColour, BIM_UL_fork_layer_colours, LayerColours)
