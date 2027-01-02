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

"""fork: copying many elements at once, faster, with the same result.

Measured on a storey of an apartment house (2,300 elements), copying took more than three minutes, and the cost of each
copy grew with the size of the storey:

1. Undo record. Each copy is added to the lists of everything that lists its source: the storey's, the type's, the
   material's. Each time the whole list was written down twice, as it was and as it became.
2. Every copied wall was built twice: alone, and again when its corners and holes were there.
3. The geometry engine was started anew for every wall.
4. Each copy made a mesh that was thrown away at once, and Blender looks through the whole file for users of every mesh
   it throws away.
5. Every object of every collection was listed to see where the source is, and again for the copy.

While ``together()`` is open: a long list is written down once as it was before the first change and once as it is at the
end, the walls are built once when everything they meet is there and loaded in one go, and the meshes go together at the
end.
"""

from __future__ import annotations

import contextlib
import types
from typing import Any, Optional

import bpy
import ifcopenshell
import ifcopenshell.util.representation

import bonsai.tool as tool

LONG = 16  # shorter lists are recorded as always

_walls: Optional[dict[bpy.types.Object, bool]] = None  # the copied walls. True: to be built even if it meets nothing
_shapes: Optional[dict[int, ifcopenshell.entity_instance]] = None  # walls whose new shape is not loaded yet


def _store_edit(self, element: ifcopenshell.entity_instance, index: int, value: Any) -> None:
    """Replacement for ``Transaction.store_edit`` on one transaction. Undo goes backwards through the record, redo forwards:
    the closing entry (see _close) takes the list back before the copies are removed, and gives it once they are made."""
    key = (element.id(), index)
    if key[0] and key in self._fork_long_lists:
        return
    if not key[0] or not isinstance(value, (tuple, list)) or len(value) < LONG:
        return type(self).store_edit(self, element, index, value)
    old = self.serialise_value(element, element[index])
    self._fork_long_lists[key] = old
    self.operations.append({"action": "edit", "id": key[0], "index": index, "old": old, "new": old})


def _store_delete(self, element: ifcopenshell.entity_instance) -> None:
    for key in [k for k in self._fork_long_lists if k[0] == element.id()]:
        _close(self, key)
    type(self).store_delete(self, element)


def _close(transaction, key: tuple[int, int]) -> None:
    old = transaction._fork_long_lists.pop(key)
    element = transaction.file.by_id(key[0])
    new = transaction.serialise_value(element, element[key[1]])
    transaction.operations.append({"action": "edit", "id": key[0], "index": key[1], "old": old, "new": new})


@contextlib.contextmanager
def _lean_undo():
    ifc_file = tool.Ifc.get()
    transaction = ifc_file.transaction if ifc_file is not None else None
    if transaction is None or "store_edit" in vars(transaction) or "store_delete" in vars(transaction):
        yield
        return
    transaction._fork_long_lists = {}
    transaction.store_edit = types.MethodType(_store_edit, transaction)
    transaction.store_delete = types.MethodType(_store_delete, transaction)
    try:
        yield
    finally:
        for key in list(transaction._fork_long_lists):
            _close(transaction, key)
        for name in ("store_edit", "store_delete", "_fork_long_lists"):
            vars(transaction).pop(name, None)


@contextlib.contextmanager
def together():
    """Around the copying of several elements. Inside another one it does nothing of its own."""
    global _walls
    if _walls is not None:
        yield
        return
    _walls = {}
    try:
        with _lean_undo(), tool.Collector.know_places(), tool.Geometry.batch_host_recut():
            yield
            build_walls()
    finally:
        _walls = None


def wall_later(obj: bpy.types.Object, always: bool = True) -> bool:
    """True: the wall is built at the end, by build_walls. False: nobody is copying several things, build it now.
    always: False for a wall that is right already unless it meets other copies."""
    if _walls is None:
        return False
    _walls[obj] = always
    return True


def shape_later(element: ifcopenshell.entity_instance, shape: ifcopenshell.entity_instance) -> bool:
    """True: the wall's new shape is loaded together with the others. False: load it now."""
    if _shapes is None:
        return False
    _shapes[element.id()] = ifcopenshell.util.representation.resolve_representation(shape)
    return True


def load_shapes() -> None:
    """Load the shapes that wait: at the end, and before anything that looks at a wall that is built already."""
    global _shapes
    if _shapes:
        waiting, _shapes = _shapes, {}
        tool.Geometry.reimport_elements_batch(waiting, as_loaded=True)


def drop_mesh(mesh: bpy.types.ID) -> None:
    """Throw away a mesh nobody uses any more, now or together with the others at the end."""
    pending = tool.Geometry._deferred_data_deletes
    if pending is not None and mesh.users == 0:
        pending.append(mesh)
    else:
        tool.Blender.remove_data_block(mesh)


def build_walls() -> None:
    """Build the copied walls: those that meet others together with them, the rest one by one."""
    global _walls, _shapes
    if not _walls:
        return
    walls, _walls = _walls, {}
    joined, alone = [], []
    for obj, always in walls.items():
        element = tool.Ifc.get_entity(obj) if tool.Blender.is_valid_data_block(obj) else None
        if element is not None:
            meets = getattr(element, "ConnectedTo", None) or getattr(element, "ConnectedFrom", None)
            if meets or always:
                (joined if meets else alone).append(obj)
    _shapes = {}
    try:
        for obj in alone:
            tool.Model.regenerate_wall(obj)
        if joined:
            tool.Model.recalculate_walls(joined)
        load_shapes()
    finally:
        _shapes = None
    for obj in (*alone, *joined):  # built with their holes just now: no need to cut them once more
        tool.Geometry._host_recut_queue.pop(tool.Ifc.get_entity(obj).id(), None)
