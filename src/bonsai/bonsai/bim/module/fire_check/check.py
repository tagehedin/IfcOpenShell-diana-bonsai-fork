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

import ifcopenshell.util.element
import numpy as np
import shapely

from bonsai.bim.module.analysis.answer import Answer, Row
from bonsai.bim.module.fire_check import arithmetic as ar
from bonsai.bim.module.fire_check import compartments as cp
from bonsai.bim.module.fire_check import fire_class as fc
from bonsai.bim.module.fire_check import walking
from bonsai.bim.module.fire_check.read import Building, Hole, Room, long_side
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
    sprinkler: str = ""
    """"" none, arithmetic.RESIDENTIAL or arithmetic.FULL."""
    load: float = 800.0
    """The design fire load, MJ/m²."""
    timber: bool = False
    """The load-bearing frame burns, and nothing covers it."""
    ground: bool = False
    """Somebody has said that the ground lies level with the entrance all round, and that one can walk from there to the street."""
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
    fault: str = ""
    """Why it does not hold, when it is something else than the distance."""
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
    """False: it may do, but something has to be measured or asked first."""
    note: str
    above_ground: float
    width: float
    height: float
    sill: float
    measure: bool = False
    """What is not sure is the clear opening; otherwise it is the ground, or whether the room can be shut."""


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
    where = "typed in" if typed else "counted in the model" + (", the top storey left out because nobody stays there" if empty else _mezzanine(result))  # fmt: skip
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
    rows += _bearing_rows(result)
    stair = ar.stairwell(rules, result.above)
    if stair:
        safer = [x.key for x in rules.stairwells[: rules.stairwells.index(stair) + 1]]
        rows.append(Row("Stairwell", stair.key, "OK" if s.stair in safer else "BAD", rules.cited(f"Needed above {stair.above:.0f} storeys", "stairwell"), group=group))  # fmt: skip
    return rows


def _mezzanine(result: Result) -> str:
    """A small top storey may be one that need not count."""
    b = result.building
    if len(b.level_z) < 2 or result.above < 2:
        return ""
    top, under = (sum(r.outline.area for r in b.by_level[lv]) for lv in (len(b.level_z) - 1, len(b.level_z) - 2))
    return f". The top one is only {top:.0f} m²: if it is a mezzanine that need not count, type the number of storeys" if top <= min(0.5 * under, 100.0) else ""  # fmt: skip


def _bearing_rows(result: Result) -> list[Row]:
    s, rules, kind, group = result.settings, result.rules, result.kind, "Building"
    if not kind.bearing and not any(u.bearing[1] for u in rules.uses.values()):
        return []
    rows, credited = [], False
    timber_most, wet_most = rules.n("timber_storeys"), rules.n("timber_storeys_sprinkled", 0)
    if s.timber and timber_most and result.above > timber_most:
        credited = s.sprinkler == ar.FULL and result.above <= wet_most and s.load <= 800
        if not credited:
            text = f"A frame that burns adds to it in buildings over {timber_most:.0f} storeys, unless it is covered or has full sprinklers (at most {wet_most:.0f} storeys). The classes here may be too low: ask a fire engineer"  # fmt: skip
            rows.append(Row("Fire load", "Not known", "MISSING", rules.cited(text, "timber"), group=group))
    more = {"load": s.load, "sprinkler": s.sprinkler, "credited": credited}
    r, note = ar.bearing_r(rules, kind, result.above, s.use, 1, carries=result.above > 1, **more) or (0, "")
    note = rules.cited("Main load-bearing system", "bearing") + (f". {note}" if note else "")
    most = max((d.minutes for d in result.walls + result.floors), default=0)
    homes = _homes(result)
    if len(homes) > 1:  # also before the walls between them are drawn
        most = max(most, ei_between(result, homes[0], homes[1]) or 0)
    if most > r:
        note += rules.cited(f". What carries an EI {most} boundary has to stand as long: R {most} there", "bearing_boundary")  # fmt: skip
    if s.sprinkler == ar.FULL:
        note += ". The sprinklers were used to set the fire load and do not lower it once more" if credited else ". The full sprinklers are counted in"  # fmt: skip
    if rules.uses[s.use].roof_free and r and kind.split:
        note += ". " + rules.cited("Parts that mainly carry the roof may do with less", "bearing_roof")
    rows.append(Row("Load-bearing structure", f"R {r}" if r else "No class", "FACT", note, group=group))
    deep = ar.bearing_r(rules, kind, result.above, s.use, -2, **more) if result.below > 1 else None
    if deep:
        rows.append(Row("Load-bearing structure, deep basement", f"R {deep[0]}", "FACT", rules.cited("Below the uppermost basement storey", "bearing_basement"), group=group))  # fmt: skip
    return rows


def _homes(result: Result) -> list[cp.Cell]:
    return [c for c in result.building.cells if c.kind == cp.HOME]


# --- walls, doors and floors between compartments


def ei_between(result: Result, a: cp.Cell, b: cp.Cell) -> int | None:
    s = result.settings
    garage = s.house and {a.kind, b.kind} == {cp.HOME, cp.GARAGE} and len(_homes(result)) == 1
    return ar.compartment_ei(result.rules, result.kind, a.use if a.kind != cp.ESCAPE else "", b.use if b.kind != cp.ESCAPE else "", garage, s.load, s.sprinkler)  # fmt: skip


