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
"""Frames: from calculation to IFC and Blender (fork, 2026-12-31).

The frame of a wall, a floor or a roof is one IfcElementAssembly ("Stomme") of beams, columns and members, or of cast
parts. What it belongs to and what was chosen is kept in its pset AS_Stomme (JSON). Every part has its section as type
and material, and in the pset AS_Dimensionering how much of it is used, by what, and what it costs. A part that is the
same after a change keeps its GlobalId."""

from __future__ import annotations

import json
import zlib

import bpy
import ifcopenshell.api
import ifcopenshell.api.aggregate
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.type
import ifcopenshell.util.element
import ifcopenshell.util.representation
import numpy as np
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.frame import read, wall
from bonsai.bim.module.frame.prices import JOINED
from bonsai.bim.module.frame.wall import CannotStand

PSET, PART_PSET = "AS_Stomme", "AS_Dimensionering"
CLASSES = {"balk": "IfcBeam", "stolpe": "IfcColumn", "regel": "IfcMember", "syll": "IfcMember"}
QUANTITIES = {"IfcBeam": "Qto_BeamBaseQuantities", "IfcColumn": "Qto_ColumnBaseQuantities", "IfcMember": "Qto_MemberBaseQuantities"}  # fmt: skip
COLOURS = {"C14": ("Konstruktionsvirke C14", (0.91, 0.80, 0.60)), "C24": ("Konstruktionsvirke C24", (0.88, 0.74, 0.52)), "GL": ("Limträ", (0.72, 0.47, 0.24)), "C25/30": ("Betong C25/30", (0.72, 0.72, 0.70))}  # fmt: skip


def data_of(assembly) -> dict | None:
    text = ifcopenshell.util.element.get_pset(assembly, PSET, "Data") if assembly is not None else None
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


_ours: tuple = (None, [])


def all_frames() -> list:
    """Every assembly made here."""
    global _ours
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        return []
    every = ifc_file.by_type("IfcElementAssembly")
    key = (id(ifc_file), tuple(e.id() for e in every))
    if _ours[0] != key:
        _ours = key, [e.id() for e in every if e.ObjectType == "STOMME" and data_of(e)]
    return [ifc_file.by_id(i) for i in _ours[1]]


def frame_of(element):
    """The frame of a wall, floor or roof; of a part of it; or the frame itself."""
    if element is None:
        return None
    if element.is_a("IfcElementAssembly"):
        return element if data_of(element) else None
    above = ifcopenshell.util.element.get_aggregate(element)
    if above is not None and above.is_a("IfcElementAssembly") and data_of(above):
        return above
    if not read.is_host(element):
        return None
    return next((a for a in all_frames() if data_of(a)["host"] == element.GlobalId), None)


def is_part(element) -> bool:
    above = ifcopenshell.util.element.get_aggregate(element) if hasattr(element, "Decomposes") else None
    return above is not None and above.is_a("IfcElementAssembly") and above.ObjectType == "STOMME"


def label(element) -> str:
    """A name one can find it by: what it is, its type and its storey."""
    what = "Wall" if element.is_a("IfcWall") else "Roof" if element.is_a("IfcRoof") or ifcopenshell.util.element.get_predefined_type(element) == "ROOF" else "Floor"  # fmt: skip
    element_type = ifcopenshell.util.element.get_type(element)
    container = ifcopenshell.util.element.get_container(element)
    name = (element_type.Name if element_type else "") or ""
    where = f" on {container.Name}" if container is not None and container.Name else ""
    size = ""
    if element.is_a("IfcWall") and (obj := tool.Ifc.get_object(element)) is not None:
        size = f", {obj.dimensions.x:.1f} m"
    return f"{what} {name}".strip() + where + size


def without_frames(elements: set) -> set:
    """For drawings: posts and beams that are seen stay, what lies inside walls and floors goes."""
    out = set()
    for element in elements:
        if element.is_a("IfcElementAssembly") and element.ObjectType == "STOMME":
            continue
        if element.is_a("IfcElement") and is_part(element) and not element.Name == "Stolpe":
            continue
        out.add(element)
    return out


def host_of(assembly):
    try:
        return tool.Ifc.get().by_guid(data_of(assembly)["host"])
    except RuntimeError:
        return None


def parts_of(assembly) -> list:
    return ifcopenshell.util.element.get_parts(assembly) or []


