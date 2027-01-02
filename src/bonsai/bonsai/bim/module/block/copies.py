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
"""Making, placing, dissolving and deleting copies of blocks, with the copies in them (fork, 2027-01-01).

One copy of every block is its original: the elements the others refer to. Nobody should have to know which one that is.
So the original can be mirrored, lie inside another block and be deleted like any other copy; when it goes, another copy
takes over (hand_over), and when the last copy goes the block is gone."""

from __future__ import annotations

import math
import uuid
from collections.abc import Iterable
from typing import Optional

import bpy
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.block import apartments, guard, ifc_store, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror


class BlockError(Exception):
    """A block operation that cannot be done; the message is for the user."""


def new_origin(context: bpy.types.Context, name: str, role: str, world: Matrix) -> bpy.types.Object:
    anchor = bpy.data.objects.new(f"Block: {name}", None)
    anchor.empty_display_type = "PLAIN_AXES"
    anchor.empty_display_size = 0.5
    anchor.matrix_world = world
    anchor["bim_block"] = name
    anchor["bim_block_role"] = role
    if role == "instance":
        anchor["bim_block_id"] = str(uuid.uuid4())
    context.collection.objects.link(anchor)
    nested.lock_origin(anchor, False)
    return anchor


def rest_of_copies(objs) -> list[bpy.types.Object]:
    """What is missing among objs of the copies whose origins are: anything that is hidden, and the rooms, also those
    that are picked: the lock would stop them. What is done with a whole copy is done with all of it."""
    chosen = set(objs)
    anchors = [o for o in chosen if o.get("bim_block_role") in guard.ANCHOR_ROLES and not guard.is_being_edited(o)]
    if not anchors:
        return []
    tree = nested.Tree()
    of_them = {o for a in anchors for o in [*tree.all_elements(a), *tree.all_inner(a)]}
    rest = [o for o in of_them if o not in chosen or ((e := tool.Ifc.get_entity(o)) and e.is_a("IfcSpace"))]
    return sorted(rest, key=lambda o: o.name)


def tag(obj: bpy.types.Object, anchor: bpy.types.Object, key: str | None = None) -> None:
    """Mark an element as one of a copy's. key: what it is called in every copy (not for the original's)."""
    from bonsai.bim.module.block import operator as block_operator

    block_operator._strip_block_tags(obj)
    obj["bim_block"] = anchor.get("bim_block")
    if anchor.get("bim_block_role") == "definition_anchor":
        obj["bim_block_role"] = "definition"
        block_operator._definition_key(obj)
    else:
        obj["bim_block_role"] = "member"
        obj["bim_block_id"] = anchor.get("bim_block_id")
        if key:
            obj["bim_block_key"] = key


def hang(obj: bpy.types.Object, anchor: bpy.types.Object, local: Matrix) -> None:
    """Parent an element of a copy to its origin, at a place in it, and protect it."""
    obj.parent = anchor
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_basis = local
    obj["bim_block_offset"] = list(local.translation)
    guard.lock(obj, True)


def _free(obj: bpy.types.Object) -> None:
    from bonsai.bim.module.block import operator as block_operator

    block_operator._unparent_keep_world(obj)
    guard.lock(obj, False)


# ---------------------------------------------------------------------------------------------
# Copying
# ---------------------------------------------------------------------------------------------


