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

A check of the drawing for an architect, never an approval. It knows no country: limits, classes and paragraphs come from the RuleSet of the
Building (rules/). Where that has no limit the row is a figure (FACT) and not a verdict."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import shapely

from bonsai.bim.module.analysis.answer import Answer, Row
from bonsai.bim.module.fire_check import arithmetic as ar
from bonsai.bim.module.fire_check import compartments as cp
from bonsai.bim.module.fire_check import walking
from bonsai.bim.module.fire_check.read import Building, Hole, Room
from bonsai.bim.module.fire_check.rules import BuildingClass, RuleSet

CLOSE = 0.9  # over this share of a limit the answer is "close"


@dataclass
class Settings:
    use: str = ""
    """A key of RuleSet.uses."""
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
    """"" ordinary, else a key of RuleSet.stairwells."""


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
    kind: BuildingClass | None
    """None: the rules have no building classes."""
    why: str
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
    waiting: list[str] = field(default_factory=list)
    """GlobalIds of rooms whose way out passes storeys that have no rooms."""
    answer: Answer | None = None

    @property
    def rules(self) -> RuleSet:
        return self.building.rules

    @property
    def br(self) -> str:
        return self.kind.key if self.kind else ""


def metres(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f} m"


def _windows(count: int) -> str:
    return "One window is" if count == 1 else f"{count} windows are"


def _worst(states) -> str:
    order = ("FACT", "OK", "CLOSE", "MISSING", "BAD")
    return max(states, key=order.index, default="FACT")


def _held(value: float, limit: float | None) -> str:
    if limit is None:
        return "FACT"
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
    kind, why = ar.building_class(building.rules, n_above, n_below, footprint, settings.house)
    result = Result(kind, why, n_above, n_below, footprint, building, settings)
    rows, left_out = [], []
    _walls(result)
    _doors(result)
    _slabs(result)
    rows += _class_rows(result, bool(settings.above), empty)
    rows += _boundary_rows(result)
    result.windows = [w for h in building.holes if (w := _window(result, h))]
    rows += _gather(_ways(result))
    rows[:0] = _place_rooms(result)
    rows += _facade_rows(result)
    rows += _neighbour_rows(result, bodies)
    rows += _reminders(result)
    left_out += _left_out(result)
    result.answer = _answer(result, rows, left_out)
    return result


# --- building


def _place_rooms(result: Result) -> list[Row]:
    """Said once, before everything else, instead of in every compartment."""
    missing = _roomless(result.building)
    if not missing or not result.building.rooms:
        return []
    note = "Nothing was checked there"
    if result.waiting:
        note = "The way out passes there: no way was found from the rooms above until they are placed"
    return [
        Row(
            f"Place rooms on {_and(missing)} first",
            "",
            "MISSING",
            note,
            list(dict.fromkeys(result.waiting)),
            "Do this first",
        )
    ]


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _class_rows(result: Result, typed: bool, empty: bool) -> list[Row]:
    s, group, rules = result.settings, "Building", result.rules
    where = "typed in" if typed else "counted in the model" + (", the top storey left out because nobody stays there" if empty else "")  # fmt: skip
    use = Row(
        "Occupancy class", f"{rules.use_prefix}{s.use}", "FACT", rules.cited(rules.uses[s.use].name, "use"), group=group
    )
    if result.kind is None:
        use.name, use.value, use.note = "Use", rules.uses[s.use].name, ""
        storeys = Row(
            "Storeys", f"{result.above} above ground, {result.below} below", "FACT", where.capitalize(), group=group
        )
        return [storeys, use, Row("Footprint", f"{result.footprint:.0f} m²", "FACT", "The largest building in the model", group=group)]  # fmt: skip
    if result.kind.designed:
        return [Row("Building class", result.br, "MISSING", rules.cited(f"{result.why}: the simple rules do not hold, a fire engineer has to design it", "building_class"), group=group)]  # fmt: skip
    note = rules.cited(f"{result.why[0].upper()}{result.why[1:]}, storeys {where}", "building_class")
    rows = [Row("Building class", result.br, "FACT", note, group=group), use]
    r, more = ar.bearing_r(rules, result.kind, result.above, s.use) or (0, "")
    note = rules.cited("Main load-bearing system", "bearing") + (f". {more}" if more else "")
    most = max((d.minutes for d in result.walls + result.floors), default=0)
    homes = _homes(result)
    if len(homes) > 1:  # also before the walls between them are drawn
        most = max(most, ei_between(result, homes[0], homes[1]) or 0)
    if most > r:
        note += rules.cited(f". What carries an EI {most} boundary has to stand as long: R {most} there", "bearing_boundary")  # fmt: skip
    rows.append(Row("Load-bearing structure", f"R {r}" if r else "No class", "FACT", note, group=group))
    stair = ar.stairwell(rules, result.above)
    if stair:
        safer = [x.key for x in rules.stairwells[: rules.stairwells.index(stair) + 1]]
        rows.append(Row("Stairwell", stair.key, "OK" if s.stair in safer else "BAD", rules.cited(f"Needed above {stair.above:.0f} storeys", "stairwell"), group=group))  # fmt: skip
    return rows