class _Maker:
    def __init__(self):
        self.file = tool.Ifc.get()
        self.body = ifcopenshell.util.representation.get_context(self.file, "Model", "Body", "MODEL_VIEW")
        if self.body is None:
            raise CannotStand("The project has no Model/Body/MODEL_VIEW context.")
        for name, (material, colour) in COLOURS.items():
            for grade in ("",) if name != "GL" else ("GL24h", "GL28cs", "GL28h", "GL30c", "GL30h"):
                shared.MATERIALS.setdefault(f"{material} {grade}".strip(), (colour, 0.0))
        self.materials = shared.Materials(self.file, self.body)
        self.shapes = shared.Shapes(self.file, self.materials, self.body)
        self.mm = self.shapes.mm
        self.types = {(t.is_a(), t.Name, t.PredefinedType): t for c in ("IfcBeamType", "IfcColumnType", "IfcMemberType") for t in self.file.by_type(c)}  # fmt: skip
        self.profiles: dict = {}

    @staticmethod
    def material_name(section) -> str:
        return f"Limträ {section.grade}" if section.grade.startswith("GL") else COLOURS[section.grade][0]

    def type_of(self, ifc_class: str, kind: str, section):
        """(type, profile): one of each section in the file."""
        key = (ifc_class + "Type", section.name, kind)
        found = self.types.get(key)
        if found is None:
            found = ifcopenshell.api.root.create_entity(self.file, ifc_class=key[0], name=section.name, predefined_type=kind)  # fmt: skip
            self.types[key] = found
            material = self.materials.get(self.material_name(section))[0]
            if self.file.schema == "IFC2X3":
                ifcopenshell.api.material.assign_material(self.file, products=[found], material=material)
            else:
                sets = ifcopenshell.api.material.add_material_set(self.file, name=section.name, set_type="IfcMaterialProfileSet")  # fmt: skip
                ifcopenshell.api.material.add_profile(self.file, profile_set=sets, material=material, profile=self._profile(section))  # fmt: skip
                ifcopenshell.api.material.assign_material(self.file, products=[found], type="IfcMaterialProfileSet", material=sets)  # fmt: skip
        if section.name not in self.profiles:
            sets = ifcopenshell.util.element.get_material(found)
            rows = getattr(sets, "MaterialProfiles", None)
            self.profiles[section.name] = rows[0].Profile if rows else self._profile(section)
        return found, self.profiles[section.name]

    def _profile(self, section):
        place = None
        if self.file.schema == "IFC2X3":
            place = self.file.createIfcAxis2Placement2D(self.file.createIfcCartesianPoint((0.0, 0.0)))
        return self.file.create_entity("IfcRectangleProfileDef", ProfileType="AREA", ProfileName=section.name, Position=place, XDim=section.width * self.mm, YDim=section.h * self.mm)  # fmt: skip

    def extruded(self, profile, depth: float, material: str, points, faces) -> tuple:
        """(representation, mesh) of a prism, without asking the geometry kernel."""
        f = self.file
        place = f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0)), None, None)
        item = f.createIfcExtrudedAreaSolid(profile, place, f.createIfcDirection((0.0, 0.0, 1.0)), depth * 1000 * self.mm)  # fmt: skip
        style = self.materials.get(material)[1]
        ifcopenshell.api.style.assign_item_style(f, item=item, style=style)
        representation = f.createIfcShapeRepresentation(self.body, "Body", "SweptSolid", [item])
        mesh = bpy.data.meshes.new(tool.Loader.get_mesh_name(representation))
        mesh.from_pydata(points, [], faces)
        tool.Geometry.get_mesh_props(mesh).ifc_definition_id = representation.id()
        look = tool.Ifc.get_object(style)
        if isinstance(look, bpy.types.Material):
            mesh.materials.append(look)
        return representation, mesh

    def element(self, ifc_class: str, name: str, matrix: Matrix, made: tuple, kind: str | None = None):
        representation, mesh = made
        element = ifcopenshell.api.root.create_entity(self.file, ifc_class=ifc_class, name=name, predefined_type=kind)
        ifcopenshell.api.geometry.assign_representation(self.file, product=element, representation=representation)
        obj = bpy.data.objects.new(tool.Loader.get_name(element), mesh)
        obj.matrix_world = matrix
        tool.Ifc.link(element, obj)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        return element

    def describe(self, element, use: dict, price: float, key: str, **more) -> None:
        what, most = max(use.items(), key=lambda u: u[1]) if use else ("", 0.0)
        values = {k: v for k, v in more.items()}
        if use:
            values |= {"Utnyttjande %": round(most * 100, 1), "Avgörande kontroll": what}
            values |= {f"Kontroll {k} %": round(v * 100, 1) for k, v in use.items()}
        values |= {"Pris kr": round(price), "Nyckel": key}
        shared._set_pset(self.file, element, PART_PSET, values)


