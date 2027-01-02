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

"""Roof parts as IFC (fork). Sizes come in as mm, places as metres in the model.

What stands along a line keeps its line and sizes in the property set AS_RoofPart, so that it can be made anew with
others. What stands at a point has a type with the shape, one for every set of sizes."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit
import numpy as np
from ifcopenshell.util.shape_builder import ShapeBuilder
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder as makers
from bonsai.bim.module.cabinets import operator as surfaces
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.roof_parts import logic
from bonsai.bim.module.roof_parts.logic import RoofError

PSET = "AS_RoofPart"
MM = 1000.0
ROOFS = ("IfcSlab", "IfcRoof")
# what: (class, predefined type, class in IFC2X3, class of its type in IFC2X3)
CLASSES = {
    "GUTTER": ("IfcPipeSegment", "GUTTER", "IfcFlowSegment", "IfcPipeSegmentType"),
    "PIPE": ("IfcPipeSegment", "RIGIDSEGMENT", "IfcFlowSegment", "IfcPipeSegmentType"),
    "GUARD": ("IfcRailing", "SNOW GUARD", "IfcRailing", "IfcRailingType"),
    "RAIL": ("IfcRailing", "GUARDRAIL", "IfcRailing", "IfcRailingType"),
    "WALKWAY": ("IfcDiscreteAccessory", "ROOF WALKWAY", "IfcDiscreteAccessory", "IfcDiscreteAccessoryType"),
    "LADDER": ("IfcDiscreteAccessory", "ROOF LADDER", "IfcDiscreteAccessory", "IfcDiscreteAccessoryType"),
    "BEAM": ("IfcBeam", "BEAM", "IfcBeam", "IfcBeamType"),
    "VENT": ("IfcStackTerminal", "COWL", "IfcFlowTerminal", "IfcStackTerminalType"),
    "ANCHOR": ("IfcDiscreteAccessory", "ANCHOR EYE", "IfcDiscreteAccessory", "IfcDiscreteAccessoryType"),
    "WINDOW": ("IfcWindow", "SKYLIGHT", "IfcWindow", "IfcWindowStyle"),
    "HATCH": ("IfcWindow", "SKYLIGHT", "IfcWindow", "IfcWindowStyle"),
}
ON_LINE = ("GUTTER", "PIPE", "GUARD", "RAIL", "WALKWAY", "LADDER", "BEAM")
IN_HOLE = ("WINDOW", "HATCH")
# how one of them stands, which says nothing of what is bought: not a part of its type
OF_PLACE = (
    "neck",
    "neck_angle",
    "pipe_top",
    "pipe_bottom",
    "into_gutter",
    "drop",
    "ladder_foot",
    "ladder_out",
    "beam_below",
)


def data_of(element) -> dict | None:
    """What a roof part, or the type of one, was made with."""
    text = ifcopenshell.util.element.get_pset(element, PSET, "Data", should_inherit=False) if element else None
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("what") in CLASSES else None


# ---------------------------------------------------------------- the roof under a place


class Roofs:
    """The roofs that are seen over a part of the plan, in this file and in the linked ones."""

    def __init__(self, context, points, margin: float = 0.5):
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        lo = Vector((min(xs) - margin, min(ys) - margin, -1e4))
        hi = Vector((max(xs) + margin, max(ys) + margin, 1e4))
        self.objects = surfaces._surfaces(context, ROOFS, lo, hi)
        tops = [(o.matrix_world @ Vector(c)).z for o in self.objects if hasattr(o, "bound_box") for c in o.bound_box]
        self.top = max(tops, default=500.0) + 1.0
        if any(not hasattr(o, "bound_box") for o in self.objects):  # a linked one can be higher
            self.top = max(self.top, 500.0)

    def hit(self, x: float, y: float):
        """(place, normal) of the highest roof, or None"""
        found = surfaces._cast(self.objects, Vector((x, y, self.top)), Vector((0, 0, -1)), self.top + 1000.0)
        return found if found and found[1].z > 0.05 else None

    def plane(self, x: float, y: float) -> tuple[float, float, float]:
        """The plane (mm) of the roof at a place. Just beside an edge counts: the line of a gutter lies on one."""
        for reach in (0.0, 0.01, 0.05):
            for k in range(8 if reach else 1):
                turn = math.pi / 4 * k
                found = self.hit(x + reach * math.cos(turn), y + reach * math.sin(turn))
                if found:
                    return logic.plane_at([c * MM for c in found[0]], found[1])
        raise RoofError("There is no roof there. Draw one first, or show it")

    def under(self, line) -> list[tuple]:
        """The plane under each part of a line (metres)."""
        return [self.plane((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(line, line[1:])]

    def air_side(self, a, b) -> int:
        """1 when the roof ends on the right side of a line along its edge, -1 on the left."""
        way = Vector((b[0] - a[0], b[1] - a[1])).normalized()
        right = Vector((way.y, -way.x))
        middle = (Vector(a[:2]) + Vector(b[:2])) / 2
        for reach in (0.02, 0.06, 0.15):
            heights = []
            for side in (1, -1):
                at = middle + right * reach * side
                found = self.hit(at.x, at.y)
                heights.append(found[0].z if found else -1e9)
            if abs(heights[0] - heights[1]) > 0.1:  # nothing on one side, or a roof far below
                return 1 if heights[0] < heights[1] else -1
        raise RoofError("Draw the gutter along an edge of the roof")


def host_at(context, x: float, y: float):
    """The object of the highest layered roof of this file at a place, with the place."""
    found = Roofs(context, [(x, y)])
    best = None
    for obj in found.objects:
        if not hasattr(obj, "bound_box"):
            continue
        hit = surfaces._cast([obj], Vector((x, y, found.top)), Vector((0, 0, -1)), found.top + 1000.0)
        if hit and (best is None or hit[0].z > best[1].z):
            best = obj, hit[0], hit[1]
    if best is None:
        raise RoofError("There is no roof in this file there. A roof in a linked file is changed in that file")
    return best


# ---------------------------------------------------------------- slopes


def slope_types() -> list:
    found = tool.Ifc.get().by_type("IfcSlabType") if tool.Ifc.get() else []
    return sorted(
        (t for t in found if tool.Model.get_usage_type(t) == "LAYER3" and _is_roof(t)),
        key=lambda t: (t.Name or "").lower(),
    )


def _is_roof(element_type) -> bool:
    return ifcopenshell.util.element.get_predefined_type(element_type) == "ROOF"


def add_slope(slab_type, outline, level: float, slope: float):
    """A layered slab on a slope. outline: in plan, its first side is the eave. level: top of the roof there (metres).
    slope: radians. Its sides are upright, so neighbours that end at the same line meet without a gap."""
    import shapely

    from bonsai.bim.module.hip_roof import logic as hips
    from bonsai.bim.module.model.slab import DumbSlabGenerator, DumbSlabPlaner

    start, end = Vector(outline[0][:2]), Vector(outline[1][:2])
    polygon = shapely.Polygon([p[:2] for p in outline])
    if not polygon.is_valid or polygon.area < 1e-4:
        raise RoofError("The outline crosses itself")
    if not polygon.exterior.is_ccw:  # the roof rises to the left of the eave
        start, end = end, start
    side = {"start": start, "direction": (end - start).normalized()}
    flat, sloped = hips.placement(side, level, slope)
    outer, _ = hips.local_outline(polygon, flat)
    props = tool.Model.get_model_props()
    before, props.x_angle = props.x_angle, slope
    try:
        generator = DumbSlabGenerator(slab_type)
        generator.derive_from_polyline = lambda: generator  # everything prepared, nothing drawn
        if generator.generate("POLYLINE") is None:
            raise RoofError("The type has no layers")
    finally:
        props.x_angle = before
    generator.x_angle = slope
    generator.location, generator.polyline = Vector(), outer
    obj = generator.create_slab()
    element = tool.Ifc.get_entity(obj)
    usage = ifcopenshell.util.element.get_material(element)
    ifcopenshell.api.material.edit_layer_usage(  # the top of the roof lies on the slope, the layers go down from it
        tool.Ifc.get(), usage=usage, attributes={"OffsetFromReferenceLine": 0.0, "DirectionSense": "NEGATIVE"}
    )
    DumbSlabPlaner().regenerate_from_occurence(element, usage)
    element.Name = slab_type.Name
    tool.Root.set_object_name(obj, element)
    obj.matrix_world = sloped
    bpy.context.view_layer.update()
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    return element


class Slope:
    """A sloped or flat layered slab, read as a plane and an outline in plan (mm)."""

    def __init__(self, element):
        self.element, self.obj = element, tool.Ifc.get_object(element)
        body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
        self.extrusion = tool.Model.get_extrusion(body) if body else None
        area = self.extrusion.SweptArea if self.extrusion else None
        if area is None or not area.is_a("IfcArbitraryClosedProfileDef") or self.obj.type != "MESH":
            raise RoofError("The outline of this roof can't be changed")
        curve = area.OuterCurve
        if curve.is_a("IfcPolyline"):
            points = [p.Coordinates for p in curve.Points]
        elif curve.is_a("IfcIndexedPolyCurve") and not any(s.is_a("IfcArcIndex") for s in curve.Segments or ()):
            points = [p[:2] for p in curve.Points.CoordList]
        else:
            raise RoofError("An outline with arcs can't meet another slope")
        if math.dist(points[0], points[-1]) < 1e-6:
            points = points[:-1]
        scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        matrix = self.obj.matrix_world
        self.local = [(p[0] * scale, p[1] * scale) for p in points]
        self.outline = [tuple(c * MM for c in (matrix @ Vector((*p, 0.0))).to_2d()) for p in self.local]
        top = max(v.co.z for v in self.obj.data.vertices)
        self.plane = logic.plane_at(
            [c * MM for c in matrix @ Vector((0.0, 0.0, top))], matrix.to_3x3() @ Vector((0.0, 0.0, 1.0))
        )

    def to_line(self, line) -> None:
        import shapely

        new = logic.moved_to(self.outline, line)
        if not shapely.Polygon(new).is_valid or shapely.Polygon(new).area < 100:
            raise RoofError("The slopes meet so far away that the outline would cross itself")
        matrix, scale = self.obj.matrix_world, ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        # the slab's own plane, straight above or below the new corners
        own = logic.plane_at([c * MM for c in matrix.translation], matrix.to_3x3() @ Vector((0.0, 0.0, 1.0)))
        back = matrix.inverted()
        points = [back @ (Vector((x, y, logic.height(own, x, y))) / MM) for x, y in new]
        points = [(round(p.x, 7) / scale, round(p.y, 7) / scale) for p in points]
        ifc_file, area = tool.Ifc.get(), self.extrusion.SweptArea
        old = area.OuterCurve
        area.OuterCurve = ShapeBuilder(ifc_file).polyline(points, closed=True)
        if not ifc_file.get_total_inverses(old):
            ifcopenshell.util.element.remove_deep2(ifc_file, old)


def meet(first, second) -> float:
    """Moves the nearest side of two slopes to the line where they have the same height. The worst error left (mm)."""
    one, two = Slope(first), Slope(second)
    line = logic.hip(one.plane, two.plane)
    logic.moved_to(one.outline, line), logic.moved_to(two.outline, line)  # raises before anything is changed
    one.to_line(line)
    two.to_line(line)
    tool.Model.reload_body_representation([one.obj, two.obj])
    (px, py), (dx, dy) = line
    return min(abs((x - px) * dy - (y - py) * dx) for x, y in Slope(first).outline)


# ---------------------------------------------------------------- shapes


class Maker(makers.Maker):
    def __init__(self, settings: dict):
        names = {k: settings[f"{k}_material"] for k in (logic.METAL, logic.GLASS, logic.FRAME)}
        try:
            super().__init__(names)
        except makers.logic.CabinetError as error:
            raise RoofError(str(error)) from error

    def bodies(self, shape):
        """An IFC representation of closed bodies (points in mm, in the element's own frame)."""
        mm, items = self.shapes.mm, []
        for points, faces, part in shape:
            item = self.shapes.builder.mesh(np.round(np.asarray(points) * mm, 6).tolist(), faces)
            if not self.ifc2x3:
                item.Closed = True
            ifcopenshell.api.style.assign_item_style(
                self.file, item=item, style=self.materials.get(self.names[part])[1]
            )
            items.append(item)
        kind = "Brep" if self.ifc2x3 else "Tessellation"
        return self.file.createIfcShapeRepresentation(self.body, self.body.ContextIdentifier, kind, items)

    def write_data(self, element, data: dict) -> None:
        text = self.file.createIfcText(json.dumps(data, ensure_ascii=False))
        # its own set: a thing along a line has a type with one of the same name
        found = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
        pset = self.file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(self.file, element, PSET)
        ifcopenshell.api.pset.edit_pset(self.file, pset=pset, properties={"Data": text})


def _named(element, word: str) -> None:
    """The predefined type, or the word as a type of one's own where this IFC version does not know it."""
    own = "ElementType" if element.is_a("IfcTypeObject") else "ObjectType"
    if not hasattr(element, "PredefinedType"):
        if hasattr(element, own):
            setattr(element, own, word)
        return
    try:
        element.PredefinedType = word
    except (RuntimeError, ValueError, TypeError):
        element.PredefinedType = "USERDEFINED"
        if hasattr(element, own):
            setattr(element, own, word)


def _type(maker: Maker, what: str, name: str, mark: str, settings: dict, shape=None):
    """The type of this name and these sizes, made when the project has none. shape: for what has it in its type."""
    ifc_class, predefined, _, old = CLASSES[what]
    of_class = old if maker.ifc2x3 else ifc_class + "Type"
    data = {"what": what, "name": name, "settings": {k: v for k, v in settings.items() if k not in OF_PLACE}}
    for found in maker.file.by_type(of_class):
        if data_of(found) == data:
            return found
    title = shared.free_name(maker.file, of_class, name)
    element = ifcopenshell.api.root.create_entity(maker.file, ifc_class=of_class, name=title)
    _named(element, predefined)
    if of_class == "IfcWindowStyle":
        element.ConstructionType, element.OperationType = "NOTDEFINED", "NOTDEFINED"
        element.ParameterTakesPrecedence, element.Sizeable = False, False
    elif of_class == "IfcWindowType":
        element.PartitioningType = "SINGLE_PANEL"
    if mark and hasattr(element, "Tag"):
        element.Tag = mark
    obj = bpy.data.objects.new(title, bpy.data.meshes.new(title) if shape else None)
    tool.Ifc.link(element, obj)
    tool.Root.set_object_name(obj, element)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    parts = (
        [logic.FRAME if what == "BEAM" else logic.METAL]
        if shape is None
        else list(dict.fromkeys(part for _, _, part in shape))
    )
    maker._set_materials(element, parts)
    if shape:
        tool.Model.replace_object_ifc_representation(maker.body, obj, maker.bodies(shape))
    maker.write_data(element, data)
    return element


def _occurrence(maker: Maker, what: str, name: str, matrix: Matrix, container):
    ifc_class, predefined, old, _ = CLASSES[what]
    element, obj = maker._element(name, matrix, container, old if maker.ifc2x3 else ifc_class)
    _named(element, predefined)
    return element, obj


# ---------------------------------------------------------------- along a line


def _gutter_at(point, reach: float = 300.0):
    """(top, depth) in mm of the gutter nearest to a place in plan (metres), None without one."""
    best = None
    for ifc_class in ("IfcPipeSegment", "IfcFlowSegment"):
        try:
            found = tool.Ifc.get().by_type(ifc_class)
        except RuntimeError:  # not a class of this IFC version
            continue
        for element in found:
            data, obj = data_of(element), tool.Ifc.get_object(element)
            if not data or data["what"] != "GUTTER" or obj is None:
                continue
            line = [obj.matrix_world @ (Vector(p) / MM) for p in data["line"]]
            for a, b in zip(line, line[1:]):
                flat = (b - a).to_2d()
                part = (Vector(point[:2]) - a.to_2d()).dot(flat) / max(flat.length_squared, 1e-9)
                off = (a.lerp(b, min(max(part, 0), 1)).to_2d() - Vector(point[:2])).length * MM
                if off < reach + data["settings"]["width"] and (best is None or off < best[0]):
                    top = a.lerp(b, min(max(part, 0), 1)).z * MM - data["settings"]["drop"]
                    best = off, top, logic.gutter_depth(data["settings"])
    return best[1:] if best else None


def read_line(context, what: str, points, settings: dict, level: float) -> dict:
    """What a thing along this line (metres) needs to know of the roof, in mm in the model."""
    if what == "PIPE":
        a, b = points[0], points[-1]
        start, end = _gutter_at(a), _gutter_at(b)
        if start is None:
            top = level * MM + settings["pipe_top"]
        else:
            top = start[0] - start[1] + 15  # a little into the gutter's bottom
        bottom = level * MM + settings["pipe_bottom"]
        if settings["neck"] == "BOTTOM" and settings["into_gutter"] and end is not None:
            bottom = end[0] - 20  # it ends in the lower gutter
        return {"line": [[a[0] * MM, a[1] * MM, top], [b[0] * MM, b[1] * MM, bottom]]}
    roofs = Roofs(context, points)
    if what == "LADDER":  # it stands on what lies in front of the wall
        a, b = points[0], points[-1]
        at = Vector(a[:2]).lerp(Vector(b[:2]), 0.5)
        if settings["ladder_form"] != "ROOF":
            at = Vector(a[:2]) + (Vector(b[:2]) - Vector(a[:2])).normalized() * (settings["ladder_out"] / MM + 0.07)
        planes = [roofs.plane(at.x, at.y)]
        line = [(*(c * MM for c in p[:2]), logic.height(planes[0], p[0] * MM, p[1] * MM)) for p in (a, b)]
    else:
        planes = roofs.under(points)
        line = [
            [float(c) for c in p]
            for p in logic.joined(logic.on_surface([(x * MM, y * MM) for x, y, *_ in points], planes))
        ]
    out = {"line": [list(p) for p in line], "planes": [list(p) for p in planes]}
    if what == "GUTTER":
        out["side"] = roofs.air_side(points[0], points[1])
    return out


def shape_of(what: str, place: dict, s: dict) -> list:
    """The bodies from a place as read_line gives it."""
    line, planes = [np.array(p, float) for p in place["line"]], place.get("planes")
    if what == "GUTTER":
        return logic.gutter(line, place["side"], s)
    if what == "PIPE":
        return logic.down_pipe(line[0], line[1], line[0][2], line[1][2], s)
    if what in ("GUARD", "RAIL"):
        return logic.rails(logic.on_surface(line, planes), s)
    if what == "WALKWAY":
        return logic.walkway(line, s, planes)
    if what == "BEAM":
        return logic.beam(line, s)
    return logic.ladder(line[0], line[1], planes[0], s)


def _own_frame(place: dict) -> tuple[Matrix, dict]:
    """The frame of a thing along a line: X along its first part in plan, and the place told in it (mm)."""
    a, b = np.array(place["line"][0], float), np.array(place["line"][1], float)
    turn = math.atan2(b[1] - a[1], b[0] - a[0])
    c, s = math.cos(turn), math.sin(turn)
    line = [[c * x + s * y, c * y - s * x, z] for x, y, z in (np.array(p, float) - a for p in place["line"])]
    out = {**place, "line": [[round(v, 4) for v in p] for p in line]}
    if "planes" in place:
        out["planes"] = [
            [
                c * p[0] + s * p[1],
                c * p[1] - s * p[0],
                round(logic.height(p, a[0], a[1]) - a[2], 5),
            ]
            for p in place["planes"]
        ]
    return Matrix.Translation(Vector(a) / MM) @ Matrix.Rotation(turn, 4, "Z"), out


def add_on_line(context, what: str, points, settings: dict, name: str, mark: str, container, level: float):
    maker = Maker(settings)
    matrix, place = _own_frame(read_line(context, what, points, settings, level))
    shape = shape_of(what, place, settings)  # raises before anything is made
    relating = _type(maker, what, name, mark, settings)
    element, obj = _occurrence(maker, what, name, matrix, container)
    ifcopenshell.api.type.assign_type(maker.file, related_objects=[element], relating_type=relating)
    maker.write_data(element, {"what": what, "name": name, "settings": settings, **place})
    tool.Model.replace_object_ifc_representation(maker.body, obj, maker.bodies(shape))
    _measure(maker, element, what, place)
    return element


def _measure(maker: Maker, element, what: str, place: dict) -> None:
    """Its length, for schedules and prices."""
    line = place["line"]
    length = sum(math.dist(a, b) for a, b in zip(line, line[1:]))
    if what == "PIPE":
        length = abs(line[0][2] - line[1][2]) + math.dist(line[0][:2], line[1][:2]) * (math.sqrt(2) - 1)
    names = {"GUTTER": "Qto_PipeSegmentBaseQuantities", "PIPE": "Qto_PipeSegmentBaseQuantities"}
    names.update(GUARD="Qto_RailingBaseQuantities", RAIL="Qto_RailingBaseQuantities")
    if what in names:
        shared._set_pset(maker.file, element, names[what], {"Length": length * maker.shapes.mm}, qto=True)


def change_on_line(element, settings: dict, name: str, mark: str) -> None:
    """Other sizes for one that is there. Its line stays."""
    data, maker = data_of(element), Maker(settings)
    what = data["what"]
    place = {k: data[k] for k in ("line", "planes", "side") if k in data}
    shape = shape_of(what, place, settings)
    relating = _type(maker, what, name, mark, settings)
    ifcopenshell.api.type.assign_type(maker.file, related_objects=[element], relating_type=relating)
    maker.write_data(element, {"what": what, "name": name, "settings": settings, **place})
    obj = tool.Ifc.get_object(element)
    tool.Model.replace_object_ifc_representation(maker.body, obj, maker.bodies(shape))
    _measure(maker, element, what, place)


# ---------------------------------------------------------------- at a point


def add_at_point(context, what: str, point, settings: dict, name: str, mark: str, container):
    """One on the roof at a place in plan (metres)."""
    maker, turn = Maker(settings), Matrix.Rotation(math.radians(settings["turn"]), 4, "Z")
    kept = {k: v for k, v in settings.items() if k != "turn"}  # which way it stands belongs to each one
    if what in IN_HOLE:
        return _add_in_hole(context, maker, what, point, kept, name, mark, container)
    plane = Roofs(context, [point]).plane(*point[:2])
    place = Vector((point[0], point[1], logic.height(plane, point[0] * MM, point[1] * MM) / MM))
    shape = logic.SHAPES_AT_POINT[what](kept)
    relating = _type(maker, what, name, mark, kept, shape)
    matrix = Matrix.Translation(place) @ turn
    if what == "ANCHOR":  # square to the roof
        x, y, z = logic.axes(
            plane, (math.cos(math.radians(settings["turn"])), math.sin(math.radians(settings["turn"])))
        )
        matrix = Matrix.Translation(place) @ Matrix([x, y, z]).transposed().to_4x4()
    element, _ = _occurrence(maker, what, relating.Name, matrix, container)
    bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating)
    return element


