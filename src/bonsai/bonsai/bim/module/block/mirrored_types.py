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
"""Mirrored versions of types (fork, 2027-01-01).

A mirrored bathroom has its toilet on the other side - and its door hung on the other side, and the sink's bowl to the
right instead of to the left. Things whose shape belongs to their type can't be reflected one by one (a mirrored desk
is another product), so the mirrored copy uses the mirrored version of the type. One that is in the project already is
used: another type of the same class, name and materials with the mirrored shape. Otherwise one is made, and remembers
what it is the mirror image of (property set BBIM_MirroredType), so that mirroring back gives the first type again.

What is alike on both sides - most doors seen from the front, chairs, tables, cabinets with two leaves - keeps its type
and is only turned."""

from __future__ import annotations

from typing import Optional

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np

import bonsai.core.type
import bonsai.tool as tool

PSET = "BBIM_MirroredType"
NEAR = 0.002  # metres: closer than this is the same point
SAME_LINE = 0.03  # metres: lines this close in a symbol look the same on paper

_alike: dict[tuple, bool] = {}  # mesh (name, points, sum) -> alike on both sides


def _points(obj: Optional[bpy.types.Object]) -> Optional[np.ndarray]:
    mesh = obj.data if obj is not None and obj.type == "MESH" else None
    if mesh is None or not len(mesh.vertices):
        return None
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    return co.reshape(-1, 3).astype(np.float64)


def middle_of(points: np.ndarray) -> float:
    return float(points[:, 0].min() + points[:, 0].max()) / 2


def same_points(a: np.ndarray, b: np.ndarray) -> bool:
    """The same places, in any order."""
    if np.abs(a.min(axis=0) - b.min(axis=0)).max() > NEAR or np.abs(a.max(axis=0) - b.max(axis=0)).max() > NEAR:
        return False
    from mathutils.kdtree import KDTree

    def all_near(some, others) -> bool:
        tree = KDTree(len(others))
        for i, p in enumerate(others):
            tree.insert(p, i)
        tree.balance()
        return all(tree.find(p)[2] <= NEAR for p in some)

    a = np.unique(np.round(a / 0.0005).astype(np.int64), axis=0) * 0.0005
    b = np.unique(np.round(b / 0.0005).astype(np.int64), axis=0) * 0.0005
    return all_near(a, b) and all_near(b, a)


def reflected(points: np.ndarray, middle: float) -> np.ndarray:
    points = points.copy()
    points[:, 0] = 2 * middle - points[:, 0]
    return points