def _axes(x, y, z, origin) -> Matrix:
    m = Matrix.Identity(4)
    for i, v in enumerate((x, y, z, origin)):
        for k in range(3):
            m[k][i] = float(v[k])
    return m


def _kind(part) -> str:
    if part.kind == "balk":
        return "JOIST" if "bjälke" in part.name else "LINTEL" if part.name == "Överliggare" else "BEAM"
    return {"stolpe": "COLUMN", "syll": "PLATE", "regel": "STUD"}[part.kind]


def _wall_places(host, piece, frame) -> tuple:
    """How a place in the wall's own frame (along, up) becomes one in the model."""
    depth = max((p.section.h for p in frame.parts if p.kind in ("regel", "syll")), default=0) / 1000
    y = host.band(frame.material, depth or frame.solids[0].plate.thickness / 1000)
    side = (*host.left, 0.0)

    def place(p):
        return Vector((*host.at(piece.a + p[0], y), piece.low + p[2]))

    return place, side, y


def put(maker: _Maker, assembly, frame, places=None, lift: float = 0.0, host=None, piece=None, prices=None) -> list:
    """Make its parts. Returns the new ones; `maker.keep` holds what was there before, by key."""
    new = []
    for part in frame.parts:
        if places:
            place, side, _y = places
            a, b = place(part.start), place(part.end)
            depth = Vector(side) if part.depth[1] else Vector(part.depth)
        else:
            a, b = (Vector((*p[:2], p[2] + (lift if i or part.kind != "stolpe" else 0.0))) for i, p in enumerate((part.start, part.end)))  # fmt: skip
            depth = Vector(part.depth)
        z = (b - a).normalized()
        length = (b - a).length
        ifc_class, kind = CLASSES[part.kind], _kind(part)
        if maker.file.schema == "IFC2X3" and kind == "LINTEL":
            kind = "BEAM"
        text = json.dumps([part.name, part.section.name, [round(c, 3) for c in (*a, *b, *depth)], {k: round(v, 3) for k, v in part.use.items()}])  # fmt: skip
        key = f"{zlib.crc32(text.encode()):08x}"
        if maker.keep.get(key):
            maker.keep[key].pop()
            continue
        element_type, profile = maker.type_of(ifc_class, kind, part.section)
        w, h = part.section.width / 2000, part.section.h / 2000
        ring = [(-w, -h), (w, -h), (w, h), (-w, h)]
        made = maker.extruded(profile, length, maker.material_name(part.section), *_prism(ring, length))
        element = maker.element(ifc_class, part.name, _axes(depth.cross(z), depth, z, a), made)
        maker.typed.setdefault(element_type, []).append(element)
        price = _cost(prices, part)
        more = {"Dimension": part.section.name}
        if frame.material == "CONCRETE":
            more["Armering"] = part.section.bars
        maker.describe(element, part.use, price, key, **more)
        volume = length * part.section.area / 1e6
        shared._set_pset(maker.file, element, QUANTITIES[ifc_class], {"Length": round(length * 1000 * maker.mm, 3), "NetVolume": round(volume, 5)}, qto=True)  # fmt: skip
        new.append(element)
    for solid in frame.solids:
        new += _put_solid(maker, frame, solid, places, lift, host, piece)
    return new


def _cost(prices, part) -> float:
    if hasattr(part.section, "bars"):
        return part.section.price * part.length + wall.fixing(prices, part)
    if part.joined:
        return part.length * part.section.price * part.section.pieces * JOINED
    return prices.piece(part.section, part.length) + wall.fixing(prices, part)


def _prism(ring: list, depth: float) -> tuple[list, list]:
    n = len(ring)
    points = [(x, y, 0.0) for x, y in ring] + [(x, y, depth) for x, y in ring]
    faces = [tuple(range(n))[::-1], tuple(range(n, 2 * n))]
    faces += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    return points, faces


