"""Cabinets: from the modules (logic.py) to IFC and Blender (fork, 2026-12-22).

Every cabinet is its own IfcFurniture and all of the same kind and size share one IfcFurnitureType, so they can be counted
and scheduled. Worktop and filler are objects of their own. The type's pset AS_Skap tells the tool what it is."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.cabinets import logic
from bonsai.bim.module.curtain_wall import builder as shared

PSET = "AS_Skap"
OVEN = "Svart glas"


def data_of(element) -> dict | None:
    """What this cabinet is: kind, width, depth, height and materials."""
    if element is None:
        return None
    text = ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("kind") in logic.KINDS else None


class Maker:
    def __init__(self, materials: dict[str, str]):
        """materials: part (front, carcass, plinth, worktop) -> material name"""
        self.file = tool.Ifc.get()
        self.body = ifcopenshell.util.representation.get_context(self.file, "Model", "Body", "MODEL_VIEW")
        if self.body is None:
            raise logic.CabinetError("The project has no Model/Body/MODEL_VIEW context.")
        self.names = dict(materials, oven=OVEN)
        self.materials = shared.Materials(self.file, self.body)
        self.shapes = shared.Shapes(self.file, self.materials, self.body)
        self.ifc2x3 = self.file.schema == "IFC2X3"

    def _shape(self, boxes):
        items = []
        for part, (x0, y0, z0, x1, y1, z1) in boxes:
            item = self.shapes.front((x0, z0, x1, z1), y0, y1)
            style = self.materials.get(self.names[part])[1]
            ifcopenshell.api.style.assign_item_style(self.file, item=item, style=style)
            items.append(item)
        return self.shapes.builder.get_representation(self.body, items)

    def _set_materials(self, element, parts):
        names = list(dict.fromkeys(self.names[p] for p in parts))
        materials = [self.materials.get(n)[0] for n in names]
        if len(materials) == 1:
            ifcopenshell.api.material.assign_material(self.file, products=[element], material=materials[0])
            return
        if self.ifc2x3:
            kind, container = "IfcMaterialList", self.file.create_entity("IfcMaterialList", Materials=materials)
        else:
            kind, container = "IfcMaterialConstituentSet", shared.constituent_set(self.file, names, materials)
        ifcopenshell.api.material.assign_material(self.file, products=[element], type=kind, material=container)

    def type_for(self, kind: str, width: float, depth: float, height: float):
        """The shared type of this kind and size, made if the project has none."""
        run, _, name, _ = logic.KINDS[kind]
        parts = [p for p, _ in logic.boxes(kind, width, depth, height)]
        used = {p: self.names[p] for p in dict.fromkeys(parts)}
        data = {"kind": kind, "width": width, "depth": depth, "height": height, "materials": used}
        for found in self.file.by_type("IfcFurnitureType"):
            if {k: v for k, v in (data_of(found) or {}).items() if k != "all_materials"} == data:
                return found
        data["all_materials"] = self.names  # also those this kind has no part for: they come back with the next change
        _, _, usual_height, usual_depth, _ = logic.RUNS[run]
        title = f"{name} {width:.0f}"
        title += f" D{depth:.0f}" if depth != usual_depth else ""
        title += f" H{height:.0f}" if height != usual_height else ""
        title = shared.free_name(self.file, "IfcFurnitureType", title)  # the same size in other materials
        predefined = "SHELF" if kind.endswith("OPEN") else "CABINET"
        shape = self._shape(logic.boxes(kind, width, depth, height))
        element = self.make_type("IfcFurnitureType", title, predefined, parts, shape, PSET, data)
        if not self.ifc2x3:
            mm = self.shapes.mm
            size = {"NominalLength": width * mm, "NominalDepth": depth * mm, "NominalHeight": height * mm}
            shared._set_pset(self.file, element, "Pset_FurnitureTypeCommon", size)
        return element

    def make_type(self, ifc_class: str, title: str, predefined: str, parts, representation, pset: str, data: dict):
        """A new type with its object, materials, shape and the pset the tool reads back."""
        element = ifcopenshell.api.root.create_entity(self.file, ifc_class=ifc_class, name=title)
        if hasattr(element, "PredefinedType"):
            try:
                element.PredefinedType = predefined
            except (RuntimeError, ValueError):  # not a word this IFC version knows
                element.PredefinedType, element.ElementType = "USERDEFINED", predefined
        if hasattr(element, "AssemblyPlace"):
            element.AssemblyPlace = "FACTORY"
        obj = bpy.data.objects.new(title, bpy.data.meshes.new(title))
        tool.Ifc.link(element, obj)
        tool.Root.set_object_name(obj, element)
        tool.Collector.assign(obj, should_clean_users_collection=True)
        self._set_materials(element, parts)
        tool.Model.replace_object_ifc_representation(self.body, obj, representation)
        text = self.file.createIfcText(json.dumps(data, ensure_ascii=False))
        shared._set_pset(self.file, element, pset, {"Data": text})
        from bonsai.bim.module.furniture import symbols

        symbols.store(self.file, element)  # its 2D shapes for drawings
        return element

    def _element(self, name: str, matrix: Matrix, container, ifc_class: str = ""):
        ifc_class = ifc_class or ("IfcFurnishingElement" if self.ifc2x3 else "IfcFurniture")
        element = ifcopenshell.api.root.create_entity(self.file, ifc_class=ifc_class, name=name)
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        obj.matrix_world = matrix
        tool.Ifc.link(element, obj)
        tool.Root.set_object_name(obj, element)
        if container is not None:
            ifcopenshell.api.spatial.assign_container(self.file, products=[element], relating_structure=container)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        tool.Collector.assign(obj, should_clean_users_collection=True)
        return element, obj

    def cabinet(self, relating_type, matrix: Matrix, container, ifc_class: str = ""):
        element, _ = self._element(relating_type.Name, matrix, container, ifc_class)
        bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating_type)
        return element

    def loose(self, name: str, part: str, box: tuple, matrix: Matrix, container):
        """A worktop or filler: its size belongs to this one place, so it has no type."""
        element, obj = self._element(name, matrix, container)
        self._set_materials(element, [part])
        tool.Model.replace_object_ifc_representation(self.body, obj, self._shape([(part, box)]))
        from bonsai.bim.module.furniture import symbols

        symbols.store(self.file, element)  # or a plan would draw a tall filler as a wall it cuts through
        return element


def matrix_of(start: Vector, finish: Vector, room_on_right: bool) -> tuple[Matrix, float]:
    """The run's own frame (see logic.py) and its length in mm. The room is where the fronts are."""
    a, b = (start, finish) if room_on_right else (finish, start)
    along = b - a
    turn = Matrix.Rotation(math.atan2(along.y, along.x), 4, "Z")
    return Matrix.Translation(a) @ turn, along.xy.length * 1000


