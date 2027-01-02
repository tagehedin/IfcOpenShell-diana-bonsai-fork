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

"""What object_sheets/logic.py works on, read from the model (fork, Martin 2027-01-02)."""

from __future__ import annotations

import re

import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.littera import logic as littera
from bonsai.bim.module.object_sheets import logic
from bonsai.bim.module.rooms import rooms_core
from bonsai.bim.module.rumsuppstallning import operator as sheets_of_rooms
from bonsai.bim.module.rumsuppstallning import rooms
from bonsai.bim.module.uppstallning import layered

FAR = 3.0  # metres from side to side: no wall that it stands at
APART = 2.0  # metres between things that don't belong together
NOT_THESE = ("IfcFeatureElement", "IfcVirtualElement")


def whole(element):
    """What it is a part of: the roof and not one of its slabs."""
    while (above := ue.get_aggregate(element)) is not None and above.is_a("IfcElement"):
        element = above
    return element


def chosen(context) -> list:
    """The things that are selected, each as a whole."""
    found = {}
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcElement") or any(element.is_a(c) for c in NOT_THESE):
            continue
        element = whole(element)
        found[element.id()] = element
    return sorted(found.values(), key=lambda e: e.id())


def with_shape(element) -> list:
    """Itself, or the parts it is made of."""
    parts = [p for p in ue.get_decomposition(element) if p.is_a("IfcElement") and not p.is_a("IfcFeatureElement")]
    return [e for e in (element, *parts) if getattr(e, "Representation", None) and tool.Ifc.get_object(e) is not None]


def shapes(elements: list) -> list[tuple[np.ndarray, np.ndarray]]:
    """[(points, triangles)] in the 3D view, from the IFC: a plan that is open shows some as flat symbols."""
    file = tool.Ifc.get()
    scale = ifcopenshell.util.unit.calculate_unit_scale(file)
    parts = {p.id(): p for e in elements for p in with_shape(e)}
    made = rooms_core.build_shapes(file, parts.values())
    out = []
    for i, part in parts.items():
        if (shape := made.get(i)) is None:
            continue
        own = ifcopenshell.util.placement.get_local_placement(part.ObjectPlacement).astype(float)
        own[:3, 3] *= scale
        m = np.array(tool.Ifc.get_object(part).matrix_world) @ np.linalg.inv(own)
        out.append((shape["verts"] @ m[:3, :3].T + m[:3, 3], np.asarray(shape["faces"]).reshape(-1, 3)))
    return out


def spread(parts: list) -> float:
    """Metres between two groups of parts that have nothing beside them: 0 when they all stand together."""
    boxes = [(p.min(0) - APART / 2, p.max(0) + APART / 2) for p, _t in parts]
    together, left = [boxes.pop()], boxes
    while left:
        near = [b for b in left if any((b[0] <= t[1]).all() and (t[0] <= b[1]).all() for t in together)]
        if not near:
            return min(
                float(np.linalg.norm(np.maximum(0, np.maximum(b[0] - t[1], t[0] - b[1])))) for b in left for t in together
            ) + APART  # fmt: skip
        left = [b for b in left if not any(b is n for n in near)]
        together += near
    return 0.0


def _storey(elements: list):
    """(its height, the storey) that they are on, else the nearest one under them."""
    own = rooms.own_storeys()
    there = next((s for e in elements if (s := ue.get_container(e)) is not None), None)
    while there is not None and not there.is_a("IfcBuildingStorey"):
        there = ue.get_aggregate(there)
    for z, storey in own:
        if storey == there:
            return z, storey
    return own[0] if own else (None, None)


def _free(context, one_side: tuple, low: float, high: float) -> float:
    """Metres from one of its sides to what is nearest outside it."""
    way, middle, length = one_side
    along = np.array((-way[1], way[0]))
    depsgraph, best = context.evaluated_depsgraph_get(), np.inf
    for up in (0.2, 0.5, 0.8):
        for beside in (-0.3, 0.0, 0.3):
            at = middle + along * beside * length + way * 0.002
            start = Vector((*at, low + up * (high - low)))
            hit, place, *_rest = context.scene.ray_cast(depsgraph, start, Vector((*way, 0.0)), distance=FAR)
            if hit:
                best = min(best, (place - start).length)
    return best


