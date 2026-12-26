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

"""Town plans in IFC (fork, 2026-12-26).

A block is one IfcBuildingElementProxy with its buildings and its garden; whole blocks of the same pattern share a type.
Ground, parks and the sea are IfcGeographicElements, roads and railways IfcCivilElements (IFC2X3 knows neither: proxies).
What was drawn is kept in the pset AS_Town, in metres in the element's own frame."""

from __future__ import annotations

import json

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.util.element
import numpy as np
import shapely
from mathutils import Matrix
from shapely.affinity import affine_transform, translate

import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.town import logic
from bonsai.bim.module.town.logic import TownError

PSET = "AS_Town"
COLOURS = {
    "Kvartershus": (0.86, 0.80, 0.70),
    "Stadshus äldre": (0.45, 0.36, 0.30),
    "Kvarterspark": (0.60, 0.68, 0.48),
    "Stadsmark": (0.93, 0.90, 0.83),
    "Gata": (0.97, 0.95, 0.90),
    "Järnväg": (0.35, 0.33, 0.32),
    "Park": (0.45, 0.58, 0.38),
    "Trädkronor": (0.30, 0.46, 0.27),
    **{f"Hav {i + 1}": (0.70 - 0.055 * i, 0.82 - 0.045 * i, 0.86 - 0.035 * i) for i in range(8)},
}
FLAT = {  # name, IFC class, object type, height over zero in metres
    "LAND": ("Stadsmark", "IfcGeographicElement", "LAND", -0.4),
    "ROAD": ("Gata", "IfcCivilElement", "ROAD", 0.5),
    "RAILWAY": ("Järnväg", "IfcCivilElement", "RAILWAY", 1.0),
    "PARK": ("Park", "IfcGeographicElement", "PARK", 0.6),
    "SEA": ("Hav", "IfcGeographicElement", "WATER", -1.0),
}
for _name, _colour in COLOURS.items():
    shared.MATERIALS.setdefault(_name, (_colour, 0.0))


def data_of(element) -> dict | None:
    """What was drawn: {"role": BLOCK or one of FLAT, ...}. A block of a type has it from the type."""
    text = element is not None and ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and "role" in data else None


def _rings(shape) -> list:
    return [[[round(x, 3), round(y, 3)] for x, y in ring.coords[:-1]] for ring in (shape.exterior, *shape.interiors)]


def outline_of(data: dict) -> shapely.Polygon:
    return shapely.Polygon(data["outline"][0], data["outline"][1:])


def in_world(element, shape) -> shapely.Geometry:
    m = tool.Ifc.get_object(element).matrix_world
    return affine_transform(shape, [m[0][0], m[0][1], m[1][0], m[1][1], m[0][3], m[1][3]])


def blocks() -> list[tuple]:
    """(element, data) of every block in the project."""
    if not (ifc_file := tool.Ifc.get()):
        return []
    known, out = {}, []
    for element in ifc_file.by_type("IfcBuildingElementProxy"):
        kind = ifcopenshell.util.element.get_type(element)
        if kind is not None:
            if kind.id() not in known:
                known[kind.id()] = data_of(kind)
            data = known[kind.id()]
        else:
            data = data_of(element)
        if data and data["role"] == "BLOCK" and tool.Ifc.get_object(element):
            out.append((element, data))
    return out


