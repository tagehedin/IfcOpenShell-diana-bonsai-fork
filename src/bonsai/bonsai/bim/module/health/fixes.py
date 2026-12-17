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

# This file was generated with the assistance of an AI coding tool.

"""Fixes for Modellkontroll findings (diana-bonsai-fork, batch 2, proposal 5).

Only run from the Fix button (BIM_OT_health_fix, an IFC operator, so Ctrl+Z undoes it). Every fix re-reads the
current IFC before it changes anything: an item whose element is gone, or no longer has the problem, is skipped,
never guessed. Each fix uses ifcopenshell.api or Bonsai's core, as the matching Bonsai tool would.
"""

from __future__ import annotations

from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.guid
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit

import bonsai.core.spatial
import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.health.checks import _RELATION_ENDS, Item, _as_tuple


class Outcome:
    def __init__(self):
        self.done = 0
        self.skipped: list[str] = []


def _entity(ifc: ifcopenshell.file, step_id: int) -> Optional[ifcopenshell.entity_instance]:
    if not step_id:
        return None
    try:
        return ifc.by_id(step_id)
    except RuntimeError:
        return None


# ---------------------------------------------------------------------------------------------------------------


def new_guid(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    """The newer element of each pair gets a new GlobalId; the oldest keeps its ID (BCF issues still find it)."""
    by_guid: dict[str, list[ifcopenshell.entity_instance]] = {}
    for root in ifc.by_type("IfcRoot"):
        by_guid.setdefault(root.GlobalId, []).append(root)
    for item in items:
        element = _entity(ifc, item.target_id or item.element_id)
        if element is None:
            outcome.skipped.append(f"{item.text} (the element no longer exists)")
            continue
        old = element.GlobalId
        sharing = by_guid.get(old, [])
        oldest = min(sharing, key=lambda e: e.id()) if sharing else None
        if len(sharing) < 2 or oldest is None or oldest.id() == element.id():
            continue  # already unique, or this is the one that keeps the ID
        new = ifcopenshell.guid.new()
        element.GlobalId = new  # plain attribute edit, recorded by the IFC transaction (undo)
        sharing.remove(element)
        if (obj := IfcStore.id_map.get(element.id())) is not None:
            IfcStore.guid_map[new] = obj
        if (oldest_obj := IfcStore.id_map.get(oldest.id())) is not None:
            IfcStore.guid_map[old] = oldest_obj
        outcome.done += 1


def _storey_at(ifc: ifcopenshell.file, element: ifcopenshell.entity_instance):
    """The storey at the element's height: the highest storey whose floor is at or below the element's
    placement (5 cm tolerance), else the lowest storey."""
    storeys = ifc.by_type("IfcBuildingStorey")
    if not storeys:
        return None
    elevations = sorted((ifcopenshell.util.placement.get_storey_elevation(s), s.id(), s) for s in storeys)
    if element.ObjectPlacement is None:
        return None
    z = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)[2][3]
    tolerance = 0.05 / ifcopenshell.util.unit.calculate_unit_scale(ifc)
    below = [s for elevation, _, s in elevations if elevation <= z + tolerance]
    return below[-1] if below else elevations[0][2]


def _still_needs_storey(element: ifcopenshell.entity_instance) -> bool:
    """True while the element is still on no storey, or directly on the site or building. The list may be older
    than the model: an element the user has put on a storey, in a space or into an assembly since is left alone."""
    container = ifcopenshell.util.element.get_container(element, should_get_direct=True)
    if container is not None:
        return container.is_a("IfcSite") or container.is_a("IfcBuilding")
    for inverse in ("Decomposes", "Nests", "FillsVoids", "VoidsElements", "ProjectsElements"):
        if getattr(element, inverse, None):
            return False  # it follows its whole, opening or host
    return True


