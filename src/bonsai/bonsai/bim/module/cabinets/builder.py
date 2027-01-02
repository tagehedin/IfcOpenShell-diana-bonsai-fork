"""Cabinets: from the modules (logic.py) to IFC and Blender (fork, 2026-12-22).

Every cabinet is its own IfcFurniture and all of the same kind and size share one IfcFurnitureType, so they can be counted
and scheduled; a fridge or a dishwasher is an IfcElectricAppliance. Worktop, filler and end panel are objects of their own.
The type's pset AS_Skap tells the tool what it is; on a worktop, filler or panel it stands on the object itself."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.type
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
FIXED = {"oven": OVEN, "steel": "Rostfritt stål", "appliance": "Vitt stål"}  # parts whose material is not asked for
COMMON = "Pset_FurnitureTypeCommon"
PART = "Part"  # the property of a loose piece: FILLER, PANEL or WORKTOP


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


def is_mirror_image(element_type) -> bool:
    """A type made for mirrored copies (block/mirrored_types.py). It has the settings of the type it is the image of."""
    from bonsai.bim.module.block import mirrored_types

    return bool(ifcopenshell.util.element.get_pset(element_type, mirrored_types.PSET, "Of"))


def same_hand(old, new):
    """The new type of a piece that had the old one: in a mirrored copy the mirror image of it."""
    from bonsai.bim.module.block import mirrored_types

    if old is None or not is_mirror_image(old):
        return new
    return mirrored_types.twin_of(new, tool.Ifc.get_object(new))[0] or new


class Maker:
    def __init__(self, materials: dict[str, str]):
        """materials: part (front, carcass, plinth, worktop) -> material name"""
        self.file = tool.Ifc.get()
        self.body = ifcopenshell.util.representation.get_context(self.file, "Model", "Body", "MODEL_VIEW")
        if self.body is None:
            raise logic.CabinetError("The project has no Model/Body/MODEL_VIEW context.")
        self.names = {**FIXED, **materials}
        self.materials = shared.Materials(self.file, self.body)
        self.shapes = shared.Shapes(self.file, self.materials, self.body)
        self.ifc2x3 = self.file.schema == "IFC2X3"

    def _shape(self, boxes, holes=()):
        """holes: (x0, y0, x1, y1) cut through the boxes, which are then extruded up instead of back."""
        items, mm = [], self.shapes.mm
        for part, (x0, y0, z0, x1, y1, z1) in boxes:
            if holes:
                rings = [[(a, b), (c, b), (c, d), (a, d)] for a, b, c, d in ((x0, y0, x1, y1), *holes)]
                outer, *inner = map(self.shapes._curve, rings)
                profile = self.shapes.builder.profile(outer, inner_curves=inner)
                item = self.shapes.builder.extrude(profile, (z1 - z0) * mm, position=(0.0, 0.0, z0 * mm))
            else:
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

    def class_of(self, kind: str) -> tuple[str, str]:
        """(class of each one, predefined type) of a kind"""
        if kind in logic.APPLIANCES:
            ifc_class, predefined = logic.APPLIANCES[kind]
            return ("IfcFlowTerminal" if self.ifc2x3 else ifc_class), predefined
        return "IfcFurnishingElement" if self.ifc2x3 else "IfcFurniture", "SHELF" if kind.endswith(
            "OPEN"
        ) else "CABINET"

    def type_for(self, kind: str, width: float, depth: float, height: float, plinth: float = logic.PLINTH, letter=None):
        """The shared type of this kind and size, made if the project has none. letter: what a plan writes on it; None
        for that of its kind, empty for nothing."""
        _, _, name, _ = logic.KINDS[kind]
        boxes = logic.boxes(kind, width, depth, height, plinth) + logic.in_worktop(kind, width, depth, height)
        parts = [p for p, _ in boxes]
        used = {p: self.names[p] for p in dict.fromkeys(parts)}
        data = {"kind": kind, "width": width, "depth": depth, "height": height, "materials": used}
        if plinth != logic.PLINTH and logic.KINDS[kind][0] != "WALL" and kind not in logic.COLD:
            data["plinth"] = plinth
        usual = logic.LETTERS.get(kind, "")
        data["letter"] = usual if letter is None else letter
        ifc_class = (logic.APPLIANCE if kind in logic.APPLIANCES else "IfcFurniture") + "Type"
        for found in self.file.by_type(ifc_class):
            had = data_of(found)
            if had is None or had["kind"] != kind or is_mirror_image(found):
                continue
            had = {k: v for k, v in had.items() if k not in ("all_materials", "title")}
            if {**had, "letter": logic.letter_of(had)} == data:  # types from before 2027 have no letter written down
                return found
        if not data["letter"] and not usual:
            del data["letter"]
        data["all_materials"] = self.names  # also those this kind has no part for: they come back with the next change
        _, usual_height, usual_depth = logic.usual(kind)
        title = f"{name} {width:.0f}"
        title += f" D{depth:.0f}" if depth != usual_depth else ""
        title += f" H{height:.0f}" if height != usual_height else ""
        title += f" S{plinth:.0f}" if "plinth" in data else ""
        title += letter_mark(data.get("letter", ""), usual)
        title = data["title"] = shared.free_name(self.file, ifc_class, title)  # the same size in other materials
        shape = self._shape(boxes)
        element = self.make_type(ifc_class, title, self.class_of(kind)[1], parts, shape, PSET, data)
        mm = self.shapes.mm
        size = {"NominalLength": width * mm, "NominalDepth": depth * mm, "NominalHeight": height * mm}
        if (
            ifc_class == "IfcFurnitureType"
        ):  # built in: drawings have it on a layer apart from loose furniture, in black
            common = {"IsBuiltIn": True} if self.ifc2x3 else {**size, "IsBuiltIn": True}
            shared._set_pset(self.file, element, COMMON, common)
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

    def give_type(self, element, relating_type):
        """Another type for a cabinet that stands there. It stays the same element, also when it becomes an appliance:
        then its class is another."""
        kind = data_of(relating_type)["kind"]
        ifc_class = self.class_of(kind)[0]
        if element.is_a() != ifc_class:
            ifcopenshell.api.type.unassign_type(self.file, related_objects=[element])
            element = ifcopenshell.api.root.reassign_class(self.file, product=element, ifc_class=ifc_class)
        bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=relating_type)
        return element

    def loose(self, name: str, part: str, box: tuple, matrix: Matrix, container, kind: str = "", holes=()):
        """A worktop, filler or end panel: its size belongs to this one place, so it has no type."""
        element, obj = self._element(name, matrix, container)
        self._set_materials(element, [part])
        self._give_shape(element, obj, part, box, holes)
        set_part(element, kind or ("WORKTOP" if part == "worktop" else "FILLER"))
        shared._set_pset(self.file, element, COMMON, {"IsBuiltIn": True})  # drawn as the cabinets beside it
        return element

    def _give_shape(self, element, obj, part: str, box: tuple, holes) -> None:
        tool.Model.replace_object_ifc_representation(self.body, obj, self._shape([(part, box)], holes))
        from bonsai.bim.module.furniture import symbols

        symbols.store(self.file, element)  # or a plan would draw a tall filler as a wall it cuts through

    def reshape(self, element, name: str, part: str, box: tuple, holes=()) -> None:
        """Give a loose piece another size. What else is known about it stays, also a name the user has given."""
        material = ifcopenshell.util.element.get_material(element)
        if material is not None and material.is_a("IfcMaterial"):
            self.names[part] = material.Name
        if old := ifcopenshell.util.representation.get_representation(element, "Plan", "Body", "PLAN_VIEW"):
            ifcopenshell.api.geometry.unassign_representation(self.file, product=element, representation=old)
            ifcopenshell.api.geometry.remove_representation(self.file, representation=old)
        obj = tool.Ifc.get_object(element)
        self._give_shape(element, obj, part, box, holes)
        words = (element.Name or "").split(" ")
        if len(words) == 2 and words[0] == name.split(" ")[0] and words[1].isdigit():  # the tool's own
            element.Name = name
            tool.Root.set_object_name(obj, element)


def set_part(element, kind: str) -> None:
    """Write on a loose piece what it is, so that it is known again when its name is another (row.py)."""
    shared._set_pset(tool.Ifc.get(), element, PSET, {PART: kind})


def letter_mark(letter: str, usual: str) -> str:
    """What the name of a type says about its letter when that is another than its kind has."""
    return "" if letter == usual else f" ({letter})" if letter else " (utan bokstav)"


def same_types(element, read) -> list:
    """The type of a piece and every other made alike: its mirror image, and those of the same size and materials.
    read: data_of, of the module that made it."""

    def settings(element_type):
        data = read(element_type)
        return data and {k: v for k, v in data.items() if k not in ("all_materials", "title")}

    own = ifcopenshell.util.element.get_type(element) or element
    wanted = settings(own)
    if not wanted:
        return []
    return [own, *(t for t in tool.Ifc.get().by_type(own.is_a()) if t != own and settings(t) == wanted)]


def set_letter_of_all(element, letter: str, read, pset: str, usual: str) -> None:
    """What plans write on every piece that is made as this one. The types stay the same ones, so the pieces stay as
    they are, in blocks too; a name that says another letter is put right."""
    file = tool.Ifc.get()
    for element_type in same_types(element, read):
        data, old = read(element_type), element_type.Name or ""
        said = letter_mark(usual if data.get("letter") is None else data["letter"], usual)
        data["letter"] = letter
        if said and said in old:
            new = shared.free_name(file, element_type.is_a(), old.replace(said, letter_mark(letter, usual)))
            if data.get("title") == old:
                data["title"] = new
            for thing in (element_type, *ifcopenshell.util.element.get_types(element_type)):
                if thing.Name == old:  # not a name the user has given
                    thing.Name = new
                    if obj := tool.Ifc.get_object(thing):
                        tool.Root.set_object_name(obj, thing)
        shared._set_pset(file, element_type, pset, {"Data": file.createIfcText(json.dumps(data, ensure_ascii=False))})


def matrix_of(start: Vector, finish: Vector, room_on_right: bool) -> tuple[Matrix, float]:
    """The run's own frame (see logic.py) and its length in mm. The room is where the fronts are."""
    a, b = (start, finish) if room_on_right else (finish, start)
    along = b - a
    turn = Matrix.Rotation(math.atan2(along.y, along.x), 4, "Z")
    return Matrix.Translation(a) @ turn, along.xy.length * 1000


