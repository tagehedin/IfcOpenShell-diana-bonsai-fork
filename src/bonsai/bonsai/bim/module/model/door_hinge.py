# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""Change Hinge Side (fork, 2026-12-23): hang only the selected doors on the other side.

Which side a door is hung on belongs to its type, so Bonsai's own swing button turns every door of the type. Here the
selected doors move to the mirrored twin of their type instead: one that is in the project already, or a new one.

Windows with a light that is hung on a side work the same way (2027-01-02, model/window_leaves.py). Their twin is the
whole window in a mirror: where the left one of two lights opens, it is the right one that opens in the twin."""

from __future__ import annotations

import json
import re

import bpy
import ifcopenshell.util.element

import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.model import window_leaves

PSET = "BBIM_Door"
MARK = "spegelvänd"  # project data, so in Swedish like the other type names
SIDES = (("vänster", "höger"), ("Vänster", "Höger"), ("left", "right"), ("Left", "Right"))


def data_of(element_type) -> dict | None:
    text = ifcopenshell.util.element.get_pset(element_type, PSET, "Data") if element_type else None
    # doors made before there were sidelights don't say that they have none
    return {"sidelight_side": "NONE", **json.loads(text)} if text else None


def other_side(door_type: str) -> str | None:
    for a, b in (("LEFT", "RIGHT"), ("RIGHT", "LEFT")):
        if a in door_type:
            return door_type.replace(a, b)
    return None  # double doors and the like have no hinge side


def settings_of(element_type) -> dict | None:
    """What the type of a door or a window is made from; None for a shape of another kind."""
    if element_type is None:
        return None
    return window_leaves.data_of(element_type) if "Window" in element_type.is_a() else data_of(element_type)


def turned(element_type) -> dict | None:
    """The settings of this type hung on its other side; None when it has no such side. A door's sidelight stays where
    it is, only the leaf turns. A window is mirrored as a whole."""
    if not (data := settings_of(element_type)):
        return None
    if "door_type" in data:
        kind = other_side(data["door_type"])
        return {**data, "door_type": kind} if kind else None
    if not window_leaves.has_side(data):
        return None
    wanted = window_leaves.mirrored(data)  # a window that opens from its middle is the same in a mirror
    return None if _same(wanted, data) else wanted


def has_other_side(element) -> bool:
    """Can this door or window be hung on its other side?"""
    return element is not None and turned(ifcopenshell.util.element.get_type(element)) is not None


def twin_name(name: str) -> str:
    """The name of the mirrored type: vänster and höger change places, else "(spegelvänd)" comes or goes."""
    for pair in SIDES:
        for a, b in (pair, pair[::-1]):
            if re.search(rf"{a}(?=\b|häng)", name):
                return re.sub(rf"{a}(?=\b|häng)", b, name)
    mark = f" ({MARK})"
    return name.removesuffix(mark) if name.endswith(mark) else name + mark


def _family(name: str) -> str:
    """The name without its hand and without a leading type mark (DT01, DT02)."""
    words = [w for w in re.split(r"[\s,()]+", name.lower()) if w and w != MARK]
    if len(words) > 1 and re.fullmatch(r"[a-zåäö]+\d+(-\d+)*", words[0]):
        words = words[1:]
    return " ".join(re.sub(r"^(vänster|höger|left|right)", "", w) for w in words).strip()


def _same(a, b) -> bool:
    """Equal settings; numbers to one part in 100,000 (saving a door rounds away float noise)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-6 + 1e-5 * max(abs(a), abs(b))
    return a == b


def _materials(element_type) -> list[str]:
    return sorted(m.Name or "" for m in ifcopenshell.util.element.get_materials(element_type))


HANDS = ({"vänster", "left"}, {"höger", "right"})
RATINGS = ("FireRating", "AcousticRating", "ThermalTransmittance", "SecurityRating")


def _hand(name: str) -> int | None:
    words = [w for w in re.split(r"[^a-zåäö]+", name.lower()) if w]
    return next((i for i, hand in enumerate(HANDS) if any(w.startswith(h) for w in words for h in hand)), None)


def related(a, b) -> bool:
    """Can these two types be the same door hung on either side? DS10-1-1 and DS10-1-2 of one size and name are two
    doors: a mark may only differ when the names say vänster and höger. What they withstand must be the same."""
    name_a, name_b = a.Name or "", b.Name or ""
    if _family(name_a) != _family(name_b):
        return False
    hands = {_hand(name_a), _hand(name_b)}
    if (getattr(a, "Tag", None) or "") != (getattr(b, "Tag", None) or "") and hands != {0, 1}:
        return False
    common = f"Pset_{'Window' if 'Window' in a.is_a() else 'Door'}Common"
    pa, pb = (ifcopenshell.util.element.get_pset(t, common) or {} for t in (a, b))
    return all(_same(pa.get(k), pb.get(k)) for k in RATINGS)


def find_twin(element_type, wanted: dict | None = None):
    """The type that only differs in its hinge side, or None. wanted: other settings to look for than those."""
    if (wanted := wanted or turned(element_type)) is None:
        return None
    for candidate in element_type.file.by_type(element_type.is_a()):
        if (
            candidate != element_type
            and _same(settings_of(candidate), wanted)
            and related(candidate, element_type)
            and _materials(candidate) == _materials(element_type)
        ):
            return candidate
    return None