def assign_storey(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    by_storey: dict[int, list] = {}
    for item in items:
        element = _entity(ifc, item.element_id)
        if element is None:
            outcome.skipped.append(f"{item.text} (the element no longer exists)")
            continue
        if not _still_needs_storey(element):
            continue  # placed by the user since the check (a storey, a space or an assembly): keep that choice
        if element.ObjectPlacement is None:
            outcome.skipped.append(f"{item.text} It has no position, so its storey is unknown: assign it by hand.")
            continue
        storey = _storey_at(ifc, element)
        if storey is None:
            outcome.skipped.append("The model has no storeys. Add a storey first (Spatial > Add Storey).")
            break
        by_storey.setdefault(storey.id(), []).append(element)
    for storey_id, elements in by_storey.items():
        storey = ifc.by_id(storey_id)
        with_objects = [obj for e in elements if (obj := tool.Ifc.get_object(e)) is not None]
        without = [e for e in elements if tool.Ifc.get_object(e) is None]
        if with_objects:
            # Bonsai's own Assign Container: also moves the objects to the storey's collection
            bonsai.core.spatial.assign_container(tool.Ifc, tool.Collector, tool.Spatial, storey, with_objects)
        if without:
            ifcopenshell.api.spatial.assign_container(ifc, products=without, relating_structure=storey)
        outcome.done += len(elements)


def remove_opening(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    for item in items:
        opening = _entity(ifc, item.target_id or item.element_id)
        if opening is None or not opening.is_a("IfcOpeningElement"):
            continue
        if getattr(opening, "VoidsElements", None):
            continue  # it has a host again
        if getattr(opening, "HasFillings", None):
            outcome.skipped.append(f"{item.text} It still holds a door or window, so it was kept.")
            continue
        obj = tool.Ifc.get_object(opening)
        if obj is not None:
            tool.Geometry.delete_ifc_object(obj)
        else:
            ifcopenshell.api.root.remove_product(ifc, product=opening)
        outcome.done += 1


def _blender_uses(rep_ids: set[int]) -> set[int]:
    """Representation ids that a Blender mesh still shows; such a shape is never removed."""
    used = set()
    for mesh in bpy.data.meshes:
        if mesh.library is None and (rep_id := tool.Geometry.get_mesh_props(mesh).ifc_definition_id) in rep_ids:
            used.add(rep_id)
    return used


def remove_empty_shape(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    for item in items:
        if not item.fixable:
            continue
        target = _entity(ifc, item.target_id)
        if target is None:
            continue
        if target.is_a("IfcProductDefinitionShape"):
            if target.Representations:
                continue  # no longer empty
            if getattr(target, "HasShapeAspects", None):
                outcome.skipped.append(f"{item.text} It has shape aspects; it was kept.")
                continue
            for product in list(getattr(target, "ShapeOfProduct", None) or ()):
                product.Representation = None
            ifc.remove(target)
            outcome.done += 1
            continue
        if not target.is_a("IfcShapeRepresentation") or target.Items:
            continue
        if getattr(target, "RepresentationMap", None):
            outcome.skipped.append(f"{item.text} It belongs to a type; edit the type instead.")
            continue
        for pds in list(getattr(target, "OfProductRepresentation", None) or ()):
            for product in list(getattr(pds, "ShapeOfProduct", None) or ()):
                obj = tool.Ifc.get_object(product)
                if obj is not None and obj.data is not None and hasattr(obj.data, "BIMMeshProperties"):
                    mprops = tool.Geometry.get_mesh_props(obj.data)
                    if mprops.ifc_definition_id == target.id():
                        mprops.ifc_definition_id = 0  # the mesh stays, it just no longer points at a removed shape
                ifcopenshell.api.geometry.unassign_representation(ifc, product=product, representation=target)
        if _entity(ifc, item.target_id) is not None:
            ifcopenshell.api.geometry.remove_representation(ifc, representation=target)
        outcome.done += 1


def _only_layers_use(ifc: ifcopenshell.file, rep: ifcopenshell.entity_instance) -> bool:
    return all(i.is_a("IfcPresentationLayerAssignment") for i in ifc.get_inverse(rep))


def remove_orphan_shape(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    targets = [t for item in items if (t := _entity(ifc, item.target_id)) is not None]
    rep_ids = {t.id() for t in targets if t.is_a("IfcShapeRepresentation")}
    for pds in (t for t in targets if t.is_a("IfcProductDefinitionShape")):
        rep_ids.update(r.id() for r in pds.Representations or ())
    shown = _blender_uses(rep_ids)
    for target in targets:
        if _entity(ifc, target.id()) is None:
            continue
        if target.is_a("IfcProductDefinitionShape"):
            if ifc.get_total_inverses(target):
                continue  # in use again
            reps = list(target.Representations or ())
            ifc.remove(target)
            for rep in reps:
                if rep.id() not in shown and _only_layers_use(ifc, rep):
                    ifcopenshell.api.geometry.remove_representation(ifc, representation=rep)
            outcome.done += 1
            continue
        if target.id() in shown:
            outcome.skipped.append(f"Shape #{target.id()} is still shown by a Blender object; it was kept.")
            continue
        if not _only_layers_use(ifc, target):
            continue  # used again
        ifcopenshell.api.geometry.remove_representation(ifc, representation=target)
        outcome.done += 1


def _still_broken(rel: ifcopenshell.entity_instance) -> bool:
    """Re-read both ends of the relationship now, as check_relations does."""
    ends = next((ends for cls, ends in _RELATION_ENDS.items() if rel.is_a(cls)), None)
    if ends is None:
        return False  # not a kind the check reports
    relating = getattr(rel, ends[0], None)
    related = _as_tuple(getattr(rel, ends[1], None))
    if relating is None:
        return True
    return not related and not rel.is_a("IfcRelSpaceBoundary")


def remove_relation(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    for item in items:
        rel = _entity(ifc, item.target_id)
        if rel is None or not rel.is_a("IfcRelationship"):
            continue
        if not _still_broken(rel):
            continue  # repaired since the check (e.g. Bonsai reused an empty storey link): it now holds elements
        pset = None
        if rel.is_a("IfcRelDefinesByProperties"):
            pset = rel.RelatingPropertyDefinition
        ifc.remove(rel)
        if pset is not None and not ifc.get_total_inverses(pset):
            ifcopenshell.util.element.remove_deep2(ifc, pset)  # the unused property set goes with its link
        outcome.done += 1


def write_edits(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    """Bonsai's Update Representation for each object with unsaved shape edits."""
    for item in items:
        obj = bpy.data.objects.get(item.object_name) if item.object_name else None
        if obj is None:
            element = _entity(ifc, item.element_id)
            obj = tool.Ifc.get_object(element) if element else None
        if obj is None or obj not in IfcStore.edited_objs:
            continue
        try:
            bpy.ops.bim.update_representation(obj=obj.name)
        except RuntimeError as error:
            outcome.skipped.append(f"{obj.name}: {error}")
            continue
        if obj in IfcStore.edited_objs:
            outcome.skipped.append(
                f"{obj.name}: the shape could not be written (it may have openings applied; "
                "use Update Representation with Alt+click)."
            )
        else:
            outcome.done += 1


def fit_window_trim(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    """window_trim_mismatch: each window to the variant of its type made for its wall (missing ones are made)."""
    from bonsai.bim.module.window_trim import logic as trim
    from bonsai.bim.module.window_trim import operator as trim_operator

    windows = [w for i in items if (w := _entity(ifc, i.element_id)) is not None and w.is_a("IfcWindow")]
    windows, skipped = trim_operator._without_blocks(windows)
    report = trim.fit_windows(windows, trim_operator.hooks())
    outcome.done += report["moved"]
    outcome.skipped += skipped + report["skipped"]
    if report["created"]:
        outcome.skipped.append("New variants: " + ", ".join(report["created"]))


def rebuild_window_trim(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    from bonsai.bim.module.window_trim import logic as trim
    from bonsai.bim.module.window_trim import operator as trim_operator

    done = []
    for item in items:
        element_type = _entity(ifc, item.target_id)
        if element_type is None or element_type in done:
            continue
        reason = trim.stale_reason(element_type)
        if reason is None or reason == "handmade":
            continue
        try:
            trim.rebuild(element_type)
            done.append(element_type)
            outcome.done += 1
        except trim.TrimError as error:
            outcome.skipped.append(f"{element_type.Name}: {error}")
    trim_operator.refresh_types(done)


def upgrade_window_trim(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    from bonsai.bim.module.window_trim import logic as trim
    from bonsai.bim.module.window_trim import operator as trim_operator

    if not trim.legacy_coverings(ifc):
        return
    report = trim.migrate(ifc, trim_operator.hooks())
    trim_operator.refresh_types({ifcopenshell.util.element.get_type(w) for w in ifc.by_type("IfcWindow")} - {None})
    outcome.done += report.coverings_removed
    print("Uppgradera fönstertillbehör:\n  " + "\n  ".join(report.lines()))
    outcome.skipped += [f"{n}: {why}" for n, why in report.windows_without_trim]


def fit_door_foder(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    """door_foder_mismatch: each door to the variant of its type made for its wall (missing ones are made)."""
    from bonsai.bim.module.door_trim import logic as foder
    from bonsai.bim.module.door_trim import operator as foder_operator

    doors = [d for i in items if (d := _entity(ifc, i.element_id)) is not None and d.is_a("IfcDoor")]
    doors, skipped = foder_operator._without_blocks(doors)
    report = foder.fit_doors(doors, foder_operator.hooks())
    outcome.done += report["moved"]
    outcome.skipped += skipped + report["skipped"]
    if report["created"]:
        outcome.skipped.append("New variants: " + ", ".join(report["created"]))


def rebuild_door_foder(ifc: ifcopenshell.file, items: list[Item], outcome: Outcome) -> None:
    from bonsai.bim.module.door_trim import logic as foder
    from bonsai.bim.module.door_trim import operator as foder_operator

    done = []
    for item in items:
        element_type = _entity(ifc, item.target_id)
        if element_type is None or element_type in done:
            continue
        reason = foder.stale_reason(element_type)
        if reason is None or reason == "handmade":
            continue
        try:
            foder.rebuild(element_type)
            done.append(element_type)
            outcome.done += 1
        except foder.TrimError as error:
            outcome.skipped.append(f"{element_type.Name}: {error}")
    foder_operator.refresh_types(done)


FIXES = {
    "new_guid": new_guid,
    "assign_storey": assign_storey,
    "remove_opening": remove_opening,
    "remove_empty_shape": remove_empty_shape,
    "remove_orphan_shape": remove_orphan_shape,
    "remove_relation": remove_relation,
    "write_edits": write_edits,
    "fit_window_trim": fit_window_trim,  # fork 2026-12-16: window trim in the window type
    "rebuild_window_trim": rebuild_window_trim,
    "upgrade_window_trim": upgrade_window_trim,
    "fit_door_foder": fit_door_foder,  # fork 2026-12-17: door foder that follows the wall
    "rebuild_door_foder": rebuild_door_foder,
}