def _homes(result: Result) -> list[cp.Cell]:
    return [c for c in result.building.cells if c.kind == cp.HOME]


# --- walls, doors and floors between compartments


def ei_between(result: Result, a: cp.Cell, b: cp.Cell) -> int | None:
    s = result.settings
    garage = s.house and {a.kind, b.kind} == {cp.HOME, cp.GARAGE} and len(_homes(result)) == 1
    return ar.compartment_ei(result.rules, result.kind, a.use if a.kind != cp.ESCAPE else "", b.use if b.kind != cp.ESCAPE else "", garage)  # fmt: skip


def _judge(item, minutes: int, insulated: bool, smoke: str = "", is_wall: bool = False) -> tuple[str, str]:
    """(state, what to do). On a wall the value on the wall itself is the demand at that place (cad2/fire_lines.py) and the value on its type is
    what it can do. On a door the value on the door goes before its type's: a door is ordered with its class."""
    own, kind = item.own_class(), item.type_class()
    if is_wall:
        can = ar.manages(kind, minutes, insulated)
        if can is False:
            return "BAD", f"The type manages {kind}: choose a type that manages it"
        asked = ar.manages(own, minutes, insulated)
        if asked is False:
            return "BAD", f"The wall asks for {own}, too little"
        if can is None:
            return "MISSING", "The type does not say what it manages" + ("" if asked else ", and the demand is not written on the wall")  # fmt: skip
        return ("OK", "") if asked else ("CLOSE", "The type manages it, but the demand is not written on the wall")
    stated = own if ar.parse_class(own) else kind
    can = ar.manages(stated, minutes, insulated)
    if can is None:
        return "MISSING", "The door does not say its fire class"
    if not can:
        return "BAD", f"The door says {stated}"
    if ar.smoke_rank(stated) < ar.smoke_rank(smoke):
        return "CLOSE", f"The door says {stated}, but not that it keeps smoke out ({smoke})"
    return "OK", ""


def _walls(result: Result) -> None:
    cells = result.building.cells
    for wall in result.building.walls:
        if not wall.between:
            continue
        ei, pair = max((ei_between(result, cells[a], cells[b]) or 0, (a, b)) for a, b in wall.between)
        if not ei:
            continue
        state, note = _judge(wall, ei, True, is_wall=True)
        names = " / ".join(cells[k].name for k in pair)
        result.walls.append(Demand(wall, f"EI{ei}", ei, True, state, note, names))


def _doors(result: Result) -> None:
    for hole in result.building.holes:
        if hole.kind == "window" or None in hole.rooms or hole.rooms[0].cell is hole.rooms[1].cell:
            continue
        a, b = hole.rooms[0].cell, hole.rooms[1].cell
        ei, names = ei_between(result, a, b), f"{a.name} / {b.name}"
        if not ei:
            continue
        if hole.kind == "opening":
            result.doors.append(Demand(hole, f"EI{ei}", ei, True, "BAD", "An opening with nothing in it between two compartments", names))  # fmt: skip
            continue
        kinds = {a.kind, b.kind}
        stair = any(cp.is_stair(r.info) for r in hole.rooms if r.cell.kind == cp.ESCAPE)
        demand = ar.door_demand(result.rules, ei, cp.ESCAPE in kinds, kinds == {cp.ESCAPE}, stair, cp.HOME in kinds and cp.GARAGE not in kinds)  # fmt: skip
        state, note = _judge(hole, demand.minutes, demand.insulated, demand.smoke)
        result.doors.append(Demand(hole, demand.text, demand.minutes, demand.insulated, state, note, names))


