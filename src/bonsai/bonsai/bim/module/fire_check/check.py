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
"""The rules held against the model. Reads a Building (read.py), writes nothing: the operator does that.

A check of the drawing for an architect, never an approval. What only a fire engineer can decide stands in ENGINEER."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import shapely

from bonsai.bim.module.analysis.answer import Answer, Row
from bonsai.bim.module.fire_check import compartments as cp
from bonsai.bim.module.fire_check import rules, walking
from bonsai.bim.module.fire_check.read import Building, Hole, Room

CLOSE = 0.9  # over this share of a limit the answer is "close"
ENGINEER = (
    (
        "Whether this is enough",
        "This is a check of the drawing, not an approval and not a brandskyddsdokumentation (1 kap. 20 §)",
    ),
    (
        "Other solutions than these rules",
        "Also everything in building class 0 or occupancy class 0: analytical design (1 kap. 12 §)",
    ),
    (
        "Fire load and load-bearing",
        "How much there is to burn, and whether the structure really has its R class (3 kap.)",
    ),
    (
        "Stairwells and the fire brigade's way in",
        "Whether they meet Tr1 or Tr2, smoke vents, dry risers, fire lifts (2 kap. 23-24 §§, 8 kap.)",
    ),
    ("Help out through windows", "Whether the fire brigade has the time and the equipment (7 kap. 15 §)"),
    (
        "Facades, attics, eaves, shafts and ducts",
        "How fire is kept from passing the compartments there; windows at an angle or facing each other (5 kap. 32-48 §§)",
    ),
    ("Sprinklers, alarms, and those who cannot use stairs", "7 kap. 31-32 and 43-48 §§"),
)


@dataclass
class Settings:
    use: str = "3A"
    house: bool = False
    """One- or two-family house (detached, or a terraced house in its own building)."""
    above: int = 0
    below: int = -1
    """Storeys above and below ground; 0 and -1: from the model."""
    persons: int = 0
    """In the largest activity; 0: not known."""
    sprinkler: bool = False
    rescue: bool = False
    """The fire brigade can help through windows."""
    stair: str = ""
    """"" ordinary, "Tr2", "Tr1"."""


@dataclass
class RoomResult:
    way: walking.Way
    text: str = ""
    state: str = "FACT"
    exit: Hole | None = None
    line: list = field(default_factory=list)
    """[(storey or None, [(x, y, z), ...])] from the room to the exit."""


@dataclass
class Demand:
    item: object
    text: str
    """What is needed: "EI60", "EI2 30-S200"."""
    minutes: int
    insulated: bool
    state: str
    note: str
    cells: str
    group: str = ""


@dataclass
class WindowResult:
    hole: Hole
    way: str
    sure: bool
    note: str
    above_ground: float
    width: float
    height: float
    sill: float


@dataclass
class Result:
    br: int
    br_why: str
    above: int
    below: int
    footprint: float
    building: Building
    settings: Settings
    rooms: dict[Room, RoomResult] = field(default_factory=dict)
    walls: list[Demand] = field(default_factory=list)
    doors: list[Demand] = field(default_factory=list)
    floors: list[Demand] = field(default_factory=list)
    windows: list[WindowResult] = field(default_factory=list)
    answer: Answer | None = None


def metres(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f} m"


def _windows(count: int) -> str:
    return "One window is" if count == 1 else f"{count} windows are"


def _worst(states) -> str:
    order = ("FACT", "OK", "CLOSE", "MISSING", "BAD")
    return max(states, key=order.index, default="FACT")


def _held(value: float, limit: float) -> str:
    return "BAD" if value > limit + 1e-6 else "CLOSE" if value > CLOSE * limit else "OK"


def _some(names: list[str], most: int = 3) -> str:
    names = list(dict.fromkeys(names))
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def run(building: Building, settings: Settings) -> Result:
    above, below = building.storeys()
    empty = building.top_is_empty()
    n_above = settings.above or max(len(above) - (1 if empty and len(above) > 1 else 0), 1)
    n_below = settings.below if settings.below >= 0 else len(below)
    bodies = building.bodies()
    footprint = max((b.area for b in bodies), default=0.0)
    br, why = rules.building_class(n_above, n_below, footprint, settings.house)
    result = Result(br, why, n_above, n_below, footprint, building, settings)
    rows, left_out = [], []
    rows += _class_rows(result, bool(settings.above), empty)
    _walls(result)
    _doors(result)
    _slabs(result)
    rows += _boundary_rows(result)
    result.windows = [w for h in building.holes if (w := _window(result, h))]
    rows += _gather(_ways(result))
    rows += _facade_rows(result)
    rows += _neighbour_rows(result, bodies)
    rows += _reminders(result)
    left_out += _left_out(result)
    result.answer = _answer(result, rows, left_out)
    return result


# --- building


def _class_rows(result: Result, typed: bool, empty: bool) -> list[Row]:
    s, group = result.settings, "Building"
    if result.br == 0:
        return [Row("Building class", "Br 0", "MISSING", f"{result.br_why}: the simple rules do not hold, a fire engineer has to design it", group=group)]  # fmt: skip
    where = "typed in" if typed else "counted in the model" + (", the top storey left out because nobody stays there" if empty else "")  # fmt: skip
    rows = [
        Row(
            "Building class",
            f"Br {result.br}",
            "FACT",
            f"{result.br_why[0].upper()}{result.br_why[1:]} (storeys {where}). BFS 2024:7 2 kap. 5-8 §§",
            group=group,
        ),  # fmt: skip
        Row("Occupancy class", f"Vk {s.use}", "FACT", f"{rules.USES[s.use][0]}. 2 kap. 10-20 §§", group=group),
    ]
    r = rules.bearing_r(result.br, result.above, s.use)
    note = "Main load-bearing system, 3 kap. 9-17 §§."
    if result.above > 4 and result.br == 1:
        note += " Floors R 60 up to eight storeys."
    if any(d.minutes >= 60 for d in result.walls + result.floors) and (r or 0) < 60 or (s.use in rules.SLEEPING and len(_homes(result)) > 1 and (r or 0) < 60):  # fmt: skip
        note += " What carries an EI 60 boundary has to stand as long: R 60 there (3 kap. 8 §)."
    rows.append(Row("Load-bearing structure", f"R {r}" if r else "No class", "FACT", note, group=group))
    kind = rules.stairwell(result.above)
    if kind:
        ok = s.stair == kind or s.stair == "Tr1"
        rows.append(Row("Stairwell", kind, "OK" if ok else "BAD", f"Needed above {8 if kind == 'Tr2' else 16} storeys, 5 kap. 40 §", group=group))  # fmt: skip
    return rows


def _homes(result: Result) -> list[cp.Cell]:
    return [c for c in result.building.cells if c.kind == cp.HOME]


# --- walls, doors and floors between compartments


def ei_between(result: Result, a: cp.Cell, b: cp.Cell) -> int:
    s = result.settings
    garage = s.house and {a.kind, b.kind} == {cp.HOME, cp.GARAGE} and len(_homes(result)) == 1
    return rules.compartment_ei(result.br or 1, a.use if a.kind != cp.ESCAPE else "", b.use if b.kind != cp.ESCAPE else "", garage)  # fmt: skip


def _judge(item, minutes: int, insulated: bool, is_wall: bool) -> tuple[str, str]:
    """(state, what to do). On a wall the value on the wall itself is the demand at that place (cad2/fire_lines.py) and the value on its type is
    what it can do. On a door the value on the door goes before its type's: a door is ordered with its class."""
    own, kind = item.own_class(), item.type_class()
    if is_wall:
        can = rules.manages(kind, minutes, insulated)
        if can is False:
            return "BAD", f"The type manages {kind}: choose a type that manages it"
        asked = rules.manages(own, minutes, insulated)
        if asked is False:
            return "BAD", f"The wall asks for {own}, too little" if own else ""
        if can is None:
            return "MISSING", "The type does not say what it manages" + ("" if asked else ", and the demand is not written on the wall")  # fmt: skip
        return ("OK", "") if asked else ("CLOSE", "The type manages it, but the demand is not written on the wall")
    can = rules.manages(own or kind, minutes, insulated)
    if can is None:
        return "MISSING", "The door does not say its fire class"
    return ("OK", "") if can else ("BAD", f"The door says {own or kind}")


