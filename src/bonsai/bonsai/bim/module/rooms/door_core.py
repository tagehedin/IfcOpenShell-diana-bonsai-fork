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

"""Door and window data from the model: From/To room, door hand (H/V) and door numbers.

diana-bonsai-fork bolt-on (audit 2612 proposal 10). Works on the IFC file alone (no bpy). All
geometry is in IFC world coordinates (metres), so Bonsai's false origin never enters.

From and To room
    The rooms on the two sides of the door's wall: test points a little outside the opening
    element (the hole), in front of and behind the door. "Till rum" is the room the door opens
    into (its swing side), "Från rum" the other one. The swing side is the door's local +Y, as
    the IFC standard defines it and as Bonsai draws its doors. Sliding and folding doors have no
    swing side; for them (and for windows) the same +Y convention gives Till rum.

Door hand (Hängning)
    Swedish practice (as DIN 107): stand on the side the door opens towards, so that the door
    opens towards you. Hinges on your right = högerhängd "H", on your left = vänsterhängd "V".
    It is computed from geometry, not from flags: the hinge side comes from the door's
    OperationType (IFC: SINGLE_SWING_LEFT has its hinges on the left "as viewed in the direction
    of the positive y-axis", i.e. from the side it does NOT open towards), turned into world
    directions with the door's real placement. So the result is the same however the door got
    there: Bonsai's Flip (bim.flip_fill turns the door 180°: the same door on the other face, same
    hand, From/To swap), a wall flip (doors do not move), Bonsai's faux mirror and Blocks mirror
    (they turn, never mirror), or a truly mirrored placement from another program (hand changes).
    Consequence worth knowing: an IFC SINGLE_SWING_LEFT door is "H" in Swedish practice.

Door numbers (IfcDoor.Tag)
    As A-Sidan's Revit tool Dörrnummer: the room number plus a letter, 1012-A, 1012-B …, in
    clockwise order around the room's centre starting from north (project +Y); a room with only
    one door gives the door just the room number. The room a door belongs to is, by default, the
    one that is not a communication space (corridor, stair, hall …); if both or neither are, the
    room it opens into. Numbers are kept when they still fit; numbers typed by hand (or from
    another program) are kept and reserved unless the user asks to replace them.

Where it is stored
    IfcDoor.Tag: the door number.
    Pset AS_Dörr: Dörrnummer (the number this tool wrote, so that a hand-typed Tag can be told
    apart), Från rum, Till rum (room numbers), Hängning (H/V, empty when the door has no hand).
    Pset AS_Fönster on windows: Från rum, Till rum.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

import ifcopenshell
import ifcopenshell.api.attribute
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import numpy as np
import shapely

from bonsai.bim.module.rooms import rooms_core as rc

PSET_DOOR = "AS_Dörr"
PSET_WINDOW = "AS_Fönster"

RIGHT, LEFT = "H", "V"  # Swedish: högerhängd / vänsterhängd
# the project's own rule for H/V, in PSET_DOOR on IfcProject so that it follows the file
HAND_SIDE = "Hängning sedd från"
HINGE_SIDE, OTHER_SIDE = "Gångjärnssidan", "Motsatt sida"

# Words that make a room a communication space (A-Sidan's Revit tool, editable there). A room
# counts when its name or function *contains* a word; É compares as E.
COMMUNICATION_WORDS = (
    "KORRIDOR",
    "TRAPPHUS",
    "TRAPPA",
    "HALL",
    "ENTRE",
    "PASSAGE",
    "LOFTGANG",
    "KOMMUNIKATION",
    "HISS",
    "SLUSS",
)

FORMATS = {
    "DASH_LETTER": "1012-A, 1012-B",
    "DOT_NUMBER": "1012.1, 1012.2",
    "LETTER": "1012A, 1012B",
}

# How far beyond the hole the rooms are looked for (m): catches rooms whose outline stops short of
# the wall (a lining, a gap at the skirting).
PROBE_MARGIN = 0.5
ROOM_TOLERANCE = 0.02  # m

# Door operation types: the hinge side as IFC defines it (viewed in the direction of +Y).
HINGE_LEFT_TYPES = ("SINGLE_SWING_LEFT", "DOUBLE_SWING_LEFT")
HINGE_RIGHT_TYPES = ("SINGLE_SWING_RIGHT", "DOUBLE_SWING_RIGHT")
NO_HAND_TYPES = (
    "DOUBLE_DOOR_SINGLE_SWING",
    "DOUBLE_DOOR_DOUBLE_SWING",
    "DOUBLE_DOOR_SINGLE_SWING_OPPOSITE_LEFT",
    "DOUBLE_DOOR_SINGLE_SWING_OPPOSITE_RIGHT",
    "SLIDING_TO_LEFT",
    "SLIDING_TO_RIGHT",
    "DOUBLE_DOOR_SLIDING",
    "FOLDING_TO_LEFT",
    "FOLDING_TO_RIGHT",
    "DOUBLE_DOOR_FOLDING",
    "REVOLVING",
    "REVOLVING_HORIZONTAL",
    "REVOLVING_VERTICAL",
    "ROLLINGUP",
    "SWING_FIXED_LEFT",
    "SWING_FIXED_RIGHT",
    "LIFTING_HORIZONTAL",
    "LIFTING_VERTICAL",
)


# ---------------------------------------------------------------- reading the door


def operation_type(door: ifcopenshell.entity_instance) -> str:
    """The door's operation type: from its type (IfcDoorType / IFC2X3 IfcDoorStyle), else its own."""
    element_type = ifcopenshell.util.element.get_type(door)
    value = getattr(element_type, "OperationType", None) if element_type is not None else None
    if not value or value == "NOTDEFINED":
        value = getattr(door, "OperationType", None) or value
    return value or "NOTDEFINED"


