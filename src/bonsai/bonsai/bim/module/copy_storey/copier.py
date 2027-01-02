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

"""Copy things to other storeys: what stands on one storey stands at the same place on another. Blocks stay copies of
their blocks, doors stay in the walls they were in, floors belong to the rooms that were copied with them, and the
apartments and their rooms get the numbers of their new storey. What is there already is left out."""

from __future__ import annotations

import collections
from dataclasses import dataclass, field

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartment_core
from bonsai.bim.module.block import copies as block_copies
from bonsai.bim.module.block import guard, ifc_store, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror

from . import logic

SAME = 0.002  # m: so near is the same place
NEVER = ("IfcAnnotation", "IfcGrid", "IfcFeatureElement")


@dataclass
class Things:
    """What is to be copied: loose things, and whole copies of blocks by their origins."""

    storey: object = None
    loose: list[bpy.types.Object] = field(default_factory=list)
    blocks: list[bpy.types.Object] = field(default_factory=list)
    refusal: str = ""
    apartments: list[bpy.types.Object] = field(default_factory=list)  # those of the blocks that are whole apartments

    def __len__(self) -> int:
        return len(self.loose) + len(self.blocks)


@dataclass
class Result:
    copied: int = 0
    there: int = 0  # stood there already
    failed: int = 0
    numbers_kept: int = 0  # rooms whose number does not begin with that of the storey
    changed: list[str] = field(default_factory=list)  # apartments that stand there already, but are not the same


def kind_of(element) -> str:
    """The class without its Ifc: what the window calls it."""
    return element.is_a()[3:]


def whole_of(element):
    """What the element is a part of: a stair, a curtain wall, or for a room its storey."""
    return ifcopenshell.util.element.get_aggregate(element)


def _is_ours(element) -> bool:
    if any(element.is_a(c) for c in NEVER):
        return False
    return element.is_a("IfcElement") or element.is_a("IfcSpace")


def _with_parts(objs) -> list[bpy.types.Object]:
    """Stairs and curtain walls with everything they are made of."""
    from bonsai.bim.module.curtain_wall import builder as curtain_wall

    found = dict.fromkeys(curtain_wall.with_parts(objs))
    for obj in list(found):
        element = tool.Ifc.get_entity(obj)
        if element is not None and tool.Aggregate.is_copied_with_parts(element):
            for part in tool.Aggregate.get_parts_recursively(element):
                if isinstance(one := tool.Ifc.get_object(part), bpy.types.Object):
                    found[one] = None
    return list(found)


def _sorted_out(objs, storey, tree) -> Things:
    things, blocks = Things(storey), {}
    loose = []
    for obj in objs:
        anchor = obj if obj.get("bim_block_role") in guard.ANCHOR_ROLES else guard.copy_anchor(obj)
        if anchor is not None:
            blocks[nested.top_of(anchor)] = None
        elif (element := tool.Ifc.get_entity(obj)) is not None and _is_ours(element):
            loose.append(obj)
    things.blocks = [b for b in blocks if tree.all_elements(b)]
    in_blocks = {o for b in things.blocks for o in tree.all_elements(b)}
    things.loose = [o for o in _with_parts(loose) if o not in in_blocks]
    return things


def on_storey(storey) -> Things:
    """Everything on a storey except drawings' notes, grids and holes."""
    objs = []
    for element in ifcopenshell.util.element.get_decomposition(storey):
        obj = tool.Ifc.get_object(element) if _is_ours(element) else None
        if isinstance(obj, bpy.types.Object) and block_members.get_storey(element) == storey:
            objs.append(obj)
    return _sorted_out(objs, storey, nested.Tree())


def selected(context) -> Things:
    """The selected things, all on one storey."""
    tree = nested.Tree()
    things = _sorted_out(context.selected_objects, None, tree)
    storeys = collections.Counter()
    for obj in (*things.loose, *(o for b in things.blocks for o in tree.all_elements(b))):
        if storey := block_members.get_storey(tool.Ifc.get_entity(obj)):
            storeys[storey] += 1
    loose_storeys = {block_members.get_storey(tool.Ifc.get_entity(o)) for o in things.loose} - {None}
    if not storeys:
        things.refusal = "Nothing that stands on a storey is selected"
    elif len(loose_storeys) > 1:
        things.refusal = "The selected things stand on several storeys. Select things on one storey"
    else:
        things.storey = next(iter(loose_storeys)) if loose_storeys else storeys.most_common(1)[0][0]
    return things