def _slabs(result: Result) -> None:
    worst: dict = {}
    cells = result.building.cells
    for slab, (a, b) in result.building.floors:
        ei = ei_between(result, cells[a], cells[b])
        if not ei:
            continue
        if id(slab) not in worst or ei > worst[id(slab)][1]:
            worst[id(slab)] = slab, ei, f"{cells[a].name} / {cells[b].name}"
    for slab, ei, names in worst.values():
        can = ar.manages(slab.type_class() or slab.own_class(), ei)
        state = "MISSING" if can is None else "OK" if can else "BAD"
        note = {"MISSING": "The floor does not say its fire class", "BAD": f"The floor says {slab.type_class() or slab.own_class()}"}.get(state, "")  # fmt: skip
        result.floors.append(Demand(slab, f"EI{ei}", ei, True, state, note, names))


def _boundary_rows(result: Result) -> list[Row]:
    group, rows, cells, rules = "Fire compartments", [], result.building.cells, result.rules
    count: dict[str, int] = {}
    for c in cells:
        count[c.kind] = count.get(c.kind, 0) + 1
    if cells:
        said = sum(c.given for c in cells)
        note = (
            rules.cited(", ".join(f"{k} {cp.WORDS[kind][k > 1]}" for kind, k in count.items()), "compartments") + ". "
        )
        note += f"{said} of them are given in the model, the rest are a proposal" if said else "A proposal from the rooms' names and apartments"  # fmt: skip
        rows.append(Row("Compartments", str(len(cells)), "FACT", note, [r.guid for r in result.building.rooms], group))
    for what, demands in (("Walls", result.walls), ("Doors", result.doors), ("Floors", result.floors)):
        found: dict = {}
        for d in demands:
            found.setdefault((d.text, d.state, d.note), []).append(d)
        for (text, state, note), those in sorted(found.items(), key=lambda f: (("BAD", "MISSING", "CLOSE", "OK").index(f[0][1]), f[0][0])):  # fmt: skip
            where = rules.cited(_some([d.cells for d in those], 2), "doors" if what == "Doors" else "boundaries")
            rows.append(Row(f"{what} that need {_spaced(text)}", str(len(those)), state, ". ".join(t for t in (note, where) if t), [d.item.guid for d in those], group))  # fmt: skip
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
    storeys, area = rules.n("cell_storeys"), rules.n("cell_area")
    for c in cells:
        ids = [r.guid for r in c.rooms]
        if storeys and c.kind in (cp.ACTIVITY, cp.OTHER, cp.GARAGE) and len(c.levels) > storeys:
            rows.append(Row(c.name, f"{len(c.levels)} storeys", "BAD", rules.cited(f"A compartment has at most {storeys:.0f} storeys", "cell_storeys"), ids, group))  # fmt: skip
        if area and c.kind != cp.ESCAPE and c.area > area and not result.settings.sprinkler:
            rows.append(Row(c.name, f"{c.area:.0f} m²", "BAD", rules.cited(f"More than {area:.0f} m² has to be a fire section or have sprinklers", "cell_area"), ids, group))  # fmt: skip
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
    way, why = ar.window_height(result.rules, over, use, result.kind, result.settings.rescue)
    size = ar.window_size(result.rules, width, height, sill if hole.kind == "window" else 0.0)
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
    return walking.Plan(areas, passages, flights, b.direction, stairs=b.rules.n("stair_factor", 4.0))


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
            rows += _cell_way(result, cell, plan, ar.reach(result.rules, cell.use, result.settings.sprinkler))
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