def make_run(run: str, start: Vector, finish: Vector, room_on_right: bool, settings: dict) -> list:
    """Cabinets, filler and worktop from start to finish (metres, standing on their z). settings as
    ForkCabinetProperties.to_settings gives them; kind, module, underside, plinth and overhang can be left out."""
    _, underside, _, _, kind = logic.RUNS[run]
    kind = settings.get("kind") or kind
    underside = settings.get("underside", underside)
    plinth, module = settings.get("plinth", logic.PLINTH), settings.get("module", logic.MODULES[0])
    matrix, length = matrix_of(start, finish, room_on_right)
    widths, filler = logic.split(length, module)
    # "at the start" is where the user began to draw, which is the right-hand end when the room is on the left
    first = settings["filler_at_start"] == room_on_right
    cabinets, filler_x = logic.place(widths, filler, first)
    maker, container = Maker(settings["materials"]), tool.Root.get_default_container()
    depth, height = settings["depth"], settings["height"]
    logic.boxes(kind, min(widths), depth, height, plinth)  # raises before anything is made

    def at(x):
        return matrix @ Matrix.Translation((x / 1000, 0.0, underside / 1000))

    ifc_class = maker.class_of(kind)[0]
    out = [
        maker.cabinet(maker.type_for(kind, w, depth, height, plinth), at(x), container, ifc_class) for x, w in cabinets
    ]
    if filler_x is not None:
        box = (0.0, -depth, 0.0, filler, 0.0, height)
        out.append(maker.loose(f"Passbit {filler:.0f}", "front", box, at(filler_x), container))
    if run == "BASE" and settings["worktop"]:
        overhang = settings.get("overhang", logic.WORKTOP_OVERHANG)
        box = (0.0, -depth - overhang, 0.0, length, 0.0, logic.WORKTOP)
        top = matrix @ Matrix.Translation((0.0, 0.0, (underside + height) / 1000))
        cut = [(x + a, b, x + c, d) for x, w in cabinets for a, b, c, d in logic.holes(kind, w, depth)]
        out.append(maker.loose(f"Bänkskiva {length:.0f}", "worktop", box, top, container, holes=cut))
    return out


