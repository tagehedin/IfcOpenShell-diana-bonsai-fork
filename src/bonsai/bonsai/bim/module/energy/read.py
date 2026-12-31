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
"""Reads the open file and the linked ones for the energy calculation (fork, 2026-12-31).

Shapes in the open file come from Blender, so what has just been moved counts. In linked files they come from the geometry kernel.
Everything ends in metres in the 3D view's coordinates."""

from __future__ import annotations

import math
import os
import re
from collections import Counter

import ifcopenshell.util.element as ue
import ifcopenshell.util.geolocation as geolocation
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.energy.constructions import Raw, Studs
from bonsai.bim.module.energy.envelope import Solid, Storey
from bonsai.bim.module.energy.work import Room, Thing

PSET = "AS_Energy"
CLASSES = {
    "IfcWall": "WALL",
    "IfcCurtainWall": "CURTAIN",
    "IfcSlab": "DECK",
    "IfcRoof": "DECK",
    "IfcWindow": "WINDOW",
    "IfcDoor": "DOOR",
    "IfcSpace": "ROOM",
}
COMMON = {"WALL": "Pset_WallCommon", "CURTAIN": "Pset_CurtainWallCommon", "WINDOW": "Pset_WindowCommon", "DOOR": "Pset_DoorCommon"}  # fmt: skip
WORDS = {"WALL": "walls", "CURTAIN": "glass walls", "DECK": "floors and roofs", "WINDOW": "windows", "DOOR": "doors", "ROOM": "rooms"}  # fmt: skip


EXCLUDED = re.compile(r"kyrk|kapell|andakt|bönerum|moské|synagog|församling|worship|chapel|church|prayer|industri|verkstad|workshop|factory|fabrik|\bstall\b|ladugård|djurstall|lantbruk|jordbruk|växthus|barn\b|stable|greenhouse", re.I)  # fmt: skip
GARAGE = re.compile(r"garage|carport", re.I)
WARM = 10.0  # °C: what is meant to be warmer is heated floor (BFS 2026:9 1 kap. 5 §; BBR 9:12 the same)


class Model:
    """solids, storeys and things of all files."""

    def __init__(self):
        self.solids: list[Solid] = []
        self.storeys: list[Storey] = []
        self.things: dict[str, Thing] = {}
        self.rooms: list[tuple[Room, float]] = []  # with the height of its floor
        self.files: list[str] = []
        self.demolished: list[str] = []  # GlobalIds
        self.shapeless: Counter = Counter()
        self.shapeless_ids: list[str] = []
        self.no_storeys = False


def common_pset(element, kind: str) -> str:
    return COMMON.get(kind) or ("Pset_RoofCommon" if element.is_a("IfcRoof") else "Pset_SlabCommon")


def number(value) -> float | None:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 and math.isfinite(value) else None


def declared(element, kind: str) -> float | None:
    """The U-value that is typed on the element or its type."""
    return number(ue.get_pset(element, common_pset(element, kind), "ThermalTransmittance"))


def coldest_allowed(room) -> float | None:
    """°C that a room is meant to have at least. The property moved to another set in IFC4X3."""
    for name, prop in (("Pset_SpaceHVACDesign", "TemperatureMin"), ("Pset_SpaceThermalRequirements", "SpaceTemperatureMin")):  # fmt: skip
        try:
            value = float(ue.get_pset(room, name, prop))
        except (TypeError, ValueError):
            continue
        return value - 273.15 if value > 150 else value  # some programs write kelvin
    return None


def room_of(room, area: float) -> Room:
    said = (
        f"{room.Name or ''} {getattr(room, 'LongName', None) or ''} {ue.get_pset(room, 'AS_Rum', 'Rumsfunktion') or ''}"
    )
    lowest = coldest_allowed(room)
    word = EXCLUDED.search(said)
    excluded = "marked" if ue.get_pset(room, PSET, "NotCounted") else word[0].lower() if word else ""
    name = getattr(room, "LongName", None) or room.Name or "a room"
    return Room(room.GlobalId, name, area, lowest is not None and lowest <= WARM, excluded, bool(GARAGE.search(said)))


