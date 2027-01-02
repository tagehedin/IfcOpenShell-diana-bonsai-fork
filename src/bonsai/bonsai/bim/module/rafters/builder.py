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
"""Rafters as IFC (fork, 2027-01-02).

The timbers of a slope are parts of one IfcElementAssembly ("Sparrar"). What was chosen, and how every timber lay when it
was made, is kept in its pset AS_Sparrar (JSON, millimetres, in the frame of the slope), so that they can be laid anew when
the roof changes, and so that one sees which of them somebody has moved or deleted by hand. Timbers that are alike share
one shape, and one that is the same after a change keeps its GlobalId."""

from __future__ import annotations

import json
import math
import zlib
from dataclasses import asdict, fields

import bpy
import ifcopenshell.api.aggregate
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.unit
import numpy as np
import shapely
import shapely.ops
from mathutils import Matrix

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.cad2 import layer_colours
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.rafters import logic
from bonsai.bim.module.rafters.logic import RoofError, Settings
from bonsai.bim.module.roof_parts import builder as roofs
from bonsai.bim.module.roof_parts.logic import height

PSET, OURS = "AS_Sparrar", "SPARRAR"
MM = 1000.0
MATERIAL, COLOUR, GREY = "Konstruktionsvirke", (0.88, 0.74, 0.52), "#c0c0c0"
# kind: (name of each one and, with its size, of its type; predefined type, or the word where IFC has none)
KINDS = {
    "RAFTER": ("Sparre", "RAFTER"),
    "PURLIN": ("Ås", "PURLIN"),
    "TRIMMER": ("Växel", "TRIMMER"),
    "HIP": ("Gratsparre", "HIP RAFTER"),
    "VALLEY": ("Ränndalssparre", "VALLEY RAFTER"),
}
TOUCH = 1.0  # mm: a timber that is this far from where it was made has been moved by hand
QTO = "Qto_MemberBaseQuantities"


# ---------------------------------------------------------------- what there is


_groups: tuple = (None, [])


def groups() -> list:
    """Every set of rafters in the file."""
    global _groups
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        return []
    every = ifc_file.by_type("IfcElementAssembly")
    key = (id(ifc_file), tuple(e.id() for e in every))
    if _groups[0] != key:
        _groups = key, [e.id() for e in every if e.ObjectType == OURS and data_of(e)]
    return [ifc_file.by_id(i) for i in _groups[1]]


def data_of(group) -> dict | None:
    text = ifcopenshell.util.element.get_pset(group, PSET, "Data") if group is not None else None
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and "hosts" in data else None


def settings_of(data: dict) -> Settings:
    known = {f.name for f in fields(Settings)}
    return Settings(**{k: v for k, v in data["settings"].items() if k in known})


def group_of(element):
    """The set of rafters that one of them belongs to, or the set itself."""
    if element is None or not element.is_a("IfcElement"):
        return None
    if not element.is_a("IfcElementAssembly"):
        element = ifcopenshell.util.element.get_aggregate(element)
    if element is None or not element.is_a("IfcElementAssembly") or element.ObjectType != OURS:
        return None
    return element


def groups_on(element) -> list:
    """The sets that lie in a slope."""
    return [g for g in groups() if element.GlobalId in data_of(g)["hosts"]]


def parts_of(group) -> list:
    return list(ifcopenshell.util.element.get_parts(group) or [])


def hosts_of(data: dict) -> list:
    """Its slopes that are still there."""
    out = []
    for guid in data["hosts"]:
        try:
            out.append(tool.Ifc.get().by_guid(guid))
        except RuntimeError:
            pass
    return out


def is_slope(element) -> bool:
    return (
        element is not None
        and element.is_a("IfcSlab")
        and ifcopenshell.util.element.get_predefined_type(element) == "ROOF"
        and isinstance(obj := tool.Ifc.get_object(element), bpy.types.Object)
        and obj.type == "MESH"
    )


# ---------------------------------------------------------------- reading the roof