def copy_into(
    context: bpy.types.Context,
    source: bpy.types.Object,
    target: bpy.types.Object,
    elements: list[bpy.types.Object],
    inner: Iterable[bpy.types.Object] = (),
    tree: nested.Tree | None = None,
) -> tuple[dict[bpy.types.Object, bpy.types.Object], list[bpy.types.Object]]:
    """Copy elements of source's copy, and copies that lie in it, to the same place in target's copy.

    Everything is copied in one go with Bonsai's own Shift+D (members.duplicate): copied walls get their openings,
    filled by the copied doors and windows, and stay joined, also between a copy and the copies in it. A door or window
    whose wall is not copied, but is in the target already, gets an opening in that wall.
    Returns ({source: copy} for the elements at every depth, those that could not be copied)."""
    from bonsai.bim.module.block import operator as block_operator

    tree = tree or nested.Tree()
    source_key = block_operator._source_key
    goes_to = {o: (source, target) for o in elements}

    def take(one: bpy.types.Object, outer: bpy.types.Object, into: bpy.types.Object) -> None:
        new = new_origin(context, one.get("bim_block") or "", "instance", one.matrix_world)
        for axis in block_mirror.mirror_axes(one):
            new[f"bim_block_mirrored_{axis}"] = True
        guard.set_excluded_keys(new, guard.excluded_keys(one))
        new[nested.KEY] = nested.key_of(one)
        new.parent = into
        new.matrix_parent_inverse = Matrix.Identity(4)
        new.matrix_basis = outer.matrix_world.inverted() @ one.matrix_world
        nested.lock_origin(new, True)
        goes_to.update({o: (one, new) for o in tree.elements(one)})
        for other in tree.inner(one):
            take(other, one, new)

    for one in inner:
        take(one, source, target)

    # Doors and windows copied without their wall
    paths = {o.as_pointer(): path for path, o in tree.by_path(source, source_key).items()}
    hosts: dict[bpy.types.Object, str | None] = {}
    for obj in goes_to:
        element = tool.Ifc.get_entity(obj)
        host = block_members.get_host(element) if element else None
        host_obj = tool.Ifc.get_object(host) if host else None
        if host_obj is not None and host_obj not in goes_to:
            hosts[obj] = paths.get(host_obj.as_pointer())

    copies, skipped = block_members.duplicate(list(goes_to))
    context.view_layer.update()
    delta_z = target.matrix_world.translation.z - source.matrix_world.translation.z
    by_storey: dict = {}
    for obj, new in copies.items():
        own, into = goes_to[obj]
        # Blender's material slots: the source's own, not copies of them
        if new.data is not None and new.data is not obj.data:
            materials = getattr(new.data, "materials", None)
            if materials is not None and len(materials) == len(obj.material_slots):
                for i, slot in enumerate(obj.material_slots):
                    materials[i] = slot.material
        tag(new, into, source_key(obj))
        hang(new, into, own.matrix_world.inverted() @ obj.matrix_world)
        # Each copy lives on the storey it is placed on (as a Revit group on its level)
        if element := tool.Ifc.get_entity(obj):
            storey = block_operator._storey_for_placement(element, delta_z)
            if storey and storey != block_members.get_storey(element):
                by_storey.setdefault(storey, []).append(new)
    for storey, objs in by_storey.items():
        block_members.assign_storey(storey, objs)
    apartments.settle({tool.Ifc.get_entity(o): tool.Ifc.get_entity(new) for o, new in copies.items()}, source, target)

    # The places go to the IFC now, not at the next save: clash, drawings, schedules and BCF read the IFC
    context.view_layer.update()
    block_members.write_placements(copies.values())

    if hosts:
        in_target = nested.Tree().by_path(target, source_key)
        cut = []
        with tool.Geometry.batch_host_recut():  # each wall is cut once, at the end
            for obj, path in hosts.items():
                new, host_obj = copies.get(obj), in_target.get(path) if path else None
                if new is not None and host_obj is not None:
                    ends = tool.Ifc.get_entity(obj), tool.Ifc.get_entity(new), tool.Ifc.get_entity(host_obj)
                    cut.append(block_members.fill_existing_host(*ends))
            block_members.recut(cut)
    if any(e.is_a("IfcCovering") for o in copies if (e := tool.Ifc.get_entity(o)) is not None):
        after = nested.Tree()  # a floor may go to a room that was there already
        block_members.sync_coverings(after.by_path(source, source_key), after.by_path(target, source_key))
    return copies, skipped