def _judge(item, minutes: int, insulated: bool, smoke: str = "", is_wall: bool = False) -> tuple[str, str]:
    """(state, what to do). On a wall the value on the wall itself is the demand at that place (cad2/fire_lines.py) and the value on its type is
    what it can do. On a door the value on the door goes before its type's: a door is ordered with its class."""
    own, kind = item.own_class(), item.type_class()
    if is_wall:
        can = fc.manages(kind, minutes, insulated)
        if can is False:
            return "BAD", f"The type manages {kind}: choose a type that manages it"
        asked = fc.manages(own, minutes, insulated)
        if asked is False:
            return "BAD", f"The wall asks for {own}, too little"
        if can is None:
            return "MISSING", "The type does not say what it manages" + ("" if asked else ", and the demand is not written on the wall")  # fmt: skip
        return ("OK", "") if asked else ("CLOSE", "The type manages it, but the demand is not written on the wall")
    stated = own if fc.parse_class(own) else kind
    can = fc.manages(stated, minutes, insulated)
    if can is None:
        return "MISSING", "The door does not say its fire class"
    if not can:
        return "BAD", f"The door says {stated}"
    if fc.smoke_rank(stated) < fc.smoke_rank(smoke):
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
        demand = ar.door_demand(result.rules, ei, cp.ESCAPE in kinds, kinds == {cp.ESCAPE}, stair, cp.HOME in kinds and cp.GARAGE not in kinds, result.settings.sprinkler)  # fmt: skip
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
        can = fc.manages(slab.type_class() or slab.own_class(), ei)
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
    rows += _lobby_rows(result)
    if rules.uses[result.settings.use].guests and cells and not count.get(cp.GUEST) and not count.get(cp.HOME):
        rows.append(Row("Guest rooms", "None found", "MISSING", rules.cited("Every guest room is a compartment with its own ways out. Name them Hotellrum, Gästrum or Rum 101, or give them the function Sovrum: until then a whole storey is taken as one activity, which hides what is wrong", "compartments"), group=group))  # fmt: skip
    storeys, area = rules.n("cell_storeys"), ar.pick(rules.areas, result.settings.load)
    for c in cells:
        ids = [r.guid for r in c.rooms]
        if storeys and c.kind in (cp.ACTIVITY, cp.OTHER, cp.GARAGE, cp.GUEST) and len(c.levels) > storeys:
            rows.append(Row(c.name, f"{len(c.levels)} storeys", "BAD", rules.cited(f"A compartment has at most {storeys:.0f} storeys", "cell_storeys"), ids, group))  # fmt: skip
        if area and c.kind != cp.ESCAPE and c.area > area:
            rows.append(Row(c.name, f"{c.area:.0f} m²", *_too_large(result, c, area), ids, group))
    return rows


def _too_large(result: Result, cell: cp.Cell, area: float) -> tuple[str, str]:
    rules, wall = result.rules, ar.pick(result.kind.section, result.settings.load) if result.kind else ""
    walls = f" with walls in {wall} (floors need no M)" if wall else ""
    text = f"More than {area:.0f} m² has to be a fire section{walls}"
    if result.settings.sprinkler == ar.FULL:
        return "CLOSE", rules.cited(f"{text}. With full sprinklers it may then have any size", "cell_area", "section")
    twice, four = area * rules.n("section_times", 1), area * rules.n("section_alarm_times", 1)
    return "BAD", rules.cited(f"{text}, and is then at most {twice:.0f} m², {four:.0f} with a fire alarm that is passed on, any size with full sprinklers", "cell_area", "section")  # fmt: skip


def _lobby_rows(result: Result) -> list[Row]:
    """A garage whose door leads straight to somebody else's escape route."""
    if not result.rules.cite("fire_lobby") or result.settings.sprinkler == ar.FULL:
        return []
    found = [h for h in result.building.holes if h.kind != "window" and None not in h.rooms and {r.cell.kind for r in h.rooms} == {cp.GARAGE, cp.ESCAPE} and not any(cp.is_lobby(r.info) for r in h.rooms)]  # fmt: skip
    if not found:
        return []
    names = _some([" / ".join(r.cell.name for r in h.rooms) for h in found])
    return [Row("Garage straight to an escape route", str(len(found)), "BAD", result.rules.cited(f"{names}: a fire lobby (brandsluss) between them, or full sprinklers in the garage. Not needed if nobody stays in the garage", "fire_lobby"), [h.guid for h in found], "Fire compartments")]  # fmt: skip


def _spaced(text: str) -> str:
    return text.replace("EI", "EI ", 1) if text[2:].isdigit() else text


# --- windows


