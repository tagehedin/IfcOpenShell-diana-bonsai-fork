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
EXTENSION_PSET = "AS_LedstångFörlängning"
GATE_PSET = "AS_RäckeGrind"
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
            shape, width, height = (*section, 0.0)[:3]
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


def rebuild(railing, line=None, design=None, geometry=None, attached=None) -> logic.Railing:
    """Make its shape from its type and its line. RailingError comes before anything is touched."""
    ifc_file = tool.Ifc.get()
    line = logic.complete_line(line or line_of(railing) or {})
    before = _attached(railing) if attached is None else attached
    line["bare"] = sorted(data["key"] for _extension, data in before)
    line["gates"] = _own_gates(railing, line)
    if geometry is None:
        geometry = logic.Railing(design or design_of(type_of(railing)) or {}, line)
    obj = tool.Ifc.get_object(railing)
    if obj is None:
        raise logic.RailingError("This railing is not loaded in Blender. Load the whole model first.")
    shapes = _put_shape(railing, obj, geometry.pieces)
    line["gates"] = [_put_gate(railing, geometry, g) for g in geometry.gates]
    shared._set_pset(ifc_file, railing, LINE_PSET, {"Data": ifc_file.createIfcText(json.dumps(line))})
    height = round(geometry.d["height"] * shapes.mm, 6)
    shared._set_pset(ifc_file, railing, "Pset_RailingCommon", {"Height": height})
    amounts = {"Length": round(geometry.length() * shapes.mm, 6)}
    shared._set_pset(ifc_file, railing, "Qto_RailingBaseQuantities", amounts, qto=True)
    tips = {tip["key"]: tip for tip in geometry.tips()}
    for extension, data in before:
        if tip := tips.get(data["key"]):
            _put_extension(extension, data, railing, tip)
    return geometry


def _put_shape(element, obj, pieces):
    ifc_file, body = tool.Ifc.get(), _body()
    materials = shared.Materials(ifc_file, body)
    shapes = shared.Shapes(ifc_file, materials, body)
    solids, items = _Solids(ifc_file, shapes), []
    for piece in pieces:
        item = solids.solid(piece)
        style = materials.get(piece.material.strip() or "Stål")[1]
        ifcopenshell.api.style.assign_item_style(ifc_file, item=item, style=style)
        items.append(item)
    if tool.Ifc.is_moved(obj):
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    shared.own_shape(element)
    kinds = {i.is_a() for i in items}
    kind = {("IfcExtrudedAreaSolid",): "SweptSolid", ("IfcFacetedBrep",): "Brep"}.get(tuple(kinds), "SolidModel")
    representation = shapes.builder.get_representation(body, items, kind)
    tool.Model.replace_object_ifc_representation(body, obj, representation)
    return shapes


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
    made = []
    for r in railings_of(element_type):
        if tool.Ifc.get_object(r):
            bare = sorted(data["key"] for _extension, data in _attached(r))
            line = line_of(r)
            made.append((r, logic.Railing(design, dict(line, bare=bare, gates=_own_gates(r, line)))))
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
    _note(railing)
    return railing


def _note(railing) -> None:
    from bonsai.bim.module.railing import follow  # it needs this module

    follow.note(railing)


def redraw(railing, points: list, closed: bool, steps: list | None = None) -> None:
    """Another line for the same railing. Its place becomes the start of the new line."""
    matrix, path = frame_of(points)
    line = dict(line_of(railing), path=path, closed=closed, steps=steps or [], start=0.0, end=0.0, follows=None)
    line["gates"] = gates_on(railing, line, matrix)
    geometry = logic.Railing(design_of(type_of(railing)), line)
    obj = tool.Ifc.get_object(railing)
    obj.matrix_world = matrix
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    rebuild(railing, line, geometry=geometry)
    _note(railing)


def mirrored(line: dict) -> dict:
    """The line seen in a mirror (its frame's Y turned)."""
    path = [[p[0], -p[1], *p[2:]] for p in line["path"]]
    return dict(line, path=path, flip=not line["flip"], offset=-line["offset"], follows=None)


# ---------------------------------------------------------------- extensions of handrails


def extension_of(element) -> dict | None:
    """What an extension of a handrail is made of, else None. It is an IfcRailing (HANDRAIL) of its own."""
    if element is None or not element.is_a("IfcRailing"):
        return None
    found = _read(element, EXTENSION_PSET, "shape")
    return {**logic.EXTENSION, **found} if found else None


def _numbers(matrix) -> list:
    return [round(c, 5) for row in matrix for c in row]


def _is_near(a, b) -> bool:
    return bool(a) and bool(b) and len(a) == len(b) and max(abs(p - q) for p, q in zip(a, b)) < 0.002