def make_run(run: str, start: Vector, finish: Vector, room_on_right: bool, settings: dict) -> list:
    """Cabinets, filler and worktop from start to finish (metres, standing on their z)."""
    _, underside, _, _, kind = logic.RUNS[run]
    matrix, length = matrix_of(start, finish, room_on_right)
    widths, filler = logic.split(length)
    # "at the start" is where the user began to draw, which is the right-hand end when the room is on the left
    first = settings["filler_at_start"] == room_on_right
    cabinets, filler_x = logic.place(widths, filler, first)
    maker, container = Maker(settings["materials"]), tool.Root.get_default_container()
    depth, height = settings["depth"], settings["height"]
    logic.boxes(kind, min(widths), depth, height)  # raises before anything is made

    def at(x):
        return matrix @ Matrix.Translation((x / 1000, 0.0, underside / 1000))

    out = [maker.cabinet(maker.type_for(kind, w, depth, height), at(x), container) for x, w in cabinets]
    if filler_x is not None:
        box = (0.0, -depth, 0.0, filler, 0.0, height)
        out.append(maker.loose(f"Passbit {filler:.0f}", "front", box, at(filler_x), container))
    if run == "BASE" and settings["worktop"]:
        box = (0.0, -depth - logic.WORKTOP_OVERHANG, 0.0, length, 0.0, logic.WORKTOP)
        top = matrix @ Matrix.Translation((0.0, 0.0, height / 1000))
        out.append(maker.loose(f"Bänkskiva {length:.0f}", "worktop", box, top, container))
    return out


def change(element, kind: str) -> bool:
    """Swap a cabinet for another kind of the same size and materials."""
    data = data_of(element)
    if data is None or logic.KINDS[data["kind"]][0] != logic.KINDS[kind][0] or data["kind"] == kind:
        return False
    names = {"front": "Vit lucka", "carcass": "Vit lucka", "plinth": "Vit lucka", "worktop": "Rostfritt stål"}
    maker = Maker({**names, **data.get("all_materials", {}), **data["materials"]})
    new = maker.type_for(kind, data["width"], data["depth"], data["height"])
    old_name = ifcopenshell.util.element.get_type(element).Name
    bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=new)
    if element.Name == old_name:  # keep a name the user has given
        element.Name = new.Name
        tool.Root.set_object_name(tool.Ifc.get_object(element), element)
    return True
