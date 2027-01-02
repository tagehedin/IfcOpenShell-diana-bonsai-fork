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

"""Copy, add and remove block members with Bonsai's own duplicate machinery (fork, 2026-12-15).

Blocks used to copy each element with root.copy_class alone. That API deliberately skips filled
openings and wall joins, so a placed wall copy had no hole and the window copy filled nothing
(BLK-09). Bonsai's Shift+D (tool.Geometry.duplicate_ifc_objects) already does it right for a set
of objects copied together: it copies the openings of copied hosts, fills them with the copied
doors/windows (tool.Duplicate.recreate_decompositions), recreates wall joins between copied walls
and regenerates the copied walls. This module wraps it for blocks, and adds the one case Shift+D
does not have: a new door/window that must go into an EXISTING wall of a block copy (Sync after a
window was added to the block). That case reuses recreate_decompositions with a hand-made
old->new map, then puts the opening at the same place in the target wall as in the source wall.

Doors and windows belong to their wall: a filling sitting in a block element is taken into the
block with it (``adopt_hosted_fillings``), so a wall is never copied without its windows.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable
from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import numpy as np

import bonsai.core.geometry
import bonsai.core.spatial
import bonsai.tool as tool
from bonsai.bim.module.block import coverings

# Y flip in an element's own axes. Mirror Block Instance flips member geometry in local Y.
FLIP_Y = np.diag([1.0, -1.0, 1.0, 1.0])


def get_opening(filling: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    rels = getattr(filling, "FillsVoids", None)
    return rels[0].RelatingOpeningElement if rels else None


def get_host(filling: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    return tool.Spatial.get_host_element(filling)


def hosted_fillings(element: ifcopenshell.entity_instance) -> list[ifcopenshell.entity_instance]:
    """Doors, windows etc. that fill an opening of element."""
    result = []
    for rel in getattr(element, "HasOpenings", None) or []:
        for fill in getattr(rel.RelatedOpeningElement, "HasFillings", None) or []:
            result.append(fill.RelatedBuildingElement)
    return result


def untagged_hosted_fillings(objs: Iterable[bpy.types.Object]) -> list[bpy.types.Object]:
    """Objects of fillings sitting in the given objects' elements that are in no block yet."""
    result: list[bpy.types.Object] = []
    seen: set[str] = set()
    objs = list(objs)
    names = {o.name for o in objs}
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if element is None:
            continue
        for filling in hosted_fillings(element):
            filling_obj = tool.Ifc.get_object(filling)
            if (
                filling_obj is None
                or filling_obj.library is not None
                or filling_obj.name in names
                or filling_obj.name in seen
                or filling_obj.get("bim_block_role")
            ):
                continue
            seen.add(filling_obj.name)
            result.append(filling_obj)
    return result


def _remember_selection() -> tuple[list[bpy.types.Object], Optional[bpy.types.Object]]:
    view_layer = bpy.context.view_layer
    return list(bpy.context.selected_objects), view_layer.objects.active


def _restore_selection(selection: tuple[list[bpy.types.Object], Optional[bpy.types.Object]]) -> None:
    selected, active = selection
    view_layer = bpy.context.view_layer
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    for obj in selected:
        try:
            if obj.name in view_layer.objects:
                obj.select_set(True)
        except ReferenceError:
            continue
    try:
        view_layer.objects.active = active if active is None or active.name in view_layer.objects else None
    except ReferenceError:
        view_layer.objects.active = None


@contextlib.contextmanager
def rooms_unlocked(objs: Iterable[bpy.types.Object]):
    """Rooms (IfcSpace) are spatial elements, which Bonsai's duplicate refuses while the spatial structure is locked
    (the default). A room in a block is copied with it, so the lock is lifted for that copy only."""
    props = tool.Spatial.get_spatial_props()
    unlock = props.is_locked and any((e := tool.Ifc.get_entity(o)) is not None and e.is_a("IfcSpace") for o in objs)
    if not unlock:
        yield
        return
    rooms = [o for e in tool.Ifc.get().by_type("IfcSpace") if (o := tool.Ifc.get_object(e)) is not None]
    could_be_picked = [o for o in rooms if not o.hide_select]
    props.is_locked = False
    try:
        yield
    finally:
        props.is_locked = True
        for obj in could_be_picked:  # the switch makes none of them pickable: after that no room had its card any more
            if tool.Blender.is_valid_data_block(obj):
                obj.hide_select = False