def _close(a: Matrix, b: Matrix) -> bool:
    return (a.translation - b.translation).length < SAME and all(
        (a.col[i].xyz - b.col[i].xyz).length < 0.001 for i in range(3)
    )


class There:
    """What stands on the storey that is copied to, so that nothing is put there twice."""

    def __init__(self, storey):
        self.loose, self.blocks = collections.defaultdict(list), collections.defaultdict(list)
        there = on_storey(storey)
        for obj in there.loose:
            self.loose[self._kind(obj)].append(obj)
        for anchor in there.blocks:
            self.blocks[anchor.get("bim_block")].append(anchor)

    @staticmethod
    def _kind(obj) -> tuple:
        element = tool.Ifc.get_entity(obj)
        kind = ifcopenshell.util.element.get_type(element)
        return element.is_a(), kind.id() if kind else 0

    def twin(self, obj, up: Matrix):
        world = up @ obj.matrix_world
        for one in self.loose.get(self._kind(obj), ()):
            if _close(one.matrix_world, world) and (one.dimensions - obj.dimensions).length < SAME:
                return one
        return None

    def twin_block(self, anchor, up: Matrix):
        world, axes = up @ anchor.matrix_world, set(block_mirror.mirror_axes(anchor))
        for one in self.blocks.get(anchor.get("bim_block"), ()):
            if _close(one.matrix_world, world) and set(block_mirror.mirror_axes(one)) == axes:
                return one
        return None


def elevation(storey) -> float:
    return tool.Misc.get_storey_elevation_in_si(storey)


def copy(context, things: Things, target, kinds: set[str] | None = None) -> Result:
    """Copy things to one storey. kinds: only these of the loose things (kind_of), None for all. Blocks always go whole."""
    with tool.Collector.know_places():
        return _copy(context, things, target, kinds)


def _copy(context, things: Things, target, kinds: set[str] | None) -> Result:
    context.view_layer.update()
    result, tree, source = Result(), nested.Tree(), things.storey
    up = Matrix.Translation((0.0, 0.0, elevation(target) - elevation(source)))
    there, twins = There(target), {}
    loose = []
    for obj in things.loose:
        element = tool.Ifc.get_entity(obj)
        whole = whole_of(element)
        if whole is not None and whole.is_a("IfcElement"):
            continue  # goes with what it is part of
        if kinds is not None and kind_of(element) not in kinds:
            continue
        if (one := there.twin(obj, up)) is not None:
            twins[obj] = one
            result.there += 1
        else:
            loose.append(obj)
    count = len(loose)
    loose = _with_parts(loose)

    # Every copy of a block gets its origin first, with the copies in it
    goes_to: dict[bpy.types.Object, tuple] = {}
    # (what stands there already, what it is the same as, the copy it becomes part of, whether it is a copy of a block)
    joins: list[tuple] = []

    def take(one, into) -> None:
        new = block_copies.new_origin(context, one.get("bim_block") or "", "instance", up @ one.matrix_world)
        for axis in block_mirror.mirror_axes(one):
            new[f"bim_block_mirrored_{axis}"] = True
        guard.set_excluded_keys(new, guard.excluded_keys(one))
        if into is not None:
            outer, outer_new = into
            new[nested.KEY] = nested.key_of(one)
            new.parent = outer_new
            new.matrix_parent_inverse = Matrix.Identity(4)
            new.matrix_basis = outer.matrix_world.inverted() @ one.matrix_world
            nested.lock_origin(new, True)
        for obj in tree.elements(one):
            if obj in twins:
                joins.append((twins[obj], obj, new, False))
            else:
                goes_to[obj] = (one, new)
        for other in tree.inner(one):
            if other in twins:
                joins.append((twins[other], other, new, True))
            else:
                take(other, (one, new))

    for anchor in things.blocks:
        if there.twin_block(anchor, up) is not None:
            result.there += 1
            continue
        if anchor in things.apartments:  # some of it can stand there, copied before apartments were blocks
            own = _what_is_there(there, tree, anchor, up)
            number = len(tree.elements(anchor)) + len(tree.inner(anchor))
            if number > len(own) >= 0.5 * number:
                result.changed.append(anchor.get("bim_block") or "")
                continue
            twins.update(own)
            if len(own) == number:
                result.there += 1
                count -= 1
        take(anchor, None)
        count += 1
    if not loose and not goes_to and not joins:
        return result

    copies, skipped = block_members.duplicate([*goes_to, *loose])
    result.failed, result.copied = len(skipped), count - sum(1 for o in skipped if o not in goes_to)
    _put_in_place(context, copies, goes_to, up)
    _join(joins)
    _give_storeys(copies, goes_to, target, up.translation.z)
    origins = {into for _own, into in goes_to.values()} | {anchor for _obj, _source, anchor, _is_block in joins}
    for origin in origins | {o.parent for o in origins if o.parent is not None}:
        guard.take_home(origin)
    context.view_layer.update()
    block_members.write_placements(copies.values())
    _fill_walls_that_are_there(copies, twins)
    _point_at_copies(copies)
    result.numbers_kept = _number(copies, source, target)
    if goes_to or joins:
        ifc_store.write_blocks()
    return result


