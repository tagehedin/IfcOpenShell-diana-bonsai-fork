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

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

from . import constructions, glass, thermal
from .envelope import Envelope
from .rules import CARRIERS, HEATING, PUMPS, Demand, RuleSet

CLOSE = 0.10  # nearer the limit than this, nothing is promised. Not a measured accuracy: no finished calculation was compared yet
CAREFUL = "Not validated against finished calculations yet"
DRAWN = re.compile(r"(.*?: )(\d+) % (timber in \d+ mm, as its frame is drawn)$")
LEAST = 0.3  # m²: smaller pieces are counted, but get no line of their own
LINES = 15  # rows of what loses the most
COLD = 0.5  # of the loss towards a room that is not heated (TABULA)
GROUND = {
    "UNKNOWN": 2.0,
    "CLAY": 1.5,
    "SAND": 2.0,
    "ROCK": 3.5,
}  # W/mK. BR 443 section on ground floors; SAP 2012 the same
GROUND_WORDS = {"UNKNOWN": "not known, taken as sand or gravel", "CLAY": "clay or silt", "SAND": "sand or gravel", "ROCK": "rock"}  # fmt: skip
STAND_IN = {"ROOF": 0.13, "WALL": 0.18, "FLOOR": 0.15, "WINDOW": 1.1, "DOOR": 1.1}  # BFS 2026:9 appendix 2 table 6
PLACE = {"WALL": "WALL", "CURTAIN": "WALL", "ROOF": "ROOF", "FLOOR": "FLOOR", "GROUND": "GROUND"}
LIKE = {"CURTAIN": "WINDOW", "GROUND": "FLOOR"}
# W/mK, measured inside, floor edges counted in the walls. SBUF 12801 table 7: sandwich, concrete insulated outside, light wall
# between concrete floors. TIMBER: SINTEF Byggforsk report 25 (2008) table 6, "normale løsninger"; its roof edge is 0.02 at the
# eaves and 0.03 at the gables: 0.03 is used for all
PSI = {
    "TIMBER": {"STOREY": 0.0, "CORNER": 0.03, "ROOF_EDGE": 0.03, "GROUND_EDGE": 0.09, "WINDOW": 0.05},
    "SANDWICH": {"STOREY": 0.022, "CORNER": 0.064, "ROOF_EDGE": 0.103, "GROUND_EDGE": 0.282, "WINDOW": 0.116},
    "OUTSIDE": {"STOREY": 0.001, "CORNER": 0.056, "ROOF_EDGE": 0.125, "GROUND_EDGE": 0.246, "WINDOW": 0.108},
    "INFILL": {"STOREY": 0.025, "CORNER": 0.056, "ROOF_EDGE": 0.119, "GROUND_EDGE": 0.234, "WINDOW": 0.079},
}
PSI_WORDS = {"TIMBER": "a timber house with ordinary details (SINTEF report 25)", "SANDWICH": "concrete sandwich walls (SBUF 12801)", "OUTSIDE": "concrete insulated on the outside (SBUF 12801)", "INFILL": "light walls between concrete floors (SBUF 12801)"}  # fmt: skip
# W/K for each m² of warm floor, where the kind of wall is not known: the most of the three values of NS 3031 that SINTEF report 25
# quotes on p. 47 (timber 0.05; concrete, masonry or steel with 10 cm of insulation outside it 0.09, with 5 cm 0.12). Norwegian, 2008
UNKNOWN_BRIDGES = 0.12
RECOVERY = 0.80  # Boverket's impact assessment of BFS 2026:9. The product's own value is better
SFP = {"BALANCED": 1.5, "EXHAUST": 0.5, "EXHAUST_PUMP": 0.75}  # kW per m³/s, BBR 9:6 (BFS 2020:4)
CIRCULATION = 6.0  # kWh/m² for every kind of building: impact assessment of BFS 2026:9, p. 81
AIRING = 4.0  # kWh/m², BEN (BFS 2017:6) 2 kap. 6 §
CONTROL = 1.05  # heat lost because no control is perfect. It has to be counted (Boverket's page, step 2); how much is our own guess
PUMP = 2.6  # heat for each kWh: Boverket's own ratio between electricity and district heating, 1.8 / 0.7
WATER = {"DISTRICT": 1.0, "ELECTRIC": 1.0, "EXHAUST_PUMP": 1.7, "AIR_PUMP": 2.0, "GROUND_PUMP": 2.5, "BIO": 0.75}  # BEN table 3:2  # fmt: skip
TIGHT = {
    "TIGHT": 0.3,
    "STANDARD": 0.6,
}  # l/s m² at 50 Pa. Our own choice; 0.6 was BBR's limit for buildings up to 50 m²
G, ANGLE, SHADE = 0.57, 0.9, 0.5  # triple glass with one soft coat, SAP 2012 table 6b; Sveby 2.0: 0.71 x 0.71
GLAZED = {"WINDOW": 0.7, "CURTAIN": 0.8}  # SAP 2012 table 6c: wood, metal
CAPACITY = (28.0, 69.0, 125.0)  # Wh/m²K: light, medium, heavy. SAP 2012 table 1f
CIRCULATES = {"YES": "Yes, or not decided", "NO": "No"}
PLANS = {"AUTO": "By itself", "ONE": "One storey", "MORE": "More than one"}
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
    ground: str = "UNKNOWN"
    circulation: str = "YES"
    plans: str = "AUTO"