def _cell_way(result: Result, cell: cp.Cell, plan: walking.Plan, limit: ar.Reach) -> list[Row]:
    group, rules = "Ways out", result.rules
    exits = _exits(result, cell)
    ids = [r.guid for r in cell.rooms]
    ways = plan.ways(exits, rules.n("independent", 0.0))
    windows = [w for w in result.windows if w.hole.room.cell is cell]
    good = [w for w in windows if w.way == "SELF"]
    unstayed = cell.kind == cp.GARAGE or all(r.info.function in cp.UNSTAYED for r in cell.rooms)
    if not exits:
        reason = "No door leads out of it to the open or to a stairwell. Is a door or a room missing, or does the ground lie elsewhere?"  # fmt: skip
        for r in cell.rooms:
            result.rooms[r] = RoomResult(ways[r], "no way out", "MISSING")
        if _waits(result, cell):
            result.waiting += ids
            return []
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
        if state == "BAD" and good and rules.n("to_window"):  # to a window instead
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
        most = lambda metre: "" if metre is None else f", at most {metre:g} m"
        note = rules.cited(f"From {far.label}{most(limit.total)}; the part with one way only {metres(ways[shared].shared)}{most(limit.shared)}", "way")  # fmt: skip
        alone = _count_apart(exits, rules) < 2
        old = ar.old_distance(rules, cell.use, ways[far].total, ways[far].shared, alone, result.settings.sprinkler)
        if old:
            note += f". {rules.older}: {old[0]:.0f} of {old[1]:.0f} m"
        over = any(
            _held(v, m) == "BAD" for v, m in ((ways[far].total, limit.total), (ways[shared].shared, limit.shared))
        )
        if over and _worst(states) == "CLOSE":
            note += f". It holds only because an escape window is within {rules.n('to_window'):.0f} m"
        rows.append(Row(f"{cell.name}: longest way", metres(ways[far].total), _worst(states), note, [far.guid], group))
    if lost and _waits(result, cell):
        result.waiting += [r.guid for r in lost]
    elif lost:
        rows.append(Row(f"{cell.name}: rooms with no way out", str(len(lost)), "MISSING", f"{_some([r.label for r in lost])}. A door or a stair is missing, or does not reach the room", [r.guid for r in lost], group))  # fmt: skip
    if ar.doors_needed(rules, 0):
        rows += _second_way(result, cell, exits, good, windows, unstayed)
    rows += _door_rows(result, cell, exits)
    return rows


def _count_apart(exits: list[walking.Exit], rules: RuleSet) -> int:
    """How many of the doors do not depend on each other."""
    kept: list[walking.Exit] = []
    for e in exits:
        if all((e.group is None or e.group != k.group) and (e.room.level != k.room.level or e.shape.centroid.distance(k.shape.centroid) >= rules.n("independent", 0.0)) for k in kept):  # fmt: skip
            kept.append(e)
    return len(kept)