def _plan_lines(element_type) -> list[np.ndarray]:
    """The lines of the type's 2D symbols, in metres; none where it has none that can be read."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(element_type.file)
    found = []
    for a_map in getattr(element_type, "RepresentationMaps", None) or []:
        rep = a_map.MappedRepresentation
        if getattr(rep.ContextOfItems, "ContextType", None) != "Plan":
            continue
        queue = list(rep.Items)
        while queue:
            item = queue.pop()
            if item.is_a("IfcGeometricSet"):
                queue += item.Elements
            elif item.is_a("IfcCompositeCurve"):
                queue += [s.ParentCurve for s in item.Segments]
            elif item.is_a("IfcPolyline"):
                found.append([p.Coordinates[:2] for p in item.Points])
            elif item.is_a("IfcIndexedPolyCurve"):
                places = [p[:2] for p in item.Points.CoordList]
                if item.Segments:  # the order to go through them; a closed line ends where it began
                    order = [i for segment in item.Segments for i in segment[0]]
                    places = [places[i - 1] for n, i in enumerate(order) if n == 0 or i != order[n - 1]]
                found.append(places)
    return [np.array(line, dtype=np.float64) * unit for line in found if len(line) > 1]


def _plan_is_alike(lines: list[np.ndarray], middle: float) -> bool:
    """On paper: the one line between the two cushions of a sofa may lie some millimetres beside the middle."""
    import shapely

    if not lines:
        return True
    here = shapely.MultiLineString(lines)
    there = shapely.MultiLineString([np.column_stack((2 * middle - line[:, 0], line[:, 1])) for line in lines])
    return bool(here.within(there.buffer(SAME_LINE)) and there.within(here.buffer(SAME_LINE)))


def _drawn_points(element_type) -> Optional[np.ndarray]:
    """What a plan draws of a fitting besides its stored symbol, in metres: a wardrobe is alike on both sides, but its
    door is hung on one of them (furniture/symbols.py)."""
    from bonsai.bim.module.furniture import symbols

    found = [line for _style, line in symbols.more_of(element_type)] if element_type is not None else []
    if not found:
        return None
    points = np.concatenate(found) / 1000
    return np.column_stack((points, np.zeros(len(points))))


def _drawn_is_alike(obj: Optional[bpy.types.Object], element_type) -> bool:
    points, drawn = _points(obj), _drawn_points(element_type)
    return points is None or drawn is None or same_points(drawn, reflected(drawn, middle_of(points)))


def _shape_is_alike(obj: Optional[bpy.types.Object], element_type) -> bool:
    points = _points(obj)
    if points is None:
        return True
    plan = _plan_lines(element_type) if element_type is not None else []
    key = (obj.data.name, len(points), round(float(np.abs(points).sum()), 3), len(plan), sum(map(len, plan)))
    if key not in _alike:
        if len(_alike) > 2000:
            _alike.clear()
        middle = middle_of(points)
        _alike[key] = same_points(points, reflected(points, middle)) and _plan_is_alike(plan, middle)
    return _alike[key]


# ---------------------------------------------------------------------------------------------
# Doors made with Bonsai's door tool, and its windows when it is known how they open: their settings are mirrored, not
# their shape
# ---------------------------------------------------------------------------------------------


def _other(text: str) -> str:
    return text.replace("LEFT", "*").replace("RIGHT", "LEFT").replace("*", "RIGHT")


def mirrored_door(data: dict) -> dict:
    """The settings of the same door seen in a mirror."""
    out = {**data, "door_type": _other(data.get("door_type") or "")}
    if data.get("sidelight_side") in ("LEFT", "RIGHT"):
        out["sidelight_side"] = _other(data["sidelight_side"])
    return out


def _make_window(element_type, wanted: dict):
    from bonsai.bim.module.model import door_hinge

    twin = _copy_of(element_type)
    door_hinge.write_window(twin, wanted)
    return twin


def _find_door(element_type, wanted: dict):
    from bonsai.bim.module.model import door_hinge

    for candidate in element_type.file.by_type(element_type.is_a()):
        if (
            candidate != element_type
            and door_hinge._same(door_hinge.data_of(candidate), wanted)
            and door_hinge.related(candidate, element_type)
            and door_hinge._materials(candidate) == door_hinge._materials(element_type)
        ):
            return candidate
    return None


def _make_door(element_type, wanted: dict):
    from bonsai.bim.module.model.door import FinishEditingDoor

    twin = _copy_of(element_type)
    obj = tool.Ifc.get_object(twin)
    FinishEditingDoor._enable_one(obj)
    props = tool.Model.get_door_props(obj)
    props.door_type = wanted["door_type"]
    if "sidelight_side" in wanted:
        props.sidelight_side = wanted["sidelight_side"]
    FinishEditingDoor._finish_one(obj, bpy.context)
    return twin


# ---------------------------------------------------------------------------------------------
# Everything else: the shape itself is mirrored
# ---------------------------------------------------------------------------------------------


def _copy_of(element_type):
    """A new type like this one, named as its mirror image."""
    from bonsai.bim.module.model import door_hinge

    file = tool.Ifc.get()
    name = door_hinge.twin_name(element_type.Name or "Unnamed")
    before = {t.id(): t.Name for t in file.by_type(element_type.is_a())}
    base, number = name, 2
    while name in before.values():
        name, number = f"{base} {number}", number + 1
    selected, active = list(bpy.context.selected_objects), bpy.context.view_layer.objects.active
    bpy.ops.bim.duplicate_type(element=element_type.id(), name=name)
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    for obj in selected:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = active
    return next(t for t in file.by_type(element_type.is_a()) if t.id() not in before)


def _pair(element_type):
    """The type it is the mirror image of, or the one made as its mirror image."""
    file = element_type.file
    values = ifcopenshell.util.element.get_pset(element_type, PSET, should_inherit=False) or {}
    if values.get("Of"):
        try:
            return file.by_guid(values["Of"]), False
        except RuntimeError:
            pass
    for pset in file.by_type("IfcPropertySet"):
        if pset.Name != PSET:
            continue
        for candidate in pset.DefinesType or []:
            values = ifcopenshell.util.element.get_pset(candidate, PSET, should_inherit=False) or {}
            if values.get("Of") == element_type.GlobalId and candidate.is_a() == element_type.is_a():
                return candidate, True
    return None, False


def _remember(twin, element_type) -> None:
    file = tool.Ifc.get()
    old = ifcopenshell.util.element.get_pset(twin, PSET, should_inherit=False)
    pset = file.by_id(old["id"]) if old else tool.Ifc.run("pset.add_pset", product=twin, name=PSET)
    tool.Ifc.run("pset.edit_pset", pset=pset, properties={"Of": element_type.GlobalId})


def _find_shape(element_type, obj: bpy.types.Object):
    """Another type of the same class, name and materials with the mirrored shape."""
    from bonsai.bim.module.model import door_hinge

    points = _points(obj)
    wanted = reflected(points, middle_of(points))
    materials = door_hinge._materials(element_type)
    for candidate in element_type.file.by_type(element_type.is_a()):
        if candidate == element_type or not door_hinge.related(candidate, element_type):
            continue
        other = _points(tool.Ifc.get_object(candidate))
        if (
            other is not None
            and len(other) == len(wanted)
            and same_points(other, wanted)
            and door_hinge._materials(candidate) == materials
        ):
            return candidate
    return None


def _representations(element_type) -> list:
    return [m.MappedRepresentation for m in element_type.RepresentationMaps or []]


def _reflect_type(twin, middle: float) -> bool:
    """Mirror the shapes of a type of its own in X about the middle. False if one of them can't be."""
    from bonsai.bim.module.block import mirror

    file, obj = tool.Ifc.get(), tool.Ifc.get_object(twin)
    unit = ifcopenshell.util.unit.calculate_unit_scale(file)
    how = mirror._Flip(0, middle / unit)
    for a_map in twin.RepresentationMaps or []:
        rep = a_map.MappedRepresentation
        if all(mirror._item_ok(item) for item in rep.Items):
            rep = mirror._own(file, a_map, "MappedRepresentation")
            for item in mirror._own_list(file, rep, "Items"):
                mirror._flip_item(file, item, how)
        elif getattr(rep.ContextOfItems, "ContextType", None) == "Model" and rep.RepresentationIdentifier == "Body":
            if not _write_mesh(file, a_map, obj, middle):
                return False
        elif getattr(rep.ContextOfItems, "ContextType", None) == "Plan":
            return False  # a symbol that would show the wrong hand
    mirror._flip_blender_mesh(obj, 0, middle)
    return True


