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

"""Door and window data operators (diana-bonsai-fork bolt-on). The logic is in door_core.py."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import bpy
import ifcopenshell
import shapely

import bonsai.tool as tool
from bonsai.bim.module.rooms import door_core as dc
from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.bim.module.rooms.operator import _opening_shapes, get_props


def _commit_moved(elements) -> None:
    # A door or wall moved with G is only written to the IFC later: write it now, so the data
    # follows what the user sees.
    for element in elements:
        obj = tool.Ifc.get_object(element)
        if obj is not None and tool.Ifc.is_moved(obj):
            tool.Geometry.commit_placement_if_moved(obj)


def analyse_project(ifc_file: ifcopenshell.file, rule: str) -> tuple[list[dc.ElementData], list]:
    """From/To, hand and owning room for every door and window, storey by storey.

    :return: (results, elements that are on no storey)
    """
    fillings = list(ifc_file.by_type("IfcDoor")) + list(ifc_file.by_type("IfcWindow"))
    by_storey: dict = {}
    homeless = []
    for element in fillings:
        storey = rc.get_storey(element)
        if storey is None:
            homeless.append(element)
            continue
        by_storey.setdefault(storey, []).append(element)

    moved = list(fillings) + list(ifc_file.by_type("IfcSpace"))
    for element in fillings:
        for rel in element.FillsVoids or []:
            moved.append(rel.RelatingOpeningElement)
    _commit_moved(moved)

    results = []
    # fork review: every room is read once. A door can lead into a room of another storey that
    # reaches through this one (a double-height room, a stairwell modelled as one room).
    all_shapes = rc.build_shapes(ifc_file, ifc_file.by_type("IfcSpace")) if by_storey else {}
    for storey, elements in by_storey.items():
        spaces = rc.storey_spaces(storey)
        footprints = {s: rc.footprint(all_shapes[s.id()]) for s in spaces if s.id() in all_shapes}
        door_z = rc.storey_z(ifc_file, storey) + 1.0  # about door-handle height
        footprints.update(rc.spaces_reaching(ifc_file, door_z, exclude=spaces, shapes=all_shapes))
        rooms = dc.make_rooms(footprints)
        opening_shapes = _opening_shapes(ifc_file, storey) if rooms else {}
        hulls = {}
        without_hole = []
        for element in elements:
            opening = element.FillsVoids[0].RelatingOpeningElement if element.FillsVoids else None
            data = opening_shapes.get(opening.id()) if opening is not None else None
            if data is not None:
                hulls[element] = shapely.MultiPoint(data["verts"][:, :2]).convex_hull
            else:
                without_hole.append(element)
        if rooms and without_hole:
            # Fillings without a hole in a wall (e.g. a glass partition modelled on its own): their own shape.
            own = rc.build_shapes(ifc_file, without_hole)
            for element in without_hole:
                if element.id() in own:
                    hulls[element] = shapely.MultiPoint(own[element.id()]["verts"][:, :2]).convex_hull
        for element in elements:
            results.append(dc.analyse(element, hulls.get(element), rooms, rule))
    return results, homeless


STATUS_ICONS = {
    "OK": "CHECKMARK",
    "NEW": "FILE_REFRESH",
    "TYPED": "GREASEPENCIL",
    "PROBLEM": "ERROR",
    "DUPLICATE": "ERROR",
}


def run(context, write: bool) -> tuple[str, list[dc.ElementData]]:
    props = get_props()
    ifc_file = tool.Ifc.get()
    t = time.perf_counter()
    results, homeless = analyse_project(ifc_file, props.door_room_rule)
    doors = [d for d in results if d.kind == "door"]
    all_tags = {d.element: d.old_number for d in doors}
    dc.plan_door_numbers(
        doors,
        all_tags,
        fmt=props.door_number_format,
        lone_without_suffix=props.door_lone_without_suffix,
        renumber_all=props.door_renumber_all,
        replace_typed=props.door_replace_typed,
    )
    after = {d.element: (d.new_number if d.new_number is not None else d.old_number) for d in doors}
    dups = dc.duplicates(after)
    changed = 0
    if write:
        for d in results:
            changed += dc.write(ifc_file, d)

    rows = []
    for d in sorted(results, key=lambda d: (d.kind, after.get(d.element) or "~", d.element.id())):
        number = after.get(d.element, "")
        messages = list(d.problems)
        status = "PROBLEM" if d.problems else "OK"
        if d.kind == "door":
            if d.number_status == "NEW":
                status = "NEW" if not d.problems else status
                verb = "Gets" if not write else "Got"
                old = f" (was {d.old_number})" if d.old_number else ""
                messages.insert(0, f"{verb} number {d.new_number}{old}: {d.owner_reason}, {d.owner.label}.")
            elif d.number_status == "TYPED":
                status = "TYPED" if not d.problems else status
                messages.insert(
                    0, f"Its number {d.old_number} was typed by hand or comes from another program, so it is kept."
                )
            if number in dups:
                status = "DUPLICATE"
                messages.append(f"The number {number} is used by {len(dups[number])} doors.")
        if status == "OK":
            continue  # nothing to say about a door or window that is already right
        frm = d.from_room.number if d.from_room else "-"
        to = d.to_room.number if d.to_room else "-"
        summary = f"From {frm} to {to}" + (f", hand {d.hand}" if d.hand else "")
        rows.append((d, status, number, summary, " ".join(messages)))
    for element in homeless:
        rows.append(
            (
                dc.ElementData(element, "door" if element.is_a("IfcDoor") else "window"),
                "PROBLEM",
                element.Tag or "",
                "",
                "It is not on any storey.",
            )
        )

    props.door_results.clear()
    for d, status, number, summary, message in rows:
        item = props.door_results.add()
        item.space_id = d.element.id()
        item.label = f"{number or d.element.Name or d.element.is_a()[3:]}  {summary}".strip()
        item.status = status
        item.message = message
    props.active_door_result_index = 0

    n_doors, n_windows = len(doors), len(results) - len(doors)
    new = sum(1 for d in doors if d.number_status == "NEW")
    typed = sum(1 for d in doors if d.number_status == "TYPED")
    problems = sum(1 for d in results if d.problems) + len(homeless)
    seconds = time.perf_counter() - t
    if write:
        props.door_results_title = "Last update"
        text = (
            f"{n_doors} doors and {n_windows} windows updated ({changed} changed): {new} new door numbers, "
            f"{typed} hand-typed numbers kept, {problems} need your attention, {len(dups)} duplicate numbers "
            f"({seconds:.1f} s)."
        )
    else:
        props.door_results_title = "Last check (nothing changed)"
        text = (
            f"{n_doors} doors and {n_windows} windows checked: {new} would get a new number, {typed} hand-typed "
            f"numbers kept, {problems} need your attention, {len(dups)} duplicate numbers ({seconds:.1f} s)."
        )
    return text, results


class CheckDoorData(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_data_check"
    bl_label = "Check Doors"
    bl_description = (
        "List what Update Doors would do: new door numbers, and doors and windows whose rooms or hand "
        "cannot be found. Nothing is changed"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True

    def _execute(self, context):
        text, _ = run(context, write=False)
        self.report({"INFO"}, text)


class UpdateDoorData(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_data_update"
    bl_label = "Update Doors"
    bl_description = (
        "For every door and window in the project: find the rooms on each side (From room, To room), "
        "the door hand (H/V, seen from the side the door opens towards) and number the doors after "
        "their room (1012-A, 1012-B …). Numbers that still fit and numbers typed by hand are kept"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True

    def _execute(self, context):
        text, _ = run(context, write=True)
        self.report({"INFO"}, text)


class SwitchDoorHandSide(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.door_hand_side"
    bl_label = "Door Hand Seen From"
    bl_description = (
        "Whether H (right) and V (left) are read from the hinge side or from the other side, in this project"
    )
    bl_options = {"REGISTER", "UNDO"}

    side: bpy.props.EnumProperty(
        name="Seen From",
        items=[
            ("HINGE", "Hinge Side", "Seen from the side the door opens towards"),
            ("OTHER", "Other Side", "Seen from the side the door opens away from"),
        ],
    )

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True

    def _execute(self, context):
        dc.set_hand_side(tool.Ifc.get(), dc.OTHER_SIDE if self.side == "OTHER" else dc.HINGE_SIDE)
        self.report({"INFO"}, "Run Update Doors, and make the door sheets again, to use the new rule")


class SelectDoorResult(bpy.types.Operator):
    bl_idname = "bim.door_data_select"
    bl_label = "Select Door or Window"
    bl_description = "Select this door or window and frame it in the 3D view"
    bl_options = {"REGISTER", "UNDO"}

    element_id: bpy.props.IntProperty()

    if TYPE_CHECKING:
        element_id: int

    def execute(self, context):
        try:
            element = tool.Ifc.get().by_id(self.element_id)
        except RuntimeError:
            self.report({"ERROR"}, "This door or window no longer exists. Run Check Doors again.")
            return {"CANCELLED"}
        obj = tool.Ifc.get_object(element)
        if obj is None or obj.name not in context.view_layer.objects:
            self.report({"ERROR"}, "This door or window is not loaded in the 3D view.")
            return {"CANCELLED"}
        for o in context.selected_objects:
            o.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        for area in context.screen.areas if context.screen else []:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region is not None:
                    with context.temp_override(area=area, region=region):
                        bpy.ops.view3d.view_selected()
                break
        return {"FINISHED"}