def _second_way(result: Result, cell: cp.Cell, exits, good, windows, unstayed: bool) -> list[Row]:
    """Are there two ways out, and one from every storey?"""
    s, group, ids, rules = result.settings, "Two ways out", [r.guid for r in cell.rooms], result.rules
    use = rules.uses[cell.use]
    if unstayed:
        return []
    persons = s.persons if cell.kind == cp.ACTIVITY else 0
    need = ar.doors_needed(rules, persons)
    apart = _count_apart(exits, rules)
    to_open = [e for e in exits if e.group is None]
    routes = {e.group for e in exits if e.group is not None}
    rescue = [w for w in windows if w.way == "RESCUE"]
    sure = [w for w in good if w.sure]
    largest, brigade_reach = rules.n("rescue_area", np.inf), rules.n("ground_rescue", 0.0)
    rows = []
    if apart >= need:
        state, value = "OK", f"{apart} doors"
        note = rules.cited(f"{need} are needed, at least {rules.n('independent', 0.0):.0f} m apart", "number_of_doors")
    elif need > 2:
        state, value = "BAD", f"{apart} doors" if apart > 1 else "1 door"
        note = rules.cited(f"{need} doors are needed for {persons} persons", "number_of_doors")
    elif to_open and ar.one_door_out(rules, cell.use, persons):
        state = "OK" if cell.kind == cp.HOME or persons else "CLOSE"
        value, note = "1 door to the open", rules.cited(f"Enough for up to {use.one_door} persons", "one_door")
    elif routes and s.stair and ar.one_stair(rules, cell.use, result.above, s.stair):
        state, value = "CLOSE", f"1 door to a {s.stair} stairwell"
        note = rules.cited("Enough if the stairwell is built as one", "stairwell_kinds", "one_door")
    elif use.one_door and any(_route_doors(result, g) >= 2 for g in routes):
        state, value = "CLOSE", "1 door to a shared route"
        note = rules.cited("Enough if that route leads two independent ways out and is shut off from the stairs", "shared_route")  # fmt: skip
    elif sure:
        state, value = "OK", "1 door and a window"
        note = rules.cited(f"{_windows(len(sure))} big enough and low enough", "escape_window", "windows_out")
    elif good:
        state, value = "CLOSE", "1 door and a window"
        note = f"The window is on the limit: {good[0].note}. Measure the clear opening"
    elif rescue and cell.area <= largest:
        state, value = "CLOSE", "1 door and the fire brigade"
        limits = [f"{rules.n(code):.0f} {what}" for code, what in (("ground_rescue", "m up"), ("rescue_persons", "persons"), ("rescue_reach", "m from the house")) if rules.n(code)]  # fmt: skip
        note = rules.cited(f"Ask the fire brigade: at most {', '.join(limits)}", "rescue")
    else:
        state, value = "BAD", "1 way out"
        others = ["another stairwell"]
        others += [f"a {rules.stairwells[-1].key} stairwell"] if rules.stairwells and use.one_stair else []
        others += ["a window for escape"] if use.windows else []
        note = rules.cited(f"One more is needed: {' or '.join(others)}", "second_way")
        if rescue:
            note = rules.cited(f"The fire brigade can only help from compartments of at most {largest:.0f} m², this is {cell.area:.0f}", "rescue")  # fmt: skip
        elif use.windows and result.kind and result.kind.rescue and not s.rescue and any(w.above_ground <= brigade_reach for w in windows):  # fmt: skip
            note += ". With the help of the fire brigade the windows may do: ask them, and tick it here"
    rows.append(Row(cell.name, value, state, note, ids, group))
    levels = sorted(cell.levels)
    for level in levels:  # a way out from every storey
        rooms = [r for r in cell.rooms if r.level == level]
        area = sum(r.outline.area for r in rooms)
        if any(e.room.level == level for e in exits) or all(r.info.function in cp.UNSTAYED for r in rooms):
            continue
        if area <= rules.n("same_storey", np.inf) and any(e.room.level in (level - 1, level + 1) for e in exits):
            continue
        here = [w for w in windows if w.hole.room.level == level]
        fine = [w for w in here if w.way]
        storey = next((r.storey.Name for r in rooms if r.storey is not None), "") or f"storey {level + 1}"
        name = f"{cell.name}: {storey}"
        if not here:
            rows.append(Row(name, "No way out", "BAD", rules.cited(f"There must be a door out or an escape window on every storey over {rules.n('same_storey', 0.0):.0f} m²", "every_storey"), [r.guid for r in rooms], group))  # fmt: skip
        elif not fine:
            rows.append(Row(name, "No escape window", "BAD", rules.cited(f"No window there will do: {_some([w.note for w in here], 2)}", "every_storey"), [w.hole.guid for w in here], group))  # fmt: skip
        else:
            sure_here = [w for w in fine if w.sure and w.way == "SELF"]
            best = min(fine, key=lambda w: (not w.sure, w.above_ground))
            note = f"{metres(best.above_ground)} above the ground" + (
                "" if result.building.has_terrain else " (the ground is a guess)"
            )
            note += ". " + rules.cited("The room must have a door that shuts", "window_room", "every_storey")
            if not sure_here:
                note = f"On the limit: {best.note}. " + note
            rows.append(Row(name, f"{len(fine)} escape window{'s' if len(fine) > 1 else ''}", "OK" if sure_here else "CLOSE", note, [w.hole.guid for w in fine], group))  # fmt: skip
    return rows