def _walls(result: Result) -> None:
    cells = result.building.cells
    for wall in result.building.walls:
        if not wall.between:
            continue
        ei, pair = max((ei_between(result, cells[a], cells[b]), (a, b)) for a, b in wall.between)
        state, note = _judge(wall, ei, True, True)
        names = " / ".join(cells[k].name for k in pair)
        result.walls.append(Demand(wall, f"EI{ei}", ei, True, state, note, names))


def _doors(result: Result) -> None:
    for hole in result.building.holes:
        if hole.kind == "window" or None in hole.rooms or hole.rooms[0].cell is hole.rooms[1].cell:
            continue
        a, b = hole.rooms[0].cell, hole.rooms[1].cell
        ei, names = ei_between(result, a, b), f"{a.name} / {b.name}"
        if hole.kind == "opening":
            result.doors.append(Demand(hole, f"EI{ei}", ei, True, "BAD", "An opening with nothing in it between two compartments", names))  # fmt: skip
            continue
        kinds = {a.kind, b.kind}
        stair = any(cp.is_stair(r.info) for r in hole.rooms if r.cell.kind == cp.ESCAPE)
        demand = rules.door_demand(ei, cp.ESCAPE in kinds, kinds == {cp.ESCAPE}, stair, cp.HOME in kinds and cp.GARAGE not in kinds)  # fmt: skip
        state, note = _judge(hole, demand.minutes, demand.insulated, False)
        result.doors.append(Demand(hole, demand.text, demand.minutes, demand.insulated, state, note, names))


def _slabs(result: Result) -> None:
    worst: dict = {}
    cells = result.building.cells
    for slab, (a, b) in result.building.floors:
        ei = ei_between(result, cells[a], cells[b])
        if id(slab) not in worst or ei > worst[id(slab)][1]:
            worst[id(slab)] = slab, ei, f"{cells[a].name} / {cells[b].name}"
    for slab, ei, names in worst.values():
        can = rules.manages(slab.type_class() or slab.own_class(), ei)
        state = "MISSING" if can is None else "OK" if can else "BAD"
        note = {"MISSING": "The floor does not say its fire class", "BAD": f"The floor says {slab.type_class() or slab.own_class()}"}.get(state, "")  # fmt: skip
        result.floors.append(Demand(slab, f"EI{ei}", ei, True, state, note, names))