class Seen:
    """One slope as it is now: in plan, in millimetres of the model."""

    def __init__(self, element):
        slope = roofs.Slope(element)  # raises when its outline has arcs
        self.element, self.obj, self.plane = element, slope.obj, slope.plane
        self.matrix = np.array(slope.obj.matrix_world, dtype=float)
        self.matrix[:3, 3] *= MM
        outer = slope.outline
        way = self.matrix[:3, :3] @ np.array(slope.extrusion.ExtrudedDirection.DirectionRatios, float)
        z = [v.co.z for v in slope.obj.data.vertices]
        self.thick = (max(z) - min(z)) * MM
        # sides that are square to the roof instead of upright: taken as they are half way down
        deep = self.thick / 2 / max(abs(float(way @ self.up)), 1e-6)
        shift = way[:2] * deep
        self.polygon = shapely.Polygon([np.array(p) + shift for p in outer], [[np.array(p) + shift for p in r] for r in self._inner(slope)])  # fmt: skip
        if not self.polygon.is_valid:
            raise RoofError("The outline of the roof crosses itself")

    @property
    def up(self) -> np.ndarray:
        return self.matrix[:3, 2]

    def _inner(self, slope) -> list:
        """Holes drawn in the outline itself."""
        area = slope.extrusion.SweptArea
        scale, out = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get()) * MM, []
        for curve in getattr(area, "InnerCurves", None) or ():
            if curve.is_a("IfcPolyline"):
                points = [p.Coordinates for p in curve.Points]
            elif curve.is_a("IfcIndexedPolyCurve"):
                points = [p[:2] for p in curve.Points.CoordList]
            else:
                continue
            out.append([(self.matrix @ (p[0] * scale, p[1] * scale, 0.0, 1.0))[:2] for p in points])
        return out

    def to_local(self, point) -> list[float]:
        return [round(float(c), 1) + 0.0 for c in (np.linalg.inv(self.matrix) @ (*point, 1.0))[:3]]

    def to_world(self, point) -> np.ndarray:
        return (self.matrix @ (*point, 1.0))[:3]

    def layers(self) -> list[tuple[float, str]]:
        """(thickness, name) from the top of the roof."""
        usage = ifcopenshell.util.element.get_material(self.element)
        if usage is None or not usage.is_a("IfcMaterialLayerSetUsage"):
            return []
        scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get()) * MM
        rows = [(l.LayerThickness * scale, f"{l.Material.Name if l.Material else ''} {getattr(l, 'Name', None) or ''}".strip()) for l in usage.ForLayerSet.MaterialLayers]  # fmt: skip
        return rows if usage.DirectionSense == "NEGATIVE" else rows[::-1]

    def holes(self) -> list[np.ndarray]:
        """The edges of every hole cut in it."""
        out, ifc_file = [], tool.Ifc.get()
        relations = getattr(self.element, "HasOpenings", None) or ()
        if not relations:
            return out
        settings = ifcopenshell.geom.settings()
        settings.set("use-world-coords", True)
        place = np.array(ifcopenshell.util.placement.get_local_placement(self.element.ObjectPlacement), float)
        place[:3, 3] *= ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        into = self.matrix @ np.diag((MM, MM, MM, 1.0)) @ np.linalg.inv(place)
        for relation in relations:
            try:
                shape = ifcopenshell.geom.create_shape(settings, relation.RelatedOpeningElement).geometry
            except RuntimeError:
                continue
            points = np.array(shape.verts, float).reshape(-1, 3)
            points = (np.c_[points, np.ones(len(points))] @ into.T)[:, :3]
            out.append(points[np.array(shape.edges, int).reshape(-1, 2)])
        return out


def read_all() -> dict[int, Seen]:
    """Every slope of the file that can be read."""
    out = {}
    for element in tool.Ifc.get().by_type("IfcSlab"):
        if is_slope(element):
            try:
                out[element.id()] = Seen(element)
            except (RoofError, ValueError, AttributeError):
                continue
    return out


def together(slopes: list[Seen]) -> list[list[Seen]]:
    """Slopes that go on in one another, as a roof and its overhang, count as one. The largest of each comes first."""
    left, out = sorted(slopes, key=lambda s: -s.polygon.area), []
    while left:
        one = [left.pop(0)]
        for s in one:  # grows while it is gone through
            for other in list(left):
                if _goes_on(s, other):
                    one.append(other)
                    left.remove(other)
        out.append(one)
    return out


def _goes_on(a: Seen, b: Seen) -> bool:
    if math.dist(a.plane[:2], b.plane[:2]) > 2e-3 or a.polygon.distance(b.polygon) > logic.NEAR:
        return False
    near = shapely.ops.nearest_points(a.polygon, b.polygon)[0]
    shared = a.polygon.boundary.buffer(logic.NEAR).intersection(b.polygon.boundary)
    return (
        abs(height(a.plane, near.x, near.y) - height(b.plane, near.x, near.y)) < 2 * logic.NEAR and shared.length > 50
    )


