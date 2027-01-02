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
import csv
import math
import os
from pathlib import Path

import bpy
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.apartment import core, gaps


def _selected_spaces(context) -> list:
    out = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcSpace"):
            out.append(element)
    return out


def _poll_ifc(cls) -> bool:
    if tool.Ifc.get() is None:
        cls.poll_message_set("Open or start an IFC project first.")
        return False
    return True


def _storeys_sorted(ifc_file) -> list:
    from bonsai.bim.module.rooms import rooms_core

    return sorted(ifc_file.by_type("IfcBuildingStorey"), key=lambda s: rooms_core.storey_z(ifc_file, s))


def _box(obj):
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    xs, ys = [c.x for c in corners], [c.y for c in corners]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (max(xs) - min(xs)) * (max(ys) - min(ys))


def positions(ifc_file) -> dict:
    """Reference points in Blender's plan coordinates (the 3D cursor's): stairs = centre, apartments = rooms'
    centres weighted by their plan size."""
    out = {}
    for space in ifc_file.by_type("IfcSpace"):
        obj = tool.Ifc.get_object(space)
        if obj is not None:
            x, y, _a = _box(obj)
            out[space.id()] = (x, y)
    for zone in core.apartments(ifc_file):
        pts = []
        for r in core.rooms_of(zone):
            obj = tool.Ifc.get_object(r)
            if obj is not None:
                pts.append(_box(obj))
        total = sum(max(a, 1e-6) for _x, _y, a in pts)
        if pts:
            out[zone.id()] = (
                sum(x * max(a, 1e-6) for x, _y, a in pts) / total,
                sum(y * max(a, 1e-6) for _x, y, a in pts) / total,
            )
    return out


def assumed_entry(ifc_file, storeys: list):
    """The storey taken as entry storey when none is set: the lowest one Areor counts as above ground (its
    AS_Areor.OvanMark, else Areor's first guess). None when an entry storey is set."""
    # fork review 12-22: one rule for "above ground" in Areor and Lägenheter
    import ifcopenshell.util.element

    from bonsai.bim.module.areor import operator as areor_operator

    if not storeys or core.entry_storey(ifc_file, storeys) is not None:
        return None
    defaults = areor_operator._default_above(ifc_file, storeys)
    above = [
        s
        for s in storeys
        if (ifcopenshell.util.element.get_pset(s, areor_operator.PSET) or {}).get("OvanMark", defaults[s.id()])
    ]
    return above[0] if above else storeys[0]


def _context():
    from bonsai.bim.module.rooms import rooms_core

    ifc_file = tool.Ifc.get()
    storeys = _storeys_sorted(ifc_file)
    codes = core.storey_codes(
        ifc_file, storeys, lambda s: rooms_core.storey_z(ifc_file, s), assumed_entry(ifc_file, storeys)
    )
    rows = core.plan(ifc_file, positions(ifc_file), rooms_core.get_storey, codes)
    return ifc_file, codes, rows


def _areas(ifc_file) -> dict:
    from bonsai.bim.module.rooms import rooms_core

    rooms = [r for z in core.apartments(ifc_file) for r in core.rooms_of(z)]
    shapes = rooms_core.build_shapes(ifc_file, rooms)
    out = {}
    for r in rooms:
        if r.id() in shapes:
            poly, _z = rooms_core.footprint(shapes[r.id()])
            if poly is not None:
                out[r.id()] = poly.area
    return out