def _boundary_rows(result: Result) -> list[Row]:
    group, rows, cells = "Fire compartments", [], result.building.cells
    by_kind: dict[str, list] = {}
    for c in cells:
        by_kind.setdefault(c.kind, []).append(c)
    words = {cp.HOME: "dwellings", cp.ACTIVITY: "activities", cp.ESCAPE: "escape routes", cp.GARAGE: "garages", cp.SHAFT: "shafts", cp.OTHER: "common rooms"}  # fmt: skip
    if cells:
        said = sum(c.given for c in cells)
        note = ", ".join(f"{len(v)} {words[k] if len(v) > 1 else words[k][:-3] + 'y' if words[k].endswith('ies') else words[k][:-1]}" for k, v in by_kind.items()) + ". 5 kap. 25-26 §§. " + (f"{said} of them are given in the model, the rest are a proposal" if said else "A proposal from the rooms' names and apartments")  # fmt: skip
        rows.append(Row("Compartments", str(len(cells)), "FACT", note, [r.guid for r in result.building.rooms], group))
    for what, demands in (("Walls", result.walls), ("Doors", result.doors), ("Floors", result.floors)):
        found: dict = {}
        for d in demands:
            found.setdefault((d.text, d.state, d.note), []).append(d)
        for (text, state, note), those in sorted(found.items(), key=lambda f: (("BAD", "MISSING", "CLOSE", "OK").index(f[0][1]), f[0][0])):  # fmt: skip
            where = _some([d.cells for d in those], 2)
            rule = "5 kap. 43-45 §§" if what == "Doors" else "5 kap. 28-30 §§"
            rows.append(Row(f"{what} that need {_spaced(text)}", str(len(those)), state, ". ".join(t for t in (note, f"{where} ({rule})") if t), [d.item.guid for d in those], group))  # fmt: skip
    gaps = result.building.open_between
    if len(cells) > 1 and not result.building.walls:
        rows.append(Row("Walls", "None", "MISSING", "There are no walls in the model yet: only the rooms were read", group=group))  # fmt: skip
    elif len(gaps) > 3:
        names = _some([f"{cells[a].name} / {cells[b].name}" for a, b in gaps])
        ids = list(dict.fromkeys(r.guid for _size, *rooms in gaps.values() for r in rooms))
        rows.append(Row("No wall between compartments", f"{len(gaps)} places", "BAD", names, ids, group))
    else:
        for (a, b), (size, first, second) in gaps.items():
            rows.append(Row("No wall between compartments", metres(size), "BAD", f"{cells[a].name} / {cells[b].name}: {first.label} and {second.label}", [first.guid, second.guid], group))  # fmt: skip
    for c in cells:
        if c.kind in (cp.ACTIVITY, cp.OTHER, cp.GARAGE) and len(c.levels) > rules.n("cell_storeys"):
            rows.append(Row(c.name, f"{len(c.levels)} storeys", "BAD", "A compartment has at most two storeys, 5 kap. 24 §", [r.guid for r in c.rooms], group))  # fmt: skip
        if c.kind != cp.ESCAPE and c.area > rules.n("cell_area") and not result.settings.sprinkler:
            rows.append(Row(c.name, f"{c.area:.0f} m²", "BAD", "More than 1250 m² has to be a fire section or have sprinklers, 5 kap. 27 § (fire load 250-800 MJ/m²)", [r.guid for r in c.rooms], group))  # fmt: skip
    return rows


def _spaced(text: str) -> str:
    return text.replace("EI", "EI ", 1) if text[2:].isdigit() else text


# --- windows


def _window(result: Result, hole: Hole) -> WindowResult | None:
    """A window, or a door to a balcony, as a way out."""
    if hole.kind == "opening" or not hole.outside or hole.room is None or hole.room.cell.kind == cp.ESCAPE:
        return None
    if hole.kind == "door" and result.building.leads_out(hole):
        return None
    room, use = hole.room, hole.room.cell.use
    ground, _known = result.building.ground_at(*hole.out)
    width, height, fixed = hole.width, hole.high - hole.low, False
    if hole.kind == "window":
        across, up, fixed = hole.panes
        width, height = width / across, height / up
    sill = max(hole.low - room.low, 0.0)
    over = max(hole.low, room.low) - ground
    way, why = rules.window_height(over, use, result.br or 1, result.settings.rescue)
    size = rules.window_size(width, height, sill if hole.kind == "window" else 0.0)
    sure = size.sure
    if fixed:
        way, why, sure = "", "It can not be opened", True
    elif way and not size.holds:
        way, why = ("" if sure else way), "; ".join(size.faults)
    return WindowResult(hole, way, sure, why, over, width, height, sill)


# --- the way out


