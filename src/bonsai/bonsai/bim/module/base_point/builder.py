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

"""The base point in the project: one IfcBuildingElementProxy in the site, and nothing that belongs to the building.

What it shows is kept in the pset AS_BasePoint, so that other programs can read it and the tool can change it."""

import math

import bpy
import ifcopenshell.api.georeference
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.unit
from mathutils import Matrix

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.base_point import logic
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.curtain_wall import builder as shared

PSET = "AS_BasePoint"
NAME = "Modellpaj"
LETTERS = "Modellpaj text"

shared.MATERIALS.setdefault(LETTERS, ((0.97, 0.97, 0.97), 0.0))
for _letter, (_about, _eighth, _colour) in logic.DISCIPLINES.items():
    shared.MATERIALS.setdefault(f"{NAME} {_letter}", (_colour, 0.0))


class BasePointError(ValueError):
    pass


def data_of(element) -> dict | None:
    if element is None or not element.is_a("IfcBuildingElementProxy"):
        return None
    return ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)


def existing():
    return next((e for e in tool.Ifc.get().by_type("IfcBuildingElementProxy") if data_of(e)), None)


def north() -> float:
    """Degrees, anticlockwise from the model's y axis. Of the map when the project has one."""
    ifc_file = tool.Ifc.get()
    if ifcopenshell.util.geolocation.get_helmert_transformation_parameters(ifc_file):
        return ifcopenshell.util.geolocation.get_grid_north(ifc_file)
    return ifcopenshell.util.geolocation.get_true_north(ifc_file)


def on_the_map() -> tuple[float, float, float] | None:
    """East, north and height of the origin in metres, when the project says so."""
    ifc_file = tool.Ifc.get()
    found = ifcopenshell.util.geolocation.get_helmert_transformation_parameters(ifc_file)
    if not found:
        return None
    place = ifcopenshell.util.geolocation.auto_xyz2enh(ifc_file, 0.0, 0.0, 0.0)
    crs = ifc_file.by_type("IfcProjectedCRS") if ifc_file.schema != "IFC2X3" else ()
    of_map = getattr(crs[0], "MapUnit", None) if crs else None
    scale = (
        ifcopenshell.util.unit.get_unit_scale(of_map)
        if of_map
        else ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    )
    return tuple(c * scale for c in place)


def system() -> str:
    """The name of the map system, as EPSG:3011. Empty when the project has none."""
    ifc_file = tool.Ifc.get()
    if ifc_file.schema == "IFC2X3":
        project = ifc_file.by_type("IfcProject")[0]
        return ifcopenshell.util.element.get_pset(project, "ePSet_ProjectedCRS", "Name") or ""
    return next((crs.Name or "" for crs in ifc_file.by_type("IfcProjectedCRS")), "")


def set_on_the_map(name: str, east: float, north_: float, height: float, turned: float) -> None:
    """Say where the origin is, in metres, and how far the north is turned. Nothing in the model is moved."""
    ifc_file, had = tool.Ifc.get(), on_the_map() is not None
    contexts = ifc_file.by_type("IfcGeometricRepresentationContext", include_subtypes=False)
    known = any(c.TrueNorth for c in contexts)
    same = had and abs(ifcopenshell.util.geolocation.get_true_north(ifc_file) - north()) < 1e-4
    ifcopenshell.api.georeference.add_georeferencing(ifc_file)  # does nothing when it is there
    of_map = None
    if ifc_file.schema != "IFC2X3":
        of_map = ifc_file.by_type("IfcProjectedCRS")[0].MapUnit
    unit = ifcopenshell.util.unit
    scale = unit.get_unit_scale(of_map) if of_map else unit.calculate_unit_scale(ifc_file)
    abscissa, ordinate = ifcopenshell.util.geolocation.angle2xaxis(turned)
    ifcopenshell.api.georeference.edit_georeferencing(
        ifc_file,
        projected_crs={"Name": name},
        coordinate_operation={
            "Eastings": round(east / scale, 6),
            "Northings": round(north_ / scale, 6),
            "OrthogonalHeight": round(height / scale, 6),
            "XAxisAbscissa": abscissa,
            "XAxisOrdinate": ordinate,
        },
    )
    if not known or same:  # for programs that do not read the map. One that was set apart is left alone
        ifcopenshell.api.georeference.edit_true_north(ifc_file, true_north=turned)
    tool.Georeference.set_model_origin()