def _window(result: Result, hole: Hole) -> WindowResult | None:
    """A window, or a door to a balcony, as a way out."""
    b, rules = result.building, result.rules
    if hole.kind == "opening" or hole.room is None or None not in hole.rooms or hole.room.cell.kind == cp.ESCAPE:
        return None
    if hole.kind == "door" and (not hole.outside or b.leads_out(hole)):
        return None
    room, use = hole.room, hole.room.cell.use
    ground, known = b.ground_at(*hole.out)
    width, height, fixed = hole.through, hole.high - hole.low, False
    if hole.kind == "window":
        across, up, fixed = hole.panes
        width, height = width / across, height / up
    sill = max(hole.low - room.low, 0.0)
    over = max(hole.low, room.low) - ground
    result_of = lambda way, sure, note, measure=False: WindowResult(hole, way, sure, note, over, width, height, sill, measure)  # fmt: skip
    if fixed:
        return result_of("", True, "It can not be opened")
    way, why = ar.window_height(rules, over, use, result.kind, result.settings.rescue)
    if not way:
        return result_of("", True, why)
    size = ar.window_size(rules, width, height, sill if hole.kind == "window" else 0.0)
    if not size.holds and size.sure:
        return result_of("", True, "; ".join(size.faults))
    lands, on_what = b.lands_on(hole)
    if lands == "NO":
        return result_of("", True, on_what)
    ask, measure = [], False
    if (
        way == "SELF" and over > rules.n("ground_any", 0.0) + 1e-6
    ):  # one has to jump: the room must keep the smoke out meanwhile
        shut = b.shut_off(room)
        if shut is False:
            return result_of(
                "", True, "The room is open to the stairs: it must be possible to shut it off on its own storey"
            )
        if shut is None:
            ask.append("no door was found to the room: it must be possible to shut it")
    if not size.holds:
        measure = True
        ask.append(f"measure the clear opening ({'; '.join(size.faults)})")
    if lands:
        ask.append(on_what[0].lower() + on_what[1:])
    elif not known and not result.settings.ground:
        ask.append("there is no terrain in the model: does the ground lie level with the entrance, and can one walk from there to the street? Then tick it")  # fmt: skip
    return result_of(way, not ask, f"{why}. Ask first: {'. Also '.join(ask)}" if ask else why, measure)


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
            rows += _inside_route(result, cell)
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
    judged = bool(ar.doors_needed(rules, 0))
    no_exit, storey_rows = _every_storey(result, cell, exits, windows) if judged and not unstayed else (set(), [])
    states, lost = [], []
    near_window, by_window = None, False
    for room in cell.rooms:
        way = ways[room]
        if not way.found:
            lost.append(room)
            result.rooms[room] = RoomResult(way, "no way out", "MISSING")
            continue
        total, shared = _held(way.total, limit.total), _held(way.shared, limit.shared)
        if (
            total == "BAD" and good and rules.n("to_window")
        ):  # to a window instead. The part with one way only is counted to doors alone
            if near_window is None:
                near_window = plan.ways([walking.Exit(w.hole, w.hole.room, w.hole.shape) for w in good], 0.0)
            if near_window[room].total <= rules.n("to_window"):
                total, by_window = "CLOSE", True
        state = _worst([total, shared])
        states.append(state)
        fault = ""
        if room.level in no_exit:  # decides before any distance
            state, fault = "BAD", "no way out on its own storey"
        result.rooms[room] = RoomResult(way, f"{way.total:.0f} m", state, way.exit, fault, _line(result, way))
    found = [r for r in cell.rooms if ways[r].found]
    rows = []
    if found:
        far = max(found, key=lambda r: ways[r].total)
        shared = max(found, key=lambda r: ways[r].shared)
        most = lambda metre: "" if metre is None else f", at most {metre:g} m"
        note = rules.cited(f"From {far.label}{most(limit.total)}; the part with one way only {metres(ways[shared].shared)}{most(limit.shared)}", "way")  # fmt: skip
        alone, state = _count_apart(exits, rules) < 2, _worst(states)
        if alone and _held(ways[shared].shared, limit.shared) == "BAD":
            note += ". " + rules.cited("With a single door the whole way is one way only, also where there is an escape window. The fixed limit is passed: another door, or ask a fire engineer", "one_way")  # fmt: skip
        elif by_window and state == "CLOSE":
            note += f". It holds only because an escape window is within {rules.n('to_window'):.0f} m"
        if no_exit and state in ("OK", "CLOSE"):
            state = "FACT"
            note += ". It does not help: a storey has no way out of its own"
        rows.append(Row(f"{cell.name}: longest way", metres(ways[far].total), state, note, [far.guid], group))
    if lost and _waits(result, cell):
        result.waiting += [r.guid for r in lost]
    elif lost:
        rows.append(Row(f"{cell.name}: rooms with no way out", str(len(lost)), "MISSING", f"{_some([r.label for r in lost])}. A door or a stair is missing, or does not reach the room", [r.guid for r in lost], group))  # fmt: skip
    if judged and not unstayed:
        second = _second_way(result, cell, exits, good, windows)
        if second.state == "BAD":
            for r in found:
                kept = result.rooms[r]
                if kept.state != "BAD":
                    kept.state, kept.fault = "BAD", "too few ways out"
        rows += [*storey_rows, second]
    rows += _door_rows(result, cell, exits)
    return rows


def _count_apart(exits: list[walking.Exit], rules: RuleSet) -> int:
    """How many of the doors do not depend on each other."""
    kept: list[walking.Exit] = []
    for e in exits:
        if all((e.group is None or e.group != k.group) and (e.room.level != k.room.level or e.shape.centroid.distance(k.shape.centroid) >= rules.n("independent", 0.0)) for k in kept):  # fmt: skip
            kept.append(e)
    return len(kept)


def _second_way(result: Result, cell: cp.Cell, exits, good, windows) -> Row:
    """Are there two ways out?"""
    s, group, ids, rules = result.settings, "Two ways out", [r.guid for r in cell.rooms], result.rules
    use = rules.uses[cell.use]
    persons = s.persons if cell.kind == cp.ACTIVITY else 0
    need = ar.doors_needed(rules, persons)
    apart = _count_apart(exits, rules)
    to_open = [e for e in exits if e.group is None]
    routes = {e.group for e in exits if e.group is not None}
    rescue = [w for w in windows if w.way == "RESCUE"]
    sure = [w for w in good if w.sure]
    largest, brigade_reach = rules.n("rescue_area", np.inf), rules.n("ground_rescue", 0.0)
    if apart >= need:
        state, value = "OK", f"{apart} doors"
        note = rules.cited(f"{need} are needed, at least {rules.n('independent', 0.0):.0f} m apart", "number_of_doors")
    elif need > 2:
        state, value = "BAD", f"{apart} doors" if apart > 1 else "1 door"
        note = rules.cited(f"{need} doors are needed for {persons} persons", "number_of_doors")
    elif to_open and ar.one_door_out(rules, cell.use, persons):
        state = "OK" if cell.kind in (cp.HOME, cp.GUEST) or persons else "CLOSE"
        value, note = "1 door to the open", rules.cited(f"Enough for up to {use.one_door} persons", "one_door")
    elif routes and s.stair and ar.one_stair(rules, cell.use, result.above, s.stair):
        state, value = "CLOSE", f"1 door to a {s.stair} stairwell"
        note = rules.cited("Enough if the stairwell is built as one", "stairwell_kinds", "one_door")
    elif use.one_door and any(_shared_route(result, e) for e in exits if e.group is not None):
        state, value = "CLOSE", "1 door to a shared route"
        note = rules.cited("Enough if that route leads two independent ways out and is shut off from the stairs", "shared_route")  # fmt: skip
    elif sure:
        state, value = "OK", "1 door and a window"
        note = rules.cited(f"{_windows(len(sure))} big enough and low enough", "escape_window", "windows_out")
    elif good:
        state, value = "CLOSE", "1 door and a window"
        note = rules.cited(good[0].note, "escape_window", "windows_out")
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
    return Row(cell.name, value, state, note, ids, group)