def _exits(result: Result, cell: cp.Cell) -> list[walking.Exit]:
    out = []
    for hole in result.building.holes:
        if hole.kind == "window":
            continue
        a, b = hole.rooms
        if hole.room is not None and (a is None or b is None):
            if hole.room.cell is cell and result.building.leads_out(hole):
                out.append(walking.Exit(hole, hole.room, hole.shape, None))
        elif a is not None and b is not None and a.cell is not b.cell and cell in (a.cell, b.cell):
            mine, other = (a, b) if a.cell is cell else (b, a)
            if other.cell.kind == cp.ESCAPE and hole.kind == "door":
                out.append(walking.Exit(hole, mine, hole.shape, other.cell.no))
    return out


def _plan(result: Result, cell: cp.Cell) -> walking.Plan:
    b, rooms = result.building, set(cell.rooms)
    areas = [walking.Area(r, r.outline, r.level) for r in cell.rooms]
    passages = []
    for h in b.holes:
        if h.kind != "window" and h.rooms[0] in rooms and h.rooms[1] in rooms:
            passages.append(walking.Passage(h.rooms[0], h.rooms[1], _through(h)))
    flights = []
    for stair in b.stairs:
        for (low, x, y, z), (high, x2, y2, z2) in zip(stair.landings, stair.landings[1:]):
            flights.append(walking.Flight((x, y), (x2, y2), low, high, z2 - z))
    return walking.Plan(areas, passages, flights, b.direction)


def _through(hole: Hole):
    """The way through the wall: as wide as the hole, and no longer than from room to room."""
    a, b = hole.rooms
    c = np.array(hole.shape.centroid.coords[0])
    reach = min(max(a.outline.distance(hole.shape.centroid), b.outline.distance(hole.shape.centroid)) + 0.1, 1.5)
    u, v = hole.along * hole.width / 2, hole.across * reach
    return shapely.Polygon([c - u - v, c + u - v, c + u + v, c - u + v])


def _ways(result: Result) -> list[Row]:
    rows = []
    for cell in result.building.cells:
        if cell.kind == cp.SHAFT:
            continue
        plan = _plan(result, cell)
        if cell.kind == cp.ESCAPE:
            rows += _inside_route(result, cell, plan)
        else:
            rows += _cell_way(result, cell, plan, rules.reach(cell.use, result.settings.sprinkler))
    return rows


def _gather(rows: list[Row], most: int = 3) -> list[Row]:
    """A house with a hundred flats gets one line for all that are alike, not a hundred."""
    found: dict = {}
    for r in rows:
        cell, _colon, rest = r.name.partition(": ")
        alike = None if r.state == "OK" or rest == "longest way" else (r.value, r.note)
        found.setdefault((r.group, r.state, rest if r.group == "Ways out" else bool(rest), alike), []).append((cell, r))
    out = []
    for (group, state, rest, alike), those in found.items():
        if len(those) <= most:
            out += [r for _cell, r in those]
            continue
        number = lambda r: float(r.value.split()[0]) if r.value.endswith(" m") else 0.0
        cell, worst = max(those, key=lambda c: number(c[1]))
        names = _some([c for c, _r in those])
        what = f"{len(those)} {'storeys' if rest is True else 'compartments'}" + (f": {rest}" if isinstance(rest, str) and rest else "")  # fmt: skip
        note = f"{names}. {worst.note}" if alike else f"{names}. The one with least to spare, {cell}: {worst.note}"
        value = f"up to {worst.value}" if number(worst) else worst.value if alike else ""
        out.append(Row(what, value, state, note, list(dict.fromkeys(i for _c, r in those for i in r.ids)), group))
    return out


def _line(result: Result, way: walking.Way) -> list:
    levels = sorted(way.points, reverse=True)
    out = []
    for level in levels:
        z = result.building.level_z[level]
        storey = next((r.storey for r in result.building.by_level[level] if r.storey is not None), None)
        out.append((storey, [(x, y, z) for x, y in way.points[level]]))
    return out


def _cell_way(result: Result, cell: cp.Cell, plan: walking.Plan, limit: rules.Reach) -> list[Row]:
    group = "Ways out"
    exits = _exits(result, cell)
    ids = [r.guid for r in cell.rooms]
    ways = plan.ways(exits, rules.n("independent"))
    windows = [w for w in result.windows if w.hole.room.cell is cell]
    good = [w for w in windows if w.way == "SELF"]
    unstayed = cell.kind == cp.GARAGE or all(r.info.function in cp.UNSTAYED for r in cell.rooms)
    if not exits:
        reason = "No door leads out of it to the open or to a stairwell. Is a door or a room missing, or does the ground lie elsewhere?"  # fmt: skip
        if _roomless(result.building):
            reason = "The way out passes storeys that have no rooms yet. Place rooms there"
        for r in cell.rooms:
            result.rooms[r] = RoomResult(ways[r], "no way out", "MISSING")
        return [Row(cell.name, "No way out found", "MISSING", reason, ids, group)]
    states, lost = [], []
    near_window = None
    for room in cell.rooms:
        way = ways[room]
        if not way.found:
            lost.append(room)
            result.rooms[room] = RoomResult(way, "no way out", "MISSING")
            continue
        state = _worst([_held(way.total, limit.total), _held(way.shared, limit.shared)])
        if state == "BAD" and good:  # 7 kap. 19 §: to a window, at most 15 m
            if near_window is None:
                near_window = plan.ways([walking.Exit(w.hole, w.hole.room, w.hole.shape) for w in good], 0.0)
            if near_window[room].total <= rules.n("to_window"):
                state = "CLOSE"
        result.rooms[room] = RoomResult(way, f"{way.total:.0f} m", state, way.exit, _line(result, way))
        states.append(state)
    found = [r for r in cell.rooms if ways[r].found]
    rows = []
    if found:
        far = max(found, key=lambda r: ways[r].total)
        shared = max(found, key=lambda r: ways[r].shared)
        old, old_limit = rules.old_distance(cell.use, ways[far].total, ways[far].shared, 0.0, _count_apart(exits) < 2)
        note = f"From {far.label}, at most {limit.total:.0f} m; the part with one way only {metres(ways[shared].shared)}, at most {limit.shared:.0f} m (7 kap. 19-22 §§). Older BBR: {old:.0f} of {old_limit:.0f} m"  # fmt: skip
        if limit.shared < ways[shared].shared and _worst(states) == "CLOSE":
            note += ". It holds only because an escape window is within 15 m"
        rows.append(Row(f"{cell.name}: longest way", metres(ways[far].total), _worst(states), note, [far.guid], group))
    if lost:
        rows.append(Row(f"{cell.name}: rooms with no way out", str(len(lost)), "MISSING", f"{_some([r.label for r in lost])}. A door or a stair is missing, or does not reach the room", [r.guid for r in lost], group))  # fmt: skip
    rows += _second_way(result, cell, exits, good, windows, unstayed)
    rows += _door_rows(result, cell, exits)
    return rows


