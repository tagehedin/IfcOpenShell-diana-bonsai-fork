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
"""Ramp: from the geometry (logic.py) to IFC and Blender (fork, 2026-12-24).

One IfcRamp with a body of its own: slabs and guards, one surface style per material. The settings are kept in the
ramp's pset AS_Ramp (JSON, millimetres), so it can be edited."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import builder as shared
from bonsai.bim.module.ramp import logic

PSET = "AS_Ramp"


def data_of(element) -> dict | None:
    if element is None or not element.is_a("IfcRamp"):
        return None
    text = ifcopenshell.util.element.get_pset(element, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and "run" in data else None


def rebuild(ramp, settings: dict) -> None:
    """Make the shape match the settings (raises RampError before touching anything when it can't be built)."""
    ifc_file = tool.Ifc.get()
    geometry = logic.Ramp(settings)
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if body is None:
        raise logic.RampError("The project has no Model/Body/MODEL_VIEW context.")
    obj = tool.Ifc.get_object(ramp)
    if obj is None:
        raise logic.RampError("This ramp is not loaded in Blender. Load the whole model first.")
    before = data_of(ramp)
    materials = shared.Materials(ifc_file, body)
    shapes = shared.Shapes(ifc_file, materials, body)
    mm, items, names = shapes.mm, [], []
    for key, pieces in (("material", geometry.slab()), ("guard_material", geometry.guards())):
        name = geometry.s[key].strip() or logic.DEFAULTS[key]
        if not pieces:
            continue
        names.append(name)
        for outline, y0, y1 in pieces:
            item = shapes.builder.extrude(
                shapes.builder.profile(shapes._curve(outline)),
                (y1 - y0) * mm,
                position=(0.0, y0 * mm, 0.0),
                **shapes.builder.extrude_kwargs("Y"),
            )
            ifcopenshell.api.style.assign_item_style(ifc_file, item=item, style=materials.get(name)[1])
            items.append(item)
    if tool.Ifc.is_moved(obj):
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    shared.own_shape(ramp)
    tool.Model.replace_object_ifc_representation(body, obj, shapes.builder.get_representation(body, items))
    if before is None or any(before.get(k) != geometry.s[k] for k in ("material", "guard_material")):
        shared.assign_materials(ifc_file, shapes, names, ramp)
    attribute = "PredefinedType" if hasattr(ramp, "PredefinedType") else "ShapeType"  # the latter: IFC2X3
    setattr(ramp, attribute, "HALF_TURN_RAMP" if geometry.u else "STRAIGHT_RUN_RAMP")
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "PLANEANGLEUNIT")
    slope = math.atan(geometry.slope) / unit
    shared._set_pset(ifc_file, ramp, "Pset_RampCommon", {"RequiredSlope": slope})
    shared._set_pset(ifc_file, ramp, PSET, {"Data": ifc_file.createIfcText(json.dumps(geometry.s))})


def create(matrix, name: str, settings: dict):
    """A ramp at a place and direction in the model (Blender matrix, metres)."""
    ifc_file = tool.Ifc.get()
    logic.Ramp(settings)  # raises before anything is made
    ramp = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcRamp", name=name or "Ramp")
    obj = bpy.data.objects.new("IfcRamp", bpy.data.meshes.new("IfcRamp"))
    obj.matrix_world = matrix
    tool.Ifc.link(ramp, obj)
    tool.Root.set_object_name(obj, ramp)
    if (container := tool.Root.get_default_container()) is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[ramp], relating_structure=container)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    rebuild(ramp, settings)
    return ramp
