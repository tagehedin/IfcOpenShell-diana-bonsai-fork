"""Furniture: from the solids (logic.py) to IFC and Blender (fork, 2026-12-22).

Pieces of the same kind, size and materials share one type. The type's pset AS_Mobel tells the tool what it is."""

from __future__ import annotations

import json
import math

import ifcopenshell.api.geometry
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder as cabinets
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.furniture import fittings, foliage, goods, logic, porcelain, side_shapes, symbols

PSET = "AS_Mobel"
for _part, _name in goods.NAMES.items():
    shared.MATERIALS.setdefault(_name, (goods.COLOURS[_part], 0.0))
shared.MATERIALS.setdefault("Spegel", ((0.74, 0.79, 0.82), 0.0))
# IFC2X3 has no such class: (class, predefined type)
IN_IFC2X3 = {
    fittings.AUDIOVISUAL: ("IfcElectricAppliance", "TV"),
    fittings.BOARD: ("IfcBuildingElementProxy", "CONSUMERUNIT"),
    fittings.SWITCH: (fittings.SWITCH, "USERDEFINED"),
}


def data_of(element) -> dict | None:
    if element is None:
        return None
    text = ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("kind") in logic.KINDS else None


def add_uvs(element) -> bool:
    """Put the leaves' uvs on the Blender mesh of a plant or tree (or its type). An IFC file can only hold uvs together
    with a picture, so they come from the type's settings instead, and can be put back after a file is opened."""
    data, obj = data_of(element), tool.Ifc.get_object(element)
    if (
        not data
        or data.get("shape") != foliage.shape_of(data["kind"])
        or obj is None
        or not obj.data
        or not obj.data.polygons
    ):
        return False
    mesh, uvs = obj.data, {}

    def place(x, y, z):  # tenths of a millimetre
        return round(x * 10), round(y * 10), round(z * 10)

    for _, points, triangles, uv in foliage.meshes(
        data["kind"], data["width"], data["depth"], data["height"], data["pot"]
    ):
        corners = [place(*p) for p in points]
        for t in triangles:
            uvs[frozenset(corners[i] for i in t)] = {corners[i]: uv[i] for i in t}
    corners = [place(*(c * 1000 for c in v.co)) for v in mesh.vertices]
    layer = mesh.uv_layers.get("UVMap") or mesh.uv_layers.new(name="UVMap")
    found = 0
    for polygon in mesh.polygons:
        face = uvs.get(frozenset(corners[i] for i in polygon.vertices))
        if face:
            found += 1
            for loop, vertex in zip(polygon.loop_indices, polygon.vertices):
                layer.data[loop].uv = face[corners[vertex]]
    return found == len(mesh.polygons)