def _put_solid(maker: _Maker, frame, solid, places, lift, host, piece) -> list:
    from shapely.geometry.polygon import orient

    t, new = solid.plate.thickness / 1000, []
    text = json.dumps([solid.name, solid.plate.name, solid.outline.wkt, [round(c, 3) for c in (places[0]((0, 0, 0)) if places else (0, 0, lift, maker.top))], round(solid.most[1], 3)])  # fmt: skip
    key = f"{zlib.crc32(text.encode()):08x}"
    if maker.keep.get(key):
        maker.keep[key].pop()
        return []
    material = COLOURS["C25/30"][0]
    for n, shape in enumerate(getattr(solid.outline, "geoms", [solid.outline])):
        shape = orient(shape)
        if places:  # x along the wall, y up, extruded across it
            place, side, _y = places
            x, up = (place((1, 0, 0)) - place((0, 0, 0))).normalized(), Vector((0, 0, 1))
            out = x.cross(up)
            matrix = _axes(x, up, out, place((0, 0, 0)) - out * (t / 2))
        else:
            matrix = Matrix.Translation((0, 0, maker.top + lift - t))
        middle = np.array(shape.exterior.coords[0][:2])
        matrix = matrix @ Matrix.Translation((*middle, 0))
        rings = [[tuple(np.array(p[:2]) - middle) for p in list(r.coords)[:-1]] for r in (shape.exterior, *shape.interiors)]  # fmt: skip
        profile = maker.shapes.builder.profile(maker.shapes._curve([(x * 1000, y * 1000) for x, y in rings[0]]), inner_curves=[maker.shapes._curve([(x * 1000, y * 1000) for x, y in r]) for r in rings[1:]])  # fmt: skip
        made = maker.extruded(profile, t, material, *_filled(rings, t))
        element = maker.element("IfcBuildingElementPart", solid.name, matrix, made)
        shared.assign_materials(maker.file, maker.shapes, [material], element)
        price = frame.price * shape.area / solid.outline.area - sum(_cost_of_cast(p) for p in frame.parts)
        maker.describe(element, solid.use, max(price, 0), key, Dimension=solid.plate.name, Armering=solid.plate.bars, **{"Armering kg/m²": solid.plate.steel, "Volym m³": round(shape.area * t, 3)})  # fmt: skip
        new.append(element)
    return new


def _cost_of_cast(part) -> float:
    return part.section.price * part.length


def _filled(rings: list, depth: float) -> tuple[list, list]:
    """A prism with holes."""
    from mathutils.geometry import tessellate_polygon

    flat = [p for r in rings for p in r]
    n = len(flat)
    points = [(x, y, 0.0) for x, y in flat] + [(x, y, depth) for x, y in flat]
    faces = []
    for a, b, c in tessellate_polygon([[Vector((x, y, 0)) for x, y in r] for r in rings]):
        p, q, r = (Vector(flat[i]) for i in (a, b, c))
        a, b, c = (a, b, c) if (q - p).cross(r - p) > 0 else (c, b, a)
        faces += [(c, b, a), (a + n, b + n, c + n)]
    start = 0
    for ring in rings:
        for i in range(len(ring)):
            a, b = start + i, start + (i + 1) % len(ring)
            faces.append((a, b, b + n, a + n))
        start += len(ring)
    return points, faces


def make(house, element, material: str = "", posts: int | None = None):
    """Work out and build the frame of a wall, a floor or a roof. Returns (assembly, its data)."""
    what, frames = work_out(house, element, material, posts)
    ifc_file, maker = tool.Ifc.get(), _Maker()
    assembly = frame_of(element)
    maker.keep, maker.typed, maker.top = {}, {}, 0.0
    old = parts_of(assembly) if assembly else []
    for part in old:
        key = ifcopenshell.util.element.get_pset(part, PART_PSET, "Nyckel")
        maker.keep.setdefault(key, []).append(part)
    if assembly is None:
        assembly = _assembly(element)
    new = []
    for frame, piece in frames:
        if what == "WALL":
            host = house.wall(element)
            new += put(maker, assembly, frame, _wall_places(host, piece, frame), 0.0, host, piece, house.prices)
        else:
            host = house.deck(element)
            maker.top = house.deck_top(host)
            new += put(maker, assembly, frame, None, house.lift(host, frame), prices=house.prices)
    gone = [p for left in maker.keep.values() for p in left]
    for part in gone:
        shared._remove(ifc_file, part)
    for element_type, elements in maker.typed.items():
        _give_type(ifc_file, element_type, elements)
    if new:
        ifcopenshell.api.aggregate.assign_object(ifc_file, products=new, relating_object=assembly)
        for part in new:
            tool.Collector.assign(tool.Ifc.get_object(part))
    data = {
        "host": element.GlobalId,
        "material": material,
        "posts": posts,
        "made": "/".join(dict.fromkeys(f.material for f, _p in frames)),
        "system": "; ".join(dict.fromkeys(f.system for f, _p in frames)) or "Framed together with the wall below",
        "price": round(sum(f.price for f, _p in frames)),
        "boards": round(sum(f.boards for f, _p in frames)),
        "guessed": round(sum(f.guessed for f, _p in frames)),
        "deep": max((f.deep for f, _p in frames), default=0),
        "most": max((f.most for f, _p in frames), key=lambda m: m[2], default=("", "", 0)),
        "seen": seen(house, element),
    }
    shared._set_pset(ifc_file, assembly, PSET, {"Data": ifc_file.createIfcText(json.dumps(data, ensure_ascii=False)), "Pris kr": data["price"], "Varav skivor kr": data["boards"], "Varav uppskattat kr": data["guessed"], "Säkerhetsklass": house.site.safety, "Snözon kN/m²": house.site.snow_zone, "Vind m/s": house.site.vb, "Terrängtyp": house.site.terrain})  # fmt: skip
    return assembly, data