def _attached(railing) -> list:
    """(extension, its data) of those that still are where they were made: one that was moved away is left alone."""
    obj, out = tool.Ifc.get_object(railing), []
    if obj is None or not getattr(railing, "GlobalId", None):
        return out
    taken = set()
    for element in tool.Ifc.get().by_type("IfcRailing"):
        data = extension_of(element)
        if not data or data.get("railing") != railing.GlobalId or data["key"] in taken:
            continue
        own = tool.Ifc.get_object(element)
        if own is None:
            continue
        beside = _numbers(obj.matrix_world.inverted() @ own.matrix_world)
        if _is_near(beside, data.get("beside")) or _is_near(_numbers(own.matrix_world), data.get("place")):
            taken.add(data["key"])
            out.append((element, data))
    return out


def _put_extension(element, data: dict, railing=None, tip: dict | None = None) -> float:
    """Build it, at the tip of the handrail when that is given. Returns its length in mm."""
    ifc_file, obj = tool.Ifc.get(), tool.Ifc.get_object(element)
    if tip:
        data = dict(data, **{k: tip[k] for k in ("key", "slope", "wall", "section", "material")})
        data["railing"] = railing.GlobalId
    pieces, length = logic.extension(data)
    if tip:
        x, y, _z = tip["out"]
        place = Matrix.Translation(Vector(tip["point"]) / 1000) @ Matrix.Rotation(math.atan2(y, x), 4, "Z")
        obj.matrix_world = tool.Ifc.get_object(railing).matrix_world @ place
        data["beside"], data["place"] = _numbers(place), _numbers(obj.matrix_world)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    before = extension_of(element)
    shapes = _put_shape(element, obj, pieces)
    if before is None or before["material"] != data["material"]:
        shared.assign_materials(ifc_file, shapes, [data["material"]], element)
    shared._set_pset(ifc_file, element, EXTENSION_PSET, {"Data": ifc_file.createIfcText(json.dumps(data))})
    amounts = {"Length": round(length * shapes.mm, 6)}
    shared._set_pset(ifc_file, element, "Qto_RailingBaseQuantities", amounts, qto=True)
    return length


def tips_of(railing) -> list[dict]:
    """The ends of its handrails that nothing goes on from yet."""
    line = line_of(railing)
    taken = {data["key"] for _extension, data in _attached(railing)}
    return [t for t in logic.Railing(design_of(type_of(railing)), line).tips() if t["key"] not in taken]


def extend(railing, tip: dict, **values):
    """A piece of its own that goes on from the end of a handrail."""
    ifc_file = tool.Ifc.get()
    logic.extension({**values, "section": tip["section"]})  # raises before anything is made
    element = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class="IfcRailing", predefined_type="HANDRAIL", name="Ledstång, förlängning"
    )
    obj = bpy.data.objects.new("IfcRailing", bpy.data.meshes.new("IfcRailing"))
    tool.Ifc.link(element, obj)
    tool.Root.set_object_name(obj, element)
    container = ifcopenshell.util.element.get_container(railing)
    if container is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[element], relating_structure=container)
    _put_extension(element, {**logic.EXTENSION, **values}, railing, tip)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    rebuild(railing)  # its own end there gives way
    return element


def change_extension(element, **values) -> float:
    return _put_extension(element, {**extension_of(element), **values})


# ---------------------------------------------------------------- gates


def gate_of(element) -> dict | None:
    """{"railing": GlobalId, "place": where it was put} of a gate, else None. It is an IfcRailing of its own; what it is
    like is in the line of its railing."""
    return _read(element, GATE_PSET, "railing") if element is not None and element.is_a("IfcRailing") else None


def _by_guid(guid: str):
    try:
        return tool.Ifc.get().by_guid(guid) if guid else None
    except RuntimeError:
        return None


def railing_of(gate):
    """(the railing it is in, its values there), or (None, None)."""
    data = gate_of(gate)
    railing = _by_guid(data["railing"]) if data else None
    for g in (line_of(railing) or {}).get("gates") or () if railing is not None else ():
        if g["gate"] == gate.GlobalId:
            return railing, {**logic.GATE, **g}
    return None, None


def _own_gates(railing, line: dict) -> list[dict]:
    """Those that are still there. A copy of a railing has none: they belong to the first one."""
    out = []
    for g in line.get("gates") or ():
        gate = _by_guid(g["gate"])
        if gate is not None and tool.Ifc.get_object(gate) and (gate_of(gate) or {}).get("railing") == railing.GlobalId:
            out.append(g)
    return out


def _gate_place(line, g: dict) -> Matrix:
    x, y, z = line.spot(g["from"])
    side = line.sides[g["side"]]
    return Matrix.Translation(Vector((x, y, z)) / 1000) @ Matrix.Rotation(math.atan2(side[1], side[0]), 4, "Z")


