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
"""Every door and window has a mark of its own (fork, 2026-12-24).

Martin: "type är det YDS9-1, littera på instances blir YDS9-1-1, YDS9-1-2 osv". It is the occurrence's Tag: the type's
mark and a running number, given when the door is placed, copied or gets another type. A number is never moved to
another door. Other Tags are left alone: a door number after the room (1012-A), a hand-typed one, another program's."""

from __future__ import annotations

import re

import ifcopenshell.api
import ifcopenshell.util.element as ue

from bonsai.bim.module.health.littera_bip import BIP_OPENING_CODES
from bonsai.bim.module.littera import logic

LISTENED = ("root.copy_class", "type.assign_type")
_NAME = "fork_instance_marks"
_OWN = re.compile(r"^([A-ZÅÄÖ]{1,6})\d{1,3}[A-Za-z]?-\d+(?:-\d+)*-(\d+)$")


def is_own_mark(tag: str | None) -> bool:
    """YDS9-1-2, not a door number after a room"""
    m = _OWN.match(tag or "")
    return bool(m) and m.group(1) in BIP_OPENING_CODES


def _marked_types(ifc_file) -> dict[str, list]:
    out: dict[str, list] = {}
    for ifc_class in logic.OPENING_TYPES:
        try:
            types = ifc_file.by_type(ifc_class, include_subtypes=False)
        except RuntimeError:  # not in this schema
            continue
        for t in types:
            if logic.has_valid_littera(t):
                out.setdefault(logic.littera_of(t), []).append(t)
    return out


def number(ifc_file, element_type, old_mark: str = "", marked: dict[str, list] | None = None) -> int:
    """Give the type's doors that have no mark of their own one. old_mark: what the type was called before; its doors
    keep their running numbers. Returns how many Tags were written."""
    if not logic.applies_to(element_type) or not logic.has_valid_littera(element_type):
        return 0
    mark = logic.littera_of(element_type)
    marked = _marked_types(ifc_file) if marked is None else marked
    same = {element_type, *marked.get(mark, ())}  # with the mirrored twin
    doors = {o for t in same for o in ue.get_types(t) if o.is_a("IfcDoor") or o.is_a("IfcWindow")}
    parts = (m.rpartition("-") for m in marked)
    used: set[int] = {int(n) for stem, _, n in parts if stem == mark and n.isdigit()}  # a type called D9-1-2
    todo = []
    for door in sorted(doors, key=lambda d: d.id()):
        tag = (door.Tag or "").strip()
        stem, _, n = tag.rpartition("-")
        if stem == mark and n.isdigit() and int(n) not in used:
            used.add(int(n))
        elif not tag or tag in (mark, old_mark) or is_own_mark(tag):
            todo.append((door, int(n) if old_mark and stem == old_mark and n.isdigit() else 0))
    for door, wanted in sorted(todo, key=lambda x: not x[1]):
        n = wanted if wanted and wanted not in used else max(used, default=0) + 1
        used.add(n)
        door.Tag = f"{mark}-{n}"
    return len(todo)


def number_all(ifc_file) -> int:
    marked, done = _marked_types(ifc_file), 0
    for types in marked.values():
        done += number(ifc_file, types[0], marked=marked)
    return done


# --- Blender ---------------------------------------------------------------------------------------------------


def _is_open(ifc_file) -> bool:
    import bonsai.tool as tool

    return ifc_file is tool.Ifc.get()


def _is_on(ifc_file) -> bool:
    import bpy

    from bonsai.bim.module.littera import auto

    return _is_open(ifc_file) and auto.is_on(bpy.context)


def follow_mark(ifc_file, element_type, old_mark: str) -> None:
    """The type has got another mark."""
    has_marks = any(is_own_mark(getattr(o, "Tag", None)) for o in ue.get_types(element_type))
    if _is_on(ifc_file) or (has_marks and _is_open(ifc_file)):
        number(ifc_file, element_type, old_mark)


def _post(usecase_path, ifc_file, settings) -> None:
    try:
        ifc_file = ifc_file or settings.get("file")
        if ifc_file is None:
            return
        if product := settings.get("product"):
            if not (product.is_a("IfcDoor") or product.is_a("IfcWindow")):
                return
            element_type = ue.get_type(product)
        else:
            element_type = settings.get("relating_type")
        if element_type is not None and logic.applies_to(element_type) and _is_on(ifc_file):
            number(ifc_file, element_type)
    except Exception as e:  # never break the tool that made the door
        print(f"[Type Marks] could not number the doors: {e!r}")


def install() -> None:
    for path in LISTENED:
        ifcopenshell.api.add_post_listener(path, _NAME, _post)


def uninstall() -> None:
    for path in LISTENED:
        ifcopenshell.api.remove_post_listener(path, _NAME, _post)