@dataclass
class Room:
    """What the model says about the use of a room."""

    guid: str
    name: str
    area: float
    cold: bool = False  # not meant to be warmer than 10 °C
    excluded: str = ""  # why it is not to be counted: "marked", or the word in its name
    garage: bool = False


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
    light: float | None = None  # the least LT that Daylight has found for it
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
    buried: bool = False  # against the ground around a cellar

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
    power_careful: float | None = None  # without the heat of people and appliances
    power_limit: object = None
    held_back: list[str] = field(default_factory=list)
    """Why nothing here may be said to hold."""
    counted: float = 0.0  # m² of floor that the energy number is for
    need: Demand | None = None
    year: thermal.Year | None = None
    rests_on: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    storeys: int = 1
    windows: glass.Needs | None = None


def _unique(items) -> list:
    return list(dict.fromkeys(items))


def u_of(thing: Thing, kind: str, ground=None) -> tuple[float | None, str, constructions.Result | None]:
    """(U, where it comes from, how it was worked out). ground: (area, edge, thickness of the walls, W/mK of the ground)."""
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
            return thermal.ground_u(*ground, made.r), "layers", made
        except thermal.NeedsDetail as error:
            made.lacks.append(str(error))
            return None, "", made
    return made.u, "layers", made


def work_out(env: Envelope, things: dict[str, Thing], settings: Settings, rules: RuleSet, north: float, flats: int = 0, rooms=(), at=None) -> Outcome:  # fmt: skip
    """north: the way true north points in the 3D view, radians. rooms: [Room] of the warm storeys. at: latitude and longitude of
    the site. Raises ValueError with a sentence for the user."""
    out = Outcome(settings, env)
    if env.floor < 1.0 or not env.parts:
        raise ValueError("No storey here is enclosed by outer walls: nothing to work out. Do the walls meet, and are they on a storey?")  # fmt: skip
    walls = [p for p in env.parts if p.kind == "WALL"]
    thick = sum(things[p.key].thick * p.area for p in walls) / max(sum(p.area for p in walls), 1e-9) if walls else 0.3
    on_ground = (env.ground[0], env.ground[1], thick, GROUND[settings.ground])
    cellar = {s.name for s in env.storeys if s.heated and s.below_ground and s.floor > 1}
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
        # nothing here knows the ground around a cellar. A U-value that is typed is taken as it is
        deep = source != "declared" and (
            p.buried > 0.5 * p.area if p.kind == "WALL" else p.kind == "GROUND" and bool(cellar)
        )
        group = groups.setdefault((p.kind, thing.group, deep), Group(p.kind, thing.name, thing.file, buried=deep))
        if deep:
            if u is None:
                u, group.lacks = stand_in(p.kind), group.lacks + (made.lacks if made else [])
            source = "buried"
            group.lacks.append(BURIED)
        elif u is None:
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
            made = made or (constructions.work_out(thing.raws, "WALL", thing.name, thing.frame) if thing.raws else None)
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
    unknown = gap + sum(g.area for g in out.groups if g.source in UNSURE)
    out.known = 1 - unknown / total

    floors = [t for t in things.values() if t.plan > 0]
    heavy = sum(t.plan for t in floors if constructions.work_out(t.raws, "FLOOR", t.name).heavy)
    heavy_floor = heavy > 0.5 * max(sum(t.plan for t in floors), 1e-9)
    heavy_wall = heavy_walls > 0.5 * max(sum(p.area for p in walls), 1e-9)
    # the slab on the ground says nothing about the floors that the walls meet
    lowest = {p.key for p in env.parts if p.kind == "GROUND"}
    upper = [t for t in floors if t.key not in lowest]
    between = sum(t.plan for t in upper if constructions.work_out(t.raws, "FLOOR", t.name).heavy) > 0.5 * max(sum(t.plan for t in upper), 1e-9)  # fmt: skip
    bridges = _bridges(out, env, settings, kinds, between, loss)
    out.losses = thermal.Losses(loss, bridges, total)
    out.mean_u = out.losses.mean
    out.storeys = sum(1 for s in env.storeys if s.heated and s.floor > 1)
    plans = {"ONE": 1, "MORE": 2}.get(settings.plans, out.storeys)
    if settings.plans == "AUTO" and settings.category == "HOUSE" and (doubt := _one_storey(env)):
        one, more = (rules.mean_u("HOUSE", env.floor, n) for n in (1, 2))
        if one and more and one.value != more.value:
            plans = 1
            out.notes.append(f"Is this one storey or more? {doubt}, and the rules do not say. The limit for one storey ({one.value:.2f}) is used until you choose; for more it is {more.value:.2f}")  # fmt: skip
    out.mean_limit = rules.mean_u(settings.category, env.floor, plans)
    if why := rules.applies(env.floor):
        out.notes.append(why)
        out.mean_limit = None

    use, said = rules.use(settings.category, env.floor, flats)
    if use is None:
        out.notes += said
    else:
        out.rests_on += said
        _energy(
            out, things, rules, use, north, flats, CAPACITY[int(heavy_floor) + int(heavy_wall)], bool(why), rooms, at
        )
    out.rests_on += _unique(_gathered(guesses))
    return out