def kind_of(element) -> str:
    return next((k for c, k in CLASSES.items() if element.is_a(c)), "")


# ---------------------------------------------------------------- one file


class _Reader:
    def __init__(self, model: Model, file, index: str, name: str):
        self.model, self.file, self.index, self.name = model, file, index, name
        self.scale = ifcopenshell.util.unit.calculate_unit_scale(file)
        self.raws: dict = {}
        self.leads = self._old_leads()

    def _old_leads(self) -> dict:
        """IFC2X3 keeps conductivity beside the material."""
        if self.file.schema != "IFC2X3":
            return {}
        return {p.Material.id(): number(p.ThermalConductivity) for p in self.file.by_type("IfcThermalMaterialProperties") if p.Material}  # fmt: skip

    def elements(self) -> list[tuple]:
        """[(element, kind)] that stand in the building today or will."""
        from bonsai.bim.module.status import quantities

        found = [e for c in CLASSES for e in self.file.by_type(c)]
        counted, gone = quantities.split_counted(self.file, found)
        self.model.demolished += [e.GlobalId for e in gone if not e.is_a("IfcSpace")]
        out = []
        for e in counted:
            if e.is_a("IfcSlab") and ue.get_predefined_type(e) == "LANDING":
                continue
            if e.is_a("IfcSpace") and "EXTERNAL" in (getattr(e, "PredefinedType", None), getattr(e, "InteriorOrExteriorSpace", None)):  # fmt: skip
                continue
            out.append((e, kind_of(e)))
        return out

    def add(self, element, kind: str, points, faces, way) -> None:
        key = f"{self.index}:{element.GlobalId}"
        size = None
        if kind in ("WINDOW", "DOOR"):
            w, h = number(element.OverallWidth), number(element.OverallHeight)
            size = (w * self.scale, h * self.scale) if w and h else None
        ground = kind == "DECK" and ue.get_predefined_type(element) == "BASESLAB"
        solid = Solid(key, kind, np.asarray(points, float), np.asarray(faces), ground, size, way)
        if solid.shape.is_empty or solid.high - solid.low < 1e-3:
            return
        self.model.solids.append(solid)
        if kind == "ROOM":
            self.model.rooms.append((room_of(element, solid.shape.area), solid.low))
        else:
            self.model.things[key] = self.thing(element, kind, key, solid)

    def missing(self, element, kind: str) -> None:
        if kind != "ROOM":
            self.model.shapeless[WORDS[kind]] += 1
            self.model.shapeless_ids.append(element.GlobalId)

    def thing(self, element, kind: str, key: str, solid: Solid) -> Thing:
        element_type = ue.get_type(element)
        name = (element_type.Name if element_type else None) or element.Name or "without a type"
        u = declared(element, kind)
        t = Thing(key, element.GlobalId, name, (), self.name, declared=u)
        if kind in ("WALL", "DECK"):
            if kind == "DECK":
                t.thick, t.plan = solid.high - solid.low, solid.shape.area
            else:
                x, y = solid.shape.oriented_envelope.exterior.coords.xy
                t.thick = min(math.dist((x[i], y[i]), (x[i + 1], y[i + 1])) for i in (0, 1))
            t.raws, t.lacks = self.layers(element, t.thick)
        else:
            glazing = ue.get_pset(element, "Pset_DoorWindowGlazingType") or {}
            t.g = number(glazing.get("SolarHeatGainTransmittance"))
            t.light = number(ue.get_pset(element, "AS_Daylight", "RequiredLightTransmittance"))
            t.glazed = number(ue.get_pset(element, common_pset(element, kind), "GlazingAreaFraction"))
            if t.glazed and t.glazed > 1:
                t.glazed = min(t.glazed / 100, 1.0)
        t.group = (self.index.split("-")[0], element_type.id() if element_type else name, kind, u)
        return t

    def layers(self, element, thick: float) -> tuple[tuple, str]:
        """(its layers, why there are none)"""
        material = ue.get_material(element, should_skip_usage=True)
        if material is None:
            return (), "give the type material layers, or a U-value"
        if material.is_a("IfcMaterialLayerSet"):
            if material.id() not in self.raws:
                self.raws[material.id()] = tuple(self.raw(l.Material, float(l.LayerThickness or 0) * self.scale * 1000, l.IsVentilated, getattr(l, "Name", None)) for l in material.MaterialLayers)  # fmt: skip
            return self.raws[material.id()], ""
        if material.is_a("IfcMaterial"):
            return (self.raw(material, thick * 1000),), ""
        return (), "its materials have no thickness: give the type material layers, or a U-value"

    def raw(self, material, mm: float, ventilated=None, name=None) -> Raw:
        leads = None
        if material is not None:
            leads = number((ue.get_psets(material).get("Pset_MaterialThermal") or {}).get("ThermalConductivity")) if self.file.schema != "IFC2X3" else self.leads.get(material.id())  # fmt: skip
            name = material.Name or name
        # UNKNOWN comes as text, and many programs write False without having asked: only True is trusted, except for a gap
        return Raw(name or "without a name", round(mm, 2), leads, ventilated if isinstance(ventilated, bool) else None)