def describe(own: list[Seen], settings: Settings, every: dict[int, Seen], data: dict) -> logic.Slope:
    """What the layout needs to know of a slope."""
    main, ids = own[0], {s.element.id() for s in own}
    top = main.thick
    if settings.inside:
        layer = logic.rafter_layer(main.layers())
        top = layer[0] if layer else 0.0
    box = shapely.union_all([s.polygon for s in own]).buffer(10)
    others = [(s.polygon, s.plane) for i, s in every.items() if i not in ids and s.polygon.intersects(box)]
    out = logic.Slope(main.plane, [logic.Part(s.polygon, s.thick) for s in own], top, [h for s in own for h in s.holes()], others)  # fmt: skip
    if math.hypot(*main.plane[:2]) < 1e-4:
        points = np.array(main.polygon.exterior.coords)
        way = max(zip(points, points[1:]), key=lambda p: math.dist(*p))
        out.along = tuple((way[1] - way[0]) / math.dist(*way))
    if data.get("area"):
        out.area = shapely.Polygon([main.to_world(p)[:2] for p in data["area"]])
    if data.get("point"):
        out.point = tuple(main.to_world(data["point"])[:2])
    return out


def proposal(element) -> dict:
    """Size, rows and place from the layers of a slope."""
    return logic.proposal(logic.rafter_layer(Seen(element).layers()))


# ---------------------------------------------------------------- making them