def _every_storey(result: Result, cell: cp.Cell, exits, windows) -> tuple[set, list[Row]]:
    """(the storeys that have no way out of their own, a line for every storey without a door out). Looked at before any distance."""
    group, rules, bad, rows = "Two ways out", result.rules, set(), []
    small, doors = rules.n("same_storey", np.inf), {e.room.level for e in exits}
    for level in sorted(cell.levels):
        rooms = [r for r in cell.rooms if r.level == level]
        if level in doors or all(r.info.function in cp.UNSTAYED for r in rooms):
            continue
        area = sum(r.outline.area for r in rooms)
        whole = shapely.union_all([r.outline.buffer(0.3, join_style="mitre") for r in rooms]).buffer(-0.3, join_style="mitre").area  # fmt: skip
        next_to = bool(doors & {level - 1, level + 1})
        here = [w for w in windows if w.hole.room.level == level]
        fine = [w for w in here if w.way == "SELF"]
        storey = next((r.storey.Name for r in rooms if r.storey is not None), "") or f"storey {level + 1}"
        name, ids = f"{cell.name}: {storey}", [r.guid for r in rooms]
        if any(w.sure for w in fine):
            sure = [w for w in fine if w.sure]
            best = min(sure, key=lambda w: w.above_ground)
            note = f"{metres(best.above_ground)} above the ground" + ("" if result.building.has_terrain else " (level ground, as ticked)")  # fmt: skip
            rows.append(Row(name, f"{len(sure)} escape window{'s' if len(sure) > 1 else ''}", "OK", rules.cited(note, "windows_out", "every_storey"), [w.hole.guid for w in sure], group))  # fmt: skip
        elif area <= small and next_to:
            note = rules.cited(f"At most {small:.0f} m²: the door on the storey next to it will do", "every_storey")
            if whole > small:
                note += f". With the inner walls it is {whole:.0f} m²: then it needs a way out of its own"
            rows.append(Row(name, f"{area:.0f} m²", "CLOSE" if max(whole, area) > CLOSE * small else "OK", note, ids, group))  # fmt: skip
        elif fine:
            note = rules.cited(fine[0].note, "windows_out", "every_storey")
            rows.append(Row(name, f"{len(fine)} window{'s' if len(fine) > 1 else ''} to ask about", "CLOSE", note, [w.hole.guid for w in fine], group))  # fmt: skip
        else:
            bad.add(level)
            if area <= small:
                note = f"A storey of at most {small:.0f} m² needs a door out on it or on the storey next to it, or an escape window of its own"
            else:
                note = (
                    f"{area:.0f} m²: there must be a door out or an escape window on every storey over {small:.0f} m²"
                )
            if any(w.way == "RESCUE" for w in here):
                note += ". The fire brigade's help does not count here"
            elif here:
                note += f". No window there will do: {_some([w.note for w in here], 2)}"
            rows.append(Row(name, "No escape window" if here else "No way out", "BAD", rules.cited(note, "every_storey"), [w.hole.guid for w in here] or ids, group))  # fmt: skip
    return bad, rows


def _door_rows(result: Result, cell: cp.Cell, exits) -> list[Row]:
    persons, rules = result.settings.persons if cell.kind == cp.ACTIVITY else 0, result.rules
    need, bad, close = ar.door_width(rules, persons), [], []
    if need is None:
        return []
    for e in exits:
        hole = e.key
        if hole.through < need - 1e-6:
            bad.append(hole)
        elif ar.clear_door(rules, hole.through) < need - 1e-6:
            close.append(hole)
    rows, group = [], "Doors out"
    low = [e.key for e in exits if e.group is None and e.room.low < result.building.ground_at(*e.key.out)[0] - 0.3]
    if low:
        rows.append(Row(f"{cell.name}: door below the ground", str(len(low)), "CLOSE", "Taken as a way out: is there a stair or a slope up from it?", [h.guid for h in low], group))  # fmt: skip
    if bad and len(bad) == len(exits):
        rows.append(Row(cell.name, f"{len(bad)} too narrow", "BAD", rules.cited(f"The hole is {_some([metres(h.through, 2) for h in bad])}, the clear width must be {need:.2f} m", "door_width"), [h.guid for h in bad], group))  # fmt: skip
    elif close and len(bad) + len(close) == len(exits):
        rows.append(Row(cell.name, "On the limit", "CLOSE", rules.cited(f"The hole is {_some([metres(h.through, 2) for h in close])}; with a frame the clear width may be less than {need:.2f} m", "door_width"), [h.guid for h in close], group))  # fmt: skip
    together = ar.total_width(rules, persons, [max(ar.clear_door(rules, e.key.through), 0.0) for e in exits]) if persons > 50 else None  # fmt: skip
    if together:
        whole, blocked, ok = together
        wide = sum(max(ar.clear_door(rules, e.key.through), 0.0) for e in exits)
        rows.append(Row(f"{cell.name}: all doors together", f"{wide:.2f} m", "OK" if ok else "BAD", rules.cited(f"{persons} persons need {whole:.2f} m, and {blocked:.2f} m with the widest door blocked", "total_width"), [e.key.guid for e in exits], group))  # fmt: skip
    return rows


