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
"""Terrain: from the drawn lines (logic.py) to IFC and Blender (fork, 2026-12-24).

The ground is one IfcGeographicElement (TERRAIN) on the site, its water another. What the user drew is kept in the pset
AS_Terrain on the ground, so it can be changed later. Plants strewn on it point back to it with the same pset."""

from __future__ import annotations

import json

import bpy
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.style
import ifcopenshell.util.element
import numpy as np
import shapely
from mathutils import Matrix

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.terrain import logic

PSET = "AS_Terrain"
BUILDING = ("IfcWall", "IfcSlab", "IfcFooting", "IfcColumn", "IfcRoof", "IfcCurtainWall", "IfcStair", "IfcStairFlight")


def data_of(element) -> dict | None:
    """What the user drew, for a terrain made with this tool."""
    text = element is not None and ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return dict(logic.DEFAULTS, **data) if isinstance(data, dict) and "size" in data else None


def _parts(terrain, role: str) -> list:
    """Water or plants that belong to a terrain."""
    out = []
    file = tool.Ifc.get()
    for pset in file.by_type("IfcPropertySet"):
        if pset.Name != PSET:
            continue
        values = {p.Name: p.NominalValue.wrappedValue for p in pset.HasProperties if p.is_a("IfcPropertySingleValue")
                  and p.NominalValue}  # fmt: skip
        if values.get("Terrain") == terrain.GlobalId and values.get("Role") == role:
            for rel in getattr(pset, "DefinesOccurrence", None) or getattr(pset, "PropertyDefinitionOf", ()):
                out += [e for e in rel.RelatedObjects if e.is_a("IfcElement")]
    return out


def terrains() -> list:
    file = tool.Ifc.get()
    names = ("IfcBuildingElementProxy",) if file.schema == "IFC2X3" else ("IfcGeographicElement",)
    return [e for name in names for e in file.by_type(name) if data_of(e)]


class Maker(cabinets.Maker):
    def __init__(self):
        super().__init__({})
        self.site = next(iter(self.file.by_type("IfcSite")), None)

    def element(self, name: str, matrix: Matrix, kind: str):
        ifc_class = "IfcBuildingElementProxy" if self.ifc2x3 else "IfcGeographicElement"
        element, obj = self._element(name, matrix, self.site or tool.Root.get_default_container(), ifc_class)
        if self.ifc2x3 or (kind != "TERRAIN"):
            if not self.ifc2x3:
                element.PredefinedType = "USERDEFINED"
            element.ObjectType = kind
        else:
            element.PredefinedType = kind
        return element, obj

    def shape(self, element, meshes: dict) -> None:
        """{material: (corners in mm, triangles)} as the element's body, an item per material."""
        mm, items = self.shapes.mm, []
        old = ifcopenshell.util.element.get_material(element, should_inherit=False)
        if old is not None:
            ifcopenshell.api.material.unassign_material(self.file, products=[element])
        self.names = {name: name for name in meshes}
        self._set_materials(element, list(meshes))
        for name, (points, triangles) in meshes.items():
            points = (np.round(points, 1) * mm).tolist()
            triangles = triangles.tolist()
            if self.ifc2x3:
                corners = [self.file.createIfcCartesianPoint(p) for p in points]
                loops = [self.file.createIfcPolyLoop([corners[i] for i in t]) for t in triangles]
                faces = [self.file.createIfcFace([self.file.createIfcFaceOuterBound(loop, True)]) for loop in loops]
                item = self.file.createIfcFaceBasedSurfaceModel([self.file.createIfcConnectedFaceSet(faces)])
            else:
                item = self.shapes.builder.triangulated_face_set(points, triangles)
                item.Closed = False
            ifcopenshell.api.style.assign_item_style(self.file, item=item, style=self.materials.get(name)[1])
            items.append(item)
        kind = "SurfaceModel" if self.ifc2x3 else "Tessellation"
        representation = self.shapes.builder.get_representation(self.body, items, kind)
        tool.Model.replace_object_ifc_representation(self.body, tool.Ifc.get_object(element), representation)