def duplicate(objs: list[bpy.types.Object]) -> tuple[dict[bpy.types.Object, bpy.types.Object], list[bpy.types.Object]]:
    """Copy objs together the way Bonsai's Shift+D does. Returns ({source: copy}, sources not copied).

    Copied together, a wall keeps its openings filled by the copied doors/windows and copied walls
    stay joined. A source Bonsai refuses to copy (a locked element) is returned in the second list.
    The user's selection is kept.
    """
    if not objs:
        return {}, []
    selection = _remember_selection()
    # One recut per wall at the end instead of one per copied door/window.
    with rooms_unlocked(objs), tool.Geometry.batch_host_recut():
        old_to_new, _ = tool.Geometry.duplicate_ifc_objects(objs)
    copies: dict[bpy.types.Object, bpy.types.Object] = {}
    skipped: list[bpy.types.Object] = []
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        new_elements = old_to_new.get(element) if element is not None else None
        new_obj = tool.Ifc.get_object(new_elements[0]) if new_elements else None
        if new_obj is None:
            skipped.append(obj)
        else:
            copies[obj] = new_obj
    _restore_selection(selection)
    return copies, skipped


def get_storey(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    """The storey an element is on: its container, or for a room (IfcSpace) the storey it is part of."""
    container = ifcopenshell.util.element.get_container(element)
    if container is None and element.is_a("IfcSpace"):
        container = ifcopenshell.util.element.get_aggregate(element)
    return container if container is not None and container.is_a("IfcBuildingStorey") else None


def assign_storey(storey: ifcopenshell.entity_instance, objs: list[bpy.types.Object]) -> None:
    """Put the objects' elements on storey: rooms are aggregated to it, other elements contained."""
    spaces = []
    others = []
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if element is None:
            continue
        (spaces if element.is_a("IfcSpace") else others).append(obj)
    if others:
        bonsai.core.spatial.assign_container(tool.Ifc, tool.Collector, tool.Spatial, container=storey, objs=others)
    if spaces:
        tool.Ifc.run(
            "aggregate.assign_object", relating_object=storey, products=[tool.Ifc.get_entity(o) for o in spaces]
        )
        for obj in spaces:
            tool.Collector.assign(obj)


def _placement(element: ifcopenshell.entity_instance) -> Optional[np.ndarray]:
    placement = getattr(element, "ObjectPlacement", None)
    if placement is None:
        return None
    return np.array(ifcopenshell.util.placement.get_placement(placement), dtype=np.float64)


def _body(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    return ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")


def _resolved_body(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    body = _body(element)
    return ifcopenshell.util.representation.resolve_representation(body) if body else None


def _set_placement(element: ifcopenshell.entity_instance, matrix: np.ndarray) -> None:
    # Project units, as ifcopenshell.util.placement.get_placement returns them. Children (the
    # filling of an opening) keep their world position; block members get their own placement.
    tool.Ifc.run("geometry.edit_object_placement", product=element, matrix=matrix, is_si=False)


def match_opening(
    src_filling: ifcopenshell.entity_instance, tgt_filling: ifcopenshell.entity_instance, flip: bool = False
) -> Optional[ifcopenshell.entity_instance]:
    """Give tgt_filling's opening the place and shape that src_filling's opening has in its wall.

    The opening is placed relative to the target wall as the source opening is relative to the
    source wall (flip: the target wall is a mirrored copy, see Mirror Block Instance). Its body
    maps the source opening's body, as Bonsai's duplicate does. Returns the target wall when
    something changed (it needs a recut), else None. The target wall's placement must be written.
    """
    src_opening, tgt_opening = get_opening(src_filling), get_opening(tgt_filling)
    src_host, tgt_host = get_host(src_filling), get_host(tgt_filling)
    if not (src_opening and tgt_opening and src_host and tgt_host):
        return None
    src_host_m, tgt_host_m, src_open_m, tgt_open_m = (
        _placement(src_host),
        _placement(tgt_host),
        _placement(src_opening),
        _placement(tgt_opening),
    )
    if any(m is None for m in (src_host_m, tgt_host_m, src_open_m, tgt_open_m)):
        return None
    relative = np.linalg.inv(src_host_m) @ src_open_m
    if flip:
        relative = FLIP_Y @ relative @ FLIP_Y
    wanted = tgt_host_m @ relative
    changed = False
    if not np.allclose(wanted, tgt_open_m, atol=1e-4 * max(1.0, float(np.abs(wanted[:3, 3]).max()))):
        _set_placement(tgt_opening, wanted)
        changed = True
    src_body = _resolved_body(src_opening)
    if src_body is not None and not flip and _resolved_body(tgt_opening) != src_body:
        old_body = _body(tgt_opening)
        if old_body is not None:
            tool.Ifc.run("geometry.unassign_representation", product=tgt_opening, representation=old_body)
            if tool.Ifc.get().get_total_inverses(old_body) == 0:
                tool.Ifc.run("geometry.remove_representation", representation=old_body)
        mapped = tool.Ifc.run("geometry.map_representation", representation=src_body)
        tool.Ifc.run("geometry.assign_representation", product=tgt_opening, representation=mapped)
        changed = True
    return tgt_host if changed else None


def fill_existing_host(
    src_filling: ifcopenshell.entity_instance,
    new_filling: ifcopenshell.entity_instance,
    tgt_host: ifcopenshell.entity_instance,
) -> Optional[ifcopenshell.entity_instance]:
    """Cut an opening for new_filling in tgt_host (a wall already in the block copy) and fill it.

    Uses Bonsai's tool.Duplicate.recreate_decompositions, as Shift+D does for a wall and window
    copied together, then moves the opening to its place in tgt_host. Returns tgt_host.
    """
    from bonsai.tool.duplicate import DecompositionRecord

    src_host = get_host(src_filling)
    if src_host is None or get_opening(new_filling) is not None:
        return None
    tool.Duplicate.recreate_decompositions(
        {src_filling: DecompositionRecord(type="fill", element=src_host)},
        {src_filling: [new_filling], src_host: [tgt_host]},
    )
    if get_opening(new_filling) is None:
        return None
    match_opening(src_filling, new_filling)
    return tgt_host


def _same_value(a, b, memo: set) -> bool:
    if isinstance(a, ifcopenshell.entity_instance) or isinstance(b, ifcopenshell.entity_instance):
        if not (isinstance(a, ifcopenshell.entity_instance) and isinstance(b, ifcopenshell.entity_instance)):
            return False
        if a == b:
            return True
        if a.is_a() != b.is_a():
            return False
        if a.id() == 0 or b.id() == 0:  # wrapped values such as IfcLengthMeasure
            return _same_value(a.wrappedValue, b.wrappedValue, memo) if hasattr(a, "wrappedValue") else False
        pair = (a.id(), b.id())
        if pair in memo:
            return True
        memo.add(pair)
        if a.is_a("IfcRepresentationItem"):
            # Styles hang on an item through an inverse (IfcStyledItem): compare them too.
            styles_a = sorted(s.id() for si in a.StyledByItem or [] for s in si.Styles or [])
            styles_b = sorted(s.id() for si in b.StyledByItem or [] for s in si.Styles or [])
            if styles_a != styles_b:
                return False
        return len(a) == len(b) and all(_same_value(a[i], b[i], memo) for i in range(len(a)))
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        if not (isinstance(a, (tuple, list)) and isinstance(b, (tuple, list))) or len(a) != len(b):
            return False
        return all(_same_value(x, y, memo) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
            return False
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    return a == b


def same_shape(src_element: ifcopenshell.entity_instance, tgt_element: ifcopenshell.entity_instance) -> bool:
    """True if the two elements' representations are equal in value (not only the same entities).

    Sync copies the source's shape into every copy. A copy whose shape is already equal keeps
    its own: copying it again only makes new entities and forces a recut of every copied wall
    with openings (about 90 ms each on the test laptop, 9 s of a 13 s Sync of 20 copies).
    """
    a, b = src_element.Representation, tgt_element.Representation
    if a is None or b is None:
        return a is None and b is None
    if a == b:
        return False  # one shape shared by two elements: let Sync give the copy its own
    return _same_value(a, b, set())


def recut(hosts: Iterable[ifcopenshell.entity_instance]) -> int:
    """Rebuild the Blender mesh of each host from the IFC, so it shows its current openings."""
    count = 0
    done: set[int] = set()
    with tool.Geometry.batch_host_recut():
        for host in hosts:
            if host is None or host.id() in done:
                continue
            done.add(host.id())
            obj = tool.Ifc.get_object(host)
            if obj is None or obj.data is None:
                continue
            representation = tool.Geometry.get_active_representation(obj)
            if representation is not None:
                tool.Geometry.recut_host(obj, representation)
                count += 1
    return count


def _path_joins(objs_by_key: dict[str, bpy.types.Object]) -> dict[tuple[str, str], tuple]:
    """(key, key) -> (relating end, related end, rel) for wall joins between two block elements."""
    element_key = {}
    for key, obj in objs_by_key.items():
        element = tool.Ifc.get_entity(obj)
        if element is not None:
            element_key[element] = key
    result = {}
    for element, key in element_key.items():
        for rel in getattr(element, "ConnectedTo", None) or []:
            if rel.is_a("IfcRelConnectsPathElements") and rel.RelatedElement in element_key:
                result[(key, element_key[rel.RelatedElement])] = (
                    rel.RelatingConnectionType,
                    rel.RelatedConnectionType,
                    rel,
                )
    return result


def sync_path_joins(source_by_key: dict[str, bpy.types.Object], target_by_key: dict[str, bpy.types.Object]) -> set[str]:
    """Give a block copy the wall joins (IfcRelConnectsPathElements) its source has between block
    elements, and drop joins between block elements the source no longer has. Joins with walls
    outside the block (a corridor wall) belong to each copy and are left alone, unless the same
    wall end is now joined inside the block. Returns the keys of the elements whose joins changed
    (their walls need regenerating)."""
    changed: set[str] = set()
    source = _path_joins(source_by_key)
    target = _path_joins(target_by_key)
    for (a, b), (a_end, b_end, _rel) in source.items():
        if a not in target_by_key or b not in target_by_key:
            continue
        current = target.get((a, b))
        if current is not None and current[:2] == (a_end, b_end):
            continue
        tool.Ifc.run(
            "geometry.connect_path",
            relating_element=tool.Ifc.get_entity(target_by_key[a]),
            related_element=tool.Ifc.get_entity(target_by_key[b]),
            relating_connection=a_end,
            related_connection=b_end,
        )
        changed.update((a, b))
    if changed:
        target = _path_joins(target_by_key)
    for (a, b), (_a_end, _b_end, rel) in target.items():
        if (a, b) in source or a not in source_by_key or b not in source_by_key:
            continue
        tool.Ifc.run(
            "geometry.disconnect_path",
            relating_element=rel.RelatingElement,
            related_element=rel.RelatedElement,
        )
        changed.update((a, b))
    return changed


def sync_coverings(source_by_key: dict[str, bpy.types.Object], target_by_key: dict[str, bpy.types.Object]) -> int:
    """The floors and wall finishes of a copy cover its own rooms and walls, as those of the source do."""

    def elements(objs_by_key):
        return {key: e for key, o in objs_by_key.items() if (e := tool.Ifc.get_entity(o)) is not None}

    return coverings.follow(elements(source_by_key), elements(target_by_key))


def write_moved(objs: Iterable[bpy.types.Object]) -> None:
    """Write the places of those of the objects that have been moved since their place was last written."""
    write_placements([o for o in objs if tool.Ifc.get_entity(o) is not None and tool.Ifc.is_moved(o)])


def write_placements(objs: Iterable[bpy.types.Object]) -> None:
    """Write the Blender position of each object into its IFC placement (view layer must be updated)."""
    for obj in objs:
        if tool.Ifc.get_entity(obj):
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