def _what_is_there(there: There, tree, anchor, up: Matrix) -> dict:
    """The free things on the other storey that stand where a copy of the block would have its own."""
    found = {o: one for o in tree.elements(anchor) if (one := there.twin(o, up)) is not None}
    found.update({o: one for o in tree.inner(anchor) if (one := there.twin_block(o, up)) is not None})
    return found


def _join(joins: list[tuple]) -> None:
    """What stood there already becomes part of the copy, where it stands."""
    from bonsai.bim.module.block import operator as block_operator

    if joins:
        bpy.context.view_layer.update()
    for obj, source, anchor, is_block in joins:
        if is_block:
            nested.put_in(obj, anchor, nested.key_of(source))
        else:
            block_copies.tag(obj, anchor, block_operator._source_key(source))
            block_copies.hang(obj, anchor, anchor.matrix_world.inverted() @ obj.matrix_world)


def _put_in_place(context, copies: dict, goes_to: dict, up: Matrix) -> None:
    from bonsai.bim.module.block import operator as block_operator

    context.view_layer.update()
    made = set(copies.values())
    parts = []
    for obj, new in copies.items():
        if new.data is not None and new.data is not obj.data:  # the source's own materials, not copies of them
            materials = getattr(new.data, "materials", None)
            if materials is not None and len(materials) == len(obj.material_slots):
                for i, slot in enumerate(obj.material_slots):
                    materials[i] = slot.material
        if obj in goes_to:
            own, into = goes_to[obj]
            block_copies.tag(new, into, block_operator._source_key(obj))
            block_copies.hang(new, into, own.matrix_world.inverted() @ obj.matrix_world)
        elif new.parent in made:
            parts.append((obj, new))
        else:
            new.matrix_world = up @ obj.matrix_world
    if parts:
        context.view_layer.update()
        for obj, new in parts:
            new.matrix_world = up @ obj.matrix_world


def _give_storeys(copies: dict, goes_to: dict, target, up: float) -> None:
    from bonsai.bim.module.block import operator as block_operator

    by_storey, above = collections.defaultdict(list), {}
    for obj, new in copies.items():
        element = tool.Ifc.get_entity(obj)
        whole = whole_of(element)
        if whole is not None and whole.is_a("IfcElement"):
            continue
        storey = target
        if obj in goes_to:  # a copy of a block can have things on more than one storey
            own = block_members.get_storey(element)
            if own not in above:
                above[own] = block_operator._storey_for_placement(element, up)
            storey = above[own]
        if storey is not None:
            by_storey[storey].append(new)
    for storey, objs in by_storey.items():
        block_members.assign_storey(storey, objs)