def _count_apart(exits: list[walking.Exit]) -> int:
    """How many of the doors do not depend on each other."""
    kept: list[walking.Exit] = []
    for e in exits:
        if all((e.group is None or e.group != k.group) and (e.room.level != k.room.level or e.shape.centroid.distance(k.shape.centroid) >= rules.n("independent")) for k in kept):  # fmt: skip
            kept.append(e)
    return len(kept)


def _second_way(result: Result, cell: cp.Cell, exits, good, windows, unstayed: bool) -> list[Row]:
    """Are there two ways out, and one from every storey? 7 kap. 9-16 §§."""
    s, group, ids = result.settings, "Two ways out", [r.guid for r in cell.rooms]
    if unstayed:
        return []
    persons = s.persons if cell.kind == cp.ACTIVITY else 0
    need = rules.doors_needed(persons)
    apart = _count_apart(exits)
    to_open = [e for e in exits if e.group is None]
    routes = {e.group for e in exits if e.group is not None}
    rescue = [w for w in windows if w.way == "RESCUE"]
    sure = [w for w in good if w.sure]
    rows = []
    if apart >= need:
        state, value, note = "OK", f"{apart} doors", f"{need} are needed, at least 5 m apart (7 kap. 9 §)"
    elif need > 2:
        state, value, note = "BAD", f"{apart} doors", f"{need} doors are needed for {persons} persons (7 kap. 9 §)"
    elif to_open and rules.one_door_out(cell.use, persons):
        most = rules.n("one_door_sleeping" if cell.use in rules.KNOWS else "one_door_other")
        state = "OK" if cell.kind == cp.HOME or persons else "CLOSE"
        value, note = "1 door to the open", f"Enough for up to {most:.0f} persons (7 kap. 11 §)"
    elif routes and s.stair and rules.one_stair(cell.use, result.above, s.stair):
        state, value, note = "CLOSE", f"1 door to a {s.stair} stairwell", "Enough if the stairwell is built as one (2 kap. 23-24 §§, 7 kap. 11 §)"  # fmt: skip
    elif any(_route_doors(result, g) >= 2 for g in routes) and cell.use not in ("2B", "2C"):
        state, value, note = "CLOSE", "1 door to a shared route", "Enough if that route leads two independent ways out and is shut off from the stairs (7 kap. 12 §)"  # fmt: skip
    elif sure:
        state, value, note = "OK", "1 door and a window", f"{_windows(len(sure))} big enough and low enough (2 kap. 26 §, 7 kap. 13-14 §§)"  # fmt: skip
    elif good:
        state, value, note = "CLOSE", "1 door and a window", f"The window is on the limit: {good[0].note}. Measure the clear opening"  # fmt: skip
    elif rescue and cell.area <= rules.n("rescue_area"):
        state, value, note = "CLOSE", "1 door and the fire brigade", "Ask the fire brigade: at most 23 m up, 15 persons, 9 m from the house (7 kap. 15 §)"  # fmt: skip
    else:
        state, value = "BAD", "1 way out"
        note = "One more is needed: another stairwell, a Tr2 stairwell" + (", or a window for escape" if cell.use in rules.KNOWS else "") + " (7 kap. 9-15 §§)"  # fmt: skip
        if rescue:
            note = f"The fire brigade can only help from compartments of at most 200 m², this is {cell.area:.0f} (7 kap. 15 §)"  # fmt: skip
        elif windows and result.br == 1 and not s.rescue and any(w.above_ground <= 23 for w in windows):
            note += ". With the help of the fire brigade the windows may do: ask them, and tick it here"
    rows.append(Row(cell.name, value, state, note, ids, group))
    levels = sorted(cell.levels)
    for level in levels:  # 16 §: a way out from every storey
        rooms = [r for r in cell.rooms if r.level == level]
        area = sum(r.outline.area for r in rooms)
        if any(e.room.level == level for e in exits) or all(r.info.function in cp.UNSTAYED for r in rooms):
            continue
        if area <= rules.n("same_storey") and any(e.room.level in (level - 1, level + 1) for e in exits):
            continue
        here = [w for w in windows if w.hole.room.level == level]
        fine = [w for w in here if w.way]
        storey = next((r.storey.Name for r in rooms if r.storey is not None), "") or f"storey {level + 1}"
        name = f"{cell.name}: {storey}"
        if not here:
            rows.append(Row(name, "No way out", "BAD", "There must be a door out or an escape window on every storey over 25 m² (7 kap. 16 §)", [r.guid for r in rooms], group))  # fmt: skip
        elif not fine:
            rows.append(Row(name, "No escape window", "BAD", f"No window there will do: {_some([w.note for w in here], 2)} (7 kap. 16 §)", [w.hole.guid for w in here], group))  # fmt: skip
        else:
            sure_here = [w for w in fine if w.sure and w.way == "SELF"]
            best = min(fine, key=lambda w: (not w.sure, w.above_ground))
            note = f"{metres(best.above_ground)} above the ground" + ("" if result.building.has_terrain else " (the ground is a guess)") + ". The room must have a door that shuts (7 kap. 14, 16 §§)"  # fmt: skip
            if not sure_here:
                note = f"On the limit: {best.note}. " + note
            rows.append(Row(name, f"{len(fine)} escape window{'s' if len(fine) > 1 else ''}", "OK" if sure_here else "CLOSE", note, [w.hole.guid for w in fine], group))  # fmt: skip
    return rows