def _write_mesh(file, a_map, obj: bpy.types.Object, middle: float) -> bool:
    """Shapes of a kind that can't be mirrored by their numbers are written as faces, one item for each colour."""
    mesh = obj.data
    if mesh is None or not len(mesh.polygons):
        return False
    points = reflected(_points(obj), middle)
    vertices, faces, styles = [], [], []
    for index in sorted({p.material_index for p in mesh.polygons}):
        polygons = [list(reversed(p.vertices)) for p in mesh.polygons if p.material_index == index]
        used = sorted({v for polygon in polygons for v in polygon})
        place = {v: i for i, v in enumerate(used)}
        vertices.append([tuple(map(float, points[v])) for v in used])
        faces.append([tuple(place[v] for v in polygon) for polygon in polygons])
        material = mesh.materials[index] if index < len(mesh.materials) else None
        styles.append(tool.Ifc.get_entity(material) if material else None)
    old = a_map.MappedRepresentation
    new = tool.Ifc.run("geometry.add_mesh_representation", context=old.ContextOfItems, vertices=vertices, faces=faces)
    a_map.MappedRepresentation = new
    for item, style in zip(new.Items, styles):
        if style is not None and style.is_a("IfcSurfaceStyle"):
            tool.Ifc.run("style.assign_item_style", item=item, style=style)
    for aspect in getattr(a_map, "HasShapeAspects", None) or []:
        file.remove(aspect)
    if file.get_total_inverses(old) == 0:
        tool.Ifc.run("geometry.remove_representation", representation=old)
    return True


OWN_SETTINGS = ("BBIM_Window", "BBIM_Door")  # would build the shape again, the wrong way round


def _make_shape(element_type, obj: bpy.types.Object):
    middle = middle_of(_points(obj))
    twin = _copy_of(element_type)
    if not _reflect_type(twin, middle):
        tool.Geometry.delete_ifc_object(tool.Ifc.get_object(twin))
        return None
    for name in OWN_SETTINGS:
        if old := ifcopenshell.util.element.get_pset(twin, name, should_inherit=False):
            tool.Ifc.run("pset.remove_pset", product=twin, pset=tool.Ifc.get().by_id(old["id"]))
    for name in ("OperationType", "PartitioningType"):
        value = getattr(twin, name, None)
        if value and _other(value) != value:
            setattr(twin, name, _other(value))
    for panel in twin.HasPropertySets or ():  # of a window of another program
        if panel.is_a("IfcWindowPanelProperties"):
            panel.OperationType, panel.PanelPosition = _other(panel.OperationType), _other(panel.PanelPosition)
    _remember(twin, element_type)
    return twin