def _write(element, values: dict) -> None:
    file = tool.Ifc.get()
    shared._set_pset(file, element, PSET, {k: file.createIfcText(v) for k, v in values.items()})


def create(corner, data: dict, name: str = "Mark"):
    """A new terrain with its lower left corner at (x, y), metres in the model."""
    logic.check(data)
    maker = Maker()
    element, _ = maker.element(name, Matrix.Translation((corner[0], corner[1], 0.0)), "TERRAIN")
    return rebuild(element, data, maker)


def rebuild(element, data: dict, maker: Maker | None = None):
    """Work out the ground and its water again. Raises logic.TerrainError before anything is changed."""
    ground = logic.Ground(data)
    body, water = ground.body(), ground.water()
    maker = maker or Maker()
    maker.shape(element, body)
    kept = {k: v for k, v in data.items() if k in logic.DEFAULTS}
    _write(element, {"Data": json.dumps(kept, ensure_ascii=False)})
    old = _parts(element, "WATER")
    if water:
        matrix = tool.Ifc.get_object(element).matrix_world.copy()
        if old:
            sheet = old[0]
            tool.Ifc.get_object(sheet).matrix_world = matrix
            bonsai.core.geometry.edit_object_placement(
                tool.Ifc, tool.Geometry, tool.Surveyor, obj=tool.Ifc.get_object(sheet)
            )
        else:
            sheet, _ = maker.element("Vatten", matrix, "WATER")
            _write(sheet, {"Terrain": element.GlobalId, "Role": "WATER"})
        maker.shape(sheet, water)
    else:
        remove(old)
    return element


def remove(elements: list) -> None:
    for element in elements:
        if obj := tool.Ifc.get_object(element):
            tool.Geometry.delete_ifc_object(obj)


def ground_of(element) -> logic.Ground:
    return logic.Ground(data_of(element))


# ---------------------------------------------------------------- the building


def _world(obj) -> tuple[np.ndarray, np.ndarray]:
    mesh = obj.data
    points = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", points)
    mesh.calc_loop_triangles()
    tris = np.empty(len(mesh.loop_triangles) * 3, np.int32)
    mesh.loop_triangles.foreach_get("vertices", tris)
    matrix = np.array(obj.matrix_world)
    return points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3], tris.reshape(-1, 3)


def building_shapes(terrain) -> list[tuple]:
    """(plan outline, bottom, top, IFC class) of every part of the building over the terrain, in the terrain's own mm."""
    inverse = np.array(tool.Ifc.get_object(terrain).matrix_world.inverted())
    frame, out = shapely.box(0, 0, *data_of(terrain)["size"]), []
    for ifc_class in BUILDING:
        for element in tool.Ifc.get().by_type(ifc_class):
            obj = tool.Ifc.get_object(element)
            if not isinstance(obj, bpy.types.Object) or obj.type != "MESH" or not len(obj.data.polygons):
                continue
            points, tris = _world(obj)
            points = (points @ inverse[:3, :3].T + inverse[:3, 3]) * 1000
            flat = points[tris][:, :, :2]
            area = np.abs((flat[:, 1, 0] - flat[:, 0, 0]) * (flat[:, 2, 1] - flat[:, 0, 1])
                          - (flat[:, 1, 1] - flat[:, 0, 1]) * (flat[:, 2, 0] - flat[:, 0, 0]))  # fmt: skip
            if not (area > 1).any():
                continue
            shape = shapely.union_all(shapely.polygons(flat[area > 1]), grid_size=0.1)
            if shape.intersects(frame):
                out.append((shape, float(points[:, 2].min()), float(points[:, 2].max()), ifc_class))
    return out