@dataclass
class Route:
    """An escape route, ready to be measured in."""

    plan: walking.Plan
    to_out: np.ndarray | None
    """Steps from every cell of the grid to a door to the open, stairs counted in."""
    stairs: list
    """(number of the stair, level, x, y, room, does it lead on towards the open from here)"""

    def reaches(self, room: Room) -> bool:
        return self.to_out is not None and bool((self.to_out[self.plan.label == self.plan.rooms[room]] < walking.FAR).any())  # fmt: skip


def _route(result: Result, cell: cp.Cell) -> Route:
    kept = result.__dict__.setdefault("_routes", {})
    if cell.no in kept:
        return kept[cell.no]
    b, plan = result.building, _plan(result, cell)
    seeds = [c for h in b.holes if h.room in cell.rooms and b.leads_out(h) and len(c := plan._cells_of(walking.Exit(h, h.room, h.shape)))]  # fmt: skip
    to_out = plan.distances(np.vstack(seeds)) if seeds else None
    stairs, spots = [], []
    for st in b.stairs:
        if len(st.landings) < 2:
            continue
        x, y = st.landings[0][1:3]  # flights above each other are one stair
        no = next((i for i, (u, v) in enumerate(spots) if (x - u) ** 2 + (y - v) ** 2 < 64), len(spots))
        if no == len(spots):
            spots.append((x, y))
        far = []
        for level, u, v, _z in st.landings:
            at = plan._near(level, u, v) if level in plan.level_no else None
            far.append(int(to_out[at]) if at and to_out is not None else walking.FAR)
        for i, (level, u, v, z) in enumerate(st.landings):
            room = next((r for r in cell.rooms if r.level == level and r.outline.buffer(0.3).contains(shapely.Point(u, v))), None)  # fmt: skip
            if room is None:
                continue
            beside = [k for k in (i - 1, i + 1) if 0 <= k < len(far)]
            if far[i] < walking.FAR:
                onward = any(far[k] < far[i] for k in beside)
            else:  # no door was found: the way that leads nearer to the ground
                onward = any(abs(st.landings[k][3] - b.entry_z) < abs(z - b.entry_z) - 0.3 for k in beside)
            stairs.append((no, level, u, v, room, onward))
    kept[cell.no] = Route(plan, to_out, stairs)
    return kept[cell.no]


def _targets(result: Result, cell: cp.Cell, level: int) -> list[walking.Exit]:
    """Where one can go from the corridors of a storey: doors to the open, stairwells and open stairs that lead there."""
    b, route = result.building, _route(result, cell)
    out = [walking.Exit(h, h.room, h.shape) for h in b.holes if h.room in cell.rooms and h.room.level == level and b.leads_out(h) and not cp.is_stair(h.room.info)]  # fmt: skip
    for room in cell.rooms:
        if room.level != level:
            continue
        numbers = {no for no, _lv, _x, _y, r, onward in route.stairs if r is room and onward}
        if cp.is_stair(room.info):  # the way is measured to the stairwell, not to the flight in it
            doors = [h for h in b.holes if h.room is room and b.leads_out(h)]
            if doors or numbers:
                out.append(walking.Exit(room, room, room.outline, ("stair", min(numbers, default=("room", id(room)), key=str))))  # fmt: skip
        else:
            for no, _lv, x, y, r, onward in route.stairs:
                if r is room and onward:
                    out.append(walking.Exit(room, room, shapely.Point(x, y).buffer(0.3), ("stair", no)))
    return out


def _shared_route(result: Result, exit: walking.Exit) -> bool:
    """Does this door lead to a corridor from which there are two independent ways on, on the same storey?"""
    other = next(r for r in exit.key.rooms if r is not exit.room)
    if cp.is_stair(other.info):
        return False
    cell = result.building.cells[exit.group]
    targets = _targets(result, cell, other.level)
    found = _route(result, cell).plan.ways([t for t in targets], result.rules.n("independent", 0.0))
    return found[other].found and _count_apart(targets, result.rules) >= 2


