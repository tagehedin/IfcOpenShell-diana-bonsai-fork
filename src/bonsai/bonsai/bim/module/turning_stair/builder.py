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
"""Turning stair: from the geometry (logic.py) to IFC and Blender (fork, 2026-12-22).

One IfcStair without a body of its own, made of an IfcStairFlight (treads, risers), IfcRailing for the guards and an
IfcMember for the centre post; or of straight flights, IfcSlab for the landing and IfcCovering for the contrast marks. The settings are kept in the stair's pset AS_Trappa (JSON, millimetres), so it can be
edited; on an edit the parts that remain keep their GlobalId."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.aggregate
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.util.element
import ifcopenshell.util.representation
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.turning_stair import flights, logic

PSET = "AS_Trappa"
PART_PSET = "AS_TrappaDel"
GUARDS = ("outer", "inner")
PARTS = ("flight", "landing", "flight2", "marks")
CLASSES = {
    "flight": ("IfcStairFlight", "WINDER", "Trapplöp"),
    "landing": ("IfcSlab", "LANDING", "Vilplan"),
    "flight2": ("IfcStairFlight", "STRAIGHT", "Trapplöp 2"),
    "marks": ("IfcCovering", "FLOORING", "Kontrastmarkering"),
    "outer": ("IfcRailing", "BALUSTRADE", "Räcke utsida"),
    "inner": ("IfcRailing", "BALUSTRADE", "Räcke insida"),
    "post": ("IfcMember", "POST", "Spindel"),
}


def data_of(stair) -> dict | None:
    text = ifcopenshell.util.element.get_pset(stair, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and "risers" in data else None


def stair_of(element):
    """The turning stair (made by this tool) this element is, or is part of."""
    if element is None or not element.is_a("IfcElement"):
        return None
    if not element.is_a("IfcStair"):
        element = ifcopenshell.util.element.get_aggregate(element)
        if element is None or not element.is_a("IfcStair"):
            return None
    return element if data_of(element) else None


def parts_of(stair) -> dict:
    out = {}
    for part in sorted(ifcopenshell.util.element.get_parts(stair), key=lambda e: e.id()):
        if key := ifcopenshell.util.element.get_pset(part, PART_PSET, "Nyckel"):
            out.setdefault(key, part)
    return out


def _solids(shapes, geometry, key) -> list:
    """The items of a part of a stair of straight flights."""
    mm, build, out = shapes.mm, shapes.builder, []
    for kind, *what in geometry.solids(key):
        if kind == "slab":
            outline, z0, z1 = what
            curve = shapes._curve(outline)
            out.append(build.extrude(build.profile(curve), (z1 - z0) * mm, position=(0.0, 0.0, z0 * mm)))
        elif kind == "side":  # drawn in the plane along the flight, from its left side to its right
            flight, outline = what
            x, y = flight.at(0.0, geometry.width / 2)
            along, right = (
                (math.cos(flight.angle), math.sin(flight.angle)),
                (math.sin(flight.angle), -math.cos(flight.angle)),
            )
            out.append(
                build.extrude(
                    build.profile(shapes._curve(outline)),
                    geometry.width * mm,
                    position=(x * mm, y * mm, flight.level * mm),
                    position_x_axis=(*along, 0.0),
                    position_z_axis=(*right, 0.0),
                )
            )
        else:
            points, faces = what
            out.append(build.mesh([[c * mm for c in p] for p in points], faces))
    return out


def _items(shapes, geometry, key):
    mm = shapes.mm
    if key in PARTS and isinstance(geometry, flights.Flights):
        return _solids(shapes, geometry, key)
    if key == "flight":
        plates = geometry.tread_plates() + geometry.riser_plates()
        return [
            shapes.builder.extrude(
                shapes.builder.profile(shapes._curve(outline)), (z1 - z0) * mm, position=(0.0, 0.0, z0 * mm)
            )
            for outline, z0, z1 in plates
        ]
    if key == "post":
        (x, y), radius, height = geometry.post()
        circle = shapes.builder.circle((x * mm, y * mm), radius * mm)
        return [shapes.builder.extrude(shapes.builder.profile(circle), height * mm)]
    points, faces = geometry.guard(key)
    return [shapes.builder.mesh([[c * mm for c in p] for p in points], faces)]


def _without_removed(stair, settings: dict) -> dict:
    """A guard or post that somebody deleted, as when the stair got a railing instead, does not come back when something
    else is changed. Another height for it brings it back."""
    before, parts = data_of(stair), parts_of(stair)
    if not before or "flight" not in parts:  # a new stair
        return settings
    settings, old = dict(settings), logic.stair(before)
    for key, value in (("outer", "outer_guard"), ("inner", "inner_guard")):
        if key not in parts and old.guard(key) is not None and settings.get(value) == before.get(value):
            settings[value] = 0.0
    if "post" not in parts and old.post() and settings.get("post") and before.get("post"):
        settings["post"] = False
    return settings


def rebuild(stair, settings: dict, keep_start: bool = True) -> None:
    """Make the parts match the settings (raises StairError before touching anything when it can't be built)."""
    ifc_file = tool.Ifc.get()
    geometry = logic.stair(logic.solve(_without_removed(stair, settings)))
    straight = isinstance(geometry, flights.Flights)
    wanted = geometry.parts() if straight else ["flight"]
    wanted += [k for k in ("outer", "inner") if geometry.guard(k) is not None]
    wanted += ["post"] if geometry.post() else []
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if body is None:
        raise logic.StairError("The project has no Model/Body/MODEL_VIEW context.")
    materials = shared.Materials(ifc_file, body)
    shapes = shared.Shapes(ifc_file, materials, body)
    name = geometry.s["material"].strip() or logic.DEFAULTS["material"]
    guard_name = geometry.s["guard_material"].strip() or name

    stair_obj, existing = tool.Ifc.get_object(stair), parts_of(stair)
    ours = {e.id() for e in existing.values()}
    if stair_obj is None or any(tool.Ifc.get_object(e) is None for e in existing.values()):
        raise logic.StairError("Some parts of this stair are not loaded in Blender. Load the whole model first.")
    before = data_of(stair)
    if (
        keep_start and geometry.drawn and before and (old := logic.stair(before)).drawn
    ):  # the start stays where it was clicked
        (x0, y0), (x1, y1) = old.start(), geometry.start()
        shift = stair_obj.matrix_world.to_3x3() @ Vector(((x0 - x1) / 1000, (y0 - y1) / 1000, 0.0))
        stair_obj.matrix_world = Matrix.Translation(shift) @ stair_obj.matrix_world
    if tool.Ifc.is_moved(stair_obj):
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=stair_obj)
    for extra in ifcopenshell.util.element.get_parts(stair):  # a part copied by hand is the user's own
        if extra.id() not in ours and (pset := ifcopenshell.util.element.get_pset(extra, PART_PSET)):
            ifcopenshell.api.pset.remove_pset(ifc_file, product=extra, pset=ifc_file.by_id(pset["id"]))
    material_before = str((before or {}).get("material") or "").strip() or logic.DEFAULTS["material"]
    guard_before = str((before or {}).get("guard_material") or "").strip() or material_before
    for key in [k for k in existing if k not in wanted]:
        shared._remove(ifc_file, existing.pop(key))
    new = []
    for key in wanted:
        if key in existing:
            continue
        ifc_class, predefined, part_name = CLASSES[key]
        element = ifcopenshell.api.root.create_entity(ifc_file, ifc_class=ifc_class, name=part_name)
        if hasattr(element, "PredefinedType"):
            element.PredefinedType = predefined
        obj = bpy.data.objects.new(part_name, bpy.data.meshes.new(part_name))
        tool.Ifc.link(element, obj)
        tool.Root.set_object_name(obj, element)
        existing[key] = element
        new.append(element)
    if new:
        ifcopenshell.api.aggregate.assign_object(ifc_file, products=new, relating_object=stair)
    for key in wanted:
        element = existing[key]
        obj = tool.Ifc.get_object(element)
        obj.matrix_world = stair_obj.matrix_world.copy()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        if element in new:
            tool.Collector.assign(obj, should_clean_users_collection=True)
            shared._set_pset(ifc_file, element, PART_PSET, {"Nyckel": key})
        own_name, own_before = (guard_name, guard_before) if key in GUARDS else (name, material_before)
        if key == "marks":
            own_name = geometry.s["mark_material"].strip() or logic.DEFAULTS["mark_material"]
            own_before = (before or {}).get("mark_material")
        material, style = materials.get(own_name)
        if element in new or own_before != own_name:  # or a material the user has chosen would be lost
            ifcopenshell.api.material.assign_material(ifc_file, products=[element], material=material)
        items = _items(shapes, geometry, key)
        if ifcopenshell.util.element.get_material(element) == material:
            for item in items:
                ifcopenshell.api.style.assign_item_style(ifc_file, item=item, style=style)
        shared.own_shape(element)
        tool.Model.replace_object_ifc_representation(body, obj, shapes.builder.get_representation(body, items))
    _describe(ifc_file, shapes.mm, geometry, stair, existing)


