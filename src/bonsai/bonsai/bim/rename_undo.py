# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026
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

"""fork: keep the IFC Name in step with the object name across Ctrl+Z / Ctrl+Shift+Z after a plain rename.

Why this is needed: renaming an object (F2, double-click in the outliner, Ctrl+F2 batch rename) is a Blender-only
undo step. Bonsai's name watcher (handler._names_changed -> name_callback) then writes the new name straight into
the IFC, outside any IFC transaction. Ctrl+Z restores the old object name from Blender's memory, but nothing told
the IFC, so the element kept the new name.

It can't be made a real IFC transaction: Blender stores the rename's undo step *before* the message bus reports the
rename, so a transaction key written then never lands in that step, and later undos would roll the IFC back at the
wrong moment.

What we do instead: every time the watcher writes a user rename into the IFC we remember, per element, which IFC
value belongs to which object name - both the old pair and the new one. After each undo / redo (after Bonsai's own
IFC undo and the relink), for every element renamed this session we look at its current object name and, if we
know the IFC value that belongs to it and the IFC differs, put that value back. Only objects whose name this
very undo/redo step changed are looked at: when the object name did not move, the IFC value came from Bonsai's own
IFC history (e.g. an operator that edits the Name) and is left alone. Remembering pairs (rather than
deriving the IFC name from the object name) matters because Blender adds ".001" to clashing names: a wall called
"YVB01" in the IFC is often "IfcWall/YVB01.003" in Blender, and undo must give the IFC "YVB01" back, not
"YVB01.003".

Object names never renamed by the user this session are never touched, so names Bonsai made itself (Unnamed,
.001 suffixes, names cut at Blender's 63-byte limit) stay as they are in the IFC.
"""

from __future__ import annotations

from typing import Any, Optional

import bpy

import bonsai.tool as tool

# element id -> (attribute name, {object name -> attribute value})
_pairs: dict[int, tuple[str, dict[str, Any]]] = {}
# element id -> object name when we last looked (after a recorded rename or an undo / redo)
_last_seen: dict[int, str] = {}
_file_key: Optional[int] = None


def _current_file_key() -> Optional[int]:
    # Only the file object, not its path: Save As (or the first save of a new project) changes the path of the same
    # file, and the remembered renames must survive that (review 2026-12-17). Loading another file calls clear().
    ifc = tool.Ifc.get()
    if ifc is None:
        return None
    return id(ifc)


def clear() -> None:
    """Forget every remembered rename (file loaded, new project)."""
    global _file_key
    _pairs.clear()
    _last_seen.clear()
    _file_key = None


def _attribute_for(obj: Any, element: Any) -> Optional[str]:
    if isinstance(obj, bpy.types.Material):
        return "Name"
    if element.is_a("IfcGridAxis"):
        return "AxisTag"
    if element.is_a("IfcRoot"):
        return "Name"
    return None


def _element_for(obj: Any) -> Any:
    try:
        if isinstance(obj, bpy.types.Material):
            eid = tool.Style.get_material_style_props(obj).ifc_definition_id
        else:
            eid = tool.Blender.get_object_bim_props(obj).ifc_definition_id
        if not eid:
            return None
        return tool.Ifc.get().by_id(eid)
    except (RuntimeError, ReferenceError, AttributeError):
        return None


def read_value(obj: Any) -> tuple[Any, Optional[str], Any]:
    """(element, attribute name, current value) for an IFC-linked object or style material, else (None, None, None)."""
    element = _element_for(obj)
    if element is None:
        return None, None, None
    attr = _attribute_for(obj, element)
    if attr is None:
        return element, None, None
    return element, attr, getattr(element, attr, None)


def record(
    element: Any,
    attr: str,
    old_obj_name: str,
    old_value: Any,
    new_obj_name: str,
    new_value: Any,
    typed_obj_name: Optional[str] = None,
) -> None:
    """The name watcher wrote a user rename into the IFC: remember which IFC value goes with which object name.

    typed_obj_name: the name as the user typed it, when Bonsai then changed it (added the "IfcWall/" prefix). Blender
    stored the undo step before Bonsai added the prefix, so a redo brings back the typed name, and that name must
    map to the new IFC value too (review 2026-12-17)."""
    global _file_key
    key = _current_file_key()
    if key is None:
        return
    if key != _file_key:
        clear()
        _file_key = key
    eid = element.id()
    entry = _pairs.get(eid)
    if entry is None or entry[0] != attr:
        entry = (attr, {})
        _pairs[eid] = entry
    names = entry[1]
    # The value that went with the old object name is only recorded the first time we see that object name: a later
    # rename back to it then restores what the IFC really had, not a value derived from the object name.
    names.setdefault(old_obj_name, old_value)
    names[new_obj_name] = new_value
    if typed_obj_name and typed_obj_name != new_obj_name:
        names[typed_obj_name] = new_value
    _last_seen[eid] = new_obj_name


def sync_after_undo() -> bool:
    """Called from undo_post / redo_post after Bonsai's IFC undo and the relink. Returns True if the IFC changed."""
    if not _pairs:
        return False
    if _current_file_key() != _file_key:
        clear()
        return False
    ifc = tool.Ifc.get()
    from bonsai.bim.ifc import IfcStore

    changed = False
    for eid, (attr, names) in list(_pairs.items()):
        obj = IfcStore.id_map.get(eid)
        if obj is None:
            continue  # element or object gone at this point in the history; it may come back with a later redo
        try:
            obj_name = obj.name
            element = ifc.by_id(eid)
        except (RuntimeError, ReferenceError):
            continue
        if _last_seen.get(eid) == obj_name:
            continue  # this undo step did not rename the object: whatever the IFC says came from the IFC history
        _last_seen[eid] = obj_name
        if obj_name not in names:
            continue  # a name we never saw the IFC value for: leave it to Bonsai
        want = names[obj_name]
        if getattr(element, attr, None) == want:
            continue
        setattr(element, attr, want)
        changed = True
    return changed