class Maker(cabinets.Maker):
    def _solids(self, solids, loose=()):
        """loose: meshes that lie on them, as goods.meshes gives them."""
        b, mm, items = self.shapes.builder, self.shapes.mm, []
        if loose and self.ifc2x3:  # which has no name for a shape that is both solids and surfaces
            items = [self._prism(*solid) for solid in solids] + self._triangles(loose)
            return b.get_representation(self.body, items, "SurfaceModel")
        for part, outline, z0, z1, hole in solids:
            side = hole == side_shapes.SIDE  # seen from the side: goes along the piece's back
            front = hole == side_shapes.FRONT  # seen from the front: goes into the piece
            inner = [self.shapes._curve(hole)] if hole and not side and not front else []
            profile = b.profile(self.shapes._curve(outline), inner_curves=inner)
            if side:
                item = b.extrude(profile, (z1 - z0) * mm, position=(z0 * mm, 0.0, 0.0), **b.extrude_kwargs("X"))
            elif front:
                item = b.extrude(profile, (z1 - z0) * mm, position=(0.0, z0 * mm, 0.0), **b.extrude_kwargs("Y"))
            else:
                item = b.extrude(profile, (z1 - z0) * mm, position=(0.0, 0.0, z0 * mm))
            style = self.materials.get(self.names[part])[1]
            ifcopenshell.api.style.assign_item_style(self.file, item=item, style=style)
            items.append(item)
        if not loose:
            return b.get_representation(self.body, items)
        items += self._triangles(loose)
        return b.get_representation(self.body, items, "SurfaceOrSolidModel")

    def _prism(self, part: str, outline, z0: float, z1: float, hole):
        """A solid with straight sides and no hole, as its faces."""
        mm, n = self.shapes.mm, len(outline)
        if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, (*outline[1:], outline[0]))) < 0:
            outline = outline[::-1]  # or the faces would look inwards
        side = hole == side_shapes.SIDE
        points = [((z, *p) if side else (*p, z)) for z in (z0, z1) for p in outline]
        corners = [self.file.createIfcCartesianPoint([float(c * mm) for c in p]) for p in points]
        rings = [range(n)[::-1], range(n, 2 * n)]
        rings += [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
        return self._faces(part, [[corners[i] for i in ring] for ring in rings])

    def _faces(self, part: str, rings):
        loops = [self.file.createIfcPolyLoop(ring) for ring in rings]
        faces = [self.file.createIfcFace([self.file.createIfcFaceOuterBound(loop, True)]) for loop in loops]
        item = self.file.createIfcFaceBasedSurfaceModel([self.file.createIfcConnectedFaceSet(faces)])
        ifcopenshell.api.style.assign_item_style(self.file, item=item, style=self.materials.get(self.names[part])[1])
        return item

    def _meshes(self, meshes, closed: bool = False):
        """Leaves and trunks, and porcelain: triangles, one item per part."""
        kind = "SurfaceModel" if self.ifc2x3 else "Tessellation"
        return self.shapes.builder.get_representation(self.body, self._triangles(meshes, closed), kind)

    def _triangles(self, meshes, closed: bool = False) -> list:
        mm, items = self.shapes.mm, []
        for part, points, triangles, _ in meshes:
            points = [tuple(c * mm for c in p) for p in points]
            if self.ifc2x3:
                corners = [self.file.createIfcCartesianPoint(p) for p in points]
                items.append(self._faces(part, [[corners[i] for i in t] for t in triangles]))
                continue
            item = self.shapes.builder.triangulated_face_set(points, triangles)
            item.Closed = closed
            style = self.materials.get(self.names[part])[1]
            ifcopenshell.api.style.assign_item_style(self.file, item=item, style=style)
            items.append(item)
        return items

    def piece_type(
        self,
        kind: str,
        width: float,
        depth: float,
        height: float,
        cord: float = 0.0,
        pot: bool = True,
        letter: str | None = None,
    ):
        """letter: what a plan writes on it; None for that of its kind, empty for nothing."""
        _, name, _, predefined, _, _ = logic.KINDS[kind]
        ifc_class = logic.class_of(kind, pot)
        if ifc_class == logic.LANDSCAPE and self.file.schema == "IFC4X3" and kind not in ("BOULDER", "ROCK_LEDGE"):
            predefined = "VEGETATION"
        if self.ifc2x3 and ifc_class in IN_IFC2X3:
            predefined = IN_IFC2X3[ifc_class][1]
        ifc_class = self.type_class(ifc_class)
        solids = logic.solids(kind, width, depth, height, cord, pot)
        loose = []
        if kind == "MARKET_STALL":
            loose = goods.meshes(width, depth, *side_shapes.crates(width, depth, height))
            self.names.update({k: v for k, v in goods.NAMES.items() if k not in self.names})
        parts = list(dict.fromkeys(s[0] for s in (*solids, *loose)))
        data = {"kind": kind, "width": width, "depth": depth, "height": height, "cord": cord}
        if kind in foliage.KINDS:
            data["shape"], data["pot"] = foliage.shape_of(kind), pot
            if pot != logic.usually_potted(kind):
                name += " i kruka" if pot else " utan kruka"
        if kind in porcelain.KINDS:
            data["shape"] = porcelain.SHAPE
        if loose:
            data["goods"] = goods.SHAPE
        data["materials"] = {p: self.names[p] for p in parts}
        usual = fittings.LETTERS.get(kind, "")
        if usual or letter:
            data["letter"] = usual if letter is None else letter
        for found in self.file.by_type(ifc_class + "Type"):
            if {k: v for k, v in (data_of(found) or {}).items() if k != "title"} == data:
                if not cabinets.is_mirror_image(found):
                    return found
        title = f"{name} {width:.0f}x{depth:.0f}" + (f"x{height:.0f}" if height != logic.KINDS[kind][4][2] else "")
        title += cabinets.letter_mark(data.get("letter", ""), usual)
        title = data["title"] = shared.free_name(self.file, ifc_class + "Type", title)
        if kind in porcelain.KINDS:
            shape = self._meshes(porcelain.meshes(kind, width, depth, height), closed=True)
        else:
            shape = self._meshes(solids) if kind in foliage.KINDS else self._solids(solids, loose)
        element = self.make_type(ifc_class + "Type", title, predefined, parts, shape, PSET, data)
        if predefined == "USERDEFINED":  # has to be said what it is
            element.ElementType = kind
        if kind in fittings.BUILT_IN:  # so that drawings have it black, as the walls' own, and not grey as furniture
            shared._set_pset(self.file, element, cabinets.COMMON, {"IsBuiltIn": True})
        add_uvs(element)
        return element

    def type_class(self, ifc_class: str) -> str:
        if self.ifc2x3 and ifc_class in IN_IFC2X3:
            return IN_IFC2X3[ifc_class][0]
        return "IfcBuildingElementProxy" if self.ifc2x3 and ifc_class in (logic.LANDSCAPE, logic.SOLAR) else ifc_class

    def occurrence_class(self, kind: str, pot: bool = True) -> str:
        ifc_class = logic.class_of(kind, pot)
        if not self.ifc2x3:
            return ifc_class
        if ifc_class in (logic.LANDSCAPE, logic.SOLAR, fittings.BOARD):
            return self.type_class(ifc_class)
        if ifc_class == fittings.TRANSPORT:
            return ifc_class
        if ifc_class in (fittings.VALVE, fittings.SWITCH):
            return "IfcFlowController"
        return "IfcFurnishingElement" if ifc_class == logic.FURNITURE else "IfcFlowTerminal"


def place(kind: str, back: Vector, front: Vector, settings: dict) -> list:
    """Pieces with the middle of their back at a point (metres, on the floor), facing a direction."""
    maker, container = Maker(settings["materials"]), tool.Root.get_default_container()
    relating_type = maker.piece_type(kind, *settings["size"], settings["cord"], settings["pot"], settings.get("letter"))
    turn = Matrix.Rotation(math.atan2(front.y, front.x) + math.pi / 2, 4, "Z")
    matrix = Matrix.Translation(back + Vector((0.0, 0.0, settings["above_floor"] / 1000))) @ turn
    return [
        maker.cabinet(
            relating_type,
            matrix @ Matrix.Translation((x / 1000, 0.0, 0.0)),
            container,
            maker.occurrence_class(kind, settings["pot"]),
        )
        for x in logic.row(settings["count"], settings["spacing"])
    ]


def change(element, settings: dict) -> bool:
    """Give a piece the panel's size and materials. It stays the same kind, where it is, and a
    plant keeps its pot or stays without: that decides its IFC class. So does its letter, unless a new one is given."""
    data = data_of(element)
    if data is None:
        return False
    maker = Maker(settings["materials"])
    letter = settings["letter"] if "letter" in settings else data.get("letter")
    new = maker.piece_type(data["kind"], *settings["size"], settings["cord"], data.get("pot", True), letter)
    old = ifcopenshell.util.element.get_type(element)
    new = cabinets.same_hand(old, new)
    if new == old:
        return False
    old_name = old.Name if old else None
    if data["kind"] in logic.CENTRED:  # its middle stays where it is; the origin is at the back
        obj = tool.Ifc.get_object(element)
        obj.matrix_world = obj.matrix_world @ Matrix.Translation(
            (0.0, (settings["size"][1] - data["depth"]) / 2000, 0.0)
        )
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=new)
    if element.Name == old_name:  # keep a name the user has given
        element.Name = new.Name
        tool.Root.set_object_name(tool.Ifc.get_object(element), element)
    cabinets.remove_unused(old, data, PSET)
    return True