BURIED = "it stands in the ground, which needs a calculation of its own: have it made, and type its U-value (ThermalTransmittance)"
UNSURE = ("stand-in", "partly missing", "buried")


def _one_storey(env: Envelope) -> str:
    """Why it cannot be told whether a house has one storey or more, or nothing."""
    warm = [s for s in env.storeys if s.heated and s.floor > 1]
    above = [s for s in warm if not s.below_ground]
    if len(warm) < 2:
        return ""
    if len(above) < 2:
        return "It has a cellar"
    if any(b.z - a.z < 2.0 for a, b in zip(above, above[1:])):
        return "It has floors at levels half a storey apart"
    if min(s.floor for s in above) < 0.6 * max(s.floor for s in above):
        return "One storey is much smaller than the other"
    return ""


def _bridges(out: Outcome, env: Envelope, settings: Settings, kinds: dict, heavy_floor: bool, loss: float) -> float:
    if settings.bridges > 0:
        out.rests_on.append(f"Thermal bridges: {settings.bridges * 100:.0f} % of the other losses, as typed")
        return settings.bridges * loss
    shares: dict[str, float] = defaultdict(float)  # {row of PSI: m² of walls of that kind}
    for k, area in kinds.items():
        shares["INFILL" if k in ("TIMBER", "STEEL") and heavy_floor else k if k in PSI else ""] += area
    known = {k: a for k, a in shares.items() if k}
    if not known or shares.get("", 0.0) > 0.5 * sum(shares.values()):
        out.rests_on.append(f"Thermal bridges: {UNKNOWN_BRIDGES:g} W/K for each m² of floor, as in the Norwegian NS 3031 for concrete, masonry and steel with little insulation at the joints, because the walls do not say what they are made of. Give them layers, or type your own")  # fmt: skip
        return UNKNOWN_BRIDGES * env.floor
    whole = sum(known.values())
    psi = {k: sum(PSI[kind][k] * a for kind, a in known.items()) / whole for k in PSI["TIMBER"]}
    lengths = {k: env.lengths.get(k, 0.0) for k in psi}
    names = {"STOREY": "floor edges", "CORNER": "corners", "ROOF_EDGE": "roof edge", "GROUND_EDGE": "edge on the ground", "WINDOW": "around windows and doors"}  # fmt: skip
    out.rests_on.append(f"Thermal bridges as in {' and '.join(PSI_WORDS[k] for k in known)}: " + ", ".join(f"{m:.0f} m {names[k]}" for k, m in lengths.items()) + ". Balconies and inner walls are not counted")  # fmt: skip
    return sum(psi[k] * m for k, m in lengths.items())