def place(
    context: bpy.types.Context, name: str, world: Matrix, mirrored: bool = False
) -> tuple[bpy.types.Object, dict, list]:
    """A new copy of a block with its origin at world (turned, never scaled). Returns (origin, copies, not copied)."""
    from bonsai.bim.module.block import operator as block_operator

    tree = nested.Tree()
    original = tree.original(name)
    if original is None:
        raise BlockError(f"The block '{name}' has no original. It cannot be placed.")
    edited = guard.edited_anchor()
    if edited is not None and (edited is original or edited in tree.all_inner(original)):
        raise BlockError(f"Finish editing block '{edited.get('bim_block')}' before placing '{name}'.")
    # Doors and windows put in its walls since the block was made go with it
    if block_operator._adopt_hosted_fillings(tree.elements(original), original):
        tree = nested.Tree()
    elements, inner = tree.elements(original), tree.inner(original)
    if not elements and not inner:
        raise BlockError(f"Block '{name}' is empty.")
    anchor = new_origin(context, name, "instance", world.normalized())
    for axis in block_mirror.mirror_axes(original):
        anchor[f"bim_block_mirrored_{axis}"] = True
    context.view_layer.update()
    copies, skipped = copy_into(context, original, anchor, elements, inner, tree)
    mirror_to(anchor, ["x"] if mirrored else [])
    return anchor, copies, skipped


def _stands_at_a_wall(element) -> bool:
    from bonsai.bim.module.cabinets import builder

    return element.is_a("IfcSanitaryTerminal") or element.is_a("IfcElectricAppliance") or bool(builder.data_of(element))


def corner_of(objs: list[bpy.types.Object]) -> Matrix | None:
    """The point and the direction a block of these objects is best held by: the lower left corner round its walls, along
    the longest of them. A bathroom or a kitchen without its walls stands in a corner too: round all of it then. None
    for loose things, such as a table with its chairs."""
    solid = [(o, e) for o in objs if o.type == "MESH" and (e := tool.Ifc.get_entity(o)) is not None]
    walls = [o for o, e in solid if e.is_a("IfcWall")]
    if not walls and any(_stands_at_a_wall(e) for _, e in solid):
        walls = [o for o, _ in solid]
    if not walls:
        return None
    longest = max(walls, key=lambda o: max(c[0] for c in o.bound_box) - min(c[0] for c in o.bound_box))
    way = longest.matrix_world.col[0]
    angle = math.atan2(way.y, way.x)
    angle -= round(angle / (math.pi / 2)) * math.pi / 2  # the quarter that is nearest to straight
    back = Matrix.Rotation(-angle, 4, "Z")
    points = [back @ o.matrix_world @ v.co for o in walls for v in o.data.vertices]
    corner = Vector((min(p.x for p in points), min(p.y for p in points), 0.0))
    return Matrix.Rotation(angle, 4, "Z") @ Matrix.Translation(corner)


def move_origin(context: bpy.types.Context, anchor: bpy.types.Object, world: Matrix) -> None:
    """Hold a block by another point: anchor's origin comes to world, and that of every other copy to the same point in
    it. Nothing that is built moves."""
    name = anchor.get("bim_block") or ""
    tree = nested.Tree()
    edited = guard.edited_anchor()
    if edited is not None and any(edited is a or edited in tree.all_inner(a) for a in tree.copies(name)):
        raise BlockError(f"Finish editing block '{edited.get('bim_block')}' first.")
    context.view_layer.update()

    def flip(one: bpy.types.Object) -> Matrix:
        axes = block_mirror.mirror_axes(one)
        return Matrix.Diagonal((-1.0 if "x" in axes else 1.0, -1.0 if "y" in axes else 1.0, 1.0, 1.0))

    step = flip(anchor) @ anchor.matrix_world.inverted() @ world.normalized() @ flip(anchor)
    places = {one: one.matrix_world @ flip(one) @ step @ flip(one) for one in tree.copies(name)}
    kept = {o: o.matrix_world.copy() for one in places for o in (*tree.elements(one), *tree.inner(one))}
    for one, place in places.items():
        outer = nested.outer_of(one)
        if outer is None:
            one.matrix_world = place
        else:  # the one round it is another block: that one stays
            one.matrix_basis = outer.matrix_world.inverted() @ place
    for obj, was in kept.items():
        local = places[obj.parent].inverted() @ was
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = local
        if obj.get("bim_block_role") not in guard.ANCHOR_ROLES:
            obj["bim_block_offset"] = list(local.translation)
    context.view_layer.update()


def mirror_to(anchor: bpy.types.Object, axes: list[str]) -> dict[str, int]:
    """Mirror a copy in itself until it is mirrored on exactly these axes."""
    totals: dict[str, int] = {}
    now = block_mirror.mirror_axes(anchor)
    for axis in [a for a in ("x", "y") if (a in now) != (a in axes)]:
        for kind, count in block_mirror.mirror_members(anchor, axis).items():
            totals[kind] = totals.get(kind, 0) + count
        block_mirror.toggle_flag(anchor, axis)
    return totals