def hand_from_axes(x_axis, y_axis, op_type: str) -> Optional[str]:
    """Swedish hand (H/V) from the door's world X/Y axes and its operation type, or None.

    :param x_axis: the door's local X axis in world coordinates (only X and Y are used).
    :param y_axis: the door's local Y axis in world coordinates: the side the door opens towards.
    """
    if op_type in HINGE_LEFT_TYPES:
        hinge = -np.asarray(x_axis[:2], dtype=float)
    elif op_type in HINGE_RIGHT_TYPES:
        hinge = np.asarray(x_axis[:2], dtype=float)
    else:
        return None
    opens = np.asarray(y_axis[:2], dtype=float)
    # Standing on the opening side, you look against the opening direction. Your right-hand
    # direction is (look × up) = (-opens) × Z = (-oy, ox).
    right = np.array([-opens[1], opens[0]])
    side = float(np.dot(hinge, right))
    if abs(side) < 1e-9:
        return None
    return RIGHT if side > 0 else LEFT


def body_mapping(element: ifcopenshell.entity_instance):
    """The transformation of the type's shape when the body is a mapped item (identity otherwise).

    Another program may mirror a door through this transformation (a negative scale) instead of
    using another door type; the hand must then follow the mirror.
    """
    body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    items = list(body.Items) if body is not None else []
    if len(items) == 1 and items[0].is_a("IfcMappedItem"):
        try:
            return ifcopenshell.util.placement.get_mappeditem_transformation(items[0])
        except Exception:
            return None
    return None


def world_axes(element: ifcopenshell.entity_instance):
    """The element's world X and Y axes (unit vectors) from its placement and mapped body."""
    if not element.ObjectPlacement:
        return None, None
    m = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)
    mapping = body_mapping(element)
    if mapping is not None:
        m = m @ mapping
    x, y = m[:3, 0], m[:3, 1]
    nx, ny = np.linalg.norm(x[:2]), np.linalg.norm(y[:2])
    if nx < 1e-9 or ny < 1e-9:
        return None, None
    return x / np.linalg.norm(x), y / np.linalg.norm(y)