def _describe(ifc_file, mm, geometry, stair, parts):
    if isinstance(geometry, flights.Flights):
        _describe_flights(ifc_file, mm, geometry, stair, parts)
        return
    attribute = "PredefinedType" if hasattr(stair, "PredefinedType") else "ShapeType"  # the latter: IFC2X3
    if hasattr(stair, attribute):
        kinds = {0.0: "STRAIGHT_RUN_STAIR", 90.0: "QUARTER_WINDING_STAIR", 180.0: "HALF_WINDING_STAIR"}
        setattr(stair, attribute, kinds.get(float(geometry.s["angle"]), "CURVED_RUN_STAIR"))
    flight = parts["flight"]
    if hasattr(flight, "PredefinedType"):
        flight.PredefinedType = "WINDER" if geometry.angle > 0 else "STRAIGHT"
    for attribute, value in (
        ("NumberOfRisers", geometry.n),
        ("NumberOfRiser", geometry.n),  # IFC2X3
        ("NumberOfTreads", geometry.treads),
        ("RiserHeight", geometry.riser * mm),
        ("TreadLength", geometry.going * mm),
    ):
        if hasattr(flight, attribute):
            setattr(flight, attribute, value)
    ifc2x3 = ifc_file.schema == "IFC2X3"
    values = {
        "NumberOfRiser": geometry.n,
        "NumberOfTreads": geometry.treads,
        "RiserHeight": geometry.riser * mm,
        "TreadLength": geometry.going * mm,
        "TreadLengthAtInnerSide": (
            geometry.ri * geometry.angle / geometry.winders if geometry.angle > 0 else geometry.going
        )
        * mm,
    }
    shared._set_pset(ifc_file, flight, "Pset_StairFlightCommon", values)
    if not ifc2x3:
        values.pop("TreadLengthAtInnerSide")
    shared._set_pset(ifc_file, stair, "Pset_StairCommon", {k: values[k] for k in list(values)[:4]})
    _describe_guards(ifc_file, mm, geometry, stair, parts)