def cuts_for_building(terrain) -> list[dict]:
    """The ground goes in under every floor and wall instead of up through them. Only where it reaches them."""
    ground = logic.Ground(dict(data_of(terrain), cuts=[]))
    out = []
    for shape, low, _, ifc_class in building_shapes(terrain):
        if ifc_class not in ("IfcSlab", "IfcFooting", "IfcWall"):
            continue
        reach = low + 1 if ifc_class == "IfcWall" else low - 20  # a wall that stands on the ground is left alone
        inside = shape.intersection(shapely.box(0, 0, *ground.data["size"]))
        for polygon in shapely.get_parts(inside):
            if polygon.geom_type != "Polygon" or polygon.area < 1e4:
                continue
            x0, y0, x1, y1 = polygon.bounds
            step = max(250.0, (x1 - x0) / 60, (y1 - y0) / 60)
            gx, gy = np.meshgrid(np.arange(x0, x1 + step, step), np.arange(y0, y1 + step, step))
            grid = np.column_stack((gx.ravel(), gy.ravel()))
            grid = np.vstack((grid[shapely.intersects(polygon, shapely.points(grid))], polygon.exterior.coords[:]))
            if (ground.heights(grid) > reach).any():
                polygon = polygon.simplify(5.0)
                out.append(
                    {
                        "points": [[round(c, 1) for c in p] for p in polygon.exterior.coords[:-1]],
                        "holes": [[[round(c, 1) for c in p] for p in r.coords[:-1]] for r in polygon.interiors],
                        "level": round(low - 20, 1),
                    }
                )
    return out


# ---------------------------------------------------------------- nature


def plants_on(terrain, kind: str | None = None) -> list:
    from bonsai.bim.module.furniture import builder as furniture

    found = _parts(terrain, "PLANT")
    if kind:
        found = [e for e in found
                 if (furniture.data_of(ifcopenshell.util.element.get_type(e)) or {}).get("kind") == kind]  # fmt: skip
    return found


def views() -> list[tuple]:
    """(where, direction, half angle or None) in the world, of the scene's cameras: photos, elevations and sections."""
    out = []
    for obj in bpy.context.scene.objects:
        if obj.type != "CAMERA":
            continue
        half = None if obj.data.type == "ORTHO" else obj.data.angle_x / 2
        if half is not None and obj.data.sensor_fit == "VERTICAL":
            half = np.arctan(np.tan(obj.data.angle_y / 2) * 4 / 3)  # its width follows the picture: 4:3
        out.append((np.array(obj.matrix_world.translation), -np.array(obj.matrix_world.col[2])[:3], half))
    return out


def height_at(point) -> float | None:
    """The ground's height (metres) at a place in plan, None outside every terrain of this file."""
    for terrain in terrains():
        obj = tool.Ifc.get_object(terrain)
        if obj is None:
            continue
        ground, matrix = ground_of(terrain), np.array(obj.matrix_world)
        x, y = (np.linalg.inv(matrix) @ (point[0], point[1], 0.0, 1.0))[:2] * 1000
        if 0 <= x <= ground.data["size"][0] and 0 <= y <= ground.data["size"][1]:
            z = float(ground.standing(np.array([[x, y]]))[0])
            return float((matrix @ (x / 1000, y / 1000, z / 1000, 1.0))[2])
    return None


def sunk(kind: str | None, height: float) -> float:
    """How deep a piece stands in the ground (mm), so that no root or stone hangs over a slope."""
    if kind == "PERSON":
        return 0.0
    return height * 0.3 if kind in ("BOULDER", "ROCK_LEDGE") else min(120.0, height * 0.06)