def hand_side(ifc_file: ifcopenshell.file) -> str:
    """From which side H and V are read in this project (Martin 2026-12-23: a setting)."""
    projects = ifc_file.by_type("IfcProject")
    value = ifcopenshell.util.element.get_pset(projects[0], PSET_DOOR, HAND_SIDE) if projects else None
    return OTHER_SIDE if value == OTHER_SIDE else HINGE_SIDE


def set_hand_side(ifc_file: ifcopenshell.file, side: str) -> None:
    project = ifc_file.by_type("IfcProject")[0]
    data = ifcopenshell.util.element.get_pset(project, PSET_DOOR)
    pset = (
        ifc_file.by_id(data["id"])
        if data
        else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET_DOOR)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={HAND_SIDE: side})


def seen_from(side: str, hand: Optional[str]) -> Optional[str]:
    """The hand read from that side; hand: as read from the hinge side."""
    return {RIGHT: LEFT, LEFT: RIGHT}.get(hand) if side == OTHER_SIDE else hand


def door_hand(door: ifcopenshell.entity_instance, side: Optional[str] = None) -> Optional[str]:
    """side: the open project's rule, for a door of a linked file. Default: the rule of the door's own file."""
    x, y = world_axes(door)
    if x is None:
        return None
    return seen_from(side or hand_side(door.file), hand_from_axes(x, y, operation_type(door)))


def has_hand(op_type: str) -> bool:
    return op_type in HINGE_LEFT_TYPES or op_type in HINGE_RIGHT_TYPES


# ---------------------------------------------------------------- rooms on each side


@dataclass
class Room:
    space: ifcopenshell.entity_instance
    outline: shapely.Polygon
    zone: shapely.Polygon
    centre: tuple[float, float]

    @property
    def number(self) -> str:
        return (self.space.Name or "").strip()

    @property
    def label(self) -> str:
        return " ".join(x for x in (self.space.Name, self.space.LongName) if x) or f"Room #{self.space.id()}"


def make_rooms(space_footprints: dict) -> list[Room]:
    """:param space_footprints: space -> (outline or None, base_z), as rooms_core.footprint gives."""
    rooms = []
    for space, (outline, _base) in space_footprints.items():
        if outline is None or outline.is_empty:
            continue
        minx, miny, maxx, maxy = outline.bounds
        rooms.append(Room(space, outline, outline.buffer(ROOM_TOLERANCE), ((minx + maxx) / 2, (miny + maxy) / 2)))
    return rooms


def room_at(rooms: list[Room], x: float, y: float) -> Optional[Room]:
    point = shapely.Point(x, y)
    hits = [r for r in rooms if r.zone.contains(point)]
    if not hits:
        return None
    # Overlapping rooms (should not happen): the one whose real outline holds the point.
    inside = [r for r in hits if r.outline.contains(point)]
    return (inside or hits)[0]


@dataclass
class Placed:
    """Where a door or window sits: centre of its hole and the extent of the hole across the wall."""

    centre: np.ndarray  # (x, y), metres
    y_dir: np.ndarray  # unit (x, y): the element's local +Y in plan
    behind: float  # distance from centre to the hole's face on the -Y side
    front: float  # distance from centre to the hole's face on the +Y side


def placed_from_hull(hull, y_axis) -> Optional[Placed]:
    if hull is None or hull.is_empty or y_axis is None:
        return None
    y_dir = np.asarray(y_axis[:2], dtype=float)
    y_dir = y_dir / np.linalg.norm(y_dir)
    c = hull.centroid
    centre = np.array([c.x, c.y])
    coords = np.asarray(hull.exterior.coords if hull.geom_type == "Polygon" else hull.coords)[:, :2]
    along = (coords - centre) @ y_dir
    return Placed(centre, y_dir, float(-along.min()), float(along.max()))