MATERIALS = {"front": "Vit lucka", "carcass": "Vit lucka", "plinth": "Vit lucka", "worktop": "Rostfritt stål"}


def materials_of(data: dict) -> dict[str, str]:
    """All the materials of a cabinet, also of the parts its kind does not have."""
    return {**MATERIALS, **data.get("all_materials", {}), **data["materials"]}


def change(element, kind: str) -> bool:
    """Swap a cabinet for another kind of the same width and materials. Its height and depth stay too, unless they are
    the usual ones and the other kind has others."""
    data = data_of(element)
    if data is None or logic.KINDS[data["kind"]][0] != logic.KINDS[kind][0] or data["kind"] == kind:
        return False
    letter = data.get("letter")
    if letter == logic.LETTERS.get(data["kind"], ""):
        letter = None  # that of the kind it was
    depth, height = data["depth"], data["height"]
    if logic.KINDS[kind][0] != "WALL":  # a fridge is not as high as a tall cabinet
        (_, was_high, was_deep), (_, high, deep) = logic.usual(data["kind"]), logic.usual(kind)
        height, depth = high if height == was_high else height, deep if depth == was_deep else depth
    swap(element, kind, data["width"], depth, height, data.get("plinth", logic.PLINTH), letter)
    return True


def swap(element, kind: str, width: float, depth: float, height: float, plinth: float, letter, materials=None):
    """Give a cabinet that stands there another kind or size. Returns the element, which is still the same one."""
    old = ifcopenshell.util.element.get_type(element)
    data = data_of(element)
    maker = Maker(materials or materials_of(data))
    new = same_hand(old, maker.type_for(kind, width, depth, height, plinth, letter))
    if new == old:
        return element
    old_name = old.Name if old else None
    element = maker.give_type(element, new)
    if element.Name == old_name:  # keep a name the user has given
        element.Name = new.Name
        tool.Root.set_object_name(tool.Ifc.get_object(element), element)
    remove_unused(old, data, PSET)
    return element


