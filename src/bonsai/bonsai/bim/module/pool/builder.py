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

"""Holes in floors, and pools: a basin in such a hole with water in it (fork, 2026-12-25).

The basin is an IfcSlab (USERDEFINED, POOL), the water an IfcGeographicElement (USERDEFINED, WATER). What was drawn is
kept in the pset AS_Pool on the basin, so that the depth and the water can be changed later. Its corners are those of the
water, in mm from the basin's own origin, which lies at the level of the floor round it."""

from __future__ import annotations

import json

import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.root
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation
import numpy as np
import shapely
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.curtain_wall import builder as shared

PSET = "AS_Pool"
DEFAULTS = {"depth": 600.0, "water": 200.0, "thickness": 200.0, "basin": "Betong", "water_material": "Vatten"}
BEYOND = 100.0  # mm: a hole goes this much past the faces of what it cuts


class PoolError(ValueError):
    pass


def data_of(element) -> dict | None:
    pset = ifcopenshell.util.element.get_pset(element, PSET) or {}
    try:
        data = json.loads(pset.get("Data") or "")
    except ValueError:
        return None
    return {**DEFAULTS, **data} if isinstance(data, dict) and data.get("points") else None


def water_of(basin):
    for element in tool.Ifc.get().by_type("IfcGeographicElement"):
        if ifcopenshell.util.element.get_pset(element, PSET, "Pool") == basin.GlobalId:
            return element
    return None


def check(data: dict) -> None:
    outline = shapely.Polygon(data["points"])
    if not outline.is_valid or outline.area < 10000:
        raise PoolError("The outline crosses itself or is too small")
    if data["thickness"] < 10 or data["depth"] < 50:
        raise PoolError("The basin needs a thickness of 10 mm and a depth of 50 mm at least")
    if not 0 <= data["water"] < data["depth"]:
        raise PoolError(f"The water lies between the floor and the bottom: less than {data['depth']:.0f} mm down")


def _ring(polygon) -> list[tuple[float, float]]:
    return [tuple(p) for p in shapely.geometry.polygon.orient(polygon).exterior.coords[:-1]]


def layered(element) -> bool:
    return tool.Model.get_usage_type(element) == "LAYER3"


def outline_of(obj) -> shapely.Geometry:
    """The object seen from above, in metres."""
    mesh = obj.data
    points = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", points)
    points = points.reshape(-1, 3) @ np.array(obj.matrix_world.to_3x3()).T + np.array(obj.matrix_world.translation)
    faces = [shapely.Polygon(points[list(p.vertices), :2]) for p in mesh.polygons if len(p.vertices) > 2]
    return shapely.unary_union([f for f in faces if f.is_valid and f.area > 1e-9])


def heights_of(obj) -> tuple[float, float]:
    z = [(obj.matrix_world @ Vector(c)).z for c in obj.bound_box]
    return min(z), max(z)


def floors_under(outline: shapely.Polygon, bottom: float, top: float) -> list:
    """The floors that a hole with this outline (metres) between these heights would cut."""
    found = []
    for element in tool.Ifc.get().by_type("IfcSlab"):
        obj = tool.Ifc.get_object(element)
        if obj is None or obj.data is None or not layered(element):
            continue
        low, high = heights_of(obj)
        if low < top - 1e-4 and high > bottom + 1e-4 and outline_of(obj).intersection(outline).area > 1e-3:
            found.append(element)
    return found


def cut(element, points: list, bottom: float, top: float, name: str = "Hål"):
    """An opening through the element: corners (x, y) and heights in metres in the model."""
    ifc_file, obj = tool.Ifc.get(), tool.Ifc.get_object(element)
    if tool.Ifc.is_moved(obj):
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    shapes = shared.Shapes(ifc_file, shared.Materials(ifc_file, body), body)
    ring = _ring(shapely.Polygon(points))
    (x0, y0), unit = ring[0], shapes.mm * 1000
    curve = shapes.builder.polyline([((x - x0) * unit, (y - y0) * unit) for x, y in ring], closed=True)
    solid = shapes.builder.extrude(shapes.builder.profile(curve), (top - bottom) * unit)
    opening = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class="IfcOpeningElement", predefined_type="OPENING", name=name
    )
    ifcopenshell.api.feature.add_feature(ifc_file, feature=opening, element=element)
    shape = shapes.builder.get_representation(body, [solid])
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=opening, representation=shape)
    # heights and places in the file are not always those in Blender, when the project has a false origin
    matrix = np.array(tool.Surveyor.get_absolute_matrix(obj)) @ np.array(
        obj.matrix_world.inverted() @ Matrix.Translation((x0, y0, bottom))
    )
    ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=opening, matrix=matrix, is_si=True)
    recut(element)
    return opening


def recut(element) -> None:
    obj = tool.Ifc.get_object(element)
    shape = tool.Geometry.get_representation_by_context(element, tool.Geometry.get_active_representation_context(obj))
    tool.Geometry.recut_host(obj, shape)


