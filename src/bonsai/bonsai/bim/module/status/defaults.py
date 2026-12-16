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
"""Status for new elements (diana-bonsai-fork, batch 2): in a renovation project, everything drawn, copied or pasted
gets Nytt automatically, so only the existing building needs to be marked by hand.

The setting is stored in the IFC, on the IfcProject (EPset_Renovation.DefaultStatus), so it travels with the
project file. Off (no default) unless the user turns it on.

How: ifcopenshell API listeners on root.create_entity and root.copy_class (the calls every Bonsai tool uses to
make or duplicate an element). The pre-listener notes the file's highest entity id; the post-listener gives the
default status to the physical elements made since (an API post-listener does not receive the new element). It
runs inside the operator that created the element, so Undo removes both together. A copy of an element gets the
default too, replacing the copied status: a wall copied in a renovation project is new work.
"""

from __future__ import annotations

import weakref

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.pset
import ifcopenshell.util.element

from bonsai.bim.module.status import status as st

PSET_NAME = "EPset_Renovation"
LISTENED = ("root.create_entity", "root.copy_class")
_NAME = "Bonsai.Fork.RenovationDefaultStatus"

_before: list[tuple[int, int]] = []  # (id of the file, max id before the call), a stack for nested calls
_busy = False
# file -> default, refreshed when the setting is changed or a file loads. Keyed weakly by the file object, not by
# id(file): a new file at a freed file's address must not inherit its default (review R5, fixes-nits 2026-12-16).
_cache: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _project(ifc_file):
    projects = ifc_file.by_type("IfcProject")
    return projects[0] if projects else None


def get_default(ifc_file: ifcopenshell.file | None) -> str | None:
    if ifc_file is None:
        return None
    if ifc_file not in _cache:
        project = _project(ifc_file)
        value = ifcopenshell.util.element.get_pset(project, PSET_NAME, "DefaultStatus") if project else None
        _cache[ifc_file] = value if value in st.STATUSES else None
    return _cache[ifc_file]


def set_default(ifc_file: ifcopenshell.file, status: str | None) -> None:
    project = _project(ifc_file)
    if project is None:
        raise RuntimeError("The IFC file has no IfcProject")
    pset = ifcopenshell.util.element.get_pset(project, PSET_NAME)
    if status is None:
        if pset:
            pset_entity = ifc_file.by_id(pset["id"])
            if len(pset_entity.HasProperties or ()) <= 1:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=project, pset=pset_entity)
            else:
                ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={"DefaultStatus": None})
    else:
        pset_entity = (
            ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, project, PSET_NAME)
        )
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={"DefaultStatus": status})
    forget()


def forget() -> None:
    """Read the setting again (after undo, a file load or a change)."""
    _cache.clear()


def _pre(usecase_path, ifc_file, settings) -> None:
    ifc_file = ifc_file or settings.get("file")
    if ifc_file is None or _busy:
        return
    if len(_before) > 64:  # calls that raised never reach _post; keep the stack small
        del _before[:-16]
    _before.append((id(ifc_file), ifc_file.get_max_id()))


def _post(usecase_path, ifc_file, settings) -> None:
    global _busy
    ifc_file = ifc_file or settings.get("file")
    if ifc_file is None or _busy or not _before:
        return
    file_id, max_before = _before.pop()
    if file_id != id(ifc_file):
        return
    status = get_default(ifc_file)
    if status is None:
        return
    max_after = ifc_file.get_max_id()
    if max_after <= max_before:
        return
    new_elements = []
    for i in range(max_before + 1, max_after + 1):
        try:
            entity = ifc_file.by_id(i)
        except RuntimeError:
            continue  # removed again within the call
        if st.can_have_status(entity):
            new_elements.append(entity)
    if not new_elements:
        return
    _busy = True
    try:
        for element in new_elements:
            try:
                st.write_status(ifc_file, element, status)
            except Exception as e:  # never break the tool that made the element
                print(f"[Status] could not give {element} the default status {status}: {e}")
    finally:
        _busy = False


def install() -> None:
    for path in LISTENED:
        ifcopenshell.api.add_pre_listener(path, _NAME, _pre)
        ifcopenshell.api.add_post_listener(path, _NAME, _post)


def uninstall() -> None:
    for path in LISTENED:
        ifcopenshell.api.remove_pre_listener(path, _NAME, _pre)
        ifcopenshell.api.remove_post_listener(path, _NAME, _post)
    _before.clear()
    forget()