class Maker(cabinets.Maker):
    def __init__(self):
        super().__init__({})
        self.types = None
        self.waiting = []  # (element, representation, materials) of blocks that get their shapes together
        self.container = tool.Root.get_default_container() or next(iter(self.file.by_type("IfcSite")), None)

    # ------------------------------------------------ shapes

    def _prism(self, shape, z0: float, z1: float, material: str):
        """A polygon in metres, with its holes, from z0 up to z1."""
        curves = [self.shapes._curve([(x * 1000, y * 1000) for x, y in ring]) for ring in _rings(shape)]
        profile = self.shapes.builder.profile(curves[0], inner_curves=curves[1:])
        mm = self.shapes.mm * 1000
        item = self.shapes.builder.extrude(profile, (z1 - z0) * mm, position=(0.0, 0.0, z0 * mm))
        ifcopenshell.api.style.assign_item_style(self.file, item=item, style=self.materials.get(material)[1])
        return item

    def _block_shape(self, data: dict):
        """(representation, materials)"""
        outline = outline_of(data)
        whole = logic.cut_corners(outline, data["corner"])
        built = logic.buildings(outline, data["pattern"], data["depth"], data["corner"])
        items = [self._prism(p, 0.0, data["height"], data["material"]) for p in built]
        used = [data["material"]] if items else []
        for p in logic.parts(whole.difference(shapely.union_all(built))) if data["pattern"] != "SOLID" else ():
            items.append(self._prism(p, 0.0, logic.GARDEN, "Kvarterspark"))
            used = [*used, "Kvarterspark"] if "Kvarterspark" not in used else used
        return self.shapes.builder.get_representation(self.body, items), used

    def _mesh(self, points, triangles, material: str):
        points = (np.asarray(points, float) * 1000 * self.shapes.mm).tolist()
        triangles = np.asarray(triangles, int).tolist()
        if self.ifc2x3:
            corners = [self.file.createIfcCartesianPoint(p) for p in points]
            loops = [self.file.createIfcPolyLoop([corners[i] for i in t]) for t in triangles]
            faces = [self.file.createIfcFace([self.file.createIfcFaceOuterBound(loop, True)]) for loop in loops]
            item = self.file.createIfcFaceBasedSurfaceModel([self.file.createIfcConnectedFaceSet(faces)])
        else:
            item = self.shapes.builder.triangulated_face_set(points, triangles)
            item.Closed = False
        ifcopenshell.api.style.assign_item_style(self.file, item=item, style=self.materials.get(material)[1])
        return item

    def give_shape(self, element, representation, used: list) -> None:
        old = ifcopenshell.util.element.get_material(element, should_inherit=False)
        if old is not None:
            ifcopenshell.api.material.unassign_material(self.file, products=[element])
        self.names = {name: name for name in used}
        self._set_materials(element, used)
        tool.Model.replace_object_ifc_representation(self.body, tool.Ifc.get_object(element), representation)

    def write(self, element, data: dict) -> None:
        text = self.file.createIfcText(json.dumps(data, ensure_ascii=False))
        shared._set_pset(self.file, element, PSET, {"Data": text})

    # ------------------------------------------------ blocks

    def block_type(self, data: dict):
        """The shared type of whole blocks that are alike, made if the project has none."""
        if self.types is None:
            self.types = [(t, data_of(t)) for t in self.file.by_type("IfcBuildingElementProxyType")]
        for found, its in self.types:
            if its == data:
                return found
        width = max(p[0] for p in data["outline"][0]) * 2
        title = f"Kvarter {logic.PATTERNS[data['pattern']][1]} {width:.0f} m, h {data['height']:g} m"
        title = shared.free_name(self.file, "IfcBuildingElementProxyType", title)
        element = ifcopenshell.api.root.create_entity(self.file, ifc_class="IfcBuildingElementProxyType", name=title)
        if hasattr(element, "PredefinedType"):
            element.PredefinedType = "USERDEFINED"
        element.ElementType = "BLOCK"
        obj = bpy.data.objects.new(title, bpy.data.meshes.new(title))
        tool.Ifc.link(element, obj)
        tool.Root.set_object_name(obj, element)
        tool.Collector.assign(obj, should_clean_users_collection=True)
        self.give_shape(element, *self._block_shape(data))
        self.write(element, data)
        self.types.append((element, data))
        return element

    def whole_block(self, matrix: Matrix, data: dict):
        return self.cabinet(self.block_type(data), matrix, self.container, "IfcBuildingElementProxy")

    def own_block(self, outline, data: dict, turn: float, name: str):
        """A block with a shape of its own: cut by a road, or irregular from the start. The outline is in the world."""
        middle = outline.centroid
        c, s = np.cos(-turn), np.sin(-turn)
        flat = affine_transform(translate(outline, -middle.x, -middle.y), [c, -s, s, c, 0, 0])
        data = {**data, "outline": _rings(flat)}
        matrix = Matrix.Translation((middle.x, middle.y, 0.0)) @ Matrix.Rotation(turn, 4, "Z")
        element, _obj = self._element(name, matrix, None, "IfcBuildingElementProxy")
        element.ObjectType = "BLOCK"
        self.write(element, data)
        self.waiting.append((element, *self._block_shape(data)))
        return element

    def finish(self) -> None:
        """Storey, materials and shapes of all blocks with a shape of their own: one by one a town takes minutes."""
        if not self.waiting:
            return
        elements = [e for e, _shape, _used in self.waiting]
        if self.container is not None:
            ifcopenshell.api.spatial.assign_container(self.file, products=elements, relating_structure=self.container)
        alike: dict[tuple, list] = {}
        for element, _shape, used in self.waiting:
            alike.setdefault(tuple(used), []).append(element)
        for used, products in alike.items():
            self.names = {name: name for name in used}
            self._set_materials(products[0], list(used))
            material = ifcopenshell.util.element.get_material(products[0])
            if len(products) > 1:
                kind = "IfcMaterial" if len(used) == 1 else material.is_a()
                ifcopenshell.api.material.assign_material(
                    self.file, products=products[1:], type=kind, material=material
                )
        for element, shape, _used in self.waiting:
            ifcopenshell.api.geometry.assign_representation(self.file, product=element, representation=shape)
        with tool.Geometry.batch_host_recut():  # the empty meshes go together as well
            tool.Geometry.reimport_elements_batch({e.id(): shape for e, shape, _used in self.waiting})
        if self.container is not None:
            for element in elements:
                tool.Collector.assign(tool.Ifc.get_object(element), should_clean_users_collection=True)
        self.waiting = []

    # ------------------------------------------------ ground

    def flat(self, role: str, name: str, matrix: Matrix, data: dict, meshes: list):
        """Ground, road, park or sea. meshes: (material, points, triangles)"""
        _name, ifc_class, kind, _z = FLAT[role]
        element, _obj = self._element(
            name, matrix, self.container, "IfcBuildingElementProxy" if self.ifc2x3 else ifc_class
        )
        if hasattr(element, "PredefinedType"):
            element.PredefinedType = "USERDEFINED"
        element.ObjectType = kind
        self.give_shape(element, *self.flat_shape(meshes))
        self.write(element, {"role": role, **data})
        return element

    def flat_shape(self, meshes: list) -> tuple:
        """(representation, materials)"""
        items = [self._mesh(points, triangles, material) for material, points, triangles in meshes]
        kind = "SurfaceModel" if self.ifc2x3 else "Tessellation"
        shape = self.shapes.builder.get_representation(self.body, items, kind)
        return shape, list(dict.fromkeys(m for m, _p, _t in meshes))