def _energy(out: Outcome, things: dict, rules: RuleSet, use, north: float, flats: int, capacity: float, exempt: bool, rooms=(), at=None) -> None:  # fmt: skip
    s, env, floor = out.settings, out.env, out.env.floor
    out.counted = floor
    away = _rooms(out, rules, rooms, floor)
    if away > 0.9:
        out.notes.append(f"Hardly anything is left to count: rooms for {rules.left_out_uses} are left out. No energy number is given")  # fmt: skip
        return
    # the parts that are left out are taken to lose and use as much for each m² as the rest
    out.counted = floor * (1 - away)
    billed = out.counted
    if (
        not rules.garage_counts
        and s.category != "OTHER"
        and (garage := _part(rooms, floor, lambda r: r.garage and not r.excluded))
    ):
        billed *= 1 - min(garage, 0.9)
        out.rests_on.append(f"The garage ({garage * floor:.0f} m²) is no part of Atemp in the old rules, but its heat is counted")  # fmt: skip
    dearer = out.counted / billed
    out.counted = billed
    climate = rules.climate(s.place, at)
    exhaust = s.ventilation == "EXHAUST" or s.heating == "EXHAUST_PUMP"
    recovered = 0.0 if exhaust else s.recovery
    out.losses.ventilation = thermal.ventilation(use.air, floor, recovered)
    out.losses.leakage = thermal.leakage(TIGHT[s.tight], env.area, use.air * floor if exhaust else 0.0)
    panes, plain = [], False
    for p in env.parts:
        t = things[p.key]
        if p.kind == "DOOR" and t.glazed is None or p.kind not in ("WINDOW", "CURTAIN", "DOOR"):
            continue
        plain = plain or t.g is None
        through = (t.g or G) * ANGLE * (t.glazed if t.glazed is not None else GLAZED[p.kind]) * SHADE
        panes.append(thermal.Glass(p.area, math.degrees(north - p.azimuth) % 360, through, p.tilt))
    y = thermal.year(out.losses.total, floor, use.inside, climate.temperatures, climate.sun, climate.latitude, use.inner, panes, capacity)  # fmt: skip
    out.year = y
    home = s.category in ("HOUSE", "FLATS")
    pump = s.heating in PUMPS
    factor = s.pump if pump else 0.75 if s.heating == "BIO" else 1.0
    running = use.running
    if exhaust:
        running -= (
            (SFP["BALANCED"] - SFP["EXHAUST_PUMP" if s.heating == "EXHAUST_PUMP" else "EXHAUST"]) * use.air * 8.76
        )
    _name, carrier, water = HEATING[s.heating]
    circulation = CIRCULATION if s.circulation != "NO" else 0.0
    need = Demand(y.total / floor * CONTROL + (AIRING if home else 0.0), use.hot_water, circulation, running, factor, WATER[s.heating], carrier, water, use.cooling)  # fmt: skip
    out.need = need
    out.energy = rules.energy(need, s.place) * dearer
    if not exempt:
        out.energy_limit = rules.energy_limit(s.category, out.counted, s.place)
    if carrier == "ELECTRICITY":
        room = out.losses.total * (use.inside - thermal.coldest(y.hours, climate.coldest)) / floor
        hot = use.hot_water / 365 / 2 * 1000  # a day's hot water made in two hours
        free = use.inner if rules.inner_heats else 0.0
        careful, out.power = (rules.power(s.category, floor, flats, max(room - x, 0.0), hot, circulation / 8.76, factor) for x in (0.0, free))  # fmt: skip
        out.power_careful = careful if free else None
        if not exempt:
            out.power_limit = rules.power_limit(s.category, out.counted, s.place)
        out.rests_on.append(f"Coldest day {thermal.coldest(y.hours, climate.coldest):g} °C in {climate.place} (Boverket, DVUT 1991-2020)")  # fmt: skip
    r = out.rests_on
    r += climate.said
    origin = "Boverket's general ratio, not your product" if abs(factor - PUMP) < 0.01 else "as typed"
    r.append(f"Heating: {HEATING[s.heating][0].lower()}" + (f", {factor:.1f} kWh of heat for each kWh ({origin}), {WATER[s.heating]:g} for hot water (old BEN table 3:2)" if pump else ""))  # fmt: skip
    r.append("Ventilation: exhaust only, nothing recovered" if exhaust else f"Ventilation: {recovered * 100:.0f} % of the heat in the exhaust air is recovered{' (a general value)' if abs(recovered - RECOVERY) < 0.001 else ''}")  # fmt: skip
    r.append(f"Air leakage: {TIGHT[s.tight]:g} l/s m² at 50 Pa (assumed), a twentieth of it in ordinary weather (SAP 2012)" + (". The fans draw it in: only what goes beyond half of the ventilation is added" if exhaust else ""))  # fmt: skip
    r.append(f"Sun through windows: half is shaded away by curtains and surroundings (Sveby)" + (f". Glass that says nothing lets {G * 100:.0f} % through and fills {GLAZED['WINDOW'] * 100:.0f} % of the window" if plain else ""))  # fmt: skip
    r.append(f"{CONTROL * 100 - 100:.0f} % added for what the control of the heating loses. It has to be counted; how much is our own guess" + (f" and {AIRING:g} kWh/m² for airing (old BEN; Boverket has not said yet what applies now)" if home else ""))  # fmt: skip
    r.append(f"Fans, pumps and common light: {running:.1f} kWh/m² (from Boverket's reference buildings{', less for fans that only draw out' if exhaust else ''}). Hot water that circulates: " + (f"{circulation:g} kWh/m², as Boverket reckons for every kind of building" if circulation else "none, as chosen"))  # fmt: skip
    r.append(f"The building stores {capacity:g} Wh/m²K ({'light' if capacity < 30 else 'medium' if capacity < 100 else 'heavy'}, from its floors and walls)")  # fmt: skip
    if env.ground[0]:
        r.append(f"The ground: {GROUND_WORDS[s.ground]}, {GROUND[s.ground]:g} W/mK. {env.ground[0]:.0f} m² of floor lie on it, with {env.ground[1]:.0f} m of edge")  # fmt: skip
    if use.cooling:
        r.append(f"Cooling: {use.cooling:g} kWh/m² of electricity, what Boverket's reference building uses. It is counted also where none is planned")  # fmt: skip
        out.held_back.append("The cooling is a typical figure, not worked out for this building")
    if s.category not in ("HOUSE", "FLATS") and rules.left_out_uses and not any(x.excluded for x in rooms):
        r.append(f"No part is left out. Rooms for {rules.left_out_uses} should be: write AS_Energy.NotCounted on them")