def _give_type(ifc_file, element_type, elements: list) -> None:
    ifcopenshell.api.type.assign_type(ifc_file, related_objects=elements, relating_type=element_type)


def _assembly(element):
    ifc_file = tool.Ifc.get()
    kind = "Vägg" if element.is_a("IfcWall") else "Bjälklag"
    element_type = ifcopenshell.util.element.get_type(element)
    mark = element.Tag or (element_type.Name if element_type else "") or kind
    made = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcElementAssembly", name=f"Stomme {mark}")
    made.ObjectType = "STOMME"
    if hasattr(made, "PredefinedType"):
        made.PredefinedType = "USERDEFINED"
    obj = bpy.data.objects.new(tool.Loader.get_name(made), None)
    obj.empty_display_size = 0.2
    obj.matrix_world = tool.Ifc.get_object(element).matrix_world
    tool.Ifc.link(made, obj)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    if container := ifcopenshell.util.element.get_container(element):
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[made], relating_structure=container)
    tool.Collector.assign(obj)
    return made


def remove(assembly) -> None:
    ifc_file = tool.Ifc.get()
    for part in parts_of(assembly):
        shared._remove(ifc_file, part)
    shared._remove(ifc_file, assembly)


def work_out(house, element, material: str = "", posts: int | None = None) -> tuple[str, list]:
    """(WALL or DECK, [(frame, the piece of the wall)]). Raises CannotStand."""
    if element.is_a("IfcWall"):
        host = house.wall(element)
        if host is None:
            raise CannotStand("Only straight, upright walls with layers can get a frame.")
        ways = {"TIMBER": wall.timber_wall, "CONCRETE": wall.concrete_wall}
        best, why = None, ""
        pieces = house.pieces(host)
        for name in (material,) if material else tuple(ways):  # one material for the whole wall
            try:
                made = [(ways[name](house.wall_shape(host, p), house.site, house.prices), p) for p in pieces]
            except CannotStand as error:
                why = why or str(error)
                continue
            if best is None or sum(f.price for f, _p in made) < sum(f.price for f, _p in best):
                best = made
        if best is None:
            raise CannotStand(why)
        return "WALL", best
    host = house.deck(element)
    if host is None:
        raise CannotStand("This one lies on the ground, slopes, or has no walls under it.")
    house.chosen = {**(house.chosen or {}), element.id(): (material, posts)}
    return "DECK", [(house.frame(host), None)]


def seen(house, element) -> str:
    """How the wall or floor and what comes down on it looked when the frame was made."""
    if element.is_a("IfcWall"):
        host = house.wall(element)
        if host is None:
            return ""
        parts = [host.outer, round(host.room), *(round(y, 3) for y in host.studs or ())]
        for piece in house.pieces(host):
            shape = house.wall_shape(host, piece)
            parts += [[round(float(c), 3) for c in (*host.at(piece.a, host.middle), *host.at(piece.b, host.middle), piece.low, piece.high)], [[round(c, 3) for c in (o.a, o.b, o.low, o.high)] for o in shape.openings], {k: round(v, 1) for k, v in sorted(shape.line.items())}, [[round(p[0], 2), {k: round(v) for k, v in sorted(p[1].items())}, round(p[2], 2)] for p in shape.points]]  # fmt: skip
    else:
        host = house.deck(element)
        if host is None:
            return ""
        shape = house.deck_shape(host)
        parts = [[[round(c, 3) for c in p] for r in (shape.outline.exterior, *shape.outline.interiors) for p in r.coords], round(shape.top, 3), round(shape.room), [[round(c, 2) for w in shape.walls for p in w.coords for c in p]], [[[round(c, 2) for c in p], {k: round(v) for k, v in sorted(l.items())}] for p, l in shape.points], shape.floor, *([shape.joist] if host.joists else [])]  # fmt: skip
    return f"{zlib.crc32(json.dumps([parts, vars(house.site)]).encode()):08x}"