# ---------------------------------------------------------------------------------------------
# The original
# ---------------------------------------------------------------------------------------------


def restore(
    context: bpy.types.Context, anchor: bpy.types.Object, keys: list[str] | None = None
) -> tuple[dict, list, list[str]]:
    """Bring back what was left out of a copy, as it is in the original now. Returns (copies, those that could not be
    copied, keys of things that are in the original but not loaded)."""
    from bonsai.bim.module.block import operator as block_operator

    tree = nested.Tree()
    original = tree.original(anchor.get("bim_block") or "")
    left_out = guard.excluded_keys(anchor)
    keys = left_out if keys is None else [k for k in keys if k in left_out]
    source_axes, own_axes = block_mirror.mirror_axes(original), block_mirror.mirror_axes(anchor)
    sources = {block_operator._source_key(o): o for o in tree.elements(original)}
    inner = tree.inner_by_key(original)
    in_ifc = block_operator._protected_keys(original)
    not_loaded = [k for k in keys if k not in sources and k not in inner and k in in_ifc]
    wanted, wanted_inner = [sources[k] for k in keys if k in sources], [inner[k] for k in keys if k in inner]
    copies, skipped = {}, []
    if wanted or wanted_inner:
        if source_axes:
            block_mirror.unmirror(original)
        if own_axes:
            block_mirror.unmirror(anchor)
        copies, skipped = copy_into(context, original, anchor, wanted, wanted_inner, tree)
        # A wall that comes back gets its joins with the walls that were here (a duplicate keeps only the joins
        # between walls copied together)
        join_as(original, anchor, regenerate=not own_axes)
        if source_axes:
            block_mirror.remirror(original)
        if own_axes:
            block_mirror.remirror(anchor)
    failed = {block_operator._source_key(o) for o in skipped}
    guard.set_excluded_keys(anchor, [k for k in left_out if k not in keys or k in not_loaded or k in failed])
    context.view_layer.update()
    return copies, skipped, not_loaded


def join_as(source: bpy.types.Object, target: bpy.types.Object, regenerate: bool = True) -> set[str]:
    """Join the walls of a copy as those of another one are. Returns the paths of the walls whose joins changed."""
    from bonsai.bim.module.block import operator as block_operator

    tree = nested.Tree()
    a, b = (tree.by_path(one, block_operator._source_key) for one in (source, target))
    changed = block_members.sync_path_joins(a, b)
    for path in changed if regenerate else ():
        element = tool.Ifc.get_entity(b[path]) if path in b else None
        if element is not None and block_mirror._is_layered_wall(element):
            tool.Model.recreate_wall(element, b[path])
    return changed