def _part(rooms, floor: float, which) -> float:
    """How much of the floor some rooms take. Walls take a part too, and not every room may be drawn."""
    return min(sum(r.area for r in rooms if which(r)) / max(sum(r.area for r in rooms), 0.85 * floor, 1e-9), 1.0)


def _rooms(out: Outcome, rules: RuleSet, rooms, floor: float) -> float:
    """The part of the floor that the rules leave out. Says so, and what is odd about the rooms."""
    if cold := sum(r.area for r in rooms if r.cold):
        out.notes.append(f"{cold:.0f} m² of rooms are not meant to be warmer than 10 °C, but lie inside the warm part: they are counted as warm. Move the insulated walls, or have them calculated")  # fmt: skip
        out.held_back.append("Cold rooms are counted as warm")
    if not rules.left_out_uses:
        return 0.0
    left = [r for r in rooms if r.excluded and (r.excluded == "marked" or out.settings.category not in ("HOUSE", "FLATS"))]  # fmt: skip
    if not left:
        return 0.0
    names = _unique(r.name for r in left)
    out.rests_on.append(f"Left out of the energy and the floor, {sum(r.area for r in left):.0f} m²: {', '.join(names[:5])}{' and more' if len(names) > 5 else ''} ({rules.left_out_uses}). They are taken to use as much for each m² as the rest. Um counts all of the building")  # fmt: skip
    chosen = {r.guid for r in left}
    share = _part(rooms, floor, lambda r: r.guid in chosen)
    if share > 0.1:
        out.held_back.append("A large part of the building is left out, and shares its heat with the rest")
    return share


# ---------------------------------------------------------------- telling it


def windows(out: Outcome, things: dict, solids, rooms, rules: RuleSet, north: float, again) -> glass.Needs | None:
    """What the windows have to be. again(things): the Outcome of the same building with other windows."""
    parts = [p for p in out.env.parts if p.kind in glass.GLAZED and p.area > 1e-6]
    if not parts:
        return None
    keys = list(dict.fromkeys(p.key for p in parts))
    area = sum(p.area for p in parts)
    found = glass.Needs(area, ids=[things[k].guid for k in keys], sun=rules.summer(out.settings.category))
    found.known = all(things[k].declared for k in keys)
    found.g_known = all(things[k].g for k in keys)
    stand_in = lambda p: l.value if (l := rules.part_u(LIKE.get(p.kind, p.kind))) else STAND_IN[LIKE.get(p.kind, p.kind)]  # fmt: skip
    found.now = sum((things[p.key].declared or stand_in(p)) * p.area for p in parts) / area
    glass_of = lambda p: (things[p.key].glazed if things[p.key].glazed is not None else GLAZED[p.kind], things[p.key].g or G)  # fmt: skip
    of_glass = sum(p.area * glass_of(p)[0] for p in parts)
    found.g_now = sum(p.area * math.prod(glass_of(p)) for p in parts) / max(of_glass, 1e-9)
    close = rules.close(out.settings.category)
    for name, value, limit in (("Um", "mean_u", out.mean_limit), (rules.energy_name.split(" (")[-1].rstrip(")"), "energy", out.energy_limit)):  # fmt: skip
        if limit is not None and getattr(out, value) is not None:
            at = lambda u, value=value: getattr(again(glass.with_glass(things, keys, u=u)), value)
            found.u[name] = glass.highest_u(at, limit.value * (1 - close), found.now)
    if out.energy is not None:
        year = lambda **new: again(glass.with_glass(things, keys, **new)).year.total / out.env.floor
        found.g_saves = year(g=found.g_now) - year(g=found.g_now + 0.1)
        found.u_saves = year(u=found.now) - year(u=max(found.now - 0.1, 0.1))
    if found.sun:
        by_key = {s.key: s for s in solids}
        places = [(r.guid, r.name, by_key[k]) for r in rooms if not (r.cold or r.garage) and (k := next((k for k in by_key if by_key[k].kind == "ROOM" and k.endswith(r.guid)), None))]  # fmt: skip
        found.rooms, found.roomless = glass.sunny_rooms(parts, by_key, places, north, glass_of, found.sun)
    for key in keys:
        if (least := things[key].light) is not None:
            found.light[things[key].name] = max(least, found.light.get(things[key].name, 0.0))
    return found