def _route_doors(result: Result, no: int) -> int:
    """How many independent ways lead out of an escape route: doors to the open far apart, and separate stairs."""
    cell = result.building.cells[no]
    out = _count_apart(_exits(result, cell), result.rules)
    stairs = [st for st in result.building.stairs if any(r.outline.buffer(0.2).contains(shapely.Point(x, y)) for lv, x, y, _z in st.landings for r in cell.rooms if r.level == lv)]  # fmt: skip
    spots: list = []
    for st in stairs:
        x, y = st.landings[0][1:3]
        if all((x - a) ** 2 + (y - c) ** 2 > 64 for a, c in spots):  # flights above each other are one stair
            spots.append((x, y))
    return max(out, len(spots))


def _door_rows(result: Result, cell: cp.Cell, exits) -> list[Row]:
    persons, rules = result.settings.persons if cell.kind == cp.ACTIVITY else 0, result.rules
    need, bad, close = ar.door_width(rules, persons), [], []
    if need is None:
        return []
    for e in exits:
        hole = e.key
        if hole.width < need - 1e-6:
            bad.append(hole)
        elif ar.clear_door(rules, hole.width) < need - 1e-6:
            close.append(hole)
    rows, group = [], "Doors out"
    if bad and len(bad) == len(exits):
        rows.append(Row(cell.name, f"{len(bad)} too narrow", "BAD", rules.cited(f"The hole is {_some([metres(h.width, 2) for h in bad])}, the clear width must be {need:.2f} m", "door_width"), [h.guid for h in bad], group))  # fmt: skip
    elif close and len(bad) + len(close) == len(exits):
        rows.append(Row(cell.name, "On the limit", "CLOSE", rules.cited(f"The hole is {_some([metres(h.width, 2) for h in close])}; with a frame the clear width may be less than {need:.2f} m", "door_width"), [h.guid for h in close], group))  # fmt: skip
    together = ar.total_width(rules, persons, [max(ar.clear_door(rules, e.key.width), 0.0) for e in exits]) if persons > 50 else None  # fmt: skip
    if together:
        whole, blocked, ok = together
        wide = sum(max(ar.clear_door(rules, e.key.width), 0.0) for e in exits)
        rows.append(Row(f"{cell.name}: all doors together", f"{wide:.2f} m", "OK" if ok else "BAD", rules.cited(f"{persons} persons need {whole:.2f} m, and {blocked:.2f} m with the widest door blocked", "total_width"), [e.key.guid for e in exits], group))  # fmt: skip
    return rows


def _inside_route(result: Result, cell: cp.Cell, plan: walking.Plan) -> list[Row]:
    """From the doors of the flats to the stair or out."""
    b, group, rules = result.building, "Ways out", result.rules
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
        if worst is None or length / (limit or 1.0) > worst[0] / (worst[1] or 1.0):
            worst = length, limit, h, stair
    if worst is None:
        return [Row(cell.name, "No way through", "MISSING", "No way was found from the doors to a stair or out", [r.guid for r in cell.rooms], group)]  # fmt: skip
    length, limit, h, stair = worst
    note = rules.cited(f"At most {limit:.0f} m", "route_stairwell" if stair else "route") if limit else ""
    if not stair and not two and rules.n("gallery_one"):
        note += f"; {rules.n('gallery_one'):.0f} m in an open gallery"
    return [Row(f"{cell.name}: from door to stair or out", metres(length), _held(length, limit), note, [h.guid], group)]  # fmt: skip


# --- outside


def _facade_rows(result: Result) -> list[Row]:
    """Windows of two compartments above each other."""
    holes = [h for h in result.building.holes if h.kind != "opening" and h.outside and h.room is not None]
    rules, near, close = result.rules, result.rules.n("facade_vertical"), []
    if len(result.building.cells) < 2 or not holes or not near:
        return []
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
        return [Row("Windows above each other", f"at least {near:.1f} m", "OK", rules.cited("Between compartments", "facade_windows"), group="Facade")]  # fmt: skip
    least = min(c[0] for c in close)
    return [Row("Windows above each other", metres(least, 2), "BAD", rules.cited(f"{len(close)} {'pair' if len(close) == 1 else 'pairs'} in different compartments with less than {near:.1f} m between them: more wall, or fire-rated glass in one of them", "facade_windows"), list(dict.fromkeys(h.guid for c in close for h in c[1:])), "Facade")]  # fmt: skip