def hand_over(context: bpy.types.Context, original: bpy.types.Object, going: Iterable[bpy.types.Object] = ()) -> bool:
    """Make another copy the block's original. going: copies that are about to be deleted. False if there is no other."""
    from bonsai.bim.module.block import operator as block_operator

    name = original.get("bim_block") or ""
    gone = {a.as_pointer() for a in going} | {original.as_pointer()}
    tree = nested.Tree()
    others = [a for a in tree.copies(name) if a.as_pointer() not in gone]
    if not others:
        return False
    heir = min(
        others,
        key=lambda a: (
            guard.is_being_edited(a),
            len(guard.excluded_keys(a)),
            len(block_mirror.mirror_axes(a)),
            nested.outer_of(a) is not None,
            a.name,
        ),
    )
    if guard.excluded_keys(heir):
        restore(context, heir)
        guard.set_excluded_keys(heir, [])
        tree = nested.Tree()
    was_edited = {a.as_pointer() for a in (original, heir) if guard.is_being_edited(a)}
    new_keys = {}
    for obj in tree.elements(heir):
        element = tool.Ifc.get_entity(obj)
        if (key := obj.get("bim_block_key")) and element is not None:
            new_keys[key] = element.GlobalId
    group, old_id = original.get("bim_block_group"), heir.get("bim_block_id") or ""

    old_elements = {o: new_keys.get(block_operator._definition_key(o)) for o in tree.elements(original)}
    original["bim_block_role"] = "instance"
    original["bim_block_id"] = str(uuid.uuid4())
    if "bim_block_group" in original:
        del original["bim_block_group"]
    for obj, key in old_elements.items():
        offset = list(obj.get("bim_block_offset") or (0, 0, 0))
        tag(obj, original, key)
        obj["bim_block_offset"] = offset

    ifc_store.remove_instance_group(old_id)
    heir["bim_block_role"] = "definition_anchor"
    del heir["bim_block_id"]
    if group:
        heir["bim_block_group"] = group
    for obj in tree.elements(heir):
        offset = list(obj.get("bim_block_offset") or (0, 0, 0))
        tag(obj, heir)
        obj["bim_block_offset"] = offset

    for anchor in tree.copies(name):
        if anchor is original or anchor is heir:
            continue
        for obj in tree.elements(anchor):
            if (key := obj.get("bim_block_key")) in new_keys:
                obj["bim_block_key"] = new_keys[key]
        guard.set_excluded_keys(anchor, [new_keys.get(k, k) for k in guard.excluded_keys(anchor)])
    for anchor in (original, heir):
        if anchor.as_pointer() in was_edited:
            guard.props().editing_instance_id = guard.edit_id(anchor)
    return True


def forget_block(name: str, original: Optional[bpy.types.Object]) -> None:
    """The block is gone: its groups and its line in the list. What was in it stays."""
    ifc_store.remove_definition_groups(name, original)
    props = guard.props()
    index = next((i for i, b in enumerate(props.block_definitions) if b.name == name), None)
    if index is not None:
        props.block_definitions.remove(index)
        props.active_block_index = max(0, min(props.active_block_index, len(props.block_definitions) - 1))


# ---------------------------------------------------------------------------------------------
# Taking apart and deleting
# ---------------------------------------------------------------------------------------------


def dissolve(context: bpy.types.Context, anchor: bpy.types.Object) -> tuple[int, bool]:
    """Turn a copy into ordinary elements, and the copies in it into copies of their own. In a copy that is being
    edited they become part of that one. Returns (number of elements, whether the block is gone with it)."""
    name = anchor.get("bim_block") or ""
    last = False
    if anchor.get("bim_block_role") == "definition_anchor":
        last = not hand_over(context, anchor)
    tree = nested.Tree()
    elements, inner, outer = tree.elements(anchor), tree.inner(anchor), nested.outer_of(anchor)
    being_edited = outer is not None and guard.is_being_edited(outer)
    context.view_layer.update()
    for obj in elements:
        # A copy moved with G or R since the last save has its new place only in Blender
        tool.Geometry.commit_placement_if_moved(obj)
        _free(obj)
        if outer is not None:
            local = outer.matrix_world.inverted() @ obj.matrix_world
            tag(obj, outer)
            if not being_edited:
                hang(obj, outer, local)
        else:
            from bonsai.bim.module.block import operator as block_operator

            block_operator._strip_block_tags(obj)
    for one in inner:
        nested.take_out(one)
        if being_edited:
            one[nested.EDITED] = True
            nested.key_of(one)
        elif outer is not None:
            nested.put_in(one, outer)
    if last:
        forget_block(name, anchor)
    else:
        ifc_store.remove_instance_group(anchor.get("bim_block_id") or "")
    props = guard.props()
    if guard.is_being_edited(anchor):
        props.editing_instance_id = ""
    bpy.data.objects.remove(anchor, do_unlink=True)
    return len(elements), last