OWN_COMMON = {"id", "IsBuiltIn", "NominalLength", "NominalDepth", "NominalHeight"}  # what the tools write in COMMON


def _untouched(element_type, data: dict, pset: str) -> bool:
    """Made by this tool and nothing added since: no other name, description, properties, classification or document.
    Anything else is the user's."""
    if any(not rel.is_a("IfcRelAssociatesMaterial") for rel in getattr(element_type, "HasAssociations", None) or ()):
        return False
    title = data.get("title")
    psets = set(ifcopenshell.util.element.get_psets(element_type, should_inherit=False))
    common = ifcopenshell.util.element.get_pset(element_type, COMMON, should_inherit=False) or {}
    psets -= {COMMON} if common.keys() <= OWN_COMMON else set()
    return bool(title) and element_type.Name == title and not element_type.Description and psets == {pset}


def remove_unused(element_type, data: dict, pset: str) -> None:
    """Take away the type a piece had, when nothing has it any more and it is just as the tool made it. Otherwise every
    size that was tried would stay in the list of types."""
    if element_type is None or not _untouched(element_type, data, pset):
        return
    if not ifcopenshell.util.element.get_types(element_type) and (obj := tool.Ifc.get_object(element_type)):
        tool.Geometry.delete_ifc_object(obj)


def set_type_letter(element, letter: str) -> None:
    """What plans write on every cabinet like this one."""
    set_letter_of_all(element, letter, data_of, PSET, logic.LETTERS.get(data_of(element)["kind"], ""))


def set_letter(element, letter: str) -> bool:
    """What a plan writes on this cabinet; empty for nothing."""
    data = data_of(element)
    if data is None or logic.letter_of(data) == letter:
        return False
    swap(element, data["kind"], data["width"], data["depth"], data["height"], data.get("plinth", logic.PLINTH), letter)
    return True