def _add_in_hole(context, maker: Maker, what: str, point, settings: dict, name: str, mark: str, container):
    """A roof window or hatch with its middle at a place in plan, and the hole for it."""
    import shapely

    obj, place, normal = host_at(context, *point[:2])
    host = tool.Ifc.get_entity(obj)
    plane = logic.plane_at([c * MM for c in place], normal)
    x, up, out = logic.axes(plane)
    w, h = (settings[f"{what.lower()}_{k}"] for k in ("width", "height"))
    middle = np.array((point[0] * MM, point[1] * MM, logic.height(plane, point[0] * MM, point[1] * MM)))
    corner = middle - x * w / 2 - up * h / 2
    thick = tool.Model.get_material_layer_parameters(host)["thickness"] * MM
    if not thick:
        raise RoofError("The roof there has no layers: the depth of the hole is not known")
    try:
        outline = shapely.Polygon(Slope(host).outline)
    except RoofError:
        outline = None
    corners = [corner, corner + x * w, corner + x * w + up * h, corner + up * h]
    if outline is not None and not outline.buffer(1).contains(shapely.Polygon([c[:2] for c in corners])):
        raise RoofError("It would reach outside the slope")
    shape = logic.SHAPES_AT_POINT[what](settings)
    deep, inset = settings["frame_below"], min(settings["frame_side"], settings["frame_end"])
    level = what == "WINDOW" and settings["level_reveals"]
    prisms = logic.hole(w, h, logic.slope_of(plane), thick, deep, inset, level)
    matrix = Matrix([x, -out, up]).transposed().to_4x4()
    matrix.translation = Vector(corner) / MM

    relating = _type(maker, what, name, mark, settings, shape)
    element, _ = _occurrence(maker, what, relating.Name, matrix, container)
    mm, ifc_file = maker.shapes.mm, maker.file
    element.OverallWidth, element.OverallHeight = w * mm, h * mm
    bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating)
    opening = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class="IfcOpeningElement", predefined_type="OPENING", name="Opening"
    )
    ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=opening, matrix=np.array(matrix), is_si=True)
    items = []
    for x0, x1, section in prisms:  # drawn in the plane of Y and Z, out along X
        curve = maker.shapes.builder.polyline([(a * mm, b * mm) for a, b in section], closed=True)
        items.append(
            maker.shapes.builder.extrude(
                maker.shapes.builder.profile(curve),
                (x1 - x0) * mm,
                position=(x0 * mm, 0.0, 0.0),
                position_x_axis=(0.0, 1.0, 0.0),
                position_z_axis=(1.0, 0.0, 0.0),
            )
        )
    representation = maker.shapes.builder.get_representation(maker.body, items)
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=opening, representation=representation)
    ifcopenshell.api.feature.add_feature(ifc_file, feature=opening, element=host)
    ifcopenshell.api.feature.add_filling(ifc_file, opening=opening, element=element)
    tool.Model.reload_body_representation([obj])
    return element