def _inside_route(result: Result, cell: cp.Cell) -> list[Row]:
    """Corridors from their worst point to a stairwell or out, and stairwells from their worst point to the flight."""
    b, group, rules = result.building, "Ways out", result.rules
    for r in cell.rooms:
        result.rooms[r] = RoomResult(walking.Way(), "", "FACT")
    doors = [(h, next(r for r in h.rooms if r.cell is cell)) for h in b.holes if h.kind == "door" and None not in h.rooms and (h.rooms[0].cell is cell) != (h.rooms[1].cell is cell)]  # fmt: skip
    if not doors:
        return []
    route, ids, rows = _route(result, cell), [r.guid for r in cell.rooms], []
    plan = route.plan
    if route.to_out is None and not route.stairs:
        return [Row(cell.name, "No stair or door out", "MISSING", "Neither a stair nor a door to the open was found in it", ids, group)]  # fmt: skip
    lost = [r for r in dict.fromkeys(r for _h, r in doors) if not route.reaches(r)]
    if lost and _waits(result, cell):
        result.waiting += [r.guid for r in lost]
    elif lost:
        rows.append(Row(f"{cell.name}: does not lead out", str(len(lost)), "MISSING", f"No way was found from {_some([r.label for r in lost])} to the open. A door, a stair or a room is missing", [r.guid for r in lost], group))  # fmt: skip
    niche = rules.n("niche", 0.0)
    found = []  # (state, share of the limit, metres, limit, what, room, note)
    for level in sorted(cell.levels):
        halls = [r for r in cell.rooms if r.level == level and not cp.is_stair(r.info)]
        targets = _targets(result, cell, level) if halls else []
        fields = plan.fields(targets, rules.n("independent", 0.0)) if targets else None
        only = _only_way(result, cell, [h for h, r in doors if r.level == level])
        for room in halls:
            mine = plan.label == plan.rooms[room]
            if fields is None or not (mine & (fields[2] < walking.FAR)).any():
                if room not in lost:
                    found.append(("MISSING", 9.0, 0.0, None, "corridor", room, "No stair or door out was found on the storey"))  # fmt: skip
                continue
            near, shared = fields[2] * plan.step, fields[3] * plan.step
            mine &= fields[2] < walking.FAR
            dead = mine & (shared > niche)
            one = rules.n("gallery_one") if cp.is_gallery(room.info) else rules.n("passage_one")
            parts = [(mine & ~dead, rules.n("passage_two"), "one can go two ways")]
            parts.append((dead, one, "one can go one way only") if only else (dead, rules.n("passage_two"), "every room on it has another way out"))  # fmt: skip
            for part, limit, why in parts:
                if not part.any():
                    continue
                length = round(float(near[part].max()) + plan.step, 1)
                note = rules.cited(f"At most {limit:.0f} m where {why}, from the worst point to the stairwell or out", "route") if limit else ""  # fmt: skip
                found.append((_held(length, limit), length / (limit or 100.0), length, limit, "corridor", room, note))
        stair_rooms = [r for r in cell.rooms if r.level == level and cp.is_stair(r.info)]
        for room in stair_rooms:
            if any(
                h.room is room and b.leads_out(h) for h in b.holes
            ):  # on the way in it is the way to the street that counts
                continue
            flights = [walking.Exit(room, room, shapely.Point(x, y).buffer(0.3)) for _n, _lv, x, y, r, _on in route.stairs if r is room]  # fmt: skip
            field_ = plan.fields(flights) if flights else None
            if field_ is None:
                continue
            mine = (plan.label == plan.rooms[room]) & (field_[2] < walking.FAR)
            length = round(float(field_[2][mine].max()) * plan.step + plan.step, 1)
            limit = rules.n("in_stairwell")
            note = rules.cited(f"At most {limit:.0f} m to the flight, from the worst point", "route_stairwell") if limit else ""  # fmt: skip
            found.append((_held(length, limit), length / (limit or 100.0), length, limit, "stairwell", room, note))
    order = ("FACT", "OK", "CLOSE", "MISSING", "BAD")
    for what in ("corridor", "stairwell"):
        those = [f for f in found if f[4] == what]
        if not those:
            continue
        state, _share, length, _limit, _what, room, note = max(those, key=lambda f: (order.index(f[0]), f[1]))
        name = "the corridor to the stairs or out" if what == "corridor" else "in the stairwell to the stair"
        wrong = [f[5].guid for f in those if f[0] == state] if state in ("BAD", "MISSING") else [room.guid]
        rows.append(Row(f"{cell.name}: {name}", metres(length) if length else "Not known", state, f"{room.label}. {note}", list(dict.fromkeys(wrong)), group))  # fmt: skip
    return rows


def _only_way(result: Result, cell: cp.Cell, doors) -> bool:
    """Is there anyone who must pass here? Not if every compartment along it has a door somewhere else. Windows are not counted."""
    units = {r.cell.no: r.cell for h in doors for r in h.rooms if r.cell is not cell}
    return any(
        all(e.group == cell.no for e in _exits(result, unit)) for unit in units.values() if unit.kind != cp.SHAFT
    )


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


@dataclass
class Side:
    """One of two buildings that stand close, seen from the other."""

    body: object
    cells: set
    walls: list = field(default_factory=list)
    """Those that face the other building, nearer than the distance that needs no protection."""
    bands: list = field(default_factory=list)
    open: list = field(default_factory=list)
    """The openings without a fire class there."""

    def manages(self, minutes: int) -> bool | None:
        """Do all the facing walls manage this class? None: some do not say."""
        said = [fc.manages(w.type_class(), minutes) for w in self.walls]
        return False if False in said else None if None in said or not said else True


def _thickness(shape) -> float:
    box = shape.minimum_rotated_rectangle
    return shape.area / max(box.length / 2 - shape.area / max(box.length / 2, 0.01), 0.01)


