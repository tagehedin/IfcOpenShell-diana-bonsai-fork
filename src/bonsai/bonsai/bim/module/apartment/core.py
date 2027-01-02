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
"""Lägenheter: apartments as IfcZone, numbered by Lantmäteriet's rule (fork, batch 7b-13, 2026-12-22).

Storage (plain IFC):
- an apartment = IfcZone, ObjectType "Lägenhet", its rooms assigned with IfcRelAssignsToGroup; Name = the number once
  numbered; pset AS_Lägenhet {Lägenhetsnummer, Typ ("3 rok"), BOA_rumsbaserad (m², sum of its rooms' floor areas)};
- each room: AS_Rum.Lägenhetsnummer (so room schedules and tags can show it);
- a stair: AS_Trapphus.Ankomstriktning (degrees in plan, 90 = +Y) on the stair room;
- the project: AS_Lägenhetsnumrering.Entréplan (the entry storey's GlobalId).

Numbering (Lantmäteriet, "Instruktioner för lägenhetsnumrering" v1.2, as in the office's Revit prototype):
two digits for the storey (entry storey 10, above 11, 12 ..., below 09, 08 ...) and two for the position: per storey
and stair, the apartment to the left of the arrival direction is 01, then clockwise. Up to 10 degrees behind left
still counts as first. Stair = a room without apartment whose name or function says TRAPP. An apartment belongs to
the nearest stair on its storey (judgment call: the Revit tool follows the entrance door; here the nearest stair
centre, which is the same in ordinary plans, and the check lists apartments far from their stair). Its storey is
the lowest storey of its rooms. Apartments whose rooms are all called LOKAL keep their place but get no number.
Without an arrival direction +Y is used and the check says so.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import ifcopenshell
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element

ZONE_TYPE = "Lägenhet"
PSET = "AS_Lägenhet"
ROOM_PSET = "AS_Rum"
STAIR_PSET = "AS_Trapphus"
PROJECT_PSET = "AS_Lägenhetsnumrering"
LOCK = "Låst nummer"  # typed by somebody
LIVING = ("Sovrum", "Vardagsrum", "Allrum", "Arbetsrum")
DEFAULT_ARRIVAL = 90.0
BEHIND_LEFT = 10.0


# ---------------------------------------------------------------- model access


def apartments(ifc_file) -> list:
    return sorted(
        (z for z in ifc_file.by_type("IfcZone") if z.ObjectType == ZONE_TYPE), key=lambda z: (z.Name or "", z.id())
    )


def rooms_of(zone) -> list:
    out = []
    for rel in zone.IsGroupedBy or []:
        out += [o for o in rel.RelatedObjects if o.is_a("IfcSpace")]
    return out


def apartment_of(space):
    for rel in getattr(space, "HasAssignments", None) or []:
        if rel.is_a("IfcRelAssignsToGroup"):
            group = rel.RelatingGroup
            if group.is_a("IfcZone") and group.ObjectType == ZONE_TYPE:
                return group
    return None


def without_rooms(ifc_file) -> list:
    return [z for z in apartments(ifc_file) if not rooms_of(z)]


def remove_empty(ifc_file) -> int:
    """An apartment whose rooms have all been deleted is none: its number would be taken for ever."""
    empty = without_rooms(ifc_file)
    for zone in empty:
        ifcopenshell.api.group.remove_group(ifc_file, group=zone)
    return len(empty)


def _edit_pset(ifc_file, element, name: str, properties: dict) -> None:
    pset = ifcopenshell.util.element.get_pset(element, name)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=name)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=properties, should_purge=True)
    if not pset.HasProperties:
        ifcopenshell.api.pset.remove_pset(ifc_file, product=element, pset=pset)


def _unassign(ifc_file, spaces: list) -> None:
    by_zone: dict = {}
    for s in spaces:
        z = apartment_of(s)
        if z is not None:
            by_zone.setdefault(z, []).append(s)
    for zone, members in by_zone.items():
        ifcopenshell.api.group.unassign_group(ifc_file, products=members, group=zone)
        if not rooms_of(zone):
            ifcopenshell.api.group.remove_group(ifc_file, group=zone)
    for s in spaces:
        if ifcopenshell.util.element.get_pset(s, ROOM_PSET, "Lägenhetsnummer") is not None:
            _edit_pset(ifc_file, s, ROOM_PSET, {"Lägenhetsnummer": None})


def create(ifc_file, spaces: list, name: str) -> ifcopenshell.entity_instance:
    """A new apartment of these rooms (taken out of any apartment they were in)."""
    _unassign(ifc_file, spaces)
    zone = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcZone", name=name)
    zone.ObjectType = ZONE_TYPE
    ifcopenshell.api.group.assign_group(ifc_file, products=spaces, group=zone)
    return zone


def add(ifc_file, spaces: list, zone) -> None:
    """More rooms to an apartment that is there, with its number."""
    _unassign(ifc_file, spaces)
    ifcopenshell.api.group.assign_group(ifc_file, products=spaces, group=zone)
    if number := number_of(zone):
        for space in spaces:
            _edit_pset(ifc_file, space, ROOM_PSET, {"Lägenhetsnummer": number})


def number_of(zone) -> str:
    return ifcopenshell.util.element.get_pset(zone, PSET, "Lägenhetsnummer") or ""


def is_locked(zone) -> bool:
    return bool(ifcopenshell.util.element.get_pset(zone, PSET, LOCK))


def write_number(ifc_file, zone, number: str) -> None:
    """A number that somebody typed: Number leaves it as it is. Empty: none, and Number gives it one again."""
    _edit_pset(ifc_file, zone, PSET, {"Lägenhetsnummer": number or None, LOCK: True if number else None})
    if number:
        zone.Name = number
    for room in rooms_of(zone):
        _edit_pset(ifc_file, room, ROOM_PSET, {"Lägenhetsnummer": number or None})


STORAGE_COUNTS = "Förråd i boarea"
WALL_BETWEEN = 0.15  # m, half the thickest wall inside an apartment


def storage_counts(ifc_file) -> bool:
    """Whether the storage rooms inside an apartment are part of its living area in this project."""
    projects = ifc_file.by_type("IfcProject")
    value = ifcopenshell.util.element.get_pset(projects[0], PROJECT_PSET, STORAGE_COUNTS) if projects else None
    return value is not False


def set_storage_counts(ifc_file, counts: bool) -> None:
    _edit_pset(ifc_file, ifc_file.by_type("IfcProject")[0], PROJECT_PSET, {STORAGE_COUNTS: counts})


def living_area(rooms: list) -> float:
    """BOA of one apartment in m²: its rooms with the walls between them. rooms: (floor outline, whether it counts). A
    storage room that does not count leaves a hole, the walls around it stay."""
    import shapely

    def close(shape):
        for r in (WALL_BETWEEN, -WALL_BETWEEN):
            shape = shape.buffer(r, join_style="mitre", mitre_limit=3)
        return shape

    outlines = [p for p, _counts in rooms if p is not None and not p.is_empty]
    if not outlines:
        return 0.0
    out = close(shapely.union_all(outlines))
    if without := [p for p, counts in rooms if not counts and p is not None]:
        out = out.difference(shapely.union_all(without))
    return out.area


def measure_living_areas(ifc_file, zones: list, outlines: dict) -> int:
    """Writes BOA on the apartments where it has changed. outlines: room id -> floor outline in metres."""
    every, changed = storage_counts(ifc_file), 0
    for zone in zones:
        rooms = [(outlines.get(r.id()), every or room_function(r) != "Förråd") for r in rooms_of(zone)]
        area = round(living_area(rooms), 2)
        if ifcopenshell.util.element.get_pset(zone, PSET, "BOA") != area:
            _edit_pset(ifc_file, zone, PSET, {"BOA": area or None})
            changed += 1
    return changed


def dissolve(ifc_file, zone) -> None:
    """Remove the apartment; its rooms stay. (_unassign removes the zone once it is empty: removing it a second
    time in the same transaction breaks Bonsai's undo.)"""
    rooms = rooms_of(zone)
    if rooms:
        _unassign(ifc_file, rooms)
    else:
        ifcopenshell.api.group.remove_group(ifc_file, group=zone)


def room_function(space) -> str:
    return ifcopenshell.util.element.get_pset(space, ROOM_PSET, "Rumsfunktion") or ""


def is_stair(space) -> bool:
    text = f"{space.Name or ''} {getattr(space, 'LongName', None) or ''}".upper()
    return apartment_of(space) is None and ("TRAPP" in text or room_function(space) == "Trapphus")


def is_premises(zone) -> bool:
    """All rooms called LOKAL ... (name or long name): a commercial unit, no apartment number."""
    rooms = rooms_of(zone)
    return bool(rooms) and all(
        any((t or "").upper().strip().startswith("LOKAL") for t in (r.Name, getattr(r, "LongName", None)))
        for r in rooms
    )


def arrival_of(stair) -> float | None:
    value = ifcopenshell.util.element.get_pset(stair, STAIR_PSET, "Ankomstriktning")
    return float(value) if value is not None else None


def set_arrival(ifc_file, stair, degrees: float) -> None:
    _edit_pset(ifc_file, stair, STAIR_PSET, {"Ankomstriktning": round(float(degrees) % 360.0, 1)})


def entry_storey(ifc_file, storeys: list):
    project = ifc_file.by_type("IfcProject")[0]
    guid = ifcopenshell.util.element.get_pset(project, PROJECT_PSET, "Entréplan")
    for s in storeys:
        if s.GlobalId == guid:
            return s
    return None


def set_entry_storey(ifc_file, storey) -> None:
    _edit_pset(ifc_file, ifc_file.by_type("IfcProject")[0], PROJECT_PSET, {"Entréplan": storey.GlobalId})


def storey_codes(ifc_file, storeys_sorted: list, z_of, default_entry=None) -> dict:
    """storey id -> two-digit code. Entry storey = the chosen one, else `default_entry` (the operators pass the lowest
    storey Areor counts as above ground), else the lowest at or above z -0.5 m."""
    entry = entry_storey(ifc_file, storeys_sorted)
    if entry is None:
        entry = default_entry  # fork review 12-22: z >= -0.5 m is wrong when elevations are real heights (RH2000)
    if entry is None:
        above = [s for s in storeys_sorted if z_of(s) >= -0.5]
        entry = above[0] if above else (storeys_sorted[0] if storeys_sorted else None)
    if entry is None:
        return {}
    i0 = storeys_sorted.index(entry)
    return {s.id(): f"{10 + i - i0:02d}" for i, s in enumerate(storeys_sorted)}


def apartment_type(zone) -> str:
    functions = [room_function(r) for r in rooms_of(zone)]
    if not any(functions):
        return ""
    n = sum(1 for f in functions if f in LIVING)
    return f"{n} rok" if "Kök" in functions else f"{n} rum"


# ---------------------------------------------------------------- numbering


@dataclass
class Row:
    zone: object
    storey: object = None
    stair: object = None
    old: str = ""
    new: str = ""
    basis: str = ""
    notes: list = field(default_factory=list)


def clockwise_from_left(point, centre, arrival_deg: float) -> float:
    """Degrees clockwise from the direction straight to the left of the arrival direction (0 = straight left)."""
    left = math.radians(arrival_deg + 90.0)
    a = math.atan2(point[1] - centre[1], point[0] - centre[0])
    cw = math.degrees(left - a) % 360.0
    if cw > 360.0 - BEHIND_LEFT:
        cw -= 360.0
    return cw


def plan(ifc_file, positions: dict, storey_of, codes: dict) -> list[Row]:
    """positions: element id -> (x, y) reference point (apartments: area-weighted room centre; stairs: centre).
    storey_of(element) -> storey. codes: storey id -> code."""
    rows = []
    stairs_by_storey: dict = {}
    for space in ifc_file.by_type("IfcSpace"):
        if is_stair(space) and space.id() in positions:
            st = storey_of(space)
            if st is not None:
                stairs_by_storey.setdefault(st.id(), []).append(space)
    groups: dict = {}
    for zone in apartments(ifc_file):
        row = Row(zone=zone, old=ifcopenshell.util.element.get_pset(zone, PSET, "Lägenhetsnummer") or "")
        rows.append(row)
        rooms = rooms_of(zone)
        storeys = [s for r in rooms if (s := storey_of(r)) is not None]
        if not storeys or zone.id() not in positions:
            row.notes.append("rooms without storey or shape")
            continue
        row.storey = min(storeys, key=lambda s: list(codes).index(s.id()) if s.id() in codes else 0)
        stairs = stairs_by_storey.get(row.storey.id(), [])
        if not stairs:
            row.notes.append(f"no stair on {row.storey.Name}")
            continue
        p = positions[zone.id()]
        row.stair = min(stairs, key=lambda s: math.dist(p, positions[s.id()]))
        row.basis = "room centre"
        groups.setdefault((row.storey.id(), row.stair.id()), []).append(row)
    for (storey_id, stair_id), members in groups.items():
        stair = members[0].stair
        arrival = arrival_of(stair)
        if arrival is None:
            arrival = DEFAULT_ARRIVAL
            for m in members:
                m.notes.append(f"stair {stair.Name}: no arrival direction, +Y used")
        centre = positions[stair_id]
        members.sort(key=lambda m: clockwise_from_left(positions[m.zone.id()], centre, arrival))
        code = codes.get(storey_id, "10")
        typed = {m.old for m in members if is_locked(m.zone)}
        i = 0
        for m in members:
            if is_locked(m.zone):
                m.new = m.old
                continue
            i += 1
            while f"{code}{i:02d}" in typed:
                i += 1
            if is_premises(m.zone):
                m.notes.append("LOKAL: no number (intended gap)")
                continue
            m.new = f"{code}{i:02d}"
    return rows


def apply(ifc_file, rows: list[Row], areas: dict) -> int:
    """Write numbers (zone Name, AS_Lägenhet, rooms' AS_Rum.Lägenhetsnummer), types and BOA. Returns apartments
    changed. areas: room id -> floor area m²."""
    changed = 0
    for row in rows:
        zone = row.zone
        rooms = rooms_of(zone)
        boa = round(sum(areas.get(r.id(), 0.0) for r in rooms), 1)
        props = {"Typ": apartment_type(zone) or None, "BOA_rumsbaserad": boa}
        if row.new:
            props["Lägenhetsnummer"] = row.new
        current = ifcopenshell.util.element.get_pset(zone, PSET) or {}
        if any(current.get(k) != v for k, v in props.items()) or (row.new and zone.Name != row.new):
            _edit_pset(ifc_file, zone, PSET, props)
            if row.new:
                zone.Name = row.new
            changed += 1
        if row.new:
            for r in rooms:
                if ifcopenshell.util.element.get_pset(r, ROOM_PSET, "Lägenhetsnummer") != row.new:
                    _edit_pset(ifc_file, r, ROOM_PSET, {"Lägenhetsnummer": row.new})
    return changed


NUMBER = re.compile(r"^\d{4}$")


def check(ifc_file, rows: list[Row], codes: dict) -> tuple[list[str], list[str]]:
    """(errors, information) - changes nothing."""
    errors, info = [], []
    seen: dict = {}
    per_stair: dict = {}
    for row in rows:
        name = row.zone.Name or f"#{row.zone.id()}"
        number = row.old
        rooms = rooms_of(row.zone)
        room_numbers = {ifcopenshell.util.element.get_pset(r, ROOM_PSET, "Lägenhetsnummer") for r in rooms}
        if not number and not is_premises(row.zone):
            errors.append(f"{name}: no number")
        elif number and not NUMBER.match(number):
            errors.append(f"{name}: '{number}' is not four digits")
        elif number and row.storey is not None and number[:2] != codes.get(row.storey.id(), number[:2]):
            errors.append(f"{name}: storey code {number[:2]} but {row.storey.Name} has {codes.get(row.storey.id())}")
        if number and len(room_numbers) > 1:
            errors.append(f"{name}: its rooms carry different numbers {sorted(str(n) for n in room_numbers)}")
        key = (row.stair.id() if row.stair else None, number)
        if number and key in seen:
            errors.append(f"{name}: number {number} also on {seen[key]} (same stair)")
        seen[key] = name
        if row.stair is not None:
            per_stair.setdefault(row.stair.id(), []).append(row)
        if number and row.new and number != row.new:
            info.append(f"{name}: {number}, the rule gives {row.new}")
        for note in row.notes:
            info.append(f"{name}: {note}")
    for space in ifc_file.by_type("IfcSpace"):
        if apartment_of(space) is None and ifcopenshell.util.element.get_pset(space, ROOM_PSET, "Lägenhetsnummer"):
            errors.append(f"{space.Name}: has an apartment number but belongs to no apartment")
    for members in per_stair.values():
        if len(members) == 1:
            info.append(
                f"{members[0].zone.Name}: only apartment at its stair (a single apartment at an address has no number)"
            )
    return errors, sorted(set(info))


def register_rows(ifc_file) -> list[dict]:
    rows = []
    for zone in apartments(ifc_file):
        pset = ifcopenshell.util.element.get_pset(zone, PSET) or {}
        rows.append(
            {
                "Lägenhetsnummer": str(pset.get("Lägenhetsnummer") or ""),
                "Typ": str(pset.get("Typ") or ""),
                "BOA (rumsbaserad) m²": f"{pset.get('BOA_rumsbaserad', '')}".replace(".", ","),
                "Antal rum": str(len(rooms_of(zone))),
                "Namn": zone.Name or "",
            }
        )
    return sorted(rows, key=lambda r: r["Lägenhetsnummer"])