def _put_gate(railing, geometry, g: dict) -> dict:
    """Build it where it belongs. Returns its values for the line."""
    ifc_file, gate = tool.Ifc.get(), _by_guid(g["gate"])
    obj = tool.Ifc.get_object(gate)
    obj.matrix_world = tool.Ifc.get_object(railing).matrix_world @ _gate_place(geometry.line, g)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    shown = tool.Geometry.get_active_representation(obj) if obj.data else None
    in_plan = _in_a_plan() if shown is None else shown.ContextOfItems.ContextType == "Plan"
    shapes = _put_shape(gate, obj, g["pieces"])
    names = list(dict.fromkeys(p.material for p in g["pieces"]))
    now = {m.Name for m in ifcopenshell.util.element.get_materials(gate)}
    if now != set(names):
        shared.assign_materials(ifc_file, shapes, names, gate)
    swing = _put_swing(gate, shapes, geometry.swing(g))
    if in_plan:  # as it was shown
        bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=swing)
    data = {"railing": railing.GlobalId, "place": _numbers(obj.matrix_world)}
    shared._set_pset(ifc_file, gate, GATE_PSET, {"Data": ifc_file.createIfcText(json.dumps(data))})
    shared._set_pset(ifc_file, gate, "Pset_RailingCommon", {"Height": round(geometry.d["height"] * shapes.mm, 6)})
    amounts = {"Length": round((g["to"] - g["from"]) * shapes.mm, 6)}
    shared._set_pset(ifc_file, gate, "Qto_RailingBaseQuantities", amounts, qto=True)
    return {key: g[key] for key in logic.GATE}


def _in_a_plan() -> bool:
    """Whether one looks at a plan drawing now."""
    camera = bpy.context.scene.camera
    drawing = tool.Ifc.get_entity(camera) if camera else None
    if drawing is None or ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "TargetView") != "PLAN_VIEW":
        return False
    areas = bpy.context.screen.areas if bpy.context.screen else ()
    return any(a.type == "VIEW_3D" and a.spaces.active.region_3d.view_perspective == "CAMERA" for a in areas)


def _put_swing(gate, shapes, lines: list):
    """How it opens, on plans."""
    from bonsai.bim.module.furniture import symbols

    ifc_file = tool.Ifc.get()
    context = symbols._context(ifc_file, "Plan", "PLAN_VIEW")
    old = ifcopenshell.util.representation.get_representation(gate, context)
    items = []
    for line in lines:
        closed = math.dist(line[0], line[-1]) < 0.01
        points = [(x * shapes.mm, y * shapes.mm) for x, y in (line[:-1] if closed else line)]
        items.append(shapes.builder.polyline(points, closed=closed))
    made = shapes.builder.get_representation(context, items, "Curve2D")
    if old is not None:
        ifcopenshell.api.geometry.unassign_representation(ifc_file, product=gate, representation=old)
        ifcopenshell.api.geometry.remove_representation(ifc_file, representation=old)
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=gate, representation=made)
    return made


def along(line: dict, back: Matrix, point) -> tuple[float, float]:
    """(place along the path in mm, how far beside it in plan) of a point in the model. `back`: into its frame."""
    p = [c * 1000 for c in back @ Vector(point)]
    own, best = logic.Line(logic.drawn_path(line)), (math.inf, 0.0)
    for i in range(own.n):
        a, way = own.points[i], own.sides[i]
        t = max(0.0, min(own.lengths[i], (p[0] - a[0]) * way[0] + (p[1] - a[1]) * way[1]))
        far = math.dist((a[0] + way[0] * t, a[1] + way[1] * t), p[:2])
        level = abs(p[2] - a[2] - own.slopes[i] * t) * 0.5
        best = min(best, (math.hypot(far, level), own.at[i] + t))
    return best[1] - (0.0 if own.closed else line["start"]), best[0]


def _middle_of(gate, width: float) -> Vector:
    return tool.Ifc.get_object(gate).matrix_world @ Vector((width / 2000, 0, 0))


def gates_on(railing, line: dict, matrix: Matrix) -> list[dict]:
    """Its gates where they stand now, on another line. Those far from it stay where they were along it."""
    out, back = [], matrix.inverted()
    for g in _own_gates(railing, line):
        at, far = along(line, back, _middle_of(_by_guid(g["gate"]), g["width"]))
        out.append(dict(g, at=round(at, 2)) if far < 1500 else g)
    return out