def _neighbour_rows(result: Result, bodies) -> list[Row]:
    group, rules, name = "Other buildings", result.rules, "Between the buildings in the model"
    least = rules.n("between")
    pairs = [(a.distance(b), a, b) for i, a in enumerate(bodies) for b in bodies[i + 1 :]]
    if least is None:
        return [Row(name, metres(min(p[0] for p in pairs)), "FACT", "The shortest distance", group=group)] if pairs else []  # fmt: skip
    near = [p for p in pairs if p[0] < least]
    small = [p for p in near if result.settings.house and min(p[1].area, p[2].area) <= rules.n("between_small", 0.0)]
    near = [p for p in near if p not in small]
    rows = []
    if near:
        distance = min(p[0] for p in near)
        if result.kind and not result.kind.designed:
            what = rules.cited(ar.facing_buildings(rules, distance, result.kind, result.kind), "between_all") + ". "
        else:
            what = ""
        rows.append(Row(name, metres(distance), "BAD", f"Less than {least:.0f} m. {what}Not needed if both could be one compartment, such as a house and its shed", group=group))  # fmt: skip
    elif len(bodies) > 1:
        sheds = ". " + rules.cited(f"Sheds of at most {rules.n('between_small', 0.0):.0f} m² may stand closer", "between_small") if small else ""  # fmt: skip
        rows.append(Row(name, f"{least:.0f} m or more", "OK", rules.cite("between") + sheds, group=group))
    rows.append(Row("Neighbours outside the model", "Not known", "MISSING", rules.cited(f"Measure to the buildings around: {least:.0f} m, or one of the facing walls in the class of the compartments", "between"), group=group))  # fmt: skip
    return rows


def _reminders(result: Result) -> list[Row]:
    rules, s = result.rules, result.settings
    rows = [Row(name, "", "FACT", rules.cited(text, about), group="Surfaces") for name, text, about in (result.kind.surfaces if result.kind else ())]  # fmt: skip
    homes = [c for c in _homes(result) if rules.uses[c.use].alarms]
    if homes and rules.n("alarm_area"):
        each = [ar.smoke_alarms(rules, [sum(r.outline.area for r in c.rooms if r.level == lv) for lv in c.levels]) for c in homes]  # fmt: skip
        span = f"{min(each)}" if min(each) == max(each) else f"{min(each)} to {max(each)}"
        rows.append(Row("Smoke alarms", f"at least {span} per dwelling", "FACT", rules.cited(f"One per storey and per {rules.n('alarm_area'):.0f} m², in or outside every bedroom, and above stairs", "alarm_place", "alarms"), group="Alarm"))  # fmt: skip
    what = rules.uses[s.use].sprinklers
    if what:
        rows.append(Row("Sprinklers", "Yes" if s.sprinkler else "Needed", "OK" if s.sprinkler else "BAD", rules.cited(f"In this use {what} must have them", "sprinklers"), group="Alarm"))  # fmt: skip
    return rows


def _roomless(building: Building) -> list[str]:
    """The names of the storeys that have doors but no rooms, from below."""
    return [building.name_of(z) for z in _empty_heights(building)]


def _empty_heights(building: Building) -> list[float]:
    above, below = building.storeys()
    return [z for z in (*below, *above) if not any(abs(z - lv) < 1.5 for lv in building.level_z)]


def _waits(result: Result, cell: cp.Cell) -> bool:
    """Does a storey without rooms lie between this compartment and the ground?"""
    b = result.building
    heights = [b.level_z[lv] for lv in cell.levels]
    low, high = min(min(heights), b.entry_z) - 0.5, max(max(heights), b.entry_z) + 0.5
    return any(low <= z <= high for z in _empty_heights(b))