def _fill_walls_that_are_there(copies: dict, twins: dict) -> None:
    """A door whose wall stood there already gets its hole in that wall."""
    cut = []
    with tool.Geometry.batch_host_recut():
        for obj, new in copies.items():
            host = block_members.get_host(tool.Ifc.get_entity(obj))
            wall = twins.get(tool.Ifc.get_object(host)) if host is not None else None
            if wall is not None:
                ends = tool.Ifc.get_entity(obj), tool.Ifc.get_entity(new), tool.Ifc.get_entity(wall)
                cut.append(block_members.fill_existing_host(*ends))
        block_members.recut(cut)


def _point_at_copies(copies: dict) -> None:
    """A railing that follows a stair follows the copy of that stair."""
    ids = {tool.Ifc.get_entity(o).GlobalId: tool.Ifc.get_entity(new).GlobalId for o, new in copies.items()}
    for new in copies.values():
        for rel in getattr(tool.Ifc.get_entity(new), "IsDefinedBy", None) or ():
            pset = rel.RelatingPropertyDefinition if rel.is_a("IfcRelDefinesByProperties") else None
            if pset is None or not pset.is_a("IfcPropertySet") or (pset.Name or "").startswith("BBIM_"):
                continue
            for prop in pset.HasProperties or ():
                value = prop.NominalValue if prop.is_a("IfcPropertySingleValue") else None
                text = value.wrappedValue if value is not None else None
                if isinstance(text, str) and len(text) >= 22 and (now := logic.swap_ids(text, ids)) != text:
                    ifcopenshell.api.pset.edit_pset(tool.Ifc.get(), pset=pset, properties={prop.Name: now})


def _number(copies: dict, source, target) -> int:
    """Rooms, apartments and doors get numbers of their new storey. Returns how many rooms keep theirs."""
    ifc_file = tool.Ifc.get()
    old, new = logic.storey_number(source.Name), logic.storey_number(target.Name)
    made = {tool.Ifc.get_entity(o): tool.Ifc.get_entity(n) for o, n in copies.items()}
    kept = 0
    for element, one in made.items():
        if one.is_a("IfcSpace"):
            number = logic.renumber(one.Name or "", old, new)
            if number != (one.Name or ""):
                one.Name = number
                tool.Root.set_object_name(tool.Ifc.get_object(one), one)
            elif any(c.isdigit() for c in number):
                kept += 1
        elif one.is_a("IfcDoor") or one.is_a("IfcWindow"):
            if logic.is_door_number(one.Tag or "", old):
                one.Tag = logic.renumber(one.Tag, old, new)
    new_rooms = {one for one in made.values() if one.is_a("IfcSpace")}
    for zone in apartment_core.apartments(ifc_file) if new_rooms else ():
        # Copied, a room is in the apartment of its source
        rooms = [r for r in apartment_core.rooms_of(zone) if r not in new_rooms]
        copied = [made[r] for r in rooms if r in made]
        if not copied:
            continue
        if len(copied) < len(rooms):  # some rooms of an apartment are no apartment
            apartment_core._unassign(ifc_file, copied)
            for room in copied:
                if ifcopenshell.util.element.get_pset(room, apartment_core.ROOM_PSET, "Lägenhetsnummer"):
                    apartment_core._edit_pset(ifc_file, room, apartment_core.ROOM_PSET, {"Lägenhetsnummer": None})
            continue
        data = ifcopenshell.util.element.get_pset(zone, apartment_core.PSET) or {}
        data = {k: v for k, v in data.items() if k != "id" and v is not None}
        new_zone = apartment_core.create(ifc_file, copied, logic.renumber(zone.Name or "", old, new))
        if number := data.get("Lägenhetsnummer"):
            data["Lägenhetsnummer"] = logic.renumber(number, old, new)
            for room in copied:
                number = {"Lägenhetsnummer": data["Lägenhetsnummer"]}
                apartment_core._edit_pset(ifc_file, room, apartment_core.ROOM_PSET, number)
        if data:
            apartment_core._edit_pset(ifc_file, new_zone, apartment_core.PSET, data)
    return kept