def has_older_shape(element_type) -> bool:
    """A WC or wash basin made before they were rounded."""
    data = data_of(element_type)
    return data is not None and data["kind"] in porcelain.KINDS and data.get("shape") != porcelain.SHAPE


def renew(element_type) -> None:
    """The shape a new one has, in 3D and in drawings. Every piece of the type follows, where it stands."""
    data = data_of(element_type)
    maker = Maker(data["materials"])
    meshes = porcelain.meshes(data["kind"], data["width"], data["depth"], data["height"])
    data["shape"] = porcelain.SHAPE
    obj = tool.Ifc.get_object(element_type)
    tool.Model.replace_object_ifc_representation(maker.body, obj, maker._meshes(meshes, closed=True))
    text = maker.file.createIfcText(json.dumps(data, ensure_ascii=False))
    shared._set_pset(maker.file, element_type, PSET, {"Data": text})
    if old := ifcopenshell.util.representation.get_representation(element_type, "Plan", "Body", "PLAN_VIEW"):
        old = ifcopenshell.util.representation.resolve_representation(old)
        ifcopenshell.api.geometry.unassign_representation(maker.file, product=element_type, representation=old)
        ifcopenshell.api.geometry.remove_representation(maker.file, representation=old)
    symbols.store(maker.file, element_type)


def set_type_letter(element, letter: str) -> None:
    """What plans write on every piece like this one."""
    usual = fittings.LETTERS.get(data_of(element)["kind"], "")
    cabinets.set_letter_of_all(element, letter, data_of, PSET, usual)


def set_letter(element, letter: str) -> bool:
    """What a plan writes on this piece; empty for nothing."""
    data = data_of(element)
    if data is None or logic.letter_of(data) == letter:
        return False
    size = data["width"], data["depth"], data["height"]
    settings = {"size": size, "cord": data.get("cord", 0.0), "materials": data["materials"], "letter": letter}
    return change(element, settings)