def _side(result: Result, body, other, half: int) -> Side:
    b, least = result.building, result.rules.n("between", 0.0)
    ground_up = [r for r in b.rooms if body.intersects(r.outline.representative_point())]
    side = Side(body, {r.cell.no for r in ground_up})
    corners = np.asarray(other.exterior.coords)[:, :2]

    def faces(shape, normal, thick: float) -> bool:
        """Does the other building stand in front of the outer side of this wall?"""
        c, off = np.array(shape.centroid.coords[0]), normal * (thick / 2 + 0.2)
        if body.covers(shapely.Point(c + off)) and not body.covers(shapely.Point(c - off)):
            normal = -normal
        return bool((((corners - c) @ normal) > 0.3).any())

    for wall in b.walls:
        if wall.high < b.entry_z + 0.5 or not wall.shape.intersects(body) or wall.shape.distance(other) >= least:
            continue
        if wall.shape.distance(body.boundary) > 0.15 or wall.shape.intersection(body.boundary.buffer(0.15)).area < 0.05:
            continue
        along = long_side(wall.shape)
        if along is not None and faces(wall.shape, np.array([-along[1], along[0]]), _thickness(wall.shape)):
            side.walls.append(wall)
    openings = []
    for h in b.holes:
        d = h.shape.distance(other)
        if d >= least or h.high < b.entry_z or None not in h.rooms or not h.shape.intersects(body):
            continue
        stated = h.own_class() if fc.parse_class(h.own_class()) else h.type_class()
        if h.shape.distance(body.boundary) < 0.15 and not fc.manages(stated, half):
            if faces(h.shape, h.across, _thickness(h.shape)):
                openings.append((d, h.width * (h.high - h.low)))
                side.open.append(h)
    side.bands = ar.facing_openings(result.rules, openings)
    return side