class Maker:
    def __init__(self):
        self.file = tool.Ifc.get()
        self.body = ifcopenshell.util.representation.get_context(self.file, "Model", "Body", "MODEL_VIEW")
        if self.body is None:
            raise RoofError("The project has no Model/Body/MODEL_VIEW context.")
        shared.MATERIALS.setdefault(MATERIAL, (COLOUR, 0.0))
        known = any(m.Name == MATERIAL for m in self.file.by_type("IfcMaterial"))
        self.materials = shared.Materials(self.file, self.body)
        self.shapes = shared.Shapes(self.file, self.materials, self.body)
        self.mm, self.ifc2x3 = self.shapes.mm, self.file.schema == "IFC2X3"
        self.types: dict = {}
        self.made: dict[str, tuple] = {}  # shape: (its representation, its mesh)
        if not known:  # grey where a drawing cuts it; whoever wants another colour chooses it under Layer Colours
            layer_colours.set_colour(self.file, self.materials.get(MATERIAL)[0], GREY)
        self.volume = ifcopenshell.util.unit.calculate_unit_scale(self.file, "VOLUMEUNIT")

    def type_of(self, kind: str, s: Settings) -> tuple:
        """(type, profile)"""
        if kind in self.types:
            return self.types[kind]
        word, predefined = KINDS[kind]
        size = logic.size_words(s.width, s.height)
        name = f"{word} {size}"
        found = next((t for t in self.file.by_type("IfcMemberType") if t.Name == name), None)
        if found is None:
            found = ifcopenshell.api.root.create_entity(self.file, ifc_class="IfcMemberType", name=name)
            roofs._named(found, predefined)
            # a plain material: with a profile set Bonsai makes every one of them anew, with square ends
            material = self.materials.get(MATERIAL)[0]
            ifcopenshell.api.material.assign_material(self.file, products=[found], material=material)
            shared._set_pset(self.file, found, "Pset_MemberCommon", {"Reference": size, "LoadBearing": True})
        self.types[kind] = found, self._profile(size, s)
        return self.types[kind]

    def _profile(self, name: str, s: Settings):
        for found in self.file.by_type("IfcRectangleProfileDef"):
            if found.ProfileName == name and abs(found.XDim - s.width * self.mm) + abs(found.YDim - s.height * self.mm) < 1e-6:  # fmt: skip
                return found
        place = self.file.createIfcAxis2Placement2D(self.file.createIfcCartesianPoint((0.0, 0.0)))
        return self.file.create_entity("IfcRectangleProfileDef", ProfileType="AREA", ProfileName=name, Position=place, XDim=s.width * self.mm, YDim=s.height * self.mm)  # fmt: skip

    def shape(self, timber: logic.Timber, profile, s: Settings) -> tuple:
        """(representation, mesh), the same ones for all that are alike."""
        key = json.dumps([timber.form, s.width, s.height, sorted(np.round(timber.points, 1).tolist())])
        if key not in self.made:
            self.made[key] = self._new_shape(timber, profile, s)
        representation, mesh = self.made[key]
        return ifcopenshell.api.geometry.map_representation(self.file, representation=representation), mesh

    def _new_shape(self, timber: logic.Timber, profile, s: Settings) -> tuple:
        f, mm = self.file, self.mm

        def point(*c):
            return f.createIfcCartesianPoint([round(float(v) * mm, 6) for v in c])

        def way(*c):
            return f.createIfcDirection([float(v) for v in c])

        kind = "SweptSolid"
        if timber.form == "STRAIGHT":
            place = f.createIfcAxis2Placement3D(point(0, 0, 0), None, None)
            item = f.createIfcExtrudedAreaSolid(profile, place, way(0, 0, 1), timber.length * mm)
        elif timber.form == "SIDE":  # seen from the side: along it, and up; drawn out over its width
            curve = f.createIfcPolyline([point(a, b) for a, b in (*timber.side, timber.side[0])])
            curve.Points = (*curve.Points[:-1], curve.Points[0])
            seen = f.create_entity("IfcArbitraryClosedProfileDef", ProfileType="AREA", OuterCurve=curve)
            place = f.createIfcAxis2Placement3D(point(s.width / 2, 0, 0), way(-1, 0, 0), way(0, 0, 1))
            item = f.createIfcExtrudedAreaSolid(seen, place, way(0, 0, 1), s.width * mm)
        else:
            item = self.shapes.builder.mesh(np.round(timber.points * mm, 6).tolist(), timber.faces)
            if not self.ifc2x3:
                item.Closed = True
            kind = "Brep" if self.ifc2x3 else "Tessellation"
        style = self.materials.get(MATERIAL)[1]
        ifcopenshell.api.style.assign_item_style(f, item=item, style=style)
        representation = f.createIfcShapeRepresentation(self.body, self.body.ContextIdentifier, kind, [item])
        mesh = bpy.data.meshes.new(tool.Loader.get_mesh_name(representation))
        mesh.from_pydata((timber.points / MM).tolist(), [], timber.faces)
        tool.Geometry.get_mesh_props(mesh).ifc_definition_id = representation.id()
        look = tool.Ifc.get_object(style)
        if isinstance(look, bpy.types.Material):
            mesh.materials.append(look)
        return representation, mesh

    def element(self, timber: logic.Timber, matrix: np.ndarray, s: Settings):
        element_type, profile = self.type_of(timber.kind, s)
        representation, mesh = self.shape(timber, profile, s)
        word, predefined = KINDS[timber.kind]
        element = ifcopenshell.api.root.create_entity(self.file, ifc_class="IfcMember", name=word)
        roofs._named(element, predefined)
        ifcopenshell.api.geometry.assign_representation(self.file, product=element, representation=representation)
        obj = bpy.data.objects.new(tool.Loader.get_name(element), mesh)
        obj.matrix_world = _metres(matrix)
        tool.Ifc.link(element, obj)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        qto = ifcopenshell.api.pset.add_qto(self.file, element, QTO)
        values = {"Length": round(timber.length * self.mm, 3), "NetVolume": round(timber.volume / 1e9 / self.volume, 6)}
        ifcopenshell.api.pset.edit_qto(self.file, qto=qto, properties=values)
        return element, element_type


def _metres(matrix: np.ndarray) -> Matrix:
    out = np.array(matrix, float)
    out[:3, 3] /= MM
    return Matrix(out.tolist())


def _frame(timber: logic.Timber) -> np.ndarray:
    out = np.eye(4)
    out[:3, 0], out[:3, 1], out[:3, 2], out[:3, 3] = timber.x, timber.y, timber.z, timber.origin
    return out


def _numbers(matrix: np.ndarray) -> list[float]:
    """A place, short enough to keep for every timber: where it is, and two of its axes."""
    return [*(round(float(c), 2) + 0.0 for c in matrix[:3, 3]), *(round(float(c), 5) + 0.0 for c in (*matrix[:3, 0], *matrix[:3, 2]))]  # fmt: skip


def _same(a: list[float], b: list[float]) -> bool:
    return max(abs(p - q) for p, q in zip(a[:3], b[:3])) < TOUCH and max(abs(p - q) for p, q in zip(a[3:], b[3:])) < 1e-3  # fmt: skip