def _describe_guards(ifc_file, mm, geometry, stair, parts) -> None:
    for key, setting in (("outer", "outer_guard"), ("inner", "inner_guard")):
        if key in parts:
            shared._set_pset(ifc_file, parts[key], "Pset_RailingCommon", {"Height": geometry.s[setting] * mm})
    shared._set_pset(ifc_file, stair, PSET, {"Data": ifc_file.createIfcText(json.dumps(geometry.s))})


def _describe_flights(ifc_file, mm, geometry, stair, parts) -> None:
    """Each flight with its own number of steps."""
    attribute = "PredefinedType" if hasattr(stair, "PredefinedType") else "ShapeType"  # the latter: IFC2X3
    kinds = {90.0: "QUARTER_TURN_STAIR", 180.0: "HALF_TURN_STAIR"}
    straight = "TWO_STRAIGHT_RUN_STAIR" if geometry.landing else "STRAIGHT_RUN_STAIR"
    setattr(stair, attribute, kinds.get(geometry.turn, straight))
    size = {"RiserHeight": geometry.riser * mm, "TreadLength": geometry.going * mm}
    for key, flight in zip(("flight", "flight2"), geometry.flights):
        element = parts[key]
        treads = flight.risers - (0 if flight.after >= geometry.going - 1 else 1)
        if hasattr(element, "PredefinedType"):
            element.PredefinedType = "STRAIGHT"
        counts = {"NumberOfRiser": flight.risers, "NumberOfTreads": treads}
        for name, value in {"NumberOfRisers": flight.risers, **counts, **size}.items():
            if hasattr(element, name):
                setattr(element, name, value)
        values = dict(counts, **size, TreadLengthAtInnerSide=geometry.going * mm)
        shared._set_pset(ifc_file, element, "Pset_StairFlightCommon", values)
    counts = {"NumberOfRiser": geometry.n, "NumberOfTreads": geometry.treads}
    shared._set_pset(ifc_file, stair, "Pset_StairCommon", dict(counts, **size))
    _describe_guards(ifc_file, mm, geometry, stair, parts)