def _between(result: Result, distance: float, a, b) -> tuple[str, str, list[str]] | None:
    """(state, what to do, GlobalIds) of two buildings closer than the rules' distance. None: they need nothing between them."""
    rules, kind, s = result.rules, result.kind, result.settings
    if kind is None or kind.designed or not kind.boundary:
        return "BAD", "", []
    unknown = [not any(body.intersects(r.outline.representative_point()) for r in result.building.rooms) for body in (a, b)]  # fmt: skip
    use = lambda body: {r.cell.use if r.cell.kind != cp.ESCAPE else "" for r in result.building.rooms if body.intersects(r.outline.representative_point())}  # fmt: skip
    full = max((ar.compartment_ei(rules, kind, u, "", False, s.load, s.sprinkler) or 0 for u in use(a) | use(b)), default=0)  # fmt: skip
    if any(unknown):
        full = max(full, int(rules.n("ei_sleeping", 0)))  # it may hold dwellings
    half = max(int(rules.n("ei_facing", full)), full // 2)
    sides = [_side(result, a, b, half), _side(result, b, a, half)]
    if sides[0].cells and sides[0].cells == sides[1].cells and len(sides[0].cells) == 1 and kind.split:
        return None  # one compartment in two buildings
    ids = list(dict.fromkeys(x.guid for side in sides for x in (*side.open, *side.walls)))
    where = lambda *about: rules.cite(*about)
    guess = ". The neighbour has no rooms in the model: it is taken as dwellings in the same building class" if any(unknown) else ""  # fmt: skip
    if distance < 0.05:
        return "BAD", f"{ar.facing_buildings(rules, distance, kind, kind, s.load)} ({where('between_all')})", ids
    for side in sides:
        if side.manages(full) and not side.open:
            return "CLOSE" if any(unknown) else "OK", f"One facing wall manages EI {full} and has no unclassed windows ({where('between')}){guess}", ids  # fmt: skip
    alone = f"If the neighbour's wall is not known, count it as unclassed: then the own wall within {rules.n('between'):.0f} m has to manage EI {full} without unclassed windows"  # fmt: skip
    if not kind.split:
        bad = all(side.open or side.manages(full) is False for side in sides)
        return "BAD" if bad else "MISSING", f"One of the facing walls has to manage EI {full} without unclassed windows ({where('between')}). {alone}{guess}", ids  # fmt: skip
    over = []
    for no, side in enumerate(sides, 1):
        for band in side.bands:
            if not band.holds:
                most = f"at most {band.most:.0f} m²" if band.most else "none is allowed"
                over.append(f"building {no} has {band.area:.1f} m² of unclassed windows and doors {band.start:.0f} to {band.end:.0f} m from the other, {most}")  # fmt: skip
    if over:
        text = "; ".join(over)
        return "BAD", f"{text[0].upper()}{text[1:]}, and that only when both walls manage EI {half} ({where('between_all')}). {alone}{guess}", ids  # fmt: skip
    can = [side.manages(half) for side in sides]
    if False in can:
        return "BAD", f"A facing wall manages less than EI {half} ({where('between_all')}). {alone}{guess}", ids
    if None in can:
        return "MISSING", f"The windows are few enough if both facing walls manage EI {half}, but they do not say it ({where('between_all')}). {alone}{guess}", ids  # fmt: skip
    return "CLOSE" if any(unknown) else "OK", f"Both facing walls manage EI {half}, and the unclassed windows are few enough ({where('between_all')}){guess}", ids  # fmt: skip


def _neighbour_rows(result: Result, bodies) -> list[Row]:
    group, rules, name = "Other buildings", result.rules, "Between the buildings in the model"
    least = rules.n("between")
    pairs = [(a.distance(b), a, b) for i, a in enumerate(bodies) for b in bodies[i + 1 :]]
    if least is None:
        return [Row(name, metres(min(p[0] for p in pairs)), "FACT", "The shortest distance", group=group)] if pairs else []  # fmt: skip
    near = [p for p in pairs if p[0] < least - 1e-6]
    small = [p for p in near if result.settings.house and min(p[1].area, p[2].area) <= rules.n("between_small", 0.0)]
    rows = []
    for distance, a, b in sorted((p for p in near if p not in small), key=lambda p: p[0]):
        found = _between(result, distance, a, b)
        if found is None:
            rows.append(Row(name, metres(distance), "OK", rules.cited("They hold one and the same compartment", "between_same"), group=group))  # fmt: skip
        else:
            state, note, ids = found
            rows.append(Row(name, metres(distance), state, f"Less than {least:.0f} m. {note}".strip(), ids, group))
    if small:
        rows.append(Row(name, metres(min(p[0] for p in small)), "OK", rules.cited(f"Sheds of at most {rules.n('between_small', 0.0):.0f} m² may stand closer", "between_small"), group=group))  # fmt: skip
    if len(bodies) > 1 and not near:
        rows.append(Row(name, f"{least:.0f} m or more", "OK", rules.cite("between"), group=group))
    text = f"Measure to the buildings around: {least:.0f} m or more needs nothing"
    if result.kind and result.kind.boundary and not result.kind.designed:
        full = max((ar.compartment_ei(rules, result.kind, c.use, "", False, result.settings.load, result.settings.sprinkler) or 0 for c in result.building.cells if c.kind != cp.ESCAPE), default=0)  # fmt: skip
        full = max(full, int(rules.n("ei_sleeping", 0)))
        text += f". Closer, and with nothing known of the neighbour's wall, the own wall has to manage EI {full} without unclassed windows (EI {full} because the neighbour may be dwellings)"  # fmt: skip
        if result.kind.split and rules.n("ei_facing"):
            text += f". {ar.facing_buildings(rules, least - 1, result.kind, result.kind)}"
    rows.append(Row("Neighbours outside the model", "Not known", "MISSING", rules.cited(text, "between_all"), group=group))  # fmt: skip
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
        full = rules.uses[s.use].sprinklers_full
        has = s.sprinkler == ar.FULL or (s.sprinkler and not full)
        text = f"In this use {what} must have them" + (", full ones: residential sprinklers are not enough" if full else "")  # fmt: skip
        rows.append(Row("Sprinklers", "Yes" if has else "Needed", "OK" if has else "BAD", rules.cited(text, "sprinklers"), group="Alarm"))  # fmt: skip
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
    unchecked = list(result.rules.unchecked)
    if result.rules.uses[result.settings.use].care_home and not _homes(result):
        unchecked.insert(0, ("Walls between the dwellings", "The rooms do not say which dwelling they belong to: gather each dwelling in a zone, then it becomes a compartment", "boundaries"))  # fmt: skip
    out += [Row(name, "", "FACT", result.rules.cited(text, *about.split()), group="Not checked") for name, text, about in unchecked]  # fmt: skip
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
            headline = f"Building class {result.br}, {rules.called(s.use)}: " + (", ".join(words) if words else "nothing found that breaks the simple rules, of what was checked")  # fmt: skip
    rests = [
        rules.law or "No rule set: the figures are measured, nothing is judged",
        *([rules.read] if rules.read else []),
        f"The ground: {'a terrain in the model' if b.has_terrain else f'level with {b.entry_why}' + (', as ticked here' if s.ground else '')}",
        f"Ways are measured with right-angled turns along the building's main direction, on a grid of 0.1 m, without furniture. A stair counts {rules.n('stair_factor', 4.0):g} times its height",  # fmt: skip
        "The part with only one way: as far as the shortest ways to two doors can run together",
        *rules.assumed,
        "On a wall the fire class is the demand at that place, on its type what it manages",
        "Fire classes: EI 60 keeps flames and heat back for 60 minutes, R 60 carries its load as long, E only stops flames. On doors S stands for tight against smoke and C for a door closer",  # fmt: skip
    ]
    if rules.n("frame_side"):
        rests.append(f"Frame and casement take {rules.n('frame_side') * 1000:.0f} mm on each side of windows and doors (guess). Windows are taken to be openable unless the file says fixed")  # fmt: skip
    if glass := sorted({getattr(ifcopenshell.util.element.get_type(h.element), "Name", None) or h.name for h in b.holes if h.glass}):  # fmt: skip
        rests.append(f"{_some(glass)}: drawn as a window, but it slides or is called a door and stands on the floor. Counted as a door that opens from the inside without a key")  # fmt: skip
    if any(c.kind == cp.ACTIVITY and not c.given and not use.home for c in b.cells):
        rests.append("Every storey is taken as one activity, unless the rooms are gathered in zones")
    if result.kind and any(c.kind == cp.ACTIVITY and c.use == rules.premises != s.use for c in b.cells):
        rests.append(f"Premises among the apartments are taken as {rules.called(rules.premises)}")
    if s.stair:
        rests.append(f"The stairwells are {s.stair}, as chosen here")
    if s.rescue:
        rests.append("The fire brigade can help people out through windows, as ticked here")
    if s.sprinkler == ar.FULL:
        rests.append("There are full sprinklers in the whole building, as chosen here: longer ways, and lower classes where the rules allow it")  # fmt: skip
    elif s.sprinkler:
        rests.append("There are residential sprinklers, as chosen here: longer ways, but no lower fire classes")
    if result.kind and rules.loads:
        load = next((x for x in rules.loads if x.value == s.load), rules.loads[0])
        rests.append(rules.cited(f"Fire load {load.name[0].lower()}{load.name[1:]} ({load.about[0].lower()}{load.about[1:]}), as chosen here", "fire_load"))  # fmt: skip
        if not s.timber and rules.n("timber_storeys") and result.above > rules.n("timber_storeys"):
            rests.append("The load-bearing frame does not burn, or is covered so that it cannot. A timber frame has to be ticked")  # fmt: skip
    files = [x.name for x in b.sources]
    rooms = {r.guid: (v.text, v.state) for r, v in result.rooms.items() if v.text}
    order = ("BAD", "MISSING", "CLOSE", "OK", "FACT")
    groups = list(dict.fromkeys(r.group for r in rows))
    rows = sorted(rows, key=lambda r: (groups.index(r.group), order.index(r.state)))
    return Answer("FIRE", headline, state, rows, rests, left_out, files, rooms)