def _rings(text: str) -> tuple[list, float, float]:
    """(rings, width, height) of a text in Blender's own letters, its middle in the origin."""
    curve = bpy.data.curves.new("Base Point", "FONT")
    curve.body, curve.size, curve.fill_mode, curve.resolution_u = text, 1.0, "NONE", 3
    obj = bpy.data.objects.new("Base Point", curve)
    try:
        mesh = obj.to_mesh()
        points, after = [(v.co.x, v.co.y) for v in mesh.vertices], {}
        for a, b in (e.vertices for e in mesh.edges):
            after.setdefault(a, []).append(b)
            after.setdefault(b, []).append(a)
        rings, seen = [], set()
        for start in after:
            if start in seen:
                continue
            ring, at, before = [], start, None
            while at not in seen:
                seen.add(at)
                ring.append(points[at])
                at, before = next((n for n in after[at] if n != before and n not in seen), start), at
            if len(ring) > 2:
                rings.append(ring)
        obj.to_mesh_clear()
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.curves.remove(curve)
    xs, ys = ([p[i] for ring in rings for p in ring] for i in (0, 1))
    x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return [[(a - x, b - y) for a, b in ring] for ring in rings], max(xs) - min(xs), max(ys) - min(ys)


class Maker(cabinets.Maker):
    def __init__(self):
        super().__init__({})

    def solid(self, outer: list, holes: list, bottom: float, height: float, material: str):
        mm, make = self.shapes.mm, self.shapes.builder
        curve = lambda ring: make.polyline([(x * mm, y * mm) for x, y in ring], closed=True)
        profile = make.profile(curve(outer), inner_curves=[curve(hole) for hole in holes])
        item = make.extrude(profile, height * mm, position=(0.0, 0.0, bottom * mm))
        ifcopenshell.api.style.assign_item_style(self.file, item=item, style=self.materials.get(material)[1])
        return item

    def shape(self, letter: str, date: str, place):
        items = [self.solid(logic.outline(letter), [], -logic.DEEP, logic.DEEP, f"{NAME} {letter}")]
        for text, away, height in logic.lines(letter, date, place):
            rings, _width, high = _rings(text)
            size = height / high
            set_out = [[logic.set_out(letter, x * size, y * size, away) for x, y in ring] for ring in rings]
            items += [self.solid(outer, holes, 0.0, logic.RAISED, LETTERS) for outer, holes in logic.nested(set_out)]
        return self.shapes.builder.get_representation(self.body, items)


def put(letter: str, date: str):
    """The project's base point: made, or changed when there is one."""
    ifc_file = tool.Ifc.get()
    sites = ifc_file.by_type("IfcSite")
    if not sites:
        raise BasePointError("The project has no site to put it in")
    maker, turned, place = Maker(), float(north()), on_the_map()
    matrix = Matrix.Rotation(math.radians(turned), 4, "Z")
    name = f"{NAME} {letter}"
    if element := existing():
        obj = tool.Ifc.get_object(element)
        obj.matrix_world = matrix
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        element.Name = name
        tool.Root.set_object_name(obj, element)
    else:
        element, obj = maker._element(name, matrix, sites[0], "IfcBuildingElementProxy")
    element.ObjectType = NAME
    if hasattr(element, "PredefinedType"):
        element.PredefinedType = "USERDEFINED"
    maker.names = {"slice": name, "letters": LETTERS}
    maker._set_materials(element, ["slice", "letters"])
    tool.Model.replace_object_ifc_representation(maker.body, obj, maker.shape(letter, date, place))
    data = {"Discipline": letter, "Date": date, "North": float(round(turned, 6))}
    if place:
        data |= {k: round(v, 4) for k, v in zip(("Easting", "Northing", "Height"), place)}
    shared._set_pset(ifc_file, element, PSET, data)
    return element