def judge(value: float, limit, known: float = 1.0, at_best: str = "OK", close: float = CLOSE) -> tuple[str, str]:
    """(state, words). The values as they were worked out, never rounded. close: this near below the limit is not good enough."""
    if limit is None:
        return "FACT", ""
    margin = (limit.value - value) / limit.value
    if -CLOSE < margin < close:
        return "CLOSE", "too close to call: ask an energy consultant"
    if margin < 0:
        return "BAD", f"{-margin * 100:.0f} % too much"
    if known < 0.98:
        return "MISSING", "would hold, but not everything is known"
    return at_best, f"holds with {margin * 100:.0f} % to spare" if at_best == "OK" else "seems to hold"


KIND_WORDS = {"WALL": "Outer wall", "CURTAIN": "Glass wall", "WINDOW": "Window", "DOOR": "Door", "ROOF": "Roof", "FLOOR": "Floor over open air", "GROUND": "Floor on the ground"}  # fmt: skip
SOURCES = {"declared": "as declared on the type", "layers": "worked out from its layers", "stand-in": "not known: a common value is used", "buried": "against the ground: reckoned as if it stood in the open", "partly missing": "not known for all of them"}  # fmt: skip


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


def tell(out: Outcome, rules: RuleSet, guessed=(), things=None):
    """The Answer for the window. guessed: what the user has not chosen, in words. Nothing holds on a guess."""
    from bonsai.bim.module.analysis.answer import Answer, Row

    s, env, losses = out.settings, out.env, out.losses
    rows, states = [], []
    group = "Answer"
    close = rules.close(s.category)
    best = "CLOSE" if guessed else "OK"
    state, words = judge(out.mean_u, out.mean_limit, out.known, best, close)
    states.append(state)
    limit = f", limit {out.mean_limit.value:.2f}" if out.mean_limit else ""
    rows.append(Row("Mean U-value (Um)", f"{out.mean_u:.2f} W/m²K{limit}", state, _sentence(words, out.mean_limit and out.mean_limit.source), group=group))  # fmt: skip
    head = [(f"Um {out.mean_u:.2f}{limit}", words)]
    if out.energy is not None:
        state, words = judge(out.energy, out.energy_limit, out.known, "CLOSE" if guessed or out.held_back else "OK", close)  # fmt: skip
        states.append(state)
        limit = f", limit {out.energy_limit.value:.0f}" if out.energy_limit else ""
        rows.append(Row(rules.energy_name, f"{out.energy:.0f} {rules.energy_unit}{limit}", state, _sentence(words, out.energy_limit and out.energy_limit.source, CAREFUL, *out.held_back), group=group))  # fmt: skip
        head.insert(0, (f"{rules.energy_name.split(' (')[-1].rstrip(')')} {out.energy:.0f}{limit}", words))
    if out.power is not None:
        state, words = judge(out.power, out.power_limit, out.known, "CLOSE", close)
        without = ""
        if out.power_careful is not None:
            without = f"{out.power_careful:.1f} without the heat of people and appliances"
            if out.power_limit and out.power <= out.power_limit.value < out.power_careful and "too close" not in words:
                state, words = "CLOSE", "too close to call: ask an energy consultant"
        near = state == "BAD" or "too close" in words
        states.append("CLOSE" if near else "OK" if state == "CLOSE" else state)  # no official formula: it can warn, not condemn  # fmt: skip
        limit = f", limit {out.power_limit.value:.1f}" if out.power_limit else ""
        rows.append(Row(rules.power_name, f"{out.power:.1f} {rules.power_unit}{limit}", "CLOSE" if state == "BAD" else state, _sentence(rules.power_note, words, without, out.power_limit and out.power_limit.source), group=group))  # fmt: skip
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
        note = f"Select one and press U / g / LT on its card: {named}. Until then a common value is used"
        rows.append(Row(f"{KIND_WORDS[kind]}s without a U-value", f"{sum(g.area for g in some):.0f} m²", "MISSING", note, [i for g in some for i in g.ids], group))  # fmt: skip
    for name, area in env.gaps.items():
        if area > 0.5:
            rows.append(Row(f"No {name}", f"{area:.0f} m²", "MISSING", "Nothing was found here. Is it in a file that is not linked?", group=group))  # fmt: skip

    rows += (
        _windows(out.windows, rules, things, out.known >= 0.98 and not guessed and not out.held_back)
        if out.windows
        else []
    )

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
        if n.cooling:
            rows.append(
                Row(
                    "Cooling", f"{n.cooling:.0f}", "CLOSE", "Electricity. A typical figure, not worked out", group=group
                )
            )

    unknown = f" {(1 - out.known) * 100:.0f} % of the envelope has no U-value to rely on." if out.known < 0.98 else ""
    rests = [f"Rules: {rules.name}" + (f", {rules.link}" if rules.link else ""), f"{rules.categories.get(s.category, s.category)} in {s.place}, {out.storeys} heated storey{'s' if out.storeys != 1 else ''}, Atemp (heated floor area) {env.floor:.0f} m²{f', of which {out.counted:.0f} m² count for the energy number' if out.counted and out.counted < env.floor - 0.5 else ''}, envelope {losses.area:.0f} m² measured inside"]  # fmt: skip
    if env.voids > 1:
        rests.append(f"{env.voids:.0f} m² of open air above a room below is not counted as floor. Holes up to 5 m² are taken for stairs")  # fmt: skip
    if env.leaking:
        rests.append(f"The outer walls of {', '.join(env.leaking)} do not meet all the way round: the edge of the floor is used there")  # fmt: skip
    if env.guessed_height:
        rests.append(f"No ceiling was found over part of {', '.join(env.guessed_height)}: 2.4 m is used there")
    if any(g.buried for g in out.groups):
        rests.append(
            "Walls and floors around a cellar are reckoned as if the ground were not there: the real loss is smaller"
        )
    if out.windows and out.windows.rooms:
        sun = out.windows.sun
        rests.append(f"Summer: {sun.one:.0f} W/m² on the glass, or {sun.two:.0f} on two sides at the same time, over the floor of the room. No shading from roof edges, houses or trees is counted. {sun.source}")  # fmt: skip
        rests.append(f"{sun.law}. The other number is voluntary")
        if out.windows.roomless > 0.5:
            rests.append(f"{out.windows.roomless:.0f} m² of sunny glass has no room behind it: place rooms there to have their summer worked out")  # fmt: skip
    if guessed:
        rests.append(f"Nothing is said to hold until you choose {' and '.join(guessed)}")
    rests.append("Not applied: the 1.90 m rule under sloping ceilings, and shafts. An early estimate, not proof for a permit. " + CAREFUL)  # fmt: skip
    order = ("BAD", "MISSING", "CLOSE", "OK", "FACT")
    worst = min(states, key=order.index)
    if out.known < 0.98 and worst in ("CLOSE", "OK"):
        worst = "MISSING"
    return Answer("ENERGY", _headline(head) + unknown, worst, rows, rests + _unique(out.rests_on))