def add_gate(railing, at: float, **values):
    """A gate with its middle at this place along the path."""
    ifc_file, line = tool.Ifc.get(), line_of(railing)
    design = design_of(type_of(railing))
    line["gates"] = _own_gates(railing, line)
    new = {**logic.GATE, **values, "at": at}
    geometry = logic.Railing(design, dict(line, gates=[*line["gates"], new]))  # raises before anything is made
    gate = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class="IfcRailing", predefined_type="GUARDRAIL", name="Grind"
    )
    gate.ObjectType = "Grind"
    obj = bpy.data.objects.new("IfcRailing", bpy.data.meshes.new("IfcRailing"))
    tool.Ifc.link(gate, obj)
    tool.Root.set_object_name(obj, gate)
    container = ifcopenshell.util.element.get_container(railing)
    if container is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[gate], relating_structure=container)
    data = {"railing": railing.GlobalId, "place": []}
    shared._set_pset(ifc_file, gate, GATE_PSET, {"Data": ifc_file.createIfcText(json.dumps(data))})
    new["gate"] = gate.GlobalId
    for g in geometry.gates:
        g["gate"] = g["gate"] or gate.GlobalId
    rebuild(railing, dict(line, gates=[*line["gates"], new]), geometry=geometry)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    return gate


def change_gate(gate, **values) -> None:
    railing, _g = railing_of(gate)
    if railing is None:
        raise logic.RailingError("This gate is in no railing any more.")
    line = line_of(railing)
    line["gates"] = [dict(g, **values) if g["gate"] == gate.GlobalId else g for g in line["gates"]]
    rebuild(railing, line)


def settle_gates(railings: list) -> list[str]:
    """After any change: a gate that was moved slides along its railing, one that was deleted closes, a copy of one
    makes another opening, and one whose railing was moved comes along. Returns what to tell the user."""
    told, loose, known = [], {}, {r.GlobalId for r in railings}
    lines = {r.GlobalId: line_of(r) for r in railings}
    inside = {g["gate"] for line in lines.values() for g in (line or {}).get("gates") or ()}
    for element in _gates():
        data = gate_of(element)
        if element.GlobalId not in inside and data and data["railing"] in known and tool.Ifc.get_object(element):
            loose.setdefault(data["railing"], []).append(element)
    for railing in railings:
        line, obj, copies = lines[railing.GlobalId], tool.Ifc.get_object(railing), loose.get(railing.GlobalId, [])
        if not line or obj is None or type_of(railing) is None or not (line["gates"] or copies):
            continue
        now, changed = _own_gates(railing, line), False
        changed = len(now) != len(line["gates"])
        back = obj.matrix_world.inverted()
        gates = []
        for g in now:
            gate = _by_guid(g["gate"])
            here, data = tool.Ifc.get_object(gate).matrix_world, gate_of(gate)
            if not _is_near(_numbers(here), data["place"]):  # it was moved itself, maybe with its railing
                at, _far = along(line, back, _middle_of(gate, g["width"]))
                g, changed = (dict(g, at=round(at, 2)) if abs(at - g["at"]) > 0.5 else g), True
            else:
                changed |= not _is_here(railing, line, g, here)
            gates.append(g)
        for gate in copies:
            place = _numbers(tool.Ifc.get_object(gate).matrix_world)
            if _is_near(place, gate_of(gate)["place"]):
                continue  # it still lies on the one it was copied from
            like = now[0] if now else None
            at, far = along(line, back, _middle_of(gate, (like or logic.GATE)["width"]))
            if far < 600:
                try:
                    new = {**logic.GATE, **(like or {}), "gate": gate.GlobalId, "at": round(at, 2)}
                    logic.places_of(design_of(type_of(railing)), dict(line, gates=[*gates, new]))
                    gates.append(new)
                    changed = True
                except logic.RailingError:
                    pass
        if not changed:
            continue
        try:
            rebuild(railing, dict(line, gates=gates))
        except logic.RailingError as error:
            told.append(f"{error} The gate went back")
            rebuild(railing, dict(line, gates=now))
    return told


def _is_here(railing, line: dict, g: dict, here: Matrix) -> bool:
    try:
        (found,) = logic.places_of(design_of(type_of(railing)), dict(line, gates=[g]))
    except logic.RailingError:
        return False
    place = _gate_place(logic.Line(logic.drawn_path(line)), found)
    return _is_near(_numbers(tool.Ifc.get_object(railing).matrix_world @ place), _numbers(here))


_every_gate: tuple = (None, [])


def _gates() -> list:
    """All gates in the file."""
    global _every_gate
    ifc_file = tool.Ifc.get()
    every = ifc_file.by_type("IfcRailing")
    key = (id(ifc_file), tuple(r.id() for r in every))
    if _every_gate[0] != key:
        _every_gate = key, [r.id() for r in every if gate_of(r)]
    return [ifc_file.by_id(i) for i in _every_gate[1]]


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