def matrix_of(obj) -> np.ndarray:
    """Where an object is. After an undo Blender leaves matrix_world of hidden objects at zero (storeys are hidden)."""
    return np.array(obj.matrix_basis if obj.parent is None and not obj.constraints else obj.matrix_world)


def _mesh(obj) -> dict | None:
    from bonsai.bim.module.room_finish.operator import _world_mesh

    shape = _world_mesh(obj)
    right, used = matrix_of(obj), np.array(obj.matrix_world)
    if shape is not None and not np.allclose(right, used, atol=1e-5):
        move = right @ np.linalg.inv(used)
        shape["verts"] = shape["verts"] @ move[:3, :3].T + move[:3, 3]
    return shape


def _open_file(model: Model) -> None:
    file = tool.Ifc.get()
    name = os.path.basename(tool.Ifc.get_path() or "") or "this project"
    model.files.append(name)
    reader = _Reader(model, file, "0", name)
    for element, kind in reader.elements():
        obj = tool.Ifc.get_object(element)
        meshes = [obj] if obj is not None and obj.type == "MESH" and obj.data and obj.data.polygons else []
        if not meshes:  # a glass wall or a roof that is made of parts
            meshes = [o for p in ue.get_decomposition(element) if not p.is_a("IfcOpeningElement") and (o := tool.Ifc.get_object(p)) is not None and o.type == "MESH" and o.data and o.data.polygons]  # fmt: skip
            if element.is_a("IfcRoof") and any(p.is_a("IfcSlab") for p in ue.get_decomposition(element)):
                continue  # its slabs are counted themselves
        if not meshes:
            reader.missing(element, kind)
            continue
        points, faces, count = [], [], 0
        for o in meshes:
            shape = _mesh(o)
            if shape is None:
                continue
            v, f = shape["verts"], shape["faces"]
            points.append(v)
            faces.append(f + count)
            count += len(v)
        x = matrix_of(meshes[0])[:2, 0]
        long = float(np.hypot(*x)) or 1.0
        reader.add(element, kind, np.concatenate(points), np.concatenate(faces), (float(x[0]) / long, float(x[1]) / long))  # fmt: skip
    for s in file.by_type("IfcBuildingStorey"):
        if (obj := tool.Ifc.get_object(s)) is not None and _has_something(s):
            model.storeys.append(_storey(s, "0", float(matrix_of(obj)[2, 3])))
    _frames(model)


def _has_something(storey) -> bool:
    return any(kind_of(e) for e in ue.get_contained(storey)) or any(s.is_a("IfcSpace") for s in ue.get_parts(storey) or [])  # fmt: skip