def _route_doors(result: Result, no: int) -> int:
    """How many independent ways lead out of an escape route: doors to the open far apart, and separate stairs."""
    cell = result.building.cells[no]
    out = _count_apart(_exits(result, cell))
    stairs = [st for st in result.building.stairs if any(r.outline.buffer(0.2).contains(shapely.Point(x, y)) for lv, x, y, _z in st.landings for r in cell.rooms if r.level == lv)]  # fmt: skip
    spots: list = []
    for st in stairs:
        x, y = st.landings[0][1:3]
        if all((x - a) ** 2 + (y - c) ** 2 > 64 for a, c in spots):  # flights above each other are one stair
            spots.append((x, y))
    return max(out, len(spots))


def _door_rows(result: Result, cell: cp.Cell, exits) -> list[Row]:
    persons = result.settings.persons if cell.kind == cp.ACTIVITY else 0
    need, bad, close = rules.door_width(persons), [], []
    for e in exits:
        hole = e.key
        if hole.width < need - 1e-6:
            bad.append(hole)
        elif rules.clear_door(hole.width) < need - 1e-6:
            close.append(hole)
    rows, group = [], "Doors out"
    if bad and len(bad) == len(exits):
        rows.append(Row(cell.name, f"{len(bad)} too narrow", "BAD", f"The hole is {_some([metres(h.width, 2) for h in bad])}, the clear width must be {need:.2f} m (7 kap. 27 §)", [h.guid for h in bad], group))  # fmt: skip
    elif close and len(bad) + len(close) == len(exits):
        rows.append(Row(cell.name, "On the limit", "CLOSE", f"The hole is {_some([metres(h.width, 2) for h in close])}; with a frame the clear width may be less than {need:.2f} m (7 kap. 27 §)", [h.guid for h in close], group))  # fmt: skip
    if persons > 50:
        widths = [max(rules.clear_door(e.key.width), 0.0) for e in exits]
        whole, blocked, ok = rules.total_width(persons, widths)
        rows.append(Row(f"{cell.name}: all doors together", f"{sum(widths):.2f} m", "OK" if ok else "BAD", f"{persons} persons need {whole:.2f} m, and {blocked:.2f} m with the widest door blocked (7 kap. 29 §)", [e.key.guid for e in exits], group))  # fmt: skip
    return rows