def make_twin(element_type):
    """A copy of the type, hung on the other side."""
    from bonsai.bim.module.model.door import FinishEditingDoor

    file = tool.Ifc.get()
    is_window, wanted = "Window" in element_type.is_a(), turned(element_type)
    name = twin_name(element_type.Name or ("Fönster" if is_window else "Dörr"))
    types = file.by_type(element_type.is_a())
    before, taken = {t.id() for t in types}, {t.Name for t in types}
    base, number = name, 2
    while name in taken:  # not next_type_name: it would make ID8x22 of ID8x21, another size
        name, number = f"{base} {number}", number + 1
    bpy.ops.bim.duplicate_type(element=element_type.id(), name=name)
    twin = next(t for t in file.by_type(element_type.is_a()) if t.id() not in before)
    if is_window:
        write_window(twin, wanted)
        return twin
    obj = tool.Ifc.get_object(twin)
    FinishEditingDoor._enable_one(obj)
    props = tool.Model.get_door_props(obj)
    props.door_type = other_side(props.door_type)
    FinishEditingDoor._finish_one(obj, bpy.context)
    return twin


def write_window(element_type, data: dict) -> None:
    """Make the type of a window from these settings, which are as they stand in the file."""
    from bonsai.bim.module.model.window import FinishEditingWindow

    obj = tool.Ifc.get_object(element_type)
    flat = {k: v for k, v in data.items() if k not in ("lining_properties", "panel_properties")}
    flat |= data["lining_properties"] | data["panel_properties"]
    # Bonsai makes a window of the active object, whichever one is asked for
    with bpy.context.temp_override(active_object=obj, selected_objects=[obj]):
        FinishEditingWindow._enable_one(obj)
        tool.Model.get_window_props(obj).set_props_kwargs_from_ifc_data(flat)
        FinishEditingWindow._finish_one(obj, bpy.context)


def operation_of(door) -> str | None:
    element_type = ifcopenshell.util.element.get_type(door)
    return getattr(door, "OperationType", None) or getattr(element_type, "OperationType", None)


def _is_editing(obj) -> bool:
    return tool.Model.get_door_props(obj).is_editing or tool.Model.get_window_props(obj).is_editing


def _called(elements) -> str:
    """ "1 door", "3 windows"."""
    kinds = {"window" if e.is_a("IfcWindow") else "door" for e in elements}
    plural = "s" if len(elements) > 1 else ""
    return f"{len(elements)} " + " and ".join(f"{kind}{plural}" for kind in sorted(kinds))


def selected_doors(context) -> list:
    """Windows too: whether one has a hinge side is looked up when the button is pressed."""
    out = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None and (element.is_a("IfcDoor") or element.is_a("IfcWindow")):
            out.append(element)
    return out


class ChangeHingeSide(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_change_hinge_side"
    bl_label = "Change Hinge Side"
    bl_description = (
        "Hang the selected doors or windows on the other side. Only these change: they move to the mirrored version "
        "of their type, which is made when the project has none. Use Flip to make a door open the other way"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not selected_doors(context):
            cls.poll_message_set("Select one or more doors, or windows that open")
            return False
        return True

    def _execute(self, context):
        from bonsai.bim.module.curtain_wall import builder
        from bonsai.bim.module.curtain_wall import operator as curtain_wall

        # a door in a curtain wall has its hinge side in the wall's settings, not in a type
        doors = selected_doors(context)
        in_walls = [
            d
            for d in doors
            if d.is_a("IfcDoor") and builder.is_own_filling(d) and "DOUBLE" not in (operation_of(d) or "")
        ]
        if in_walls:
            objs = [tool.Ifc.get_object(d) for d in in_walls]
            with context.temp_override(selected_objects=objs, active_object=objs[0]):
                curtain_wall.flip_in_grid(self, context, "HAND")
            doors = [d for d in doors if d not in in_walls]
            if not doors:
                self.report(
                    {"INFO"}, f"{len(in_walls)} curtain wall door{'s' * (len(in_walls) > 1)} hung on the other side"
                )
                return {"FINISHED"}
        by_type, skipped = {}, []
        for door in doors:
            element_type, obj = ifcopenshell.util.element.get_type(door), tool.Ifc.get_object(door)
            if turned(element_type) is None or not tool.Ifc.get_object(element_type):
                skipped.append(door)
            elif any(_is_editing(o) for o in (obj, tool.Ifc.get_object(element_type)) if o is not None):
                self.report({"ERROR"}, f"Finish editing the {'window' if door.is_a('IfcWindow') else 'door'} first")
                return {"CANCELLED"}
            else:
                by_type.setdefault(element_type, []).append(door)
        if skipped:
            names = ", ".join(sorted({(ifcopenshell.util.element.get_type(d) or d).Name or "-" for d in skipped}))
            self.report({"WARNING"}, f"No hinge side to change here: {names}")
        if not by_type:
            return {"CANCELLED"}
        active, selected = context.active_object, list(context.selected_objects)
        made, used = [], []
        for element_type, doors in by_type.items():
            twin = find_twin(element_type)
            if twin is None:
                twin = make_twin(element_type)
                made.append(twin.Name)
            used.append(twin.Name)
            for door in doors:
                bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=door, type=twin)
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = active
        text = f"{_called([*sum(by_type.values(), []), *in_walls])} hung on the other side: {', '.join(used)}"
        self.report({"INFO"}, text + (". New type, check its type mark" if made else ""))
        return {"FINISHED"}