def _refresh(twin, element_type) -> None:
    """The type was changed after its mirror image was made: make the image again."""
    obj, source = tool.Ifc.get_object(twin), tool.Ifc.get_object(element_type)
    points, now = _points(source), _points(obj)
    if points is None or now is None or same_points(now, reflected(points, middle_of(points))):
        return
    copied = tool.Root.copy_representation(element_type, twin)
    data = tool.Geometry.duplicate_object_data(source)
    if data and copied:
        tool.Geometry.copy_data_links(data, copied)
        old, obj.data = obj.data, data
        for occurrence in ifcopenshell.util.element.get_types(twin):
            if (other := tool.Ifc.get_object(occurrence)) is not None and other.data is old:
                other.data = data
        _reflect_type(twin, middle_of(points))
        occurrences = ifcopenshell.util.element.get_types(twin)
        for occurrence in occurrences:
            tool.Ifc.run("type.map_type_representations", related_object=occurrence, relating_type=twin)


def is_handed(obj: bpy.types.Object, element_type) -> bool:
    """Whether a mirror would show another thing: a lift with its counterweight on the other side."""
    return not (_drawn_is_alike(obj, element_type) and _shape_is_alike(obj, element_type))


def twin_of(element_type, obj: bpy.types.Object):
    """(the type to use in a mirrored copy, whether that is another one). None for the type when it can't be made."""
    from bonsai.bim.module.model import door_hinge, window_leaves

    data = door_hinge.data_of(element_type) if element_type.is_a("IfcTypeProduct") else None
    if data and data.get("door_type"):
        wanted = mirrored_door(data)
        if door_hinge._same(data, wanted):
            return element_type, False
        return _find_door(element_type, wanted) or _make_door(element_type, wanted), True
    opening = window_leaves.opening_of(element_type) if "Window" in element_type.is_a() else None
    if opening and (data := window_leaves.data_of(element_type)):  # its twin is the one Change Hinge Side gives
        wanted = window_leaves.mirrored(data)
        if door_hinge._same(data, wanted):
            return element_type, False
        return door_hinge.find_twin(element_type, wanted) or _make_window(element_type, wanted), True
    type_obj = tool.Ifc.get_object(element_type)
    swings = _other(getattr(element_type, "OperationType", None) or "")
    one_handed = bool(swings) and swings != element_type.OperationType
    one_handed = one_handed or bool(opening and window_leaves.OTHER_SIDE.keys() & set(opening.lights))
    drawn_alike = _drawn_is_alike(obj, element_type)
    if not one_handed and drawn_alike and _shape_is_alike(obj, element_type):
        return element_type, False
    points, own = _points(obj), _points(type_obj)
    if points is None or own is None or abs(middle_of(points) - middle_of(own)) > NEAR:
        return None, True  # its shape is not the type's, as it is
    twin, made_from_this = _pair(element_type)
    if twin is not None:
        if made_from_this:
            _refresh(twin, element_type)
        return twin, True
    found = _find_shape(element_type, obj) if drawn_alike else None  # another shape does not tell how its door is hung
    return found or _make_shape(element_type, type_obj), True


class Swap:
    """Gives the elements of a copy that is mirrored the mirrored versions of their types, one type at a time."""

    def __init__(self):
        self.by_type: dict = {}
        self.untyped: list = []

    def add(self, obj: bpy.types.Object, element) -> None:
        element_type = ifcopenshell.util.element.get_type(element) if element is not None else None
        if element is None or not getattr(element, "Representation", None):
            return
        if element_type is None or not getattr(element_type, "RepresentationMaps", None):
            self.untyped.append(obj)
        else:
            self.by_type.setdefault(element_type, []).append((obj, element))

    def run(self) -> int:
        """Returns how many could only be turned, though they are not alike on both sides."""
        from bonsai.bim.module.model.opening import FilledOpeningGenerator

        only_turned = sum(not _shape_is_alike(obj, None) for obj in self.untyped)
        for element_type, pairs in self.by_type.items():
            twin, other = twin_of(element_type, pairs[0][0])
            if not other:
                continue
            if twin is None:
                only_turned += len(pairs)
                continue
            FilledOpeningGenerator.keeps_openings = True
            try:
                for _obj, element in pairs:
                    bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=twin)
            finally:
                FilledOpeningGenerator.keeps_openings = False
        return only_turned