def sides(placed: Placed, rooms: list[Room]) -> tuple[Optional[Room], Optional[Room]]:
    """(room on the -Y side, room on the +Y side).

    Walks across the wall along the door's Y axis, through the middle of the hole, in 5 cm steps
    and takes the first room on each side of the wall. The hole itself can be much deeper than
    the wall (Bonsai cuts door holes 1.2 m deep), so testing just outside the hole could jump
    over a small room such as a wardrobe.
    """
    step = 0.05
    ts = np.arange(-(placed.behind + PROBE_MARGIN), placed.front + PROBE_MARGIN + step / 2, step)
    xs = placed.centre[0] + ts * placed.y_dir[0]
    ys = placed.centre[1] + ts * placed.y_dir[1]
    hit: list[Optional[Room]] = [None] * len(ts)
    box = shapely.LineString([(xs[0], ys[0]), (xs[-1], ys[-1])])
    for room in rooms:
        if not room.zone.intersects(box):
            continue
        inside = shapely.contains_xy(room.zone, xs, ys)
        for i in np.nonzero(inside)[0]:
            # The first room listed wins (the door's own storey comes first), unless only the
            # tolerance zone of that room holds the point and this room's real outline does.
            if hit[i] is None or (
                not hit[i].outline.contains(shapely.Point(xs[i], ys[i]))
                and room.outline.contains(shapely.Point(xs[i], ys[i]))
            ):
                hit[i] = room
    gaps = [i for i in range(len(ts)) if hit[i] is None]
    if not gaps:
        middle = hit[int(np.argmin(np.abs(ts)))]
        return middle, middle
    # The wall: the room-free sample nearest the middle of the hole.
    gap = min(gaps, key=lambda i: abs(ts[i]))
    back = next((hit[i] for i in range(gap, -1, -1) if hit[i] is not None), None)
    front = next((hit[i] for i in range(gap, len(ts)) if hit[i] is not None), None)
    return back, front


# ---------------------------------------------------------------- per-element result


@dataclass
class ElementData:
    element: ifcopenshell.entity_instance
    kind: str  # "door" / "window"
    placed: Optional[Placed] = None
    from_room: Optional[Room] = None
    to_room: Optional[Room] = None
    op_type: str = ""
    hand: Optional[str] = None
    owner: Optional[Room] = None  # the room whose number the door gets
    owner_reason: str = ""
    problems: list[str] = field(default_factory=list)
    old_number: str = ""
    new_number: Optional[str] = None  # None = Tag left as it is
    number_status: str = ""  # NEW, KEPT, TYPED, NONE

    @property
    def label(self) -> str:
        e = self.element
        name = e.Name or e.is_a()[3:]
        return f"{name} {e.Tag}" if e.Tag else name


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").upper())
    return "".join(c for c in text if not unicodedata.combining(c))


def is_communication(room: Room) -> bool:
    function = ifcopenshell.util.element.get_pset(room.space, rc.PSET_ROOM, "Rumsfunktion") or ""
    text = normalise(f"{room.space.LongName or ''} {function}")
    return any(word in text for word in COMMUNICATION_WORDS)


def has_number(room: Optional[Room]) -> bool:
    return room is not None and bool(room.number) and room.number not in ("Space", "Rum", "Room")


def choose_owner(data: ElementData, rule: str) -> None:
    """The room whose number the door gets. rule: NOT_COMMUNICATION (default), TO_ROOM, FROM_ROOM."""
    a, b = data.to_room, data.from_room
    if a is None and b is None:
        return
    if a is None or b is None:
        data.owner = a or b
        data.owner_reason = "the only room beside it"
        return
    if a.space == b.space:
        return
    if rule == "FROM_ROOM":
        data.owner, data.owner_reason = b, "the room it opens from"
        return
    if rule == "NOT_COMMUNICATION":
        ca, cb = is_communication(a), is_communication(b)
        if ca != cb:
            data.owner = b if ca else a
            data.owner_reason = "the room that is not a corridor, hall or stair"
            return
    data.owner, data.owner_reason = a, "the room it opens into"