def _left_out(result: Result) -> list[Row]:
    b, out = result.building, []
    unknown = [h for h in b.holes if h.kind == "door" and h.room is not None and None in h.rooms and not h.outside]
    if unknown:
        out.append(Row("Doors to a place without a room", str(len(unknown)), "MISSING", result.rules.cited("Place a room there, or the way out is not seen. A closed courtyard also ends up here: it is no safe place", "safe_place"), [h.guid for h in unknown]))  # fmt: skip
    alone = [h for h in b.holes if h.kind == "door" and h.room is None]
    if alone:
        out.append(Row("Doors with no room on either side", str(len(alone)), "MISSING", "Place rooms there", [h.guid for h in alone]))  # fmt: skip
    if b.no_shape:
        out.append(Row("Without a shape that could be read", str(len(b.no_shape)), "MISSING", _some([i.name for i in b.no_shape]), [i.guid for i in b.no_shape]))  # fmt: skip
    blind = [s for s in b.stairs if len(s.landings) < 2]
    if blind:
        out.append(Row("Stairs that do not reach two storeys with rooms", str(len(blind)), "MISSING", _some([s.name for s in blind]), [s.guid for s in blind]))  # fmt: skip
    if b.demolished:
        out.append(Row("Demolished parts", str(b.demolished), "FACT", "Left out"))
    out += [Row(name, "", "FACT", result.rules.cited(text, *about.split()), group="Only a fire engineer can decide") for name, text, about in result.rules.engineer]  # fmt: skip
    return out


def _answer(result: Result, rows: list[Row], left_out: list[Row]) -> Answer:
    b, s, rules = result.building, result.settings, result.rules
    use, roomless = rules.uses[s.use], _roomless(b)
    if not b.rooms:
        headline, state = "There are no rooms in the model: place rooms first", "MISSING"
    elif result.kind is not None and result.kind.designed:
        headline, state = f"Building class {result.br}, {result.why}: a fire engineer has to design it", "MISSING"
    else:
        bad, missing = [r for r in rows if r.state == "BAD"], [r for r in rows if r.state == "MISSING" and r.group not in ("Other buildings", "Do this first")]  # fmt: skip
        close = [r for r in rows if r.state == "CLOSE"]
        state = "BAD" if bad else "MISSING" if missing or roomless else "CLOSE" if close else "OK"
        count = lambda k, one, many: f"{k} {one if k == 1 else many}"
        words = [f"place rooms on {_and(roomless)} first"] if roomless else []
        words += [count(len(bad), "thing does not hold", "things do not hold")] if bad else []
        words += [count(len(missing), "thing is missing", "things are missing")] if missing else []
        words += [f"{len(close)} close to the limit"] if close and not bad else []
        if result.kind is None:
            state = "MISSING" if missing or roomless else "FACT"
            ways = [v.way.total for v in result.rooms.values() if v.way.found]
            words = words or ([f"the longest way out is {metres(max(ways))}"] if ways else ["figures only"])
            headline = "No rules chosen: " + ", ".join(words)
        else:
            headline = f"Building class {result.br}, {rules.called(s.use)}: " + (", ".join(words) if words else "nothing found that breaks the simple rules")  # fmt: skip
    rests = [
        rules.law or "No rule set: the figures are measured, nothing is judged",
        f"The ground: {'a terrain in the model' if b.has_terrain else f'level with {b.entry_why}'}",
        f"Ways are measured with right-angled turns along the building's main direction, on a grid of 0.1 m, without furniture. A stair counts {rules.n('stair_factor', 4.0):g} times its height",  # fmt: skip
        "The part with only one way: as far as the shortest ways to two doors can run together",
        *rules.assumed,
        "On a wall the fire class is the demand at that place, on its type what it manages",
        "Fire classes: EI 60 keeps flames and heat back for 60 minutes, R 60 carries its load as long, E only stops flames. On doors S stands for tight against smoke and C for a door closer",  # fmt: skip
    ]
    if rules.n("frame_side"):
        rests.append(f"Frame and casement take {rules.n('frame_side') * 1000:.0f} mm on each side of windows and doors (guess). Windows are taken to be openable unless the file says fixed")  # fmt: skip
    if any(c.kind == cp.ACTIVITY and not c.given and not use.home for c in b.cells):
        rests.append("Every storey is taken as one activity, unless the rooms are gathered in zones")
    if result.kind and any(c.kind == cp.ACTIVITY and c.use == rules.premises != s.use for c in b.cells):
        rests.append(f"Premises among the apartments are taken as {rules.called(rules.premises)}")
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