ROOMS_TOLD = 4


def _windows(need: glass.Needs, rules: RuleSet, things: dict, sure: bool) -> list:
    """What to ask for when the windows are ordered. sure: the rest of the building is known, so that something may be said to hold."""
    from bonsai.bim.module.analysis.answer import Row
    from bonsai.bim.module.daylight.rules import kinds_of_glass

    group, rows = "What the windows have to be", []
    if need.u:
        impossible = [name for name, u in need.u.items() if u is None]
        told = "given in the model" if need.known else "a common value, for those that have none"
        if impossible:
            rows.append(Row("U-value of the windows", f"under {glass.LEAST_U:.1f} W/m²K", "BAD", f"Better windows are not enough for {' and '.join(impossible)}: walls, roof or floor have to be better too. Now {need.now:.2f} ({told})", need.ids, group))  # fmt: skip
        else:
            name, most = min(need.u.items(), key=lambda i: i[1])
            state = "MISSING" if not need.known else "OK" if sure and need.now <= most + 0.005 else "CLOSE"
            value = "3.0 W/m²K or more" if most >= 3 else f"at most {need.highest:.2f} W/m²K"
            rows.append(Row("U-value of the windows", value, state, f"With frame. {name} decides, with {rules.close('HOUSE') * 100:.0f} % to spare, if the rest of the building stays as it is. Now {need.now:.2f} ({told})", need.ids, group))  # fmt: skip
    if need.g_saves is not None:
        told = "" if need.g_known else ", assumed where the model says nothing"
        rows.append(Row("g, the sun's heat in winter", f"0.1 more saves {need.g_saves:.1f} kWh/m²", "FACT", f"What the heating saves in a year when g is 0.1 higher. Now {need.g_now:.2f}{told}. A U-value that is 0.1 lower saves {need.u_saves:.1f}", need.ids, group))  # fmt: skip
    sun, lowest = need.sun, None
    for room in need.rooms[:ROOMS_TOLD]:
        load, g = room.load(sun), room.highest_g(sun)
        lowest = g if lowest is None else min(lowest, g)
        sides = " and ".join({"E": "east", "S": "south", "W": "west"}[k] for k in "ESW" if room.glass.get(k))
        ids = [room.guid] + [things[k].guid for k in sorted(room.keys)]
        text = f"{sum(room.glass.values()):.1f} m² of glass to the {sides} for {room.floor:.0f} m² of floor: {load:.0f} W/m² on a sunny day, and {sun.most:.0f} is what a room can take ({sun.good:.0f} is good)"  # fmt: skip
        if load <= sun.most:
            rows.append(Row(f"Summer in {room.name}", f"{load:.0f} W/m²", "OK" if load <= sun.good and need.g_known else "CLOSE", f"{text}. No shading is needed", ids, group))  # fmt: skip
        else:
            rows.append(Row(f"Summer in {room.name}", f"g at most {g:.2f} with shading", "CLOSE", f"{text}. Shading has to stop {(1 - sun.most / load) * 100:.0f} % of it: an awning, blinds outside or between the panes, a roof edge or a tree. Or less glass, or glass with a lower g", ids, group))  # fmt: skip
    if len(need.rooms) > ROOMS_TOLD:
        rows.append(Row(f"{len(need.rooms) - ROOMS_TOLD} more rooms with sun", "", "FACT", "Each of them gets less than the ones above", [r.guid for r in need.rooms[ROOMS_TOLD:]], group))  # fmt: skip
    if need.light:
        least = max(need.light.values())
        each = ", ".join(f"{name} {lt:.2f}" for name, lt in sorted(need.light.items(), key=lambda i: -i[1])[:4])
        rows.append(Row("LT, daylight", f"at least {least:.2f}", "FACT", f"From Daylight: {each}. Daylight sets the lowest LT; energy and summer heat steer U and g", need.ids, group))  # fmt: skip
    else:
        least = None
        rows.append(Row("LT, daylight", "not worked out", "MISSING", "Work out Daylight, and the lowest LT of every window type is told here", need.ids, group))  # fmt: skip
    first, cool = glass.best(kinds_of_glass(), need, least, lowest, GLAZED["WINDOW"])
    text = lambda k: f"LT {k.lt:.2f}, g {k.g:.2f}, U {k.ug:.1f} in the middle of the glass (the frame makes the whole window worse)"  # fmt: skip
    if first is None:
        rows.append(Row("Glass to ask for", "none in the table", "BAD", f"No kind of glass here lets {least:.2f} of the light through: the windows have to be larger", need.ids, group))  # fmt: skip
    else:
        shade = "" if first is cool else ". It needs the shading above in summer"
        rows.append(Row("Glass to ask for", first.name, "FACT", f"For example: {text(first)}. It saves the most heat{shade}", need.ids, group))  # fmt: skip
        if cool is None:
            rows.append(Row("Glass that needs no shading", "none in the table", "FACT", "None of them lets in enough light and stops enough of the sun", need.ids, group))  # fmt: skip
        elif cool is not first:
            rows.append(Row("Glass that needs no shading", cool.name, "FACT", f"For example: {text(cool)}. The rooms are cool enough without shading, but the sun gives less heat in winter", need.ids, group))  # fmt: skip
    return rows


def _sentence(*parts) -> str:
    return ". ".join(p[0].upper() + p[1:] for p in parts if p)