def analyse(
    element: ifcopenshell.entity_instance, hull, rooms: list[Room], rule: str = "NOT_COMMUNICATION"
) -> ElementData:
    """From/To room, hand and owning room of one door or window.

    :param hull: XY outline of its hole (opening element) or, without one, of the element itself.
    """
    kind = "door" if element.is_a("IfcDoor") else "window"
    data = ElementData(element, kind, old_number=(element.Tag or "").strip())
    x_axis, y_axis = world_axes(element)
    data.placed = placed_from_hull(hull, y_axis)
    if kind == "door":
        data.op_type = operation_type(element)
        if x_axis is not None:
            data.hand = seen_from(hand_side(element.file), hand_from_axes(x_axis, y_axis, data.op_type))
        if has_hand(data.op_type) and data.hand is None:
            data.problems.append("Its hand could not be worked out from its placement.")
        elif not has_hand(data.op_type) and data.op_type not in NO_HAND_TYPES:
            data.problems.append(
                f"Its type does not say how it opens ({data.op_type}), so it gets no hand (H/V). "
                "Set the operation type on its door type."
            )
    if not rooms:
        data.problems.append("Its storey has no rooms. Place rooms (Place Rooms) first.")
        return data
    if data.placed is None:
        data.problems.append("It has no shape or placement to find its rooms from.")
        return data
    back, front = sides(data.placed, rooms)
    data.to_room, data.from_room = front, back
    if kind == "window" and front is None:
        # A window in an outer wall: Till rum is the room inside, whichever way it was placed.
        data.to_room, data.from_room = back, None
    if front is None and back is None:
        data.problems.append("There is no room on either side. Place rooms (Place Rooms) first.")
    elif front is not None and back is not None and front.space == back.space:
        data.problems.append(
            f"Both sides are in the same room ({front.label}). Is a room separation missing, or "
            "does the room wrap around the wall end?"
        )
    if kind == "door":
        choose_owner(data, rule)
    return data


# ---------------------------------------------------------------- numbering


def letters(n: int) -> str:
    """1 -> A, 26 -> Z, 27 -> AA."""
    text = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        text = chr(ord("A") + r) + text
    return text


def suffix_number(room_number: str, index: int, fmt: str) -> str:
    if fmt == "DOT_NUMBER":
        return f"{room_number}.{index}"
    if fmt == "LETTER":
        return f"{room_number}{letters(index)}"
    return f"{room_number}-{letters(index)}"


def suffix_index(room_number: str, tag: str, fmt: str) -> Optional[int]:
    """The running index of tag in room_number's series in this format, or None."""
    escaped = re.escape(room_number)
    if fmt == "DOT_NUMBER":
        m = re.fullmatch(rf"{escaped}\.(\d+)", tag)
        return int(m.group(1)) if m and int(m.group(1)) > 0 else None
    sep = "" if fmt == "LETTER" else "-"
    m = re.fullmatch(rf"{escaped}{re.escape(sep)}([A-Z]+)", tag)
    if not m:
        return None
    n = 0
    for c in m.group(1):
        n = n * 26 + (ord(c) - ord("A") + 1)
    return n


def clockwise_key(room: Room, placed: Placed) -> tuple[float, float]:
    """Clockwise angle from north (project +Y) around the room's centre, then distance."""
    dx = float(placed.centre[0] - room.centre[0])
    dy = float(placed.centre[1] - room.centre[1])
    angle = math.atan2(dx, dy) % (2 * math.pi)
    return (round(angle, 6), math.hypot(dx, dy))


def written_by_tool(door: ifcopenshell.entity_instance) -> str:
    return ifcopenshell.util.element.get_pset(door, PSET_DOOR, "Dörrnummer", should_inherit=False) or ""


def is_free_tag(tag: str) -> bool:
    """An empty Tag, a bare number (Revit's element id in exported models) or a mark after the type (YDS9-1-2, given
    by itself when a door is placed) is not a door number."""
    from bonsai.bim.module.littera.instances import is_own_mark

    return not tag or tag.isdigit() or is_own_mark(tag)