def let_go(context: bpy.types.Context, anchors: list[bpy.types.Object]) -> tuple[list[bpy.types.Object], list[str]]:
    """Whole copies are about to be deleted: take them and the copies in them apart, so that their elements can be
    deleted as ordinary ones. Returns (the elements, names of the blocks that are gone with their last copy)."""
    from bonsai.bim.module.block import operator as block_operator

    tree = nested.Tree()
    going = []
    for anchor in anchors:
        going += [a for a in (anchor, *tree.all_inner(anchor)) if a not in going]
    gone = []
    for anchor in going:
        if anchor.get("bim_block_role") == "definition_anchor" and not hand_over(context, anchor, going):
            gone.append(anchor.get("bim_block") or "")
    tree = nested.Tree()
    elements = [o for anchor in going for o in tree.elements(anchor)]
    for obj in elements:
        _free(obj)
        block_operator._strip_block_tags(obj)
    for anchor in going:
        if anchor.get("bim_block_role") == "instance":
            ifc_store.remove_instance_group(anchor.get("bim_block_id") or "")
    for name in gone:
        forget_block(name, tree.original(name))
    for anchor in reversed(going):
        bpy.data.objects.remove(anchor, do_unlink=True)
    return elements, gone


def delete(context: bpy.types.Context, anchors: list[bpy.types.Object]) -> list[str]:
    """Delete whole copies. Returns the names of the blocks that are gone with their last copy."""
    elements, gone = let_go(context, anchors)
    delete_elements(elements)
    return gone


def delete_elements(objs: list[bpy.types.Object]) -> None:
    """Doors and windows first, so that no wall is deleted under them."""
    for obj in sorted(objs, key=lambda o: 0 if getattr(tool.Ifc.get_entity(o), "FillsVoids", None) else 1):
        if tool.Ifc.get_entity(obj) is not None:
            tool.Geometry.delete_ifc_object(obj)
        else:
            bpy.data.objects.remove(obj, do_unlink=True)


def dissolve_block(context: bpy.types.Context, name: str) -> int:
    """Turn every copy of a block into ordinary elements. Where its copies lie in other blocks, what was in them becomes
    part of those blocks, with the same keys in each of their copies. Returns the number of copies."""
    from bonsai.bim.module.block import operator as block_operator

    tree = nested.Tree()
    copies = tree.copies(name)
    original = tree.original(name)
    keys: dict[tuple, str] = {}  # (outer block, key of the copy in it, key of the element) -> key in the outer block

    def path_of(one: bpy.types.Object, outer: bpy.types.Object, obj: bpy.types.Object) -> tuple:
        return outer.get("bim_block"), nested.key_of(one), block_operator._source_key(obj)

    def inner_key(one: bpy.types.Object, other: bpy.types.Object) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_OID, f"{nested.key_of(one)}/{nested.key_of(other)}"))

    outers = {one.as_pointer(): nested.outer_of(one) for one in copies}
    for one in copies:
        outer = outers[one.as_pointer()]
        if outer is not None and outer.get("bim_block_role") == "definition_anchor":
            for obj in tree.elements(one):
                keys[path_of(one, outer, obj)] = tool.Ifc.get_entity(obj).GlobalId
    # What was left out of one copy stays left out
    for outer in {o.as_pointer(): o for o in outers.values() if o is not None}.values():
        out = []
        for key in guard.excluded_keys(outer):
            parts = [v for (block, one, _), v in keys.items() if block == outer.get("bim_block") and one == key]
            out += parts or [key]
        for one in tree.inner(outer):
            if one.get("bim_block") == name:
                found = (keys.get((outer.get("bim_block"), nested.key_of(one), k)) for k in guard.excluded_keys(one))
                out += [k for k in found if k]
        guard.set_excluded_keys(outer, out)

    context.view_layer.update()
    for one in copies:
        outer = outers[one.as_pointer()]
        for obj in tree.elements(one):
            path = path_of(one, outer, obj) if outer is not None else None
            tool.Geometry.commit_placement_if_moved(obj)
            _free(obj)
            if outer is None:
                block_operator._strip_block_tags(obj)
                continue
            local = outer.matrix_world.inverted() @ obj.matrix_world
            tag(obj, outer, keys.get(path))
            if not guard.is_being_edited(outer):
                hang(obj, outer, local)
        for other in tree.inner(one):
            key = inner_key(one, other)
            nested.take_out(other)
            if outer is not None and guard.is_being_edited(outer):
                other[nested.KEY], other[nested.EDITED] = key, True
            elif outer is not None:
                nested.put_in(other, outer, key)
        if one is not original:
            ifc_store.remove_instance_group(one.get("bim_block_id") or "")
    forget_block(name, original)
    for one in copies:
        bpy.data.objects.remove(one, do_unlink=True)
    return len(copies)