def _own_front(element) -> np.ndarray | None:
    """Our own furniture and cabinets know it: the back lies along X, and the front is at -Y."""
    if not any((ue.get_pset(element, name) or {}).get("Data") for name in ("AS_Mobel", "AS_Skap")):
        return None
    way = -np.array(tool.Ifc.get_object(element).matrix_world)[:2, 1]
    length = float(np.linalg.norm(way))
    return way / length if length > 0.1 else None


def _axes() -> list[tuple]:
    """[(name, one end, other end)] of the grid's straight lines, seen in the 3D view."""
    out = []
    for axis in tool.Ifc.get().by_type("IfcGridAxis"):
        obj = tool.Ifc.get_object(axis)
        if obj is not None and obj.type == "MESH" and len(obj.data.vertices) == 2:
            a, b = (np.array(obj.matrix_world @ v.co)[:2] for v in obj.data.vertices)
            out.append((axis.AxisTag or "-", a, b))
    return out


def layers(element) -> list[str]:
    """What it is made of, from above or from outside, as it is written on a drawing."""
    material = ue.get_material(element)
    if material is None:
        part = next((p for p in with_shape(element) if p != element and ue.get_material(p) is not None), None)
        material = ue.get_material(part) if part is not None else None
    if material is None:
        return []
    from_below = False
    if material.is_a("IfcMaterialLayerSetUsage"):
        from_below = material.LayerSetDirection == "AXIS3" and material.DirectionSense == "POSITIVE"
        material = material.ForLayerSet
    if material.is_a("IfcMaterialProfileSetUsage"):
        material = material.ForProfileSet
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get()) * 1000
    name = lambda m: (m.Name or "").strip() if m is not None else ""
    if material.is_a("IfcMaterialLayerSet"):
        found = [(layered.number(l.LayerThickness * unit), name(l.Material)) for l in material.MaterialLayers]
        out = [t if t.startswith(f"{size} ") or size == "0" else f"{size} {t}" for size, t in found if t]
        out = out[::-1] if from_below else out
    elif material.is_a("IfcMaterialConstituentSet"):
        out = [name(c.Material) for c in material.MaterialConstituents or ()]
    elif material.is_a("IfcMaterialProfileSet"):
        out = [name(p.Material) for p in material.MaterialProfiles or ()]
    elif material.is_a("IfcMaterialList"):
        out = [name(m) for m in material.Materials]
    else:
        out = [name(material)]
    return list(dict.fromkeys(t.upper() for t in out if re.search(r"[^\W\d_]{2}", t)))


def name_of(elements: list) -> str:
    """What the sheet is called to begin with: "Skärmtak SK1"."""
    first = elements[0]
    of_type = ue.get_type(first)
    name = (of_type.Name if of_type is not None else None) or first.Name or first.is_a().removeprefix("Ifc")
    mark = littera.littera_of(of_type) if of_type is not None else ""
    return (name if not mark or mark in name else f"{name} {mark}").strip()


def read(context, elements: list, turned: int, cut: tuple | None) -> logic.Thing | None:
    """turned: quarter turns from the side that is found to be its front. cut: a point that the section goes through,
    when somebody has moved it. None when there is nothing to draw"""
    context.view_layer.update()
    parts = shapes(elements)
    if not parts:
        return None
    points = np.concatenate([p for p, _t in parts])
    floor, storey = _storey(elements)
    own = np.array(tool.Ifc.get_object(with_shape(elements[0])[0]).matrix_world)[:2, 0]
    own = own if np.linalg.norm(own) > 0.1 else np.array((1.0, 0.0))
    down = np.array((0.0, -1.0))
    if storey is not None and (plan := sheets_of_rooms._model_plan(tool.Ifc.get(), storey)) is not None:
        down = -np.array(sheets_of_rooms._camera(plan).matrix_world)[:2, 1]
    found = logic.sides(points, own)
    low, high = float(points[:, 2].min()), float(points[:, 2].max())
    out = _own_front(elements[0])
    if out is None:
        out = logic.front(found, [_free(context, side, low, high) for side in found], down)
    for _ in range(turned % 4):
        out = np.array((-out[1], out[0]))
    frame = logic.frame(out)
    one = logic.Thing(parts, frame, floor, layers(elements[0]), _axes())
    if cut is not None:
        at = float(one.frame.to(cut)[0][0])
        one = logic.Thing(parts, frame, floor, one.layers, one.axes, cut=at)
    one.storey = storey
    return one
