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

"""Make copies of a block of sets that are the same already (found by find.py).

Nothing is made, moved, renamed or deleted: the things get the marks of a copy, and the copy its origin. GlobalIds,
numbers, apartments and the walls that doors sit in stay. What the set lacks is left out of this copy, as Leave Out Here
does. Only what is there but not the same becomes as in the block, and only in the copies where that was asked for."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import numpy as np
from mathutils import Matrix

import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.block import copies as block_copies
from bonsai.bim.module.block import guard, ifc_store, mirrored_types, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror
from bonsai.bim.module.block import operator as block_operator

from .find import HALF, Alike

OTHER_END = {"ATSTART": "ATEND", "ATEND": "ATSTART"}


def _matrix(place: np.ndarray) -> Matrix:
    return Matrix(place.tolist())


def _take_home(anchor: bpy.types.Object, things) -> None:
    """The origin lies in the storey of what it holds (guard.take_home: that one reads all objects for each)."""
    home = next((c for t in things if t.element is not None for c in t.obj.users_collection), None)
    if home is None:
        guard.take_home(anchor)
    elif anchor.name not in home.objects:
        for collection in list(anchor.users_collection):
            collection.objects.unlink(anchor)
        home.objects.link(anchor)


def _hold_as(anchor: bpy.types.Object, place: np.ndarray, axes: list[str]) -> bool:
    """Hold a copy of a block by the same origin as the one it stands for: mirrored in Y is the same as mirrored in X and
    turned half round. What is in it stays where it is. Returns whether that had to be done."""
    if block_mirror.mirror_axes(anchor) == axes:
        return False
    tree = nested.Tree()
    kept = {o: o.matrix_world.copy() for o in (*tree.elements(anchor), *tree.inner(anchor))}
    anchor.matrix_world = _matrix(place @ HALF if "y" in axes else place)
    for axis in block_mirror.AXES:
        if (axis in axes) != (axis in block_mirror.mirror_axes(anchor)):
            block_mirror.toggle_flag(anchor, axis)
    bpy.context.view_layer.update()
    for obj, world in kept.items():
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = anchor.matrix_world.inverted() @ world
        if obj.get("bim_block_role") in guard.ELEMENT_ROLES:
            obj["bim_block_offset"] = list(obj.matrix_basis.translation)
    return True


def _join_at_the_other_end(wall, inside: set) -> None:
    """A wall that was drawn from its other end gets the direction of the block's: its joins with walls that are not in
    the block have to say so."""
    for rel in getattr(wall, "ConnectedTo", None) or ():
        if rel.is_a("IfcRelConnectsPathElements") and rel.RelatedElement not in inside:
            rel.RelatingConnectionType = OTHER_END.get(rel.RelatingConnectionType, rel.RelatingConnectionType)
    for rel in getattr(wall, "ConnectedFrom", None) or ():
        if rel.is_a("IfcRelConnectsPathElements") and rel.RelatingElement not in inside:
            rel.RelatedConnectionType = OTHER_END.get(rel.RelatedConnectionType, rel.RelatedConnectionType)


def _give_mirrored_types(one: Alike, sources: dict) -> None:
    """What becomes as in the block gets the type it has in a mirror now: brought back from the mirror first, its own
    type would get a mirrored version that nobody needs."""
    from bonsai.bim.module.model.opening import FilledOpeningGenerator

    for key, change in one.changes.items():
        element, source = change.thing.element, sources[key]
        element_type = ifcopenshell.util.element.get_type(tool.Ifc.get_entity(source))
        if not element_type or not getattr(element_type, "RepresentationMaps", None):
            continue
        twin, _other = mirrored_types.twin_of(element_type, source)
        twin = twin or element_type
        if ifcopenshell.util.element.get_type(element) != twin:
            FilledOpeningGenerator.keeps_openings = True
            try:
                bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=twin)
            finally:
                FilledOpeningGenerator.keeps_openings = False


def link(context: bpy.types.Context, name: str, chosen: list[Alike]) -> list[bpy.types.Object]:
    """Make copies of block name of these. Returns their origins."""
    context.view_layer.update()
    tree = nested.Tree()
    original = tree.original(name)
    axes = block_mirror.mirror_axes(original)
    sources = {block_operator._source_key(o): o for o in tree.elements(original)}
    inner_axes = {nested.key_of(one): block_mirror.mirror_axes(one) for one in tree.inner(original)}
    made, to_change = [], []
    chosen = [one for one in chosen if not one.skipped]
    for one in chosen:
        anchor = block_copies.new_origin(context, name, "instance", _matrix(one.place))
        for axis in axes:
            anchor[f"bim_block_mirrored_{axis}"] = True
        if one.mirrored:
            block_mirror.toggle_flag(anchor, "x")
        made.append(anchor)
    context.view_layer.update()  # once for all: with many objects it takes a while
    held = False
    for one in chosen:
        for key, thing in one.pairs.items():
            if thing.element is None:
                wanted = set(inner_axes[key]) ^ ({"x"} if one.mirrored else set())
                held |= _hold_as(thing.obj, thing.place, [a for a in block_mirror.AXES if a in wanted])
    if held:
        context.view_layer.update()
    for one, anchor in zip(chosen, made):
        back = anchor.matrix_world.inverted()
        things = {**one.pairs, **{key: c.thing for key, c in one.changes.items()}}
        for key, thing in things.items():
            if thing.element is None:
                nested.put_in(thing.obj, anchor, key)
                continue
            local = back @ thing.obj.matrix_world
            block_copies.tag(thing.obj, anchor, key)
            block_copies.hang(thing.obj, anchor, local)
        guard.set_excluded_keys(anchor, one.missing)
        _take_home(anchor, things.values())
        if one.changes:
            inside = {t.element for t in things.values() if t.element is not None}
            for change in one.changes.values():
                if change.reversed:
                    _join_at_the_other_end(change.thing.element, inside)
            if one.mirrored:
                _give_mirrored_types(one, sources)
            to_change.append(anchor)
    context.view_layer.update()
    tree = nested.Tree()
    for anchor in made:
        block_members.write_moved(tree.all_elements(anchor))  # moved with G, and not saved since
    ifc_store.write_blocks()
    if to_change:
        block_operator.sync_block(context, name, only=to_change)
    return made