def _storey(s, index: str, z: float) -> Storey:
    from bonsai.bim.module.areor.operator import BASEMENT_WORDS

    said = ue.get_pset(s, "AS_Areor") or {}
    under = said.get("OvanMark")
    below = under is False if under is not None else any(w in (s.Name or "").upper() for w in BASEMENT_WORDS)
    warm = said.get("Uppvarmd")
    if warm is None:  # not said for the storey: it is cold when all of its rooms are
        lowest = [coldest_allowed(r) for r in ue.get_parts(s) or [] if r.is_a("IfcSpace")]
        warm = not lowest or any(t is None or t > WARM for t in lowest)
    return Storey(f"{index}:{s.GlobalId}", s.Name or "a storey", z, warm is not False, below)


def _links(model: Model) -> None:
    from bonsai.bim.module.rooms import rooms_core
    from bonsai.bim.module.uppstallning import linked

    shapes: dict[str, dict] = {}
    words = "|".join(c.upper() for c in (*CLASSES, "IfcWallStandardCase", "IfcSlabStandardCase"))
    for i, place in enumerate(linked.placements(), 1):
        try:
            file = linked.open_file(place.path, words)
        except (OSError, RuntimeError):
            model.shapeless[f"file {place.name}, which cannot be read"] += 1
            continue
        if file is None:
            continue
        model.files.append(place.name)
        reader = _Reader(model, file, f"{i}", place.name)
        to = linked.to_view(place, file)
        found = reader.elements()
        if place.path not in shapes:
            parts = [p for e, k in found if k == "CURTAIN" for p in ue.get_decomposition(e)]
            shapes[place.path] = rooms_core.build_shapes(file, [e for e, _k in found] + parts)
        made = shapes[place.path]
        for element, kind in found:
            own = [made[element.id()]] if element.id() in made else []
            if not own and kind == "CURTAIN":
                own = [made[p.id()] for p in ue.get_decomposition(element) if p.id() in made]
            if not own:
                if not (element.is_a("IfcRoof") and ue.get_decomposition(element)):
                    reader.missing(element, kind)
                continue
            points, faces, count = [], [], 0
            for shape in own:
                points.append(shape["verts"])
                faces.append(np.asarray(shape["faces"]) + count)
                count += len(shape["verts"])
            points = np.concatenate(points) @ to[:3, :3].T + to[:3, 3]
            way = np.array([1.0, 0.0])
            if kind in ("WINDOW", "DOOR") and element.ObjectPlacement:
                way = (to[:3, :3] @ ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)[:3, 0])[:2]
            long = float(np.hypot(*way)) or 1.0
            reader.add(element, kind, points, np.concatenate(faces), (float(way[0]) / long, float(way[1]) / long))
        for s in file.by_type("IfcBuildingStorey"):
            if not s.ObjectPlacement or not _has_something(s):
                continue
            z = ifcopenshell.util.placement.get_local_placement(s.ObjectPlacement)[:3, 3] * reader.scale
            z = float((to @ np.append(z, 1.0))[2])
            if not any(abs(z - o.z) < 0.5 for o in model.storeys):
                model.storeys.append(_storey(s, f"{i}", z))


def _frames(model: Model) -> None:
    """The timber that is drawn in walls, floors and roofs: how much of each it takes."""
    from bonsai.bim.module.frame import builder

    for assembly in builder.all_frames():
        data, host = builder.data_of(assembly), builder.host_of(assembly)
        thing = model.things.get(f"0:{host.GlobalId}") if host is not None else None
        if thing is None or data.get("made", data.get("material")) != "TIMBER":
            continue
        if not host.is_a("IfcWall"):
            thing.frame = _joists(builder.parts_of(assembly), tool.Ifc.get_object(host))
            continue
        wall = tool.Ifc.get_object(host)
        back = np.linalg.inv(matrix_of(wall))
        area, deep = 0.0, []
        for part in builder.parts_of(assembly):
            obj = tool.Ifc.get_object(part)
            if obj is None or obj.type != "MESH":
                continue
            to = back @ matrix_of(obj)
            box = np.array(obj.bound_box) @ to[:3, :3].T + to[:3, 3]
            size = box.max(0) - box.min(0)
            area += float(size[0] * size[2])
            deep.append(float(size[1]))
        face = _face(wall)
        if area and face > 0.5:
            thing.frame = Studs(min(area / face, 0.6), float(np.median(deep)) * 1000)


