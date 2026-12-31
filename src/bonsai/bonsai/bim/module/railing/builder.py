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
"""Railing: from design and line (logic.py) to IFC and Blender (fork, 2026-12-31).

The design is kept on the IfcRailingType (pset AS_Räcke), the line on each IfcRailing (pset AS_RäckeLinje), both as JSON
in millimetres. The line is in the railing's own frame, so it can be moved, turned and copied freely. Every railing has
a body of its own, because its line is its own; changing the type builds all of them again. Materials belong to the
type."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.util.element
import ifcopenshell.util.representation
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.layered_type.logic import colour as material_colour
from bonsai.bim.module.layered_type.logic import transparency as see_through
from bonsai.bim.module.railing import logic

PSET = "AS_Räcke"
LINE_PSET = "AS_RäckeLinje"
_LISTENER = "fork.railing"
_working = False  # our own type changes are not to be answered


def _read(element, pset: str, needed: str) -> dict | None:
    text = ifcopenshell.util.element.get_pset(element, pset, "Data") if element is not None else None
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and needed in data else None


def design_of(element_type) -> dict | None:
    """The design of a railing type made here, else None."""
    if element_type is None or not element_type.is_a("IfcRailingType"):
        return None
    found = _read(element_type, PSET, "height")
    return logic.complete(found) if found else None


def line_of(railing) -> dict | None:
    if railing is None or not railing.is_a("IfcRailing"):
        return None
    found = _read(railing, LINE_PSET, "path")
    return logic.complete_line(found) if found else None


def type_of(railing):
    """Its type, when that has a design."""
    element_type = ifcopenshell.util.element.get_type(railing)
    return element_type if design_of(element_type) else None


def types() -> list:
    ifc_file = tool.Ifc.get()
    return [t for t in ifc_file.by_type("IfcRailingType") if design_of(t)] if ifc_file else []


def railings_of(element_type) -> list:
    return [r for r in ifcopenshell.util.element.get_types(element_type) if line_of(r)]


def colour_of(name: str) -> tuple:
    """((r, g, b), transparency) that a material of this name has, or would get."""
    name = name.strip() or "Stål"
    ifc_file = tool.Ifc.get()
    material = next((m for m in ifc_file.by_type("IfcMaterial") if m.Name == name), None) if ifc_file else None
    style = shared._style_of(material) if material else None
    for shading in style.Styles if style else ():
        if shading.is_a("IfcSurfaceStyleShading"):
            tone = shading.SurfaceColour
            return (tone.Red, tone.Green, tone.Blue), getattr(shading, "Transparency", None) or 0.0
    return shared.MATERIALS.get(name) or (material_colour(name), see_through(name) or 0.0)


def _body():
    body = ifcopenshell.util.representation.get_context(tool.Ifc.get(), "Model", "Body", "MODEL_VIEW")
    if body is None:
        raise logic.RailingError("The project has no Model/Body/MODEL_VIEW context.")
    return body


class _Solids:
    """IFC solids of the pieces. Equal sections share one profile."""

    def __init__(self, ifc_file, shapes):
        self.file, self.shapes, self.mm, self.profiles = ifc_file, shapes, shapes.mm, {}

    def _point(self, p):
        return self.file.createIfcCartesianPoint([float(c) * self.mm for c in p])

    def _direction(self, d):
        return self.file.createIfcDirection([float(c) for c in d])

    def profile(self, section):
        if section not in self.profiles:
            shape, width, height = section
            if shape == "ROUND":
                made = self.file.createIfcCircleProfileDef("AREA", None, self._flat(), width / 2 * self.mm)
            elif shape == "RECT":
                made = self.file.createIfcRectangleProfileDef(
                    "AREA", None, self._flat(), width * self.mm, height * self.mm
                )
            else:
                made = self.shapes.builder.profile(self.shapes._curve(logic.outline(*section)))
            self.profiles[section] = made
        return self.profiles[section]

    def _flat(self):
        return self.file.createIfcAxis2Placement2D(self.file.createIfcCartesianPoint((0.0, 0.0)))

    def solid(self, piece):
        if piece.points is None:
            place = self.file.createIfcAxis2Placement3D(
                self._point(piece.origin), self._direction(piece.along), self._direction(piece.across)
            )
            return self.file.createIfcExtrudedAreaSolid(
                self.profile(piece.section), place, self._direction((0, 0, 1)), piece.depth * self.mm
            )
        points = [self._point(p) for p in piece.points]
        faces = []
        for face in piece.faces:
            for part in _flat_parts(piece.points, face):
                loop = self.file.createIfcPolyLoop([points[i] for i in part])
                faces.append(self.file.createIfcFace([self.file.createIfcFaceOuterBound(loop, True)]))
        return self.file.createIfcFacetedBrep(self.file.createIfcClosedShell(faces))


def _flat_parts(points, face) -> list:
    """The face, or triangles of it when it is not flat: IFC wants flat faces."""
    if len(face) == 3:
        return [face]
    a, b, c = (Vector(points[i]) for i in face[:3])
    normal = (b - a).cross(c - a)
    if normal.length < 1e-9 or all(abs((Vector(points[i]) - a).dot(normal.normalized())) < 0.05 for i in face[3:]):
        return [face]
    return [(face[0], face[i], face[i + 1]) for i in range(1, len(face) - 1)]


def rebuild(railing, line: dict | None = None, design: dict | None = None, geometry=None) -> logic.Railing:
    """Make its shape from its type and its line. RailingError comes before anything is touched."""
    ifc_file, body = tool.Ifc.get(), _body()
    line = logic.complete_line(line or line_of(railing) or {})
    if geometry is None:
        geometry = logic.Railing(design or design_of(type_of(railing)) or {}, line)
    obj = tool.Ifc.get_object(railing)
    if obj is None:
        raise logic.RailingError("This railing is not loaded in Blender. Load the whole model first.")
    materials = shared.Materials(ifc_file, body)
    shapes = shared.Shapes(ifc_file, materials, body)
    solids, items = _Solids(ifc_file, shapes), []
    for piece in geometry.pieces:
        item = solids.solid(piece)
        style = materials.get(piece.material.strip() or "Stål")[1]
        ifcopenshell.api.style.assign_item_style(ifc_file, item=item, style=style)
        items.append(item)
    if tool.Ifc.is_moved(obj):
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    shared.own_shape(railing)
    kinds = {i.is_a() for i in items}
    kind = {("IfcExtrudedAreaSolid",): "SweptSolid", ("IfcFacetedBrep",): "Brep"}.get(tuple(kinds), "SolidModel")
    representation = shapes.builder.get_representation(body, items, kind)
    tool.Model.replace_object_ifc_representation(body, obj, representation)
    shared._set_pset(ifc_file, railing, LINE_PSET, {"Data": ifc_file.createIfcText(json.dumps(line))})
    height = round(geometry.d["height"] * shapes.mm, 6)
    shared._set_pset(ifc_file, railing, "Pset_RailingCommon", {"Height": height})
    amounts = {"Length": round(geometry.length() * shapes.mm, 6)}
    shared._set_pset(ifc_file, railing, "Qto_RailingBaseQuantities", amounts, qto=True)
    return geometry


# ---------------------------------------------------------------- types


def _write(element_type, design: dict) -> None:
    ifc_file, body = tool.Ifc.get(), _body()
    before = design_of(element_type)
    shared._set_pset(ifc_file, element_type, PSET, {"Data": ifc_file.createIfcText(json.dumps(design))})
    guard = design["posts"]["on"] or design["rails"] or design["infill"]["kind"] != "NONE"
    element_type.PredefinedType = "GUARDRAIL" if guard else "HANDRAIL"
    names = logic.materials(design)
    if before is None or logic.materials(before) != names:
        shapes = shared.Shapes(ifc_file, shared.Materials(ifc_file, body), body)
        shared.assign_materials(ifc_file, shapes, names, element_type)


def create_type(name: str, design: dict, mark: str = ""):
    """A new railing type."""
    ifc_file, design = tool.Ifc.get(), logic.complete(design)
    logic.Railing(design, {"path": [[0, 0], [3000, 0]]})  # raises before anything is made
    name = shared.free_name(ifc_file, "IfcRailingType", name.strip() or "Räcke")
    element_type = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcRailingType", name=name)
    element_type.Tag = mark.strip() or None
    _write(element_type, design)
    obj = bpy.data.objects.new(name, None)
    tool.Ifc.link(element_type, obj)
    tool.Collector.assign(obj)
    tool.Root.set_object_name(obj, element_type)
    return element_type


def save_type(element_type, design: dict) -> int:
    """Change the design and every railing that has it. Returns how many."""
    design = logic.complete(design)
    logic.Railing(design, {"path": [[0, 0], [3000, 0]]})
    made = [(r, logic.Railing(design, line_of(r))) for r in railings_of(element_type) if tool.Ifc.get_object(r)]
    _write(element_type, design)
    for railing, geometry in made:
        rebuild(railing, geometry=geometry)
    return len(made)


def rename(element_type, name: str, mark: str) -> None:
    """The railings that were named after their type follow."""
    old, element_type.Tag = element_type.Name, mark or None
    if not name or name == old:
        return
    element_type.Name = shared.free_name(tool.Ifc.get(), "IfcRailingType", name)
    for element in (element_type, *(r for r in railings_of(element_type) if r.Name == old)):
        element.Name = element_type.Name
        if obj := tool.Ifc.get_object(element):
            tool.Root.set_object_name(obj, element)


# ---------------------------------------------------------------- railings


def frame_of(points: list) -> tuple[Matrix, list]:
    """(place in the model, line in mm in that frame) of points in metres."""
    first = Vector(points[0])
    ahead = next((Vector(p) - first for p in points[1:] if (Vector(p) - first).xy.length > 1e-3), None)
    if ahead is None:
        raise logic.RailingError("The line is too short for a railing.")
    matrix = Matrix.Translation(first) @ Matrix.Rotation(math.atan2(ahead.y, ahead.x), 4, "Z")
    back = matrix.inverted()
    return matrix, [[round(c * 1000, 2) for c in back @ Vector(p)] for p in points]


def create(element_type, points: list, closed: bool = False, steps: list | None = None, **line):
    """A railing along points in the model (metres)."""
    global _working
    ifc_file = tool.Ifc.get()
    matrix, path = frame_of(points)
    line = logic.complete_line(dict(line, path=path, closed=closed, steps=steps or []))
    geometry = logic.Railing(design_of(element_type), line)
    railing = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcRailing", name=element_type.Name or "Räcke")
    obj = bpy.data.objects.new("IfcRailing", bpy.data.meshes.new("IfcRailing"))
    obj.matrix_world = matrix
    tool.Ifc.link(railing, obj)
    tool.Root.set_object_name(obj, railing)
    if (container := tool.Root.get_default_container()) is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[railing], relating_structure=container)
    _working = True
    try:
        ifcopenshell.api.type.assign_type(ifc_file, related_objects=[railing], relating_type=element_type)
    finally:
        _working = False
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    rebuild(railing, line, geometry=geometry)
    return railing


def redraw(railing, points: list, closed: bool, steps: list | None = None) -> None:
    """Another line for the same railing. Its place becomes the start of the new line."""
    matrix, path = frame_of(points)
    line = dict(line_of(railing), path=path, closed=closed, steps=steps or [])
    geometry = logic.Railing(design_of(type_of(railing)), line)
    obj = tool.Ifc.get_object(railing)
    obj.matrix_world = matrix
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    rebuild(railing, line, geometry=geometry)


def mirrored(line: dict) -> dict:
    """The line seen in a mirror (its frame's Y turned)."""
    path = [[p[0], -p[1], *p[2:]] for p in line["path"]]
    return dict(line, path=path, flip=not line["flip"], offset=-line["offset"])


# ---------------------------------------------------------------- another type


def _after_type(usecase_path, ifc_file, settings) -> None:
    """The railing got another type: it is built again to look like that one."""
    if _working or ifc_file is not None and ifc_file is not tool.Ifc.get():
        return
    try:
        element_type = settings.get("relating_type")
        if not (design := design_of(element_type)):
            return
        for railing in settings.get("related_objects") or ():
            if (line := line_of(railing)) and tool.Ifc.get_object(railing):
                rebuild(railing, line, design)
    except Exception as error:  # the type itself is changed all the same
        print(f"[Railing] kept its old shape: {error}")


def install() -> None:
    ifcopenshell.api.add_post_listener("type.assign_type", _LISTENER, _after_type)


def uninstall() -> None:
    ifcopenshell.api.remove_post_listener("type.assign_type", _LISTENER, _after_type)