# ---------------------------------------------------------------- meshes


def _sheet(shape, z: float) -> tuple[np.ndarray, np.ndarray]:
    """A polygon or several as triangles, facing up."""
    corners, faces = {}, []
    for part in logic.parts(shape):
        for triangle in shapely.get_parts(shapely.constrained_delaunay_triangles(part)):
            ring = np.array(shapely.geometry.polygon.orient(triangle).exterior.coords)[:3]
            faces.append([corners.setdefault((round(x, 3), round(y, 3)), len(corners)) for x, y in ring])
    points = np.column_stack((np.array(list(corners), float).reshape(-1, 2), np.full(len(corners), z)))
    return points, np.array([f for f in faces if len(set(f)) == 3], int).reshape(-1, 3)


def _crowns(places, z: float, width: float = 6.0) -> tuple[np.ndarray, np.ndarray]:
    """A tree as six sides with a top and a bottom: thousands of them have to be drawn."""
    turn = np.arange(6) * np.pi / 3
    one = np.vstack(
        [np.column_stack((np.cos(turn) * width / 2, np.sin(turn) * width / 2, np.full(6, 5.0))), [(0, 0, 9), (0, 0, 2)]]
    )
    faces = np.array([f for i in range(6) for f in ((i, (i + 1) % 6, 6), ((i + 1) % 6, i, 7))])
    at = np.column_stack((np.array(places, float).reshape(-1, 2), np.full(len(places), z)))
    points = (at[:, None, :] + one[None]).reshape(-1, 3)
    return points, (faces[None] + np.arange(len(places))[:, None, None] * 8).reshape(-1, 3)


# ---------------------------------------------------------------- what the user draws


