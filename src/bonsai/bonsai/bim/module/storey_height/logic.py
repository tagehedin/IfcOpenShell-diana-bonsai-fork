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
"""Ändra våningshöjd (fork, batch 7c, 2026-12-22). No bpy.

Bonsai's own storey elevation field moves only the storey: its contents keep their world positions (the IFC API
recomputes their relative placements), so walls and floors stay behind. Here a storey's height (to the storey above)
is changed as an architect means it:
- every storey above moves by the difference, with everything in it (contained and aggregated elements, recursively,
  plus their openings and fillings), whatever their placements are relative to (absolute placements are common in
  imported files): each element's world placement is read first and then set to old + difference;
- the storey's Elevation attribute follows;
- walls of the changed storey whose top was at the old level of the storey above (within 5 mm) get their extrusion
  made deeper by the difference, so they still reach it. Other elements whose top was there (columns, curtain
  walls, stairs) are listed, not changed (v1).
"""

from __future__ import annotations

import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

TOUCH_M = 0.005


def storeys_sorted(ifc_file) -> list:
    return sorted(ifc_file.by_type("IfcBuildingStorey"), key=lambda s: z_of(s))


def z_of(element) -> float:
    """World Z in project units."""
    if element.ObjectPlacement:
        return float(ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)[2][3])
    return float(getattr(element, "Elevation", 0.0) or 0.0)


def height_of(ifc_file, storey) -> float | None:
    """Height to the storey above, project units (None for the top storey)."""
    storeys = storeys_sorted(ifc_file)
    i = storeys.index(storey)
    return z_of(storeys[i + 1]) - z_of(storey) if i + 1 < len(storeys) else None


def contents(storey) -> list:
    out = {storey.id(): storey}
    for e in ifcopenshell.util.element.get_decomposition(storey, is_recursive=True):
        out[e.id()] = e
    for e in list(out.values()):
        for rel in getattr(e, "HasOpenings", None) or []:
            opening = rel.RelatedOpeningElement
            # An opening placed relative to its host moves with it (the IFC API carries features along); only one
            # placed some other way is moved on its own.
            if opening.ObjectPlacement is None or opening.ObjectPlacement.PlacementRelTo != e.ObjectPlacement:
                out[opening.id()] = opening
            for fill in opening.HasFillings or []:
                out[fill.RelatedBuildingElement.id()] = fill.RelatedBuildingElement
    return [
        e
        for e in out.values()
        if getattr(e, "ObjectPlacement", None)
        and not (
            e.is_a("IfcFeatureElement")
            and (v := getattr(e, "VoidsElements", None))
            and e.ObjectPlacement.PlacementRelTo == v[0].RelatingBuildingElement.ObjectPlacement
        )
    ]


def _extrusion_top(ifc_file, element) -> tuple | None:
    """(extrusion, top z in project units, rise per unit of depth) of an element's body when it is one Z-up extrusion."""
    import ifcopenshell.util.representation

    rep = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    if rep is None:
        return None
    mapped = any(i.is_a("IfcMappedItem") for i in rep.Items)
    rep = ifcopenshell.util.representation.resolve_representation(rep)
    items = [i for i in rep.Items if i.is_a("IfcExtrudedAreaSolid")]
    if len(items) != 1:
        return None
    ex = items[0]
    # fork review 12-22: a type's mapped body or an extrusion used by more than one shape is shared: changing its
    # Depth would change every element using it (all storeys), so such walls are listed, never stretched.
    shared = mapped or sum(1 for r in ifc_file.get_inverse(ex) if r.is_a("IfcRepresentation")) > 1
    d = np.array(ex.ExtrudedDirection.DirectionRatios, dtype=float)
    m = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)
    pos = np.eye(4)
    if ex.Position:
        pos = ifcopenshell.util.placement.get_axis2placement(ex.Position)
    world_dir = m[:3, :3] @ pos[:3, :3] @ d
    if world_dir[2] < 0.9 * np.linalg.norm(world_dir):  # only (near) vertical extrusions
        return None
    base = (m @ pos)[2, 3]
    rise = float(world_dir[2] / np.linalg.norm(world_dir))
    return ex, float(base + rise * ex.Depth), rise, shared


def plan(ifc_file, storey, new_height: float) -> dict:
    """What a change would do. new_height in project units."""
    storeys = storeys_sorted(ifc_file)
    i = storeys.index(storey)
    if i + 1 >= len(storeys):
        raise ValueError("The top storey has no height to change (no storey above).")
    old_top = z_of(storeys[i + 1])
    delta = new_height - (old_top - z_of(storey))
    moved = {}
    for above in storeys[i + 1 :]:
        for e in contents(above):
            moved[e.id()] = e
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    touch = TOUCH_M / scale
    walls, listed = [], []
    for e in ifcopenshell.util.element.get_decomposition(storey, is_recursive=True):
        if e.id() in moved or not getattr(e, "ObjectPlacement", None):
            continue
        top = _extrusion_top(ifc_file, e)
        if top is None or abs(top[1] - old_top) > touch:
            continue
        stretch = e.is_a("IfcWall") and not top[3] and float(top[0].Depth) + delta / top[2] > 0
        (walls if stretch else listed).append(e)
    # fork review 12-22: plan drawings (cameras, not spatially contained) of the moved storeys move with them,
    # so their cut stays at the same height above the floor
    drawings = []
    for a in ifc_file.by_type("IfcAnnotation"):
        if a.ObjectType != "DRAWING" or not a.ObjectPlacement:
            continue
        view = (ifcopenshell.util.element.get_pset(a, "EPset_Drawing", "TargetView") or "").upper()
        if view not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
            continue
        if ifcopenshell.util.placement.get_local_placement(a.ObjectPlacement)[2, 3] >= old_top - touch:
            drawings.append(a)
    return {
        "delta": delta,
        "moved": list(moved.values()) + [d for d in drawings if d.id() not in moved],
        "walls": walls,
        "listed": listed,
        "storeys": storeys[i + 1 :],
    }


def apply(ifc_file, p: dict) -> None:
    delta = p["delta"]
    worlds = {e.id(): ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement).copy() for e in p["moved"]}
    for e in p["moved"]:
        m = worlds[e.id()]
        m[2, 3] += delta
        ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=e, matrix=m, is_si=False)
    for s in p["storeys"]:
        if s.Elevation is not None:
            s.Elevation = float(s.Elevation) + delta
    for wall in p["walls"]:
        ex, _top, rise, _shared = _extrusion_top(ifc_file, wall)
        ex.Depth = float(ex.Depth) + delta / rise