def strew(terrain, kind: str, count: int, size: tuple, spread: float, spacing: float, where: str, steepest: float,
          clear_of: float, seed: int, materials: dict, open_views: bool = False) -> list:  # fmt: skip
    """Plants of one kind over the terrain, in three sizes so that they do not look the same but share their shapes."""
    from bonsai.bim.module.furniture import builder as furniture

    ground = ground_of(terrain)
    matrix = tool.Ifc.get_object(terrain).matrix_world.copy()
    inverse = np.array(matrix.inverted())
    house = shapely.union_all([s[0] for s in building_shapes(terrain)], grid_size=0.1)
    taken = []
    for other in plants_on(terrain):
        data = furniture.data_of(ifcopenshell.util.element.get_type(other)) or {}
        if data.get("kind") == kind:
            at = np.array(tool.Ifc.get_object(other).matrix_world.translation)
            taken.append((inverse[:3, :3] @ at + inverse[:3, 3])[:2] * 1000)
    free = None
    if open_views:
        local = [
            {
                "at": (inverse[:3, :3] @ at + inverse[:3, 3])[:2] * 1000,
                "towards": (inverse[:3, :3] @ ahead)[:2],
                "half": half,
            }
            for at, ahead, half in views()
        ]
        free = logic.sight(house, local, size[2])
    places = logic.scatter(ground, count, spacing, where, steepest, house, clear_of, seed, taken, free)
    if not len(places):
        return []
    maker = furniture.Maker(materials)
    w, d, h = size
    types = [
        maker.piece_type(kind, *(round(v * f / 10) * 10.0 for v in (w, d, h)), 0.0, False)
        for f in dict.fromkeys((1.0, 1 - spread, 1 + spread))
    ]
    depths = [furniture.data_of(t)["depth"] for t in types]
    sinks = [sunk(kind, furniture.data_of(t)["height"]) for t in types]
    heights = ground.standing(places)
    dice = np.random.default_rng(seed + 11)
    site = Maker().site or tool.Root.get_default_container()
    file = tool.Ifc.get()
    out = []
    for i, ((x, y), z) in enumerate(zip(places, heights)):
        k = int(dice.integers(len(types)))
        turn = Matrix.Rotation(float(dice.random()) * 6.2832, 4, "Z")
        at = matrix @ Matrix.Translation((x / 1000, y / 1000, (z - sinks[k]) / 1000)) @ turn
        at = at @ Matrix.Translation((0.0, depths[k] / 2000, 0.0))  # its origin is behind its middle
        element = maker.cabinet(types[k], at, site, maker.occurrence_class(kind, False))
        out.append(element)
    # one property set for them all: hundreds of plants must not make the file heavy
    _write(out[0], {"Terrain": terrain.GlobalId, "Role": "PLANT"})
    if len(out) > 1:
        pset = file.by_id(ifcopenshell.util.element.get_pset(out[0], PSET)["id"])
        ifcopenshell.api.pset.assign_pset(file, products=out[1:], pset=pset)
    return out


def settle(terrain, elements: list) -> int:
    """Put plants and other things down on the ground, where they stand now."""
    from bonsai.bim.module.furniture import builder as furniture

    ground, matrix = ground_of(terrain), np.array(tool.Ifc.get_object(terrain).matrix_world)
    inverse, moved = np.linalg.inv(matrix), 0
    w, d = ground.data["size"]
    for element in elements:
        obj = tool.Ifc.get_object(element)
        if obj is None:
            continue
        data = furniture.data_of(ifcopenshell.util.element.get_type(element) or element) or {}
        middle = np.array(obj.matrix_world) @ (0, -data.get("depth", 0.0) / 2000, 0, 1)
        x, y = (inverse @ middle)[:2] * 1000
        if not (0 <= x <= w and 0 <= y <= d):
            continue
        h = data.get("height", 0.0)
        sink = sunk(data.get("kind"), h)
        z = (matrix @ (x / 1000, y / 1000, (float(ground.standing(np.array([[x, y]]))[0]) - sink) / 1000, 1))[2]
        if abs(obj.matrix_world.translation.z - z) > 0.001:
            obj.matrix_world.translation.z = z
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
            moved += 1
    return moved