def draw_blocks(points, settings: dict) -> list:
    """Fill an area with blocks. The first side that was drawn is a street front; the grid starts in its first corner.
    Blocks of an earlier area, roads and parks that are there already keep their places."""
    area, maker = logic.polygon(points), Maker()
    start, along = points[0], np.subtract(points[1], points[0])
    turn, square = float(np.arctan2(along[1], along[0])), logic.square(settings["block"])
    if np.cross((*along, 0), (*np.subtract(points[2], points[1]), 0))[2] < 0:  # drawn clockwise: the grid goes that way
        c, s = np.cos(turn), np.sin(turn)
        start = (start[0] + s * settings["block"], start[1] - c * settings["block"])
    taken = _taken(area.buffer(settings["block"]))
    data = {k: settings[k] for k in ("height", "depth", "corner")}
    data = {"role": "BLOCK", "material": "Kvartershus", **data, "outline": _rings(square)}
    out = []
    cut = settings["edge"] == "CUT"
    shapely.prepare(area)
    for (x, y), i, j in logic.grid(area, start, along, settings["block"], settings["street"], 0.01 if cut else 0.6):
        pattern = logic.mixed(i, j) if settings["pattern"] == "MIXED" else settings["pattern"]
        matrix = Matrix.Translation((x, y, 0.0)) @ Matrix.Rotation(turn, 4, "Z")
        c, s = np.cos(turn), np.sin(turn)
        outline = affine_transform(square, [c, -s, s, c, x, y])
        over = cut and area.intersection(outline).area < outline.area - 1
        if over or (taken is not None and taken.intersects(outline)):
            left = outline.intersection(area) if over else outline
            for part in logic.parts(left if taken is None else left.difference(taken)):
                if part.area >= logic.LEAST:
                    out.append(maker.own_block(part, {**data, "pattern": pattern}, turn, "Kvarter, delat"))
        else:
            out.append(maker.whole_block(matrix, {**data, "pattern": pattern}))
    if not out:
        raise TownError("No whole block has room in that area")
    maker.finish()
    return out


def draw_building(points, settings: dict):
    """One building, as a neighbour on a site plan."""
    outline, maker = logic.polygon(points), Maker()
    side = max(zip(points, [*points[1:], points[0]]), key=lambda s: np.hypot(*np.subtract(s[1][:2], s[0][:2])))
    along = np.subtract(side[1][:2], side[0][:2])
    data = {"role": "BLOCK", "pattern": "SOLID", "material": "Kvartershus", "depth": 0.0, "corner": 0.0}
    data["height"] = settings["height"]
    element = maker.own_block(outline, data, float(np.arctan2(along[1], along[0])), "Byggnad")
    element.ObjectType = "BUILDING"
    maker.finish()
    return element


def draw_old_town(points, settings: dict) -> list:
    area, maker, out = logic.polygon(points), Maker(), []
    if (taken := _taken(area)) is not None:
        area = area.difference(taken)
    data = {"role": "BLOCK", "pattern": "SOLID", "material": "Stadshus äldre", "depth": 0.0, "corner": 0.0}
    for part in logic.parts(area):
        for outline, height in logic.old_town(part, settings["quarter"], settings["lane"], settings["seed"]):
            out.append(maker.own_block(outline, {**data, "height": height}, 0.0, "Äldre kvarter"))
    if not out:
        raise TownError("The area is too small for a quarter")
    maker.finish()
    return out


def _flats(*roles) -> list[tuple]:
    out, file = [], tool.Ifc.get()
    for ifc_class in ("IfcBuildingElementProxy",) if file.schema == "IFC2X3" else {FLAT[r][1] for r in roles}:
        for element in file.by_type(ifc_class):
            data = data_of(element)
            if data and data["role"] in roles and tool.Ifc.get_object(element):
                out.append((element, data))
    return out


def _taken(area):
    """Roads, parks and blocks that lie in the area, with nothing in between."""
    shapes = [in_world(e, outline_of(d)) for e, d in blocks()]
    shapes += [in_world(e, outline_of(d)) for e, d in _flats("ROAD", "RAILWAY", "PARK", "SEA")]
    shapes = [s for s in shapes if s.intersects(area)]
    return shapely.union_all(shapes, grid_size=0.001) if shapes else None


def clear(shape) -> int:
    """Take the shape away from the blocks: the rest of each gets corners and buildings along its new sides."""
    maker, count = None, 0
    shapely.prepare(shape)
    for element, data in blocks():
        outline = in_world(element, outline_of(data))
        if not shape.intersects(outline) or shape.intersection(outline).area < 1:
            continue
        maker, count = maker or Maker(), count + 1
        obj = tool.Ifc.get_object(element)
        turn = obj.matrix_world.to_euler().z
        for part in logic.parts(outline.difference(shape)):
            if part.area >= logic.LEAST:
                name = "Kvarter, delat" if data["material"] == "Kvartershus" else element.Name
                maker.own_block(part, data, turn, name)
        tool.Geometry.delete_ifc_object(obj)
    if maker:
        maker.finish()
    return count