def _inside_route(result: Result, cell: cp.Cell, plan: walking.Plan) -> list[Row]:
    """From the doors of the flats to the stair or out, 7 kap. 23-25 §§."""
    b, group = result.building, "Ways out"
    spots = [walking.Exit(h, h.room, h.shape) for h in b.holes if h.room in cell.rooms and b.leads_out(h)]
    for st in b.stairs:
        for level, x, y, _z in st.landings:
            room = next((r for r in cell.rooms if r.level == level and r.outline.buffer(0.3).contains(shapely.Point(x, y))), None)  # fmt: skip
            if room is not None:
                spots.append(walking.Exit(st, room, shapely.Point(x, y).buffer(0.3)))
    doors = [(h, next(r for r in h.rooms if r.cell is cell)) for h in b.holes if h.kind == "door" and None not in h.rooms and (h.rooms[0].cell is cell) != (h.rooms[1].cell is cell)]  # fmt: skip
    for r in cell.rooms:
        result.rooms[r] = RoomResult(walking.Way(), "", "FACT")
    if not doors:
        return []
    if not spots:
        return [Row(cell.name, "No stair or door out", "MISSING", "Neither a stair nor a door to the open was found in it", [r.guid for r in cell.rooms], group)]  # fmt: skip
    seeds = [c for c in (plan._cells_of(e) for e in spots) if len(c)]
    if not seeds:
        return []
    dist, worst = plan.distances(np.vstack(seeds)), None
    two = _route_doors(result, cell.no) >= 2
    for h, room in doors:
        cells = plan._cells_of(walking.Exit(h, room, h.shape))
        if not len(cells):
            continue
        steps = int(dist[tuple(cells.T)].min())
        if steps >= walking.FAR:
            continue
        stair = cp.is_stair(room.info)
        limit = rules.n("in_stairwell") if stair else rules.n("passage_two") if two else rules.n("passage_one")
        length = round((steps + 1) * plan.step, 1)
        if worst is None or length / limit > worst[0] / worst[1]:
            worst = length, limit, h, stair
    if worst is None:
        return [Row(cell.name, "No way through", "MISSING", "No way was found from the doors to a stair or out", [r.guid for r in cell.rooms], group)]  # fmt: skip
    length, limit, h, stair = worst
    rule = "7 kap. 23 §" if stair else "7 kap. 24-25 §§; 15 m in an open gallery with one way out"
    return [Row(f"{cell.name}: from door to stair or out", metres(length), _held(length, limit), f"At most {limit:.0f} m ({rule})", [h.guid], group)]  # fmt: skip


# --- outside


def _facade_rows(result: Result) -> list[Row]:
    """Windows of two compartments above each other, 5 kap. 32 §."""
    holes = [h for h in result.building.holes if h.kind != "opening" and h.outside and h.room is not None]
    if len(result.building.cells) < 2 or not holes:
        return []
    close, near = [], rules.n("facade_vertical")
    tree = shapely.STRtree([h.shape.buffer(0.3) for h in holes])
    for i, low in enumerate(holes):
        for j in tree.query(low.shape):
            high = holes[j]
            gap = high.low - low.high
            if high.room.cell is not low.room.cell and -0.5 < gap < near - 0.005 and abs(low.along @ high.along) > 0.9:
                line = low.along
                a, b = (np.asarray(h.shape.exterior.coords)[:, :2] @ line for h in (low, high))
                if min(a.max(), b.max()) - max(a.min(), b.min()) > 0.0:
                    close.append((gap, holes[i], high))
    if not close:
        return [Row("Windows above each other", f"at least {near:.1f} m", "OK", "Between compartments. 5 kap. 32 §", group="Facade")]  # fmt: skip
    least = min(c[0] for c in close)
    return [Row("Windows above each other", metres(least, 2), "BAD", f"{len(close)} pairs in different compartments have less than {near:.1f} m between them: more wall, or fire-rated glass in one of them (5 kap. 32 §)", list(dict.fromkeys(h.guid for c in close for h in c[1:])), "Facade")]  # fmt: skip


def _neighbour_rows(result: Result, bodies) -> list[Row]:
    group, least = "Other buildings", rules.n("between")
    pairs = []
    small = 0
    for i, a in enumerate(bodies):
        for b in bodies[i + 1 :]:
            distance = a.distance(b)
            if distance >= least:
                continue
            if result.settings.house and min(a.area, b.area) <= rules.n("between_small"):
                small += 1
                continue
            pairs.append((distance, a, b))
    rows = []
    if pairs:
        distance = min(p[0] for p in pairs)
        rows.append(Row("Between the buildings in the model", metres(distance), "BAD", f"Less than 8 m. {rules.facing_buildings(distance, result.br, result.br)} (6 kap. 5-7 §§). Not needed if both could be one compartment, such as a house and its shed", group=group))  # fmt: skip
    elif len(bodies) > 1:
        rows.append(Row("Between the buildings in the model", "8 m or more", "OK", "6 kap. 5 §" + (". Sheds of at most 15 m² may stand closer (10 §)" if small else ""), group=group))  # fmt: skip
    rows.append(Row("Neighbours outside the model", "Not known", "MISSING", "Measure to the buildings around: 8 m, or one of the facing walls in the class of the compartments (6 kap. 5 §)", group=group))  # fmt: skip
    return rows


def _reminders(result: Result) -> list[Row]:
    rows = [Row(name, "", "FACT", f"{text}. {source}", group="Surfaces") for name, text, source in rules.surfaces(result.br)] if result.br else []  # fmt: skip
    homes = [c for c in _homes(result) if c.use in ("3A", "3C")]
    if homes:
        each = [rules.smoke_alarms([sum(r.outline.area for r in c.rooms if r.level == lv) for lv in c.levels]) for c in homes]  # fmt: skip
        span = f"{min(each)}" if min(each) == max(each) else f"{min(each)} to {max(each)}"
        rows.append(Row("Smoke alarms", f"at least {span} per dwelling", "FACT", "One per storey and per 60 m², in or outside every bedroom, and above stairs (2 kap. 35 §, 7 kap. 47 §)", group="Alarm"))  # fmt: skip
    if result.settings.use == "3C":
        rows.append(Row("Sprinklers", "Needed" if not result.settings.sprinkler else "Yes", "OK" if result.settings.sprinkler else "BAD", "Homes in 3C must have them, 7 kap. 48 §", group="Alarm"))  # fmt: skip
    if result.settings.use in ("5B", "5C") and not result.settings.sprinkler:
        rows.append(Row("Sprinklers", "Needed", "BAD", "7 kap. 48 §", group="Alarm"))
    return rows


