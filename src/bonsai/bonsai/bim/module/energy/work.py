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
"""From the envelope, the constructions and the settings to the answer. No Blender here (fork, 2026-12-31).

Every number that is an assumption comes out in Answer.rests_on. Nothing here proves that a building complies: it is an early
estimate for the one who draws."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from . import constructions, thermal
from .envelope import Envelope
from .rules import CARRIERS, HEATING, PUMPS, Demand, RuleSet

CLOSE = 0.10  # an early estimate is no better than this
DRAWN = re.compile(r"(.*?: )(\d+) % (timber in \d+ mm, as its frame is drawn)$")
LEAST = 0.3  # m²: smaller pieces are counted, but get no line of their own
LINES = 15  # rows of what loses the most
COLD = 0.5  # of the loss towards a room that is not heated (TABULA)
GROUND = 2.0  # W/mK, ground that is not known (SAP 2012). Clay 1.5
STAND_IN = {"ROOF": 0.13, "WALL": 0.18, "FLOOR": 0.15, "WINDOW": 1.1, "DOOR": 1.1}  # BFS 2026:9 appendix 2 table 6
PLACE = {"WALL": "WALL", "CURTAIN": "WALL", "ROOF": "ROOF", "FLOOR": "FLOOR", "GROUND": "GROUND"}
LIKE = {"CURTAIN": "WINDOW", "GROUND": "FLOOR"}
# W/mK, measured inside. SBUF 12801 table 7: sandwich, concrete insulated outside, light wall between concrete floors
PSI = {
    "SANDWICH": {"STOREY": 0.022, "CORNER": 0.064, "ROOF_EDGE": 0.103, "GROUND_EDGE": 0.282, "WINDOW": 0.116},
    "OUTSIDE": {"STOREY": 0.001, "CORNER": 0.056, "ROOF_EDGE": 0.125, "GROUND_EDGE": 0.246, "WINDOW": 0.108},
    "INFILL": {"STOREY": 0.025, "CORNER": 0.056, "ROOF_EDGE": 0.119, "GROUND_EDGE": 0.234, "WINDOW": 0.079},
}
PSI_WORDS = {"SANDWICH": "concrete sandwich walls", "OUTSIDE": "concrete insulated on the outside", "INFILL": "light walls between concrete floors"}  # fmt: skip
SHARE = 0.20  # of all other losses, where no open figures were found (timber houses): a rule of thumb, not confirmed
RECOVERY = 0.80  # Boverket's impact assessment of BFS 2026:9. The product's own value is better
SFP = {"BALANCED": 1.5, "EXHAUST": 0.5}  # kW per m³/s, BBR 9:6 (BFS 2020:4)
RUNNING = {
    "HOUSE": 6.0
}  # kWh/m² for fans, pumps and common light: Boverket's reference buildings, supply and exhaust air
RUNNING_ELSE = 12.0
CIRCULATION = 6.0  # kWh/m², the same source. Not in one- and two-family houses
AIRING = 4.0  # kWh/m², BEN (BFS 2017:6) 2 kap. 6 §
CONTROL = 1.05  # heat lost because no control is perfect. Our own allowance
PUMP = 2.6  # heat for each kWh: Boverket's own ratio between electricity and district heating, 1.8 / 0.7
WATER = {"DISTRICT": 1.0, "ELECTRIC": 1.0, "EXHAUST_PUMP": 1.7, "AIR_PUMP": 2.0, "GROUND_PUMP": 2.5, "BIO": 0.75}  # BEN table 3:2  # fmt: skip
TIGHT = {
    "TIGHT": 0.3,
    "STANDARD": 0.6,
}  # l/s m² at 50 Pa. Our own choice; 0.6 was BBR's limit for buildings up to 50 m²
G, ANGLE, SHADE = 0.57, 0.9, 0.5  # triple glass with one soft coat, SAP 2012 table 6b; Sveby 2.0: 0.71 x 0.71
GLAZED = {"WINDOW": 0.7, "CURTAIN": 0.8}  # SAP 2012 table 6c: wood, metal
CAPACITY = (28.0, 69.0, 125.0)  # Wh/m²K: light, medium, heavy. SAP 2012 table 1f
VENTILATION = {"BALANCED": "Supply and exhaust with heat recovery", "EXHAUST": "Exhaust only"}


@dataclass
class Settings:
    rules: str = "SE_BFS2026"
    place: str = "Uppsala"
    category: str = "HOUSE"
    heating: str = "DISTRICT"
    ventilation: str = "BALANCED"
    recovery: float = RECOVERY
    tight: str = "STANDARD"
    pump: float = PUMP
    bridges: float = 0.0  # share of the other losses. 0: worked out from lengths where there are figures


@dataclass
class Thing:
    """One element, as the model describes it."""

    key: str
    guid: str
    name: str  # of its type
    group: tuple  # the elements that are one row
    file: str
    declared: float | None = None
    raws: tuple = ()
    lacks: str = ""  # why there are no layers
    frame: constructions.Studs | None = None
    g: float | None = None
    glazed: float | None = None
    thick: float = 0.3
    plan: float = 0.0  # m² of a floor


@dataclass
class Group:
    """All of one type that belongs to the envelope."""

    kind: str
    name: str
    file: str
    area: float = 0.0
    loss: float = 0.0  # W/K
    ids: list = field(default_factory=list)
    source: str = ""
    lacks: list = field(default_factory=list)
    keys: list = field(default_factory=list)

    @property
    def u(self) -> float:
        return self.loss / self.area if self.area else 0.0


@dataclass
class Outcome:
    settings: Settings
    env: Envelope
    groups: list[Group] = field(default_factory=list)
    losses: thermal.Losses = None
    known: float = 1.0  # share of the envelope with a U-value that is not a stand-in
    mean_u: float = 0.0
    mean_limit: object = None
    energy: float | None = None
    energy_limit: object = None
    power: float | None = None
    power_limit: object = None
    need: Demand | None = None
    year: thermal.Year | None = None
    rests_on: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    storeys: int = 1


def _unique(items) -> list:
    return list(dict.fromkeys(items))


def u_of(thing: Thing, kind: str, ground=None) -> tuple[float | None, str, constructions.Result | None]:
    """(U, where it comes from, how it was worked out). ground: (area, edge, thickness of the walls)."""
    if thing.declared:
        return thing.declared, "declared", None
    if kind in ("WINDOW", "DOOR", "CURTAIN"):
        return None, "", None
    made = constructions.work_out(thing.raws, PLACE[kind], thing.name, thing.frame)
    if made.lacks:
        if not thing.raws and thing.lacks:
            made.lacks = [thing.lacks]
        return None, "", made
    if kind == "GROUND":
        try:
            return thermal.ground_u(*ground, GROUND, made.r), "layers", made
        except thermal.NeedsDetail as error:
            made.lacks.append(str(error))
            return None, "", made
    return made.u, "layers", made


def work_out(env: Envelope, things: dict[str, Thing], settings: Settings, rules: RuleSet, north: float, flats: int = 0) -> Outcome:  # fmt: skip
    """north: the way true north points in the 3D view, radians. Raises ValueError with a sentence for the user."""
    out = Outcome(settings, env)
    if env.floor < 1.0 or not env.parts:
        raise ValueError("No storey here is enclosed by outer walls: nothing to work out. Do the walls meet, and are they on a storey?")  # fmt: skip
    walls = [p for p in env.parts if p.kind == "WALL"]
    thick = sum(things[p.key].thick * p.area for p in walls) / max(sum(p.area for p in walls), 1e-9) if walls else 0.3
    on_ground = (env.ground[0], env.ground[1], thick)
    stand_in = lambda kind: l.value if (l := rules.part_u(LIKE.get(kind, kind))) else STAND_IN[LIKE.get(kind, kind)]

    groups: dict[tuple, Group] = {}
    kinds, heavy_walls, guesses = defaultdict(float), 0.0, []
    for p in env.parts:
        if p.area <= 1e-6:
            continue
        thing = things[p.key]
        u, source, made = u_of(thing, p.kind, on_ground)
        for key, area in p.others.items():  # another element in the same place, as in a model of the structure
            if area > 0.6 * p.area and key in things:
                other = u_of(things[key], p.kind, on_ground)
                if other[0] is not None and (u is None or other[0] < u):
                    thing, (u, source, made) = things[key], other
        group = groups.setdefault((p.kind, thing.group), Group(p.kind, thing.name, thing.file))
        if u is None:
            u, source = stand_in(p.kind), "stand-in"
            group.lacks += made.lacks if made else ["U-value"]
        group.source = source if group.source in ("", source) else "partly missing"
        group.area += p.area
        group.loss += u * (p.area - (1 - COLD) * p.cold_room)
        group.ids.append(thing.guid)
        group.keys.append(thing.key)
        if made:
            guesses += made.guesses
        if p.kind == "WALL":
            kind = made.kind if made else ""
            kinds[kind] += p.area
            heavy_walls += p.area if made and made.heavy else 0.0
        if p.cold_room > 0.5:
            out.rests_on.append(f"{thing.name}: {p.cold_room:.0f} m² towards a storey that is not heated, which loses half as much")  # fmt: skip
    for g in groups.values():
        g.lacks = _unique(g.lacks)
    out.groups = sorted(groups.values(), key=lambda g: -g.loss)
    gap = sum(env.gaps.values())
    loss = sum(g.loss for g in out.groups)
    for name, area in env.gaps.items():
        loss += area * stand_in("ROOF" if name.startswith("roof") else "FLOOR" if name.startswith("floor") else "WALL")
    total = env.area
    unknown = gap + sum(g.area for g in out.groups if g.source in ("stand-in", "partly missing"))
    out.known = 1 - unknown / total

    floors = [t for t in things.values() if t.plan > 0]
    heavy = sum(t.plan for t in floors if constructions.work_out(t.raws, "FLOOR", t.name).heavy)
    heavy_floor = heavy > 0.5 * max(sum(t.plan for t in floors), 1e-9)
    heavy_wall = heavy_walls > 0.5 * max(sum(p.area for p in walls), 1e-9)
    bridges = _bridges(out, env, settings, kinds, heavy_floor, loss)
    out.losses = thermal.Losses(loss, bridges, total)
    out.mean_u = out.losses.mean
    out.storeys = sum(1 for s in env.storeys if s.heated and s.floor > 1)
    out.mean_limit = rules.mean_u(settings.category, env.floor, out.storeys)
    if why := rules.applies(env.floor):
        out.notes.append(why)
        out.mean_limit = None

    use, said = rules.use(settings.category, env.floor, flats)
    if use is None:
        out.notes += said
    else:
        out.rests_on += said
        _energy(out, things, rules, use, north, flats, CAPACITY[int(heavy_floor) + int(heavy_wall)], bool(why))
    out.rests_on += _unique(_gathered(guesses))
    return out


def _bridges(out: Outcome, env: Envelope, settings: Settings, kinds: dict, heavy_floor: bool, loss: float) -> float:
    if settings.bridges > 0:
        out.rests_on.append(f"Thermal bridges: {settings.bridges * 100:.0f} % of the other losses, as typed")
        return settings.bridges * loss
    most = max(kinds, key=kinds.get) if kinds else ""
    kind = most if most in PSI else "INFILL" if most in ("TIMBER", "STEEL") and heavy_floor else ""
    if not kind:
        out.rests_on.append(f"Thermal bridges: {SHARE * 100:.0f} % of the other losses. A rule of thumb: no open figures were found for walls like these. Type your own when you have them")  # fmt: skip
        return SHARE * loss
    lengths = {k: env.lengths.get(k, 0.0) for k in PSI[kind]}
    names = {"STOREY": "floor edges", "CORNER": "corners", "ROOF_EDGE": "roof edge", "GROUND_EDGE": "edge on the ground", "WINDOW": "around windows and doors"}  # fmt: skip
    out.rests_on.append(f"Thermal bridges as in {PSI_WORDS[kind]} (SBUF 12801): " + ", ".join(f"{m:.0f} m {names[k]}" for k, m in lengths.items()) + ". Balconies and inner walls are not counted")  # fmt: skip
    return sum(PSI[kind][k] * m for k, m in lengths.items())


def _energy(out: Outcome, things: dict, rules: RuleSet, use, north: float, flats: int, capacity: float, exempt: bool) -> None:  # fmt: skip
    import math

    s, env, floor = out.settings, out.env, out.env.floor
    climate = rules.climate(s.place)
    exhaust = s.ventilation == "EXHAUST" or s.heating == "EXHAUST_PUMP"
    recovered = 0.0 if exhaust else s.recovery
    out.losses.ventilation = thermal.ventilation(use.air, floor, recovered)
    out.losses.leakage = thermal.leakage(TIGHT[s.tight], env.area)
    glass, plain = [], False
    for p in env.parts:
        t = things[p.key]
        if p.kind == "DOOR" and t.glazed is None or p.kind not in ("WINDOW", "CURTAIN", "DOOR"):
            continue
        plain = plain or t.g is None
        through = (t.g or G) * ANGLE * (t.glazed if t.glazed is not None else GLAZED[p.kind]) * SHADE
        glass.append(thermal.Glass(p.area, math.degrees(north - p.azimuth) % 360, through, p.tilt))
    y = thermal.year(out.losses.total, floor, use.inside, climate.temperatures, climate.sun, climate.latitude, use.inner, glass, capacity)  # fmt: skip
    out.year = y
    home = s.category in ("HOUSE", "FLATS")
    pump = s.heating in PUMPS
    factor = s.pump if pump else 0.75 if s.heating == "BIO" else 1.0
    running = RUNNING.get(s.category, RUNNING_ELSE)
    if not home:
        running += SFP["BALANCED"] * (use.air - 0.43) * 8.76
    if exhaust:
        running -= (SFP["BALANCED"] - SFP["EXHAUST"]) * use.air * 8.76
    _name, carrier, water = HEATING[s.heating]
    circulation = 0.0 if s.category == "HOUSE" else CIRCULATION
    need = Demand(y.total / floor * CONTROL + (AIRING if home else 0.0), use.hot_water, circulation, running, factor, WATER[s.heating], carrier, water)  # fmt: skip
    out.need = need
    out.energy = rules.energy(need, s.place)
    if not exempt:
        out.energy_limit = rules.energy_limit(s.category, floor, s.place)
    if carrier == "ELECTRICITY":
        room = out.losses.total * (use.inside - thermal.coldest(y.hours, climate.coldest)) / floor
        hot = use.hot_water / 365 / 2 * 1000  # a day's hot water made in two hours
        out.power = rules.power(s.category, floor, flats, room, hot, circulation / 8.76, factor)
        if not exempt:
            out.power_limit = rules.power_limit(s.category, floor, s.place)
        out.rests_on.append(f"Coldest day {thermal.coldest(y.hours, climate.coldest):g} °C in {climate.place} (Boverket, DVUT 1991-2020)")  # fmt: skip
    r = out.rests_on
    r += climate.said
    origin = "Boverket's general ratio, not your product" if abs(factor - PUMP) < 0.01 else "as typed"
    r.append(f"Heating: {HEATING[s.heating][0].lower()}" + (f", {factor:.1f} kWh of heat for each kWh ({origin}), {WATER[s.heating]:g} for hot water (old BEN table 3:2)" if pump else ""))  # fmt: skip
    r.append("Ventilation: exhaust only, nothing recovered" if exhaust else f"Ventilation: {recovered * 100:.0f} % of the heat in the exhaust air is recovered{' (a general value)' if abs(recovered - RECOVERY) < 0.001 else ''}")  # fmt: skip
    r.append(f"Air leakage: {TIGHT[s.tight]:g} l/s m² at 50 Pa (assumed), a twentieth of it in ordinary weather (rule of thumb)")  # fmt: skip
    r.append(f"Sun through windows: half is shaded away by curtains and surroundings (Sveby)" + (f". Glass that says nothing lets {G * 100:.0f} % through and fills {GLAZED['WINDOW'] * 100:.0f} % of the window" if plain else ""))  # fmt: skip
    r.append(f"{CONTROL * 100 - 100:.0f} % added for control" + (f" and {AIRING:g} kWh/m² for airing (old BEN; Boverket has not said yet what applies now)" if home else ""))  # fmt: skip
    r.append(f"Fans, pumps and common light: {running:.1f} kWh/m² (from Boverket's reference buildings)" + (f". Hot water that circulates: {circulation:g} kWh/m²" if circulation else ""))  # fmt: skip
    r.append(f"The building stores {capacity:g} Wh/m²K ({'light' if capacity < 30 else 'medium' if capacity < 100 else 'heavy'}, from its floors and walls)")  # fmt: skip
    if env.ground[0]:
        r.append(f"The ground is not known: {GROUND:g} W/mK. {env.ground[0]:.0f} m² of floor lie on it, with {env.ground[1]:.0f} m of edge")  # fmt: skip
    if use.cooled:
        out.notes.append("Cooling is not worked out: the real number is higher")


# ---------------------------------------------------------------- telling it


def judge(value: float, limit, known: float = 1.0, at_best: str = "OK") -> tuple[str, str]:
    """(state, words)"""
    if limit is None:
        return "FACT", ""
    margin = (limit.value - value) / limit.value
    if abs(margin) < CLOSE:
        return "CLOSE", "too close to call: ask an energy consultant"
    if margin < 0:
        return "BAD", f"{-margin * 100:.0f} % too much"
    if known < 0.98:
        return "MISSING", "would hold, but not everything is known"
    return at_best, f"holds with {margin * 100:.0f} % to spare" if at_best == "OK" else "seems to hold"


KIND_WORDS = {"WALL": "Outer wall", "CURTAIN": "Glass wall", "WINDOW": "Window", "DOOR": "Door", "ROOF": "Roof", "FLOOR": "Floor over open air", "GROUND": "Floor on the ground"}  # fmt: skip
SOURCES = {"declared": "as declared on the type", "layers": "worked out from its layers", "stand-in": "not known: a common value is used", "partly missing": "not known for all of them"}  # fmt: skip


def _headline(head: list) -> str:
    """[(number and limit, what that means)]. What holds for all of them is said once."""
    if len({words for _n, words in head}) > 1:
        return ". ".join(f"{number}: {words}" if words else number for number, words in head) + "."
    words = head[0][1]
    return ". ".join([number for number, _w in head] + ([words[0].upper() + words[1:]] if words else [])) + "."


def _gathered(lines: list[str]) -> list[str]:
    """Walls of one type have frames of their own: one line for all of them."""
    found: dict = {}
    for line in lines:
        if m := DRAWN.match(line):
            found.setdefault((m[1], m[3]), []).append(int(m[2]))
    out, told = [], set()
    for line in lines:
        m = DRAWN.match(line)
        if m is None:
            out.append(line)
        elif (key := (m[1], m[3])) not in told:
            told.add(key)
            low, high = min(found[key]), max(found[key])
            out.append(f"{m[1]}{low if low == high else f'{low} to {high}'} % {m[3]}")
    return out


def tell(out: Outcome, rules: RuleSet):
    """The Answer for the window."""
    from bonsai.bim.module.analysis.answer import Answer, Row

    s, env, losses = out.settings, out.env, out.losses
    rows, states = [], []
    group = "Answer"
    state, words = judge(out.mean_u, out.mean_limit, out.known)
    states.append(state)
    limit = f", limit {out.mean_limit.value:.2f}" if out.mean_limit else ""
    rows.append(Row("Mean U-value (Um)", f"{out.mean_u:.2f} W/m²K{limit}", state, _sentence(words, out.mean_limit and out.mean_limit.source), group=group))  # fmt: skip
    head = [(f"Um {out.mean_u:.2f}{limit}", words)]
    if out.energy is not None:
        state, words = judge(out.energy, out.energy_limit, out.known, "CLOSE" if "Cooling" in " ".join(out.notes) else "OK")  # fmt: skip
        states.append(state)
        limit = f", limit {out.energy_limit.value:.0f}" if out.energy_limit else ""
        rows.append(Row(rules.energy_name, f"{out.energy:.0f} {rules.energy_unit}{limit}", state, _sentence(words, out.energy_limit and out.energy_limit.source, "An early estimate, ±10 % at best"), group=group))  # fmt: skip
        head.insert(0, (f"{rules.energy_name.split(' (')[-1].rstrip(')')} {out.energy:.0f}{limit}", words))
    if out.power is not None:
        state, words = judge(out.power, out.power_limit, out.known, "CLOSE")
        near = state == "BAD" or "too close" in words
        states.append("CLOSE" if near else "OK" if state == "CLOSE" else state)  # no official formula: it can warn, not condemn  # fmt: skip
        limit = f", limit {out.power_limit.value:.1f}" if out.power_limit else ""
        rows.append(Row(rules.power_name, f"{out.power:.1f} {rules.power_unit}{limit}", "CLOSE" if state == "BAD" else state, _sentence(rules.power_note, words, out.power_limit and out.power_limit.source), group=group))  # fmt: skip
        if near:
            head.append((f"{rules.power_name} {out.power:.1f}{limit}", f"{words}, but {rules.power_note[0].lower()}{rules.power_note[1:]}"))  # fmt: skip
    elif out.need is not None:
        rows.append(Row(rules.power_name, "none", "FACT", f"Heated with {CARRIERS[out.need.heating_carrier]}", group=group))  # fmt: skip
    rows += [Row("Note", "", "CLOSE", n, group=group) for n in out.notes]

    group = "To be told first"
    shown = [g for g in out.groups if g.area >= LEAST]
    for kind in ("WALL", "ROOF", "GROUND", "FLOOR"):
        for g in (g for g in shown if g.kind == kind and g.lacks):
            note = f"{'; '.join(g.lacks)}. Until then U {g.u:.2f} is used"
            rows.append(
                Row(f"{KIND_WORDS[kind]} {g.name}", f"{g.area:.0f} m²", "MISSING", _sentence(note), g.ids, group)
            )
    for kind in ("CURTAIN", "WINDOW", "DOOR"):
        some = [g for g in shown if g.kind == kind and g.lacks]
        if not some:
            continue
        names = _unique(g.name for g in some)
        named = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
        note = f"Type what they let through (ThermalTransmittance): {named}. Until then a common value is used"
        rows.append(Row(f"{KIND_WORDS[kind]}s without a U-value", f"{sum(g.area for g in some):.0f} m²", "MISSING", note, [i for g in some for i in g.ids], group))  # fmt: skip
    for name, area in env.gaps.items():
        if area > 0.5:
            rows.append(Row(f"No {name}", f"{area:.0f} m²", "MISSING", "Nothing was found here. Is it in a file that is not linked?", group=group))  # fmt: skip

    group = "What loses the most heat"
    total = losses.total
    lines = []
    for g in shown:
        aim = rules.part_u(LIKE.get(g.kind, g.kind))
        better = ""
        if aim and g.source != "stand-in" and g.u > aim.value * 1.05:
            less = (g.u - aim.value) * g.area
            better = f". With U {aim.value:g} Um would be {out.mean_u - less / losses.area:.2f}"
        note = f"{g.area:.0f} m², U {g.u:.2f}, {SOURCES[g.source]}{better}"
        lines.append((g.loss, Row(f"{KIND_WORDS[g.kind]} {g.name}", "", "MISSING" if g.lacks else "FACT", note, g.ids, group)))  # fmt: skip
    lines.append((losses.bridges, Row("Thermal bridges", "", "FACT", "Where walls, floors, roof and windows meet", group=group)))  # fmt: skip
    if out.energy is not None:
        lines.append((losses.ventilation, Row("Ventilation", "", "FACT", "Heat recovery makes it smaller" if s.ventilation == "EXHAUST" else "After heat recovery", group=group)))  # fmt: skip
        lines.append((losses.leakage, Row("Air leakage", "", "FACT", "A tight house is made on the site: it is measured there", group=group)))  # fmt: skip
    lines.sort(key=lambda l: -l[0])
    if len(lines) > LINES:
        rest = lines[LINES - 1 :]
        lines = lines[: LINES - 1]
        lines.append((sum(l for l, _r in rest), Row(f"{len(rest)} more", "", "FACT", "Each of them less than the ones above", [i for _l, r in rest for i in r.ids], group)))  # fmt: skip
    for loss, row in lines:
        row.value = f"{loss / total * 100:.0f} %, {loss:.0f} W/K"
        rows.append(row)

    if out.year is not None:
        floor, group = env.floor, "The year, kWh for each m² of floor"
        n = out.need
        for name, value in (("Heat lost", out.year.loss), ("Sun that is of use", -out.year.sun), ("People and appliances", -out.year.inner)):  # fmt: skip
            rows.append(Row(name, f"{value / floor:.0f}", group=group))
        rows.append(Row("Heating", f"{n.heating:.0f}", group=group, note="With control and airing"))
        rows.append(Row("Hot water", f"{n.hot_water + n.circulation:.0f}", group=group))
        rows.append(Row("Fans, pumps, common light", f"{n.running:.0f}", group=group))

    unknown = f" {(1 - out.known) * 100:.0f} % of the envelope has no U-value." if out.known < 0.98 else ""
    rests = [f"Rules: {rules.name}" + (f", {rules.link}" if rules.link else ""), f"{rules.categories.get(s.category, s.category)} in {s.place}, {out.storeys} heated storey{'s' if out.storeys != 1 else ''}, Atemp (heated floor area) {env.floor:.0f} m², envelope {losses.area:.0f} m² measured inside"]  # fmt: skip
    if env.voids > 1:
        rests.append(f"{env.voids:.0f} m² of open air above a room below is not counted as floor. Holes up to 5 m² are taken for stairs")  # fmt: skip
    if env.leaking:
        rests.append(f"The outer walls of {', '.join(env.leaking)} do not meet all the way round: the edge of the floor is used there")  # fmt: skip
    if env.guessed_height:
        rests.append(f"No ceiling was found over part of {', '.join(env.guessed_height)}: 2.4 m is used there")
    if any(p.buried for p in env.parts):
        rests.append("Walls under the ground are counted as if they stood in the open: the real loss is smaller")
    rests.append("Not applied: the 1.90 m rule under sloping ceilings, and shafts. An early estimate, not proof for a permit")  # fmt: skip
    order = ("BAD", "MISSING", "CLOSE", "OK", "FACT")
    worst = min(states, key=order.index)
    if out.known < 0.98 and worst in ("CLOSE", "OK"):
        worst = "MISSING"
    return Answer("ENERGY", _headline(head) + unknown, worst, rows, rests + _unique(out.rests_on))


def _sentence(*parts) -> str:
    return ". ".join(p[0].upper() + p[1:] for p in parts if p)