def draw_flat(role: str, points, settings: dict):
    """A road or railway along a line; a park, ground or the sea round an outline."""
    name, _class, _kind, z = FLAT[role]
    at = np.mean(np.array(points, float), axis=0)
    local = [tuple(p) for p in np.array(points, float) - at]
    matrix, data, meshes = Matrix.Translation((*at, 0.0)), {}, []
    if role in ("ROAD", "RAILWAY"):
        width = settings["width"] if role == "ROAD" else settings["track"]
        shape, title, trees = _road(role, local, width, settings["trees"])
        data["width"], data["trees"] = width, settings["trees"]
        data["line"] = [[round(c, 3) for c in p] for p in local]
    else:
        shape, title, trees = logic.polygon(local), name, []
        if role == "PARK" and settings["trees"]:
            trees = _park_trees(shape)
    if role == "SEA":
        shore = local[: settings["shore"]] if settings.get("shore") else local
        for i, band in enumerate(logic.bands(shape, shore)):
            points_, triangles = _sheet(band, z)
            if len(triangles):
                meshes.append((f"Hav {min(i, 7) + 1}", points_, triangles))
    else:
        ground = shape
        if role == "LAND":  # not over the sea
            for element, its in _flats("SEA"):
                ground = ground.difference(translate(in_world(element, outline_of(its)), -at[0], -at[1]))
        meshes.append((name, *_sheet(ground, z)))
    if trees:
        meshes.append(("Trädkronor", *_crowns(trees, z)))
    data["outline"] = _rings(shape)
    if role in ("ROAD", "RAILWAY", "PARK"):
        clear(translate(shape, *at))
    return Maker().flat(role, title, matrix, data, meshes)


def _road(role: str, line, width: float, trees: bool) -> tuple:
    """(shape, name, places of trees)"""
    shape = logic.road(line, width)
    if len(shapely.get_parts(shape)) != 1 or not shape.is_valid:
        raise TownError("The line turns too sharply for a road this wide")
    return shape, f"{FLAT[role][0]} {width:g} m", logic.rows_of_trees(line, width) if role == "ROAD" and trees else []


def flat_of(element) -> dict | None:
    """What was drawn, if it is a road, a railway, a park, the sea or land."""
    data = data_of(element)
    return data if data and data["role"] in FLAT else None


def change_width(element, width: float) -> None:
    """Of a road or a railway, on both sides of its middle. Blocks in the way of a wider one are cut."""
    data = data_of(element)
    role, z = data["role"], FLAT[data["role"]][3]
    shape, title, trees = _road(role, data["line"], width, data.get("trees", True))
    meshes = [(FLAT[role][0], *_sheet(shape, z))]
    if trees:
        meshes.append(("Trädkronor", *_crowns(trees, z)))
    clear(in_world(element, shape))
    maker, obj = Maker(), tool.Ifc.get_object(element)
    if element.Name == f"{FLAT[role][0]} {data['width']:g} m":
        element.Name = title
        tool.Root.set_object_name(obj, element)
    maker.give_shape(element, *maker.flat_shape(meshes))
    maker.write(element, {**data, "width": width, "outline": _rings(shape)})


def _park_trees(shape, spacing: float = 16.0) -> list:
    """Loosely over the park, more along its edge."""
    dice = np.random.default_rng(int(shape.area) % 100000)
    edge = shape.buffer(-9)
    out = []
    for part in logic.parts(edge):
        ring = part.exterior
        out += [tuple(ring.interpolate(i * 11.0).coords[0]) for i in range(int(ring.length // 11))]
    inner = shape.buffer(-24)
    if not inner.is_empty:
        x0, y0, x1, y1 = inner.bounds
        grown = max(spacing, np.sqrt(inner.area / 2500))
        gx, gy = np.meshgrid(np.arange(x0, x1, grown), np.arange(y0, y1, grown))
        places = np.column_stack((gx.ravel(), gy.ravel()))
        places += (dice.random(places.shape) - 0.5) * grown * 0.8
        places = places[dice.random(len(places)) < 0.55]
        shapely.prepare(inner)
        out += [tuple(p) for p in places[shapely.contains_xy(inner, places[:, 0], places[:, 1])]]
    return out


def change_block(element, **changes) -> None:
    """Another pattern, height or depth for one block. It is no longer of the shared type, unless one is alike."""
    data = {**data_of(element), **changes}
    obj, maker = tool.Ifc.get_object(element), Maker()
    old = ifcopenshell.util.element.get_type(element)
    if old is not None:
        import bonsai.core.type

        bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=maker.block_type(data))
        return
    maker.give_shape(element, *maker._block_shape(data))
    maker.write(element, data)
    obj.update_tag()