def _joists(parts, deck) -> Studs | None:
    """The timber of a floor or roof. Beams under it and posts are no part of what insulates."""
    back = np.linalg.inv(matrix_of(deck))
    own = np.array(deck.bound_box)
    low, high = own[:, 2].min() - 0.02, own[:, 2].max() + 0.02
    area, deep = 0.0, []
    for part in parts:
        obj = tool.Ifc.get_object(part)
        if obj is None or obj.type != "MESH":
            continue
        to = back @ matrix_of(obj)
        box = np.array(obj.bound_box)
        at = box @ to[:3, :3].T + to[:3, 3]
        size = box.max(0) - box.min(0)  # across, height, length: frame/builder.py
        if abs(to[2, 2]) > 0.5 or at[:, 2].min() < low or at[:, 2].max() > high:
            continue
        area += float(size[0] * size[2])
        deep += [float(size[1])] * max(round(float(size[2]) * 10), 1)
    face = _face(deck, 2)
    return Studs(min(area / face, 0.6), float(np.median(deep)) * 1000) if area and face > 0.5 else None


def _face(wall, axis: int = 1) -> float:
    """m² of one side of a wall (or of the top of a floor: axis 2), without its openings."""
    mesh = wall.data
    normals, areas = np.empty(len(mesh.polygons) * 3), np.empty(len(mesh.polygons))
    mesh.polygons.foreach_get("normal", normals)
    mesh.polygons.foreach_get("area", areas)
    return float(areas[normals.reshape(-1, 3)[:, axis] > 0.9].sum())


def model() -> Model:
    import bpy

    bpy.context.view_layer.update()
    out = Model()
    _open_file(out)
    _links(out)
    return out


# ---------------------------------------------------------------- the project


def north() -> tuple[float, bool]:
    """(the way true north points in the 3D view, radians; is it set)"""
    file = tool.Ifc.get()
    known = any(c.TrueNorth for c in file.by_type("IfcGeometricRepresentationContext", include_subtypes=False))
    angle = geolocation.get_true_north(file) if known else 0.0
    if not known:
        angle = geolocation.get_grid_north(file) or 0.0
        known = bool(angle)
    way = math.radians(angle) + math.pi / 2
    props = tool.Georeference.get_georeference_props()
    if props.has_blender_offset:  # the view may be turned from the project
        way -= math.atan2(float(props.blender_x_axis_ordinate), float(props.blender_x_axis_abscissa))
    return way, known


def flats() -> int:
    from bonsai.bim.module.apartment import core

    return len(core.apartments(tool.Ifc.get()))


def where() -> tuple[float, float] | None:
    """Latitude and longitude of the site, when they are filled in."""
    for site in tool.Ifc.get().by_type("IfcSite"):
        if site.RefLatitude and site.RefLongitude:
            return geolocation.dms2dd(*site.RefLatitude), geolocation.dms2dd(*site.RefLongitude)
    return None


def building():
    file = tool.Ifc.get()
    return next(iter(file.by_type("IfcBuilding") or file.by_type("IfcProject")), None)


def card(element) -> str | None:
    """What the card of one element says: "U 0.18". Quick: it reads one or two property sets."""
    if element is None or not (kind := kind_of(element)) or kind == "ROOM":
        return None
    if u := declared(element, kind):
        return f"U {u:.2f}"
    found = ue.get_pset(element, PSET)
    if not found:
        return None
    u = number(found.get("UValue"))
    return f"U {u:.2f} (from its layers)" if u else "U-value missing"