def _roomless(building: Building) -> list[float]:
    """The heights of the storeys that have doors but no rooms."""
    above, below = building.storeys()
    return [z for z in (*above, *below) if not any(abs(z - lv) < 1.5 for lv in building.level_z)]


def _left_out(result: Result) -> list[Row]:
    b, out = result.building, []
    unknown = [h for h in b.holes if h.kind == "door" and h.room is not None and None in h.rooms and not h.outside]
    if unknown:
        out.append(Row("Doors to a place without a room", str(len(unknown)), "MISSING", "Place a room there, or the way out is not seen. A closed courtyard also ends up here: it is no safe place (1 kap. 4 §)", [h.guid for h in unknown]))  # fmt: skip
    alone = [h for h in b.holes if h.kind == "door" and h.room is None]
    if alone:
        out.append(Row("Doors with no room on either side", str(len(alone)), "MISSING", "Place rooms there", [h.guid for h in alone]))  # fmt: skip
    roomless = _roomless(b)
    if roomless:
        out.append(Row("Storeys without rooms", str(len(roomless)), "MISSING", "Nothing was checked there. Place rooms first"))  # fmt: skip
    if b.no_shape:
        out.append(Row("Without a shape that could be read", str(len(b.no_shape)), "MISSING", _some([i.name for i in b.no_shape]), [i.guid for i in b.no_shape]))  # fmt: skip
    blind = [s for s in b.stairs if len(s.landings) < 2]
    if blind:
        out.append(Row("Stairs that do not reach two storeys with rooms", str(len(blind)), "MISSING", _some([s.name for s in blind]), [s.guid for s in blind]))  # fmt: skip
    if b.demolished:
        out.append(Row("Demolished parts", str(b.demolished), "FACT", "Left out"))
    out += [Row(name, "", "FACT", text, group="Only a fire engineer can decide") for name, text in ENGINEER]
    return out


def _answer(result: Result, rows: list[Row], left_out: list[Row]) -> Answer:
    b, s = result.building, result.settings
    if not b.rooms:
        headline, state = "There are no rooms in the model: place rooms first", "MISSING"
    elif result.br == 0:
        headline, state = f"Br 0, {result.br_why}: a fire engineer has to design it", "MISSING"
    else:
        bad, missing = [r for r in rows if r.state == "BAD"], [r for r in rows if r.state == "MISSING" and r.group != "Other buildings"]  # fmt: skip
        close = [r for r in rows if r.state == "CLOSE"]
        state = "BAD" if bad else "MISSING" if missing else "CLOSE" if close else "OK"
        count = lambda k, one, many: f"{k} {one if k == 1 else many}"
        words = [count(len(bad), "thing does not hold", "things do not hold")] if bad else []
        words += [count(len(missing), "is missing", "are missing")] if missing else []
        words += [f"{len(close)} close to the limit"] if close and not bad else []
        headline = f"Br {result.br}, Vk {s.use}: " + (", ".join(words) if words else "nothing found that breaks the simple rules")  # fmt: skip
    rests = [
        "BFS 2024:7 with the changes in BFS 2025:10, the simple rules (preciserade krav). It holds for work applied for from 1 July 2026; older BBR only for what came in before",  # fmt: skip
        f"The ground: {'a terrain in the model' if b.has_terrain else f'level with {b.entry_why}'}",
        "Ways are measured with right-angled turns along the building's main direction, on a grid of 0.1 m, without furniture. A stair counts four times its height",  # fmt: skip
        "The part with only one way: as far as the shortest ways to two doors can run together",
        f"Frame and casement take {rules.n('frame_side') * 1000:.0f} mm on each side of windows and doors (guess). Windows are taken to be openable unless the file says fixed",  # fmt: skip
        "Fire load at most 800 MJ/m², so EI 60 in Br 1 (homes, offices, schools, hotels: 600 MJ/m², 2 kap. 3 §)",
        "On a wall the fire class is the demand at that place, on its type what it manages",
    ]
    if any(c.kind == cp.ACTIVITY and not c.given and s.use not in cp.HOMES for c in b.cells):
        rests.append("Every storey is taken as one activity, unless the rooms are gathered in zones")
    if any(c.kind == cp.ACTIVITY and c.use == "2A" and s.use != "2A" for c in b.cells):
        rests.append("Premises among the apartments are taken as Vk 2A")
    if s.stair:
        rests.append(f"The stairwells are {s.stair}, as chosen here")
    if s.rescue:
        rests.append("The fire brigade can help people out through windows, as ticked here")
    if s.sprinkler:
        rests.append("There are sprinklers for people's safety, as ticked here")
    files = [x.name for x in b.sources]
    rooms = {r.guid: (v.text, v.state) for r, v in result.rooms.items() if v.text}
    order = ("BAD", "MISSING", "CLOSE", "OK", "FACT")
    groups = list(dict.fromkeys(r.group for r in rows))
    rows = sorted(rows, key=lambda r: (groups.index(r.group), order.index(r.state)))
    return Answer("FIRE", headline, state, rows, rests, left_out, files, rooms)