def plan_door_numbers(
    doors: list[ElementData],
    all_tags: dict,
    fmt: str = "DASH_LETTER",
    lone_without_suffix: bool = True,
    renumber_all: bool = False,
    replace_typed: bool = False,
) -> None:
    """Fill in new_number and number_status on each door.

    :param all_tags: element -> current Tag for every door in the project (also the ones not
        numbered in this run), to keep numbers unique.
    """
    candidates = []
    for d in doors:
        tag = d.old_number
        ours = bool(tag) and tag == written_by_tool(d.element)
        if tag and not ours and not is_free_tag(tag) and not replace_typed:
            d.number_status = "TYPED"
            continue
        if d.owner is None or not has_number(d.owner):
            d.number_status = "NONE"
            if d.owner is not None:
                d.problems.append(f"Its room ({d.owner.label}) has no number. Run Number Rooms first.")
            continue
        candidates.append(d)

    by_room: dict[str, list[ElementData]] = {}
    for d in candidates:
        by_room.setdefault(d.owner.number, []).append(d)

    # Numbers held by doors that are not renumbered here are reserved.
    renumbered = {d.element for d in candidates}
    taken = {tag for element, tag in all_tags.items() if element not in renumbered and tag and not is_free_tag(tag)}

    for room_number, group in by_room.items():
        group.sort(key=lambda d: clockwise_key(d.owner, d.placed))
        reserved_in_series = {i for i in (suffix_index(room_number, t, fmt) for t in taken) if i is not None}
        lone = lone_without_suffix and len(group) == 1 and room_number not in taken and not reserved_in_series
        if lone:
            d = group[0]
            d.new_number = room_number
            d.number_status = "KEPT" if d.old_number == room_number else "NEW"
            taken.add(room_number)
            continue
        kept = {}
        if not renumber_all:
            seen = {}
            for d in group:
                i = suffix_index(room_number, d.old_number, fmt)
                if i is not None and i not in reserved_in_series:
                    seen.setdefault(i, []).append(d)
            for i, ds in seen.items():
                if len(ds) == 1:
                    kept[id(ds[0])] = i
        used = reserved_in_series | set(kept.values())
        serial = 1
        for d in group:
            if id(d) in kept:
                d.new_number = d.old_number
                d.number_status = "KEPT"
                continue
            while serial in used:
                serial += 1
            used.add(serial)
            d.new_number = suffix_number(room_number, serial, fmt)
            d.number_status = "KEPT" if d.new_number == d.old_number else "NEW"
        for d in group:
            taken.add(d.new_number)


def duplicates(tags: dict) -> dict:
    """tag -> [elements] for door numbers used more than once (bare numbers ignored)."""
    seen: dict[str, list] = {}
    for element, tag in tags.items():
        if tag and not is_free_tag(tag):
            seen.setdefault(tag, []).append(element)
    return {t: es for t, es in seen.items() if len(es) > 1}


# ---------------------------------------------------------------- writing


def _set_pset(ifc_file, element, name: str, properties: dict) -> bool:
    """Write properties; returns True when something changed. Empty values remove the property."""
    current = ifcopenshell.util.element.get_pset(element, name, should_inherit=False) or {}
    wanted = {k: (v if v else None) for k, v in properties.items()}
    if all(current.get(k) == v for k, v in wanted.items()):
        return False
    if not current:
        if not any(wanted.values()):
            return False
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=name)
    else:
        pset = ifc_file.by_id(current["id"])
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=wanted, should_purge=True)
    return True


def write(ifc_file: ifcopenshell.file, data: ElementData) -> bool:
    """Store the result in the IFC. Returns True when anything changed."""
    changed = False
    to_number = data.to_room.number if data.to_room else ""
    from_number = data.from_room.number if data.from_room else ""
    if data.kind == "window":
        return _set_pset(ifc_file, data.element, PSET_WINDOW, {"Från rum": from_number, "Till rum": to_number})
    if data.new_number is not None and data.new_number != (data.element.Tag or ""):
        ifcopenshell.api.attribute.edit_attributes(ifc_file, product=data.element, attributes={"Tag": data.new_number})
        changed = True
    props = {"Från rum": from_number, "Till rum": to_number, "Hängning": data.hand or ""}
    if data.new_number is not None:
        props["Dörrnummer"] = data.new_number
    changed |= _set_pset(ifc_file, data.element, PSET_DOOR, props)
    return changed
