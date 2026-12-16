# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin / diana Bonsai fork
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

"""fork: deleting a spatial container (site, building, storey, space).

A storey that is deleted must never leave its walls, doors and furniture without a
spatial container (DW-04, Martin: "ask first"). Everything that decides what a
container delete touches lives here, so the operator in ``operator.py`` and the
hooks in Bonsai's generic delete operators (viewport X / Delete, Outliner delete)
share one rule set:

- the *tree* is the container plus every spatial element aggregated below it
  (a storey's spaces, a building's storeys, ...). The tree is always deleted.
- the *contents* are the non-spatial elements held by any container of the tree
  (``IfcRelContainedInSpatialStructure``), plus non-spatial parts aggregated
  directly under one of them. The user chooses: move them to another storey, or
  delete them too.
"""

from __future__ import annotations

import textwrap
from collections import Counter
from collections.abc import Iterable
from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.placement

import bonsai.tool as tool

# ---------------------------------------------------------------------------
# What does a container delete touch?
# ---------------------------------------------------------------------------


def is_container(element: ifcopenshell.entity_instance) -> bool:
    return tool.Root.is_spatial_element(element)


def get_container_tree(container: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    """The container and every spatial element aggregated below it, shallowest first."""
    result = [container]
    queue = [container]
    seen = {container.id()}
    while queue:
        current = queue.pop(0)
        for part in ifcopenshell.util.element.get_parts(current):
            if part.id() in seen or not is_container(part):
                continue
            seen.add(part.id())
            result.append(part)
            queue.append(part)
    return result


def get_contents(tree: Iterable[ifcopenshell.entity_instance]) -> list[ifcopenshell.entity_instance]:
    """Non-spatial elements held by any container of the tree (contained, or aggregated as a part)."""
    result = []
    seen = set()
    for container in tree:
        for element in ifcopenshell.util.element.get_contained(container):
            if element.id() not in seen:
                seen.add(element.id())
                result.append(element)
        for part in ifcopenshell.util.element.get_parts(container):
            if not is_container(part) and part.id() not in seen:
                seen.add(part.id())
                result.append(part)
    return result


def get_removal_set(contents: Iterable[ifcopenshell.entity_instance]) -> list[ifcopenshell.entity_instance]:
    """Contents plus everything decomposing them (parts of a stair, nested items, fillings).

    Openings are left out: Bonsai's delete removes a wall's openings together with the wall.
    """
    result = []
    seen = set()
    for element in contents:
        for item in (element, *ifcopenshell.util.element.get_decomposition(element)):
            if item.id() in seen or item.is_a("IfcFeatureElementSubtraction"):
                continue
            seen.add(item.id())
            result.append(item)
    return result


def describe_counts(elements: Iterable[ifcopenshell.entity_instance], limit: int = 6) -> str:
    """'95 IfcWall, 61 IfcDoor, ... and 40 other' style summary."""
    counts = Counter(e.is_a() for e in elements)
    parts = [f"{n} {ifc_class.removeprefix('Ifc')}" for ifc_class, n in counts.most_common(limit)]
    rest = sum(n for _, n in counts.most_common()[limit:])
    if rest:
        parts.append(f"{rest} other")
    return ", ".join(parts)


def wrapped_labels(layout, text: str, width: int = 62) -> None:
    """One label per line, so long class lists are not cut off in the 460 px delete dialog.
    62 characters fit 460 px at UI scale 1.0 (about 7 px per character)."""
    for line in textwrap.wrap(text, width) or [""]:
        layout.label(text=line)


def container_label(container: ifcopenshell.entity_instance) -> str:
    kind = container.is_a().removeprefix("Ifc").replace("BuildingStorey", "storey").lower()
    return f'{kind} "{container.Name or "Unnamed"}"'


# ---------------------------------------------------------------------------
# Where can the contents go?
# ---------------------------------------------------------------------------


def _elevation(storey: ifcopenshell.entity_instance) -> float:
    try:
        return float(ifcopenshell.util.placement.get_storey_elevation(storey))
    except Exception:
        return float(getattr(storey, "Elevation", 0.0) or 0.0)


def _building_of(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    while element is not None:
        if element.is_a("IfcBuilding"):
            return element
        element = ifcopenshell.util.element.get_aggregate(element)
    return None


def get_target_storeys(container: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    """Storeys outside the deleted tree, lowest first."""
    tree_ids = {c.id() for c in get_container_tree(container)}
    storeys = [s for s in tool.Ifc.get().by_type("IfcBuildingStorey") if s.id() not in tree_ids]
    storeys.sort(key=lambda s: (_elevation(s), s.Name or "", s.id()))
    return storeys


def get_default_target(
    container: ifcopenshell.entity_instance, targets: list[ifcopenshell.entity_instance]
) -> Optional[ifcopenshell.entity_instance]:
    """The nearest storey below (same building first), else the nearest above, else the lowest one."""
    if not targets:
        return None
    reference = container
    while reference is not None and not reference.is_a("IfcBuildingStorey"):
        # A space: use the storey it belongs to. A building or site: no own elevation.
        parent = ifcopenshell.util.element.get_aggregate(reference)
        reference = parent if parent is not None and is_container(parent) else None
    if reference is None:
        return targets[0]
    elevation = _elevation(reference)
    building = _building_of(reference)
    same_building = [s for s in targets if _building_of(s) == building] or targets
    below = [s for s in same_building if _elevation(s) <= elevation]
    if below:
        return max(below, key=_elevation)
    return min(same_building, key=_elevation)


# ---------------------------------------------------------------------------
# Doing it
# ---------------------------------------------------------------------------


def move_contents(contents: list[ifcopenshell.entity_instance], target: ifcopenshell.entity_instance) -> int:
    """Contain the contents in target, keeping every element where it is in the world."""
    products = [e for e in contents if tool.Spatial.can_contain(target, e)]
    # The API also re-bases each element's placement on the target storey with the same
    # world matrix, so nothing moves and no placement points into the deleted storey.
    if products:
        tool.Ifc.run("spatial.assign_container", products=products, relating_structure=target)

    # Blender side: put every object (and its parts) into the target storey's collection.
    for element in products:
        for item in (element, *ifcopenshell.util.element.get_decomposition(element)):
            if obj := tool.Ifc.get_object(item):
                tool.Collector.assign(obj)
    return len(products)


def find_locked(elements: Iterable[ifcopenshell.entity_instance]) -> list[ifcopenshell.entity_instance]:
    return [e for e in elements if tool.Geometry.is_locked(e)]


def delete_contents(contents: list[ifcopenshell.entity_instance]) -> None:
    """Delete the contents through Bonsai's own IFC Delete (openings, fillings, connections, arrays)."""
    removal = get_removal_set(contents)
    objects = []
    without_object = []
    for element in removal:
        obj = tool.Ifc.get_object(element)
        if isinstance(obj, bpy.types.Object):
            objects.append(obj)
        else:
            without_object.append(element)

    if objects:
        context = bpy.context
        with context.temp_override(selected_objects=objects, active_object=None):
            try:
                bpy.ops.bim.override_object_delete(is_batch=False, confirm=False)
            except RuntimeError as error:
                # An element the IFC Delete refused (its message is in the error). Whatever is
                # left is caught by the caller, which then keeps the container.
                print(f"Delete container: IFC Delete refused some elements: {error}")

    # Elements that never got a Blender object (filtered on load): nothing for Bonsai's
    # delete to work on, so remove them in IFC directly.
    # Bonsai's delete may already have removed some of them with their parent (a pipe's ports):
    # a removed entity keeps its id(), but by_id() then raises, so look it up safely.
    for element in without_object:
        if tool.Ifc.get_entity_by_id(element.id()) == element:
            tool.Ifc.run("root.remove_product", product=element)


def rebase_dependent_placements(tree: list[ifcopenshell.entity_instance]) -> int:
    """Re-place, with the same world position, every surviving product whose placement is
    relative to a placement of the tree (for example stair flights that Revit places relative
    to the storey, not to their stair). Otherwise they stay tied to the placement of a storey
    that no longer exists, and would not follow the storey they now belong to."""
    tree_ids = {c.id() for c in tree}
    products = []
    for container in tree:
        placement = getattr(container, "ObjectPlacement", None)
        if placement is None:
            continue
        for child in placement.ReferencedByPlacements:
            products.extend(p for p in child.PlacesObject if p.id() not in tree_ids)
    for product in products:
        tool.Ifc.run(
            "geometry.edit_object_placement",
            product=product,
            matrix=ifcopenshell.util.placement.get_local_placement(product.ObjectPlacement),
            is_si=False,
        )
    return len(products)


def delete_tree(tree: list[ifcopenshell.entity_instance]) -> None:
    """Delete the (now empty) containers, deepest first, then refresh the Spatial panel once."""
    rebase_dependent_placements(tree)
    for container in reversed(tree):
        obj = tool.Ifc.get_object(container)
        if obj:
            tool.Geometry.delete_ifc_object(obj)
        else:
            tool.Ifc.run("root.remove_product", product=container)
    tool.Spatial.import_spatial_decomposition()


# ---------------------------------------------------------------------------
# Hooks for Bonsai's generic delete operators
# ---------------------------------------------------------------------------


def local_objects(objects: Iterable[bpy.types.Object]) -> list[bpy.types.Object]:
    """The objects that belong to this file: not deleted, and not linked in from another .blend.

    A link's own objects (inside its instanced collection, selectable in the Outliner) keep the
    ifc_definition_id of the linked IFC; looked up in this file that id names an unrelated element.
    """
    return [o for o in objects if tool.Blender.is_valid_data_block(o) and not getattr(o, "library", None)]


def _selected_containers(objects: Iterable[bpy.types.Object], skip_locked: bool) -> tuple[list, set[int]]:
    containers = []
    selected_ids = set()
    for obj in local_objects(objects):
        element = tool.Ifc.get_entity(obj)
        if element is None:
            continue
        selected_ids.add(element.id())
        if is_container(element) and not element.is_a("IfcProject"):
            if skip_locked and tool.Geometry.is_locked(element):
                continue  # The IFC Delete refuses locked containers with its own message.
            containers.append(element)
    return containers, selected_ids


def blocking_containers(
    objects: Iterable[bpy.types.Object], strict: bool = False, skip_locked: bool = False
) -> list[ifcopenshell.entity_instance]:
    """Selected containers that the plain IFC Delete must not delete on its own.

    strict=False (execute guard): only containers whose delete would leave something
    uncontained, i.e. part of their tree is not being deleted in the same go.
    strict=True (interactive invoke): every container that holds anything, so the user is
    always asked what happens to the elements inside (Martin: "ask first").
    skip_locked: leave locked containers to the caller (the IFC Delete refuses them itself).
    """
    containers, selected_ids = _selected_containers(objects, skip_locked)
    result = []
    for container in containers:
        tree = get_container_tree(container)
        inside = tree[1:] + get_contents(tree)
        if strict:
            if inside:
                result.append(container)
        elif any(e.id() not in selected_ids for e in inside):
            result.append(container)
    return result


def refused_message(containers: list[ifcopenshell.entity_instance]) -> str:
    names = ", ".join(container_label(c) for c in containers[:3])
    if len(containers) > 3:
        names += f" and {len(containers) - 3} more"
    return (
        f"Not deleted: {names} still holds elements. Delete one storey (or site, building, space) at a time: "
        "select only it and delete, or use the X in the Spatial Decomposition panel. You will then be asked "
        "whether its elements move to another storey or are deleted too."
    )


def try_redirect(operator: bpy.types.Operator, objects: Iterable[bpy.types.Object]) -> Optional[set[str]]:
    """Called from the invoke of Bonsai's IFC Delete operators (viewport X / Delete, Outliner).

    Returns None when the plain delete may go ahead. Otherwise the selection holds a container
    that holds elements: if that container (with or without things inside it) is all that is
    selected, the container dialog opens; any other selection is refused with a message.
    """
    if tool.Ifc.get() is None:
        return None
    objects = local_objects(objects)
    containers = blocking_containers(objects, strict=True)
    if not containers:
        return None
    if locked := [c for c in containers if tool.Geometry.is_locked(c)]:
        # Without this, deleting a locked storey's collection in the Outliner deletes all its
        # elements and silently keeps the storey.
        names = ", ".join(container_label(c) for c in locked[:3])
        operator.report(
            {"ERROR"},
            f"Nothing deleted: {names} is locked. Unlock the spatial structure in the Spatial panel "
            "(Project Overview tab) first; you will then be asked what happens to the elements inside.",
        )
        return {"CANCELLED"}
    # Keep only top-level ones: a storey selected together with its own building counts once.
    top = []
    for container in containers:
        if not any(
            other != container and container.id() in {c.id() for c in get_container_tree(other)} for other in containers
        ):
            top.append(container)
    if len(top) == 1:
        container = top[0]
        tree = get_container_tree(container)
        inside_ids = {e.id() for e in tree} | {e.id() for e in get_removal_set(get_contents(tree))}
        others = [o for o in objects if (e := tool.Ifc.get_entity(o)) is not None and e.id() not in inside_ids]
        if not others:
            bpy.ops.bim.delete_container("INVOKE_DEFAULT", container=container.id())
            # The dialog runs as its own operator (and undo step); this delete itself did nothing.
            return {"CANCELLED"}
    operator.report({"ERROR"}, refused_message(top))
    return {"CANCELLED"}