def _place_of(obj) -> np.ndarray:
    out = np.array(obj.matrix_world, float)
    out[:3, 3] *= MM
    return out


def _by_hand(group, data: dict, main: Seen) -> tuple[set[str], list]:
    """(the timbers that somebody moved or changed, [what was there, and the GlobalId it has if it was not deleted]).

    One that has gone with its slope has not been moved by hand, nor has one that was left behind when the slope moved."""
    now, own, left = {p.GlobalId: p for p in parts_of(group)}, set(), list(data.get("left", ()))
    back, before = np.linalg.inv(main.matrix), np.linalg.inv(_matrix(data["place"]))
    for guid, (_key, place, what) in data["made"].items():
        if guid not in now:
            left.append([*what, ""])
            continue
        obj = tool.Ifc.get_object(now[guid])
        if obj is None:
            continue
        matrix = _place_of(obj)
        stands = _same(_numbers(back @ matrix), place) or _same(_numbers(before @ matrix), place)
        if not stands or (obj.type == "MESH" and abs(obj.dimensions.z * MM - what[5]) > TOUCH):
            own.add(guid)
            left.append([*what, guid])
    return own, left


def _matrix(numbers: list[float]) -> np.ndarray:
    out = np.eye(4)
    out[:3, 3], out[:3, 0], out[:3, 2] = numbers[:3], numbers[3:6], numbers[6:9]
    out[:3, 1] = np.cross(out[:3, 2], out[:3, 0])
    return out


def _skip(timbers: list, left: list, back: np.ndarray, s: Settings) -> tuple[list, int]:
    """Without those in whose place somebody moved or deleted one."""
    found = {}
    for kind, row, *place, _length, _guid in left:
        best = None
        for i, t in enumerate(timbers):
            if i in found or t.kind != kind or t.row != row:
                continue
            middle = (back @ (*(t.origin + t.z * t.length / 2), 1.0))[:3]
            z = back[:3, :3] @ t.z
            away = np.array(place) - middle
            along = abs(float(away @ z))
            off = float(np.linalg.norm(away - (away @ z) * z))
            if off < s.spacing / 2 and along < t.length / 2 and (best is None or off + along / 10 < best[0]):
                best = off + along / 10, i
        if best:
            found[best[1]] = True
    return [t for i, t in enumerate(timbers) if i not in found], len(found)


def layout(own: list[Seen], settings: Settings, every: dict[int, Seen], data: dict, group=None) -> tuple[list, str]:
    """(the timbers, how all that they depend on looks now)."""
    slope = describe(own, settings, every, data)
    timbers = logic.lay(slope, settings)
    hips = _others_hips(own, every, group) if settings.hips else []
    if hips:
        timbers = [t for t in timbers if t.kind not in ("HIP", "VALLEY") or not any(_is_hip_of(t, s) for s in hips)]
    main = own[0]
    back = np.linalg.inv(main.matrix)
    look = [[t.kind, t.row, _numbers(back @ _frame(t)), round(t.length, 1), np.round(t.points, 1).tolist()] for t in timbers]  # fmt: skip
    text = json.dumps([look, _numbers(main.matrix)])
    return timbers, f"{zlib.crc32(text.encode()):08x}"


def _others_hips(own: list[Seen], every: dict[int, Seen], group) -> list[Seen]:
    """The slopes beside it whose rafters have the hip rafter that both share: the first of the two sets has it."""
    out, mine = [], group.id() if group is not None else math.inf
    for other in groups():
        if other.id() >= mine or other == group:
            continue
        data = data_of(other)
        if data["settings"].get("hips") and not data.get("area"):
            out += [every[h.id()] for h in hosts_of(data) if h.id() in every]
    return [s for s in out if s.element.id() not in {o.element.id() for o in own}]


def _is_hip_of(timber, slope: Seen) -> bool:
    """Whether a hip rafter lies along a side of this slope."""
    a, b = timber.origin, timber.origin + timber.z * timber.length
    line = shapely.LineString([a[:2], b[:2]])
    return slope.polygon.boundary.buffer(5).intersection(line).length > line.length / 2