def holes_of(element) -> list:
    """Openings that nothing stands in."""
    return [r.RelatedOpeningElement for r in element.HasOpenings or () if not r.RelatedOpeningElement.HasFillings]


class Maker(cabinets.Maker):
    def __init__(self):
        super().__init__({})

    def element(self, name: str, matrix: Matrix, container, water: bool):
        ifc_class = "IfcSlab" if not water else "IfcBuildingElementProxy" if self.ifc2x3 else "IfcGeographicElement"
        element, obj = self._element(name, matrix, container, ifc_class)
        if hasattr(element, "PredefinedType"):
            element.PredefinedType = "USERDEFINED"
        element.ObjectType = "WATER" if water else "POOL"
        return element, obj

    def shape(self, element, solids: list, material: str) -> None:
        """solids: (outer ring, inner ring or None, bottom, height) in mm"""
        mm, make, items = self.shapes.mm, self.shapes.builder, []
        for outer, inner, bottom, height in solids:
            curve = lambda ring: make.polyline([(x * mm, y * mm) for x, y in ring], closed=True)
            profile = make.profile(curve(outer), inner_curves=[curve(inner)] if inner else ())
            item = make.extrude(profile, height * mm, position=(0.0, 0.0, bottom * mm))
            ifcopenshell.api.style.assign_item_style(self.file, item=item, style=self.materials.get(material)[1])
            items.append(item)
        self.names = {material: material}
        if ifcopenshell.util.element.get_material(element, should_inherit=False) is None:
            self._set_materials(element, [material])
        tool.Model.replace_object_ifc_representation(
            self.body, tool.Ifc.get_object(element), make.get_representation(self.body, items)
        )


def create(points: list, level: float, container, settings: dict):
    """A pool with these corners (x, y) and its floor at this height, all in metres in the model."""
    ring = _ring(shapely.Polygon(points))
    corner = ring[0]
    data = {**DEFAULTS, **settings}
    data["points"] = [[round((x - corner[0]) * 1000, 1), round((y - corner[1]) * 1000, 1)] for x, y in ring]
    check(data)
    maker, matrix = Maker(), Matrix.Translation((*corner, level))
    basin, _obj = maker.element("Bassäng", matrix, container, False)
    water, _obj = maker.element("Vatten", matrix, container, True)
    shared._set_pset(maker.file, water, PSET, {"Pool": maker.file.createIfcText(basin.GlobalId)})
    return rebuild(basin, data, maker)


def rebuild(basin, data: dict, maker: Maker | None = None):
    """Basin, water and the hole in the floor again. Raises PoolError before anything is changed."""
    check(data)
    maker = maker or Maker()
    inside = shapely.Polygon(data["points"])
    outside = inside.buffer(data["thickness"], join_style="mitre")
    depth, thickness, water = data["depth"], data["thickness"], data["water"]
    inner, outer = _ring(inside), _ring(outside)
    maker.shape(basin, [(outer, None, -depth - thickness, thickness), (outer, inner, -depth, depth)], data["basin"])
    obj = tool.Ifc.get_object(basin)
    if (sheet := water_of(basin)) is not None:
        sheet_obj = tool.Ifc.get_object(sheet)
        sheet_obj.matrix_world = obj.matrix_world
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=sheet_obj)
        maker.shape(sheet, [(inner, None, -depth, depth - water)], data["water_material"])
    kept = {k: v for k, v in data.items() if k in DEFAULTS or k == "points"}
    text = maker.file.createIfcText(json.dumps(kept, ensure_ascii=False))
    shared._set_pset(maker.file, basin, PSET, {"Data": text})
    _cut_floors(basin, outer, depth + thickness)
    return basin


def _cut_floors(basin, outer: list, deep: float) -> None:
    ifc_file, obj, hosts = tool.Ifc.get(), tool.Ifc.get_object(basin), set()
    for opening in ifc_file.by_type("IfcOpeningElement"):
        if ifcopenshell.util.element.get_pset(opening, PSET, "Pool") == basin.GlobalId:
            hosts.update(r.RelatingBuildingElement for r in opening.VoidsElements)
            ifcopenshell.api.feature.remove_feature(ifc_file, feature=opening)
    points = [tuple((obj.matrix_world @ Vector((x / 1000, y / 1000, 0)))[:2]) for x, y in outer]
    level = obj.matrix_world.translation.z
    bottom, top = level - (deep + BEYOND) / 1000, level + BEYOND / 1000
    floors = floors_under(shapely.Polygon(points), level - deep / 1000, level + 0.001)
    for floor in floors:
        opening = cut(floor, points, bottom, top, "Bassäng")
        shared._set_pset(ifc_file, opening, PSET, {"Pool": ifc_file.createIfcText(basin.GlobalId)})
    for host in hosts.difference(floors):
        recut(host)