def create(matrix, name: str, settings: dict, container=None):
    """A stair at a place and direction in the model (Blender matrix, metres)."""
    ifc_file = tool.Ifc.get()
    logic.stair(logic.solve(settings)).guard("inner")  # raises before anything is made
    stair = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcStair", name=name or "Trappa")
    obj = bpy.data.objects.new("IfcStair", None)
    obj.matrix_world = matrix
    tool.Ifc.link(stair, obj)
    tool.Root.set_object_name(obj, stair)
    container = container or tool.Root.get_default_container()
    if container is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[stair], relating_structure=container)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    rebuild(stair, settings)
    return stair


def ends_of(stair) -> tuple | None:
    """(start, finish) of a drawn stair in the model, mm."""
    data, obj = data_of(stair), tool.Ifc.get_object(stair)
    if data is None or obj is None or not (geometry := logic.stair(data)).drawn:
        return None
    x, y = geometry.start()
    dx, dy = data["span"]
    ends = [obj.matrix_world @ Vector((a / 1000, b / 1000, 0.0)) for a, b in ((x, y), (x + dx, y + dy))]
    return tuple((p.x * 1000, p.y * 1000) for p in ends)


def matrix_between(settings: dict, start, finish, flip: bool, z: float) -> tuple[Matrix, dict]:
    """Place and settings of a stair from start to finish (mm in the model, `z` in metres)."""
    direction, span = logic.span_between(settings["shape"], start, finish, flip)
    solved = logic.solve(dict(settings, span=[round(v, 3) for v in span]))
    x, y = logic.stair(solved).start()
    turn = Matrix.Rotation(direction, 4, "Z")
    place = Matrix.Translation((start[0] / 1000, start[1] / 1000, z))
    return place @ turn @ Matrix.Translation((-x / 1000, -y / 1000, 0.0)), solved


def with_parts(objects) -> list:
    """The objects, plus every part of the turning stairs among them. For Bonsai's Delete. The flight counts as the
    stair: it is what one clicks, and without it railings and an unseen stair were left. A railing can go alone."""
    out, seen = list(objects), {o.name for o in objects}
    for obj in objects:
        element = tool.Ifc.get_entity(obj)
        if element is None or not (element.is_a("IfcStair") or element.is_a("IfcStairFlight")):
            continue
        if (stair := stair_of(element)) is None:
            continue
        for part in (stair, *ifcopenshell.util.element.get_parts(stair)):
            part_obj = tool.Ifc.get_object(part)
            if part_obj is not None and part_obj.name not in seen:
                seen.add(part_obj.name)
                out.append(part_obj)
    return out