def make(own: list[Seen], settings: Settings, every: dict[int, Seen], group=None, anew: bool = False, maker=None, **where) -> dict:  # fmt: skip
    """Lay the rafters of one slope, or lay them again. anew: also those that were moved or deleted by hand.
    maker: shared by several slopes, so that what is alike in them has one shape. where: `area` and `point`, in the frame
    of the slope. Returns what there is to tell."""
    main, ifc_file = own[0], tool.Ifc.get()
    data = data_of(group) if group is not None else {"made": {}, "left": [], "place": _numbers(main.matrix)}
    data = {**data, **where}
    timbers, seen = layout(own, settings, every, data, group)  # raises before anything is changed
    if not timbers and group is None:
        raise RoofError("There is no room for a rafter in that slope")
    back = np.linalg.inv(main.matrix)
    hand, left = _by_hand(group, data, main) if group is not None else (set(), [])
    changed = [*hand, *(row[-1] for row in left)] if anew else []
    if anew:
        hand, left = set(), []
    timbers, skipped = _skip(timbers, left, back, settings)
    maker = maker or Maker()
    if group is None:
        group = _new_group(main, settings)
    now = {p.GlobalId: p for p in parts_of(group)}
    keep: dict[str, list] = {}
    for guid, (key, _place, _what) in data["made"].items():
        if guid in now and guid not in hand:
            keep.setdefault(key, []).append(now[guid])
    for guid in changed:
        if guid in now and guid not in data["made"]:
            keep.setdefault("", []).append(now[guid])
    made, typed, new = {}, {}, []
    for t in timbers:
        frame = _frame(t)
        place = _numbers(back @ frame)
        text = json.dumps([t.kind, settings.width, settings.height, place, np.round(t.points, 1).tolist()])
        key = f"{zlib.crc32(text.encode()):08x}"
        if keep.get(key):
            element = keep[key].pop()
            obj = tool.Ifc.get_object(element)
            if obj is not None and not _same(_numbers(_place_of(obj)), _numbers(frame)):
                obj.matrix_world = _metres(frame)
                bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        else:
            element, element_type = maker.element(t, frame, settings)
            typed.setdefault(element_type, []).append(element)
            new.append(element)
        middle = (back @ (*(t.origin + t.z * t.length / 2), 1.0))[:3]
        made[element.GlobalId] = [
            key,
            place,
            [t.kind, t.row, *(round(float(c), 1) for c in middle), round(t.length, 1)],
        ]
    for part in [p for rest in keep.values() for p in rest]:
        shared._remove(ifc_file, part)
    for element_type, elements in typed.items():
        ifcopenshell.api.type.assign_type(ifc_file, related_objects=elements, relating_type=element_type)
        if maker.ifc2x3:  # it has no predefined type of its own there
            for element in elements:
                roofs._named(element, element_type.PredefinedType if element_type.PredefinedType != "USERDEFINED" else element_type.ElementType)  # fmt: skip
    if new:
        ifcopenshell.api.aggregate.assign_object(ifc_file, products=new, relating_object=group)
        for part in new:
            tool.Collector.assign(tool.Ifc.get_object(part))
    size = logic.size_words(settings.width, settings.height)
    group.Name = f"Sparrar {size}"
    data = {
        "hosts": [s.element.GlobalId for s in own],
        "settings": asdict(settings),
        **{k: data[k] for k in ("area", "point") if data.get(k)},
        "place": _numbers(main.matrix),
        "seen": seen,
        "made": made,
        "left": left,
    }
    text = ifc_file.createIfcText(json.dumps(data, ensure_ascii=False))
    shared._set_pset(ifc_file, group, PSET, {"Data": text, "Dimension": size, "Antal": len(made), "Centrumavstånd mm": settings.spacing})  # fmt: skip
    return {"group": group, "count": len(made), "new": len(new), "by_hand": skipped}


def _new_group(main: Seen, settings: Settings):
    ifc_file = tool.Ifc.get()
    group = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcElementAssembly", name="Sparrar")
    group.ObjectType = OURS
    if hasattr(group, "PredefinedType"):
        group.PredefinedType = "USERDEFINED"
    obj = bpy.data.objects.new(tool.Loader.get_name(group), None)
    obj.empty_display_size = 0.2
    obj.matrix_world = main.obj.matrix_world
    tool.Ifc.link(group, obj)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    if container := ifcopenshell.util.element.get_container(main.element):
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[group], relating_structure=container)
    tool.Collector.assign(obj)
    return group


def remove(group) -> None:
    ifc_file = tool.Ifc.get()
    for part in parts_of(group):
        shared._remove(ifc_file, part)
    shared._remove(ifc_file, group)