class NewApartment(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_new"
    bl_label = "New Apartment from Selected Rooms"
    bl_description = "Make the selected rooms one apartment (rooms already in another apartment are moved)"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty(name="Name", default="Lägenhet")

    @classmethod
    def poll(cls, context):
        if not _poll_ifc(cls):
            return False
        if not _selected_spaces(context):
            cls.poll_message_set("Select the apartment's rooms.")
            return False
        return True

    def invoke(self, context, event):
        self.name = f"Lägenhet {len(core.apartments(tool.Ifc.get())) + 1}"
        return context.window_manager.invoke_props_dialog(self)

    def _execute(self, context):
        spaces = _selected_spaces(context)
        stairs = [s for s in spaces if core.is_stair(s)]
        if stairs:
            self.report({"WARNING"}, f"{len(stairs)} of the rooms look like a stair; they were left out.")
            spaces = [s for s in spaces if s not in stairs]
        if not spaces:
            return {"CANCELLED"}
        core.create(tool.Ifc.get(), spaces, self.name.strip() or "Lägenhet")
        self.report({"INFO"}, f"Apartment '{self.name}' with {len(spaces)} rooms.")


class FindApartments(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_find"
    bl_label = "Find Apartments"
    bl_description = (
        "Make the apartments of this storey: rooms with doors between them, or no wall, that have a kitchen and a "
        "bathroom. Stairwells and corridors are left out. Those that are there already stay as they are"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls)

    def _execute(self, context):
        from bonsai.bim.module.apartment import find
        from bonsai.bim.module.rooms import operator as rooms
        from bonsai.bim.module.rooms import rooms_core

        ifc_file, storey = tool.Ifc.get(), rooms.current_storey(context)
        if storey is None:
            self.report({"ERROR"}, "Go to a storey first")
            return {"CANCELLED"}
        spaces = rooms_core.storey_spaces(storey)
        if not any(core.room_function(s) in find.KITCHEN for s in spaces):
            self.report({"ERROR"}, "No room here has the function Kitchen. Give the rooms their functions first")
            return {"CANCELLED"}
        core.remove_empty(ifc_file)
        new, more, alone = find.find(ifc_file, storey)
        core.apply(ifc_file, [core.Row(zone=z) for z in core.apartments(ifc_file)], _areas(ifc_file))
        said = [f"{new} new apartments on {storey.Name}"]
        said += [f"{more} got more rooms"] if more else []
        said += [f"{alone} rooms belong to none"] if alone else []
        self.report({"INFO"}, ", ".join(said))


class WriteApartmentNumber(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_write_number"
    bl_label = "Apartment Number"
    bl_description = "Type the number of the selected room's apartment. Number leaves it as it is after that"
    bl_options = {"REGISTER", "UNDO"}

    number: bpy.props.StringProperty(name="Number", description="Such as 1103. Empty: Number gives it one")

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls) and any(core.apartment_of(s) for s in _selected_spaces(context))

    @staticmethod
    def _zone(context):
        return next(z for s in _selected_spaces(context) if (z := core.apartment_of(s)))

    def invoke(self, context, event):
        self.number = core.number_of(self._zone(context))
        return context.window_manager.invoke_props_dialog(self, confirm_text="Done")

    def draw(self, context):
        self.layout.activate_init = True  # it can be typed at once
        self.layout.prop(self, "number")

    def _execute(self, context):
        from bonsai.bim.module.block import apartments as block_apartments

        ifc_file, number = tool.Ifc.get(), self.number.strip()
        zone = block_apartments.own_apartment(next(s for s in _selected_spaces(context) if core.apartment_of(s)))
        other = next((z for z in core.apartments(ifc_file) if z != zone and core.number_of(z) == number), None)
        if number and other is not None:
            self.report({"WARNING"}, f"Another apartment has the number {number} too")  # at another stair it may
        core.write_number(ifc_file, zone, number)


class CloseGaps(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_close_gaps"
    bl_label = "Close Gaps in Numbers"
    bl_description = (
        "Two apartments have become one: those after it move up, so that the numbers of this storey have no gaps. "
        "Rooms and door marks that begin with the apartment's number follow"
    )
    bl_options = {"REGISTER", "UNDO"}

    first: bpy.props.IntProperty(name="First", description="1 begins with 1301", min=0, max=99, default=1)

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls)

    @staticmethod
    def _storey_numbers(context) -> tuple:
        from bonsai.bim.module.rooms import operator as rooms

        storey = rooms.current_storey(context)
        here = {
            z: number
            for z in core.apartments(tool.Ifc.get())
            if gaps.split(number := core.number_of(z))
            and any(ifcopenshell.util.element.get_aggregate(r) == storey for r in core.rooms_of(z))
        }
        return storey, here

    def invoke(self, context, event):
        storey, here = self._storey_numbers(context)
        if not here:
            self.report({"ERROR"}, "No apartment on this storey has a number such as 1304. Number them first")
            return {"CANCELLED"}
        self.first = min(gaps.split(n)[1] for n in here.values())
        return context.window_manager.invoke_props_dialog(
            self, title=f"Close Gaps on {storey.Name}", confirm_text="Number"
        )

    def draw(self, context):
        column = self.layout.column(align=True)
        column.prop(self, "first")
        _storey, here = self._storey_numbers(context)
        new = gaps.without_gaps(here, self.first)
        changes = [(here[z], n) for z, n in new.items() if here[z] != n]
        column.separator()
        for old, number in changes[:30]:
            column.label(text=f"{old} becomes {number}")
        if not changes:
            column.label(text="There are no gaps")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        emptied = core.remove_empty(ifc_file)
        storey, here = self._storey_numbers(context)
        new = {z: n for z, n in gaps.without_gaps(here, self.first).items() if here[z] != n}
        if not new:
            self.report({"INFO"}, "There are no gaps")
            return {"FINISHED"} if emptied else {"CANCELLED"}
        numbers = list(here.values())
        for zone, number in new.items():
            old = here[zone]
            for room in core.rooms_of(zone):
                room.Name = gaps.follow(room.Name or "", {old: number})
                core._edit_pset(ifc_file, room, core.ROOM_PSET, {"Lägenhetsnummer": number})
                if obj := tool.Ifc.get_object(room):
                    tool.Root.set_object_name(obj, room)
            zone.Name = gaps.follow(zone.Name or "", {old: number})
            core._edit_pset(ifc_file, zone, core.PSET, {"Lägenhetsnummer": number})
        # A number that two had says nothing of whose a door is
        sure = {here[z]: n for z, n in new.items() if numbers.count(here[z]) == 1}
        for element in ifcopenshell.util.element.get_decomposition(storey):
            if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
                element.Tag = gaps.follow(element.Tag, sure) if element.Tag else element.Tag
        self.report(
            {"INFO"}, f"{len(new)} apartments on {storey.Name} have new numbers. Draw the plan again for its tags"
        )


class DissolveApartment(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_dissolve"
    bl_label = "Dissolve Apartment"
    bl_description = "The selected rooms' apartments are removed (the rooms stay)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _poll_ifc(cls):
            return False
        if not any(core.apartment_of(s) for s in _selected_spaces(context)):
            cls.poll_message_set("Select a room of the apartment.")
            return False
        return True

    def _execute(self, context):
        zones = {z for s in _selected_spaces(context) if (z := core.apartment_of(s))}
        for zone in zones:
            core.dissolve(tool.Ifc.get(), zone)
        self.report({"INFO"}, f"{len(zones)} apartments dissolved.")


class SelectApartment(bpy.types.Operator):
    bl_idname = "bim.apartment_select"
    bl_label = "Select Apartment's Rooms"
    bl_description = "Select all rooms of the selected rooms' apartments"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls) and any(core.apartment_of(s) for s in _selected_spaces(context))

    def execute(self, context):
        zones = {z for s in _selected_spaces(context) if (z := core.apartment_of(s))}
        for zone in zones:
            for r in core.rooms_of(zone):
                obj = tool.Ifc.get_object(r)
                if obj is not None and obj.visible_get():
                    obj.select_set(True)
        return {"FINISHED"}


class SetArrival(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_set_arrival"
    bl_label = "Arrival Direction from 3D Cursor"
    bl_description = (
        "Select the stair room and put the 3D cursor (Shift+right-click) where you look when you arrive on this "
        "floor; the direction from the stair's centre to the cursor is stored"
    )
    bl_options = {"REGISTER", "UNDO"}

    same_on_other_storeys: bpy.props.BoolProperty(
        name="Same Direction on the Stairwell's Other Storeys",
        description="Also set it on the stair rooms straight above or below (centre within 1 m)",
        default=True,
    )

    @classmethod
    def poll(cls, context):
        if not _poll_ifc(cls):
            return False
        if not [s for s in _selected_spaces(context) if core.is_stair(s)]:
            cls.poll_message_set("Select a stair room (name or function TRAPP).")
            return False
        return True

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        cursor = context.scene.cursor.location
        pos = positions(ifc_file)
        done = 0
        for stair in [s for s in _selected_spaces(context) if core.is_stair(s)]:
            if stair.id() not in pos:  # fork review 12-22: a room without shape has no centre
                continue
            cx, cy = pos[stair.id()]
            if math.dist((cx, cy), (cursor.x, cursor.y)) < 0.05:
                self.report({"ERROR"}, "The 3D cursor is at the stair's centre; put it where you look on arrival.")
                return {"CANCELLED"}
            degrees = math.degrees(math.atan2(cursor.y - cy, cursor.x - cx))
            targets = [stair]
            if self.same_on_other_storeys:
                targets += [
                    s
                    for s in ifc_file.by_type("IfcSpace")
                    if s != stair and core.is_stair(s) and s.id() in pos and math.dist(pos[s.id()], (cx, cy)) < 1.0
                ]
            for t in targets:
                core.set_arrival(ifc_file, t, degrees)
                done += 1
        self.report({"INFO"}, f"Arrival direction set on {done} stair rooms.")


_STOREY_ITEMS: list = []  # fork review 12-22: Blender needs the enum strings kept alive (garbled names otherwise)


def _storey_items(self, context):
    ifc_file = tool.Ifc.get()
    items = [(s.GlobalId, s.Name or s.GlobalId, "") for s in _storeys_sorted(ifc_file)] if ifc_file else []
    _STOREY_ITEMS[:] = items or [("", "-", "")]
    return _STOREY_ITEMS


class SetEntryStorey(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_set_entry_storey"
    bl_label = "Entry Storey"
    bl_description = "The storey where the building is entered: its apartments get numbers 10xx"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "storey"

    storey: bpy.props.EnumProperty(items=_storey_items)

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        try:  # fork review 12-22: the list may be older than the model (undo, storey deleted)
            storey = ifc_file.by_guid(self.storey)
        except RuntimeError:
            storey = None
        if storey is None or not storey.is_a("IfcBuildingStorey"):
            self.report({"ERROR"}, "That storey no longer exists.")
            return
        core.set_entry_storey(ifc_file, storey)


class NumberApartments(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apartment_number"
    bl_label = "Number Apartments"
    bl_description = "Lantmäteriet's numbers: storey code (entry storey 10) + position clockwise from left of arrival"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _poll_ifc(cls):
            return False
        if not core.apartments(tool.Ifc.get()):
            cls.poll_message_set("Make apartments first.")
            return False
        return True

    def invoke(self, context, event):
        _f, _codes, self._rows = _context()
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        col = self.layout.column(align=True)
        rows = getattr(self, "_rows", None) or []  # fork review 12-22: the redo panel draws without invoke
        for row in rows[:40]:
            change = row.new and row.new != row.old
            col.label(
                text=f"{row.zone.Name}: {row.old or '-'} -> {row.new or '-'}  ({row.storey.Name if row.storey else '?'})"
                + (f"  {row.notes[0]}" if row.notes else ""),
                icon="CHECKMARK" if change else "BLANK1",
            )
        if len(rows) > 40:
            col.label(text=f"... and {len(rows) - 40} more")

    def _execute(self, context):
        ifc_file, _codes, rows = _context()
        changed = core.apply(ifc_file, rows, _areas(ifc_file))
        notes = sorted({n for r in rows for n in r.notes})
        for n in notes[:5]:
            self.report({"WARNING"}, n)
        self.report({"INFO"}, f"{changed} apartments updated, {sum(1 for r in rows if r.new)} numbered.")


class CheckApartments(bpy.types.Operator):
    bl_idname = "bim.apartment_check"
    bl_label = "Check Apartment Numbers"
    bl_description = "List wrong, duplicate and missing apartment numbers. Changes nothing"

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls)

    def execute(self, context):
        _f, codes, rows = _context()
        errors, info = core.check(tool.Ifc.get(), rows, codes)
        entry = assumed_entry(tool.Ifc.get(), _storeys_sorted(tool.Ifc.get()))
        if entry is not None:  # fork review 12-22: make the guess visible
            info.insert(
                0, f"Entry storey not set: assumed {entry.Name or entry.GlobalId}; set it in the Apartments panel"
            )
        for line in errors:
            print(f"[Apartments] ERROR: {line}")
        for line in info:
            print(f"[Apartments] info: {line}")
        context.scene.BIMApartmentProperties.last_check = f"{len(errors)} errors, {len(info)} notes"
        if errors:
            self.report({"WARNING"}, f"{len(errors)} errors: " + "; ".join(errors[:3]))
        else:
            self.report({"INFO"}, f"No errors ({len(info)} notes in the console).")
        return {"FINISHED"}


class ExportRegister(bpy.types.Operator):
    bl_idname = "bim.apartment_register"
    bl_label = "Apartment Register (CSV)"
    bl_description = "Write the apartments (number, type, room-based BOA, rooms) as a CSV that Swedish Excel opens"

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.csv", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return _poll_ifc(cls) and bool(core.apartments(tool.Ifc.get()))

    def invoke(self, context, event):
        ifc_path = tool.Ifc.get_path()
        self.filepath = (
            str(Path(ifc_path).with_name("Lägenhetsförteckning.csv")) if ifc_path else "Lägenhetsförteckning.csv"
        )
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        rows = core.register_rows(tool.Ifc.get())
        # fork review 12-22: temp file + replace; a register open in Excel is a warning, not a traceback
        tmp = self.filepath + ".tmp"
        try:
            with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter=";")
                writer.writeheader()
                writer.writerows(rows)
            os.replace(tmp, self.filepath)
        except OSError as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            if isinstance(e, PermissionError):
                msg = f"{Path(self.filepath).name} is open in another program; close it and run again."
            else:
                msg = f"Could not write {Path(self.filepath).name}: {e.strerror or e}"
            self.report({"WARNING"}, msg)
            return {"CANCELLED"}
        self.report({"INFO"}, f"{len(rows)} apartments written to {Path(self.filepath).name}.")
        return {"FINISHED"}
