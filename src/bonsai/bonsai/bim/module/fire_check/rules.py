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
"""The Swedish fire rules an architect needs early, as arithmetic. No Blender and no IFC here.

Which rules (looked up 2026-12-31): BFS 2024:7, amended by BFS 2025:10 (in force 1 December 2025). It came into force 1 July 2025. BBR (BFS 2011:6)
may be used only for work whose application or notification reached the municipality before 1 July 2026 (BFS 2024:14, transition rule 3; there must be
no mixing). The numbers, their paragraph and the older BBR value stand in rules.csv.

These are the "preciserade krav". They hold for occupancy classes 1-5 and building classes 1-3 only (7 kap. 7 §). Anything else, and every other way of
reaching the same safety, is analytical design by a fire engineer."""

from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Number:
    value: float
    unit: str
    about: str
    source: str
    old: str
    old_source: str


def _read() -> dict[str, Number]:
    with open(Path(__file__).with_name("rules.csv"), encoding="utf-8", newline="") as f:
        rows = csv.DictReader(f, delimiter=";")
        return {r["Kod"]: Number(float(r["Värde"]), r["Enhet"], r["Gäller"], r["Källa"], r["Äldre BBR"], r["Äldre källa"]) for r in rows}  # fmt: skip


NUMBERS = _read()


def n(code: str) -> float:
    return NUMBERS[code].value


def source(code: str) -> str:
    return NUMBERS[code].source


# BFS 2024:7 2 kap. 10-20 §§. Key -> what the architect picks from.
USES = {
    "3A": ("Dwellings", "Flats and houses for people who can get out by themselves"),
    "3B": ("Shared housing", "Living units with shared rooms"),
    "3C": ("Sheltered housing", "Homes for people who may find it hard to get out by themselves"),
    "1": ("Offices, industry, storage", "People who know the building and are awake"),
    "2A": ("Shop, school, restaurant, up to 150 persons", "People who do not know the building"),
    "2B": ("The same, more than 150 persons", "Assembly rooms, big shops, schools"),
    "2C": ("Night club, more than 150 persons", "Alcohol is served to more than a small extent"),
    "4": ("Hotel", "Guests who sleep and do not know the building"),
    "5A": ("Preschool, day care", "People who need help to get out"),
    "5B": ("Care home", "Needs-tested housing where people need help to get out"),
    "5C": ("Ward", "Health care where people need help to get out"),
}
KNOWS = ("1", "3A", "3B", "3C")  # 7 kap. 11-13 §§: may have one door together with a window, up to 50 persons
SLEEPING = ("3A", "3B", "3C", "4", "5B")  # 5 kap. 30 §


def building_class(above: int, below: int = 0, footprint: float = 0.0, house: bool = False) -> tuple[int, str]:
    """(Br, why). above, below: storeys that count (not a top storey where nobody stays, not small mezzanines).
    house: a one- or two-family house, or an outbuilding belonging to one."""
    if above > n("br0_above"):
        return 0, f"more than {n('br0_above'):.0f} storeys above ground"
    if below > n("br0_below"):
        return 0, f"more than {n('br0_below'):.0f} storeys below ground"
    if above >= n("br1_from"):
        if house and above == n("br1_from"):
            return 2, "a one- or two-family house of three storeys"
        return 1, f"{above} storeys above ground"
    if above == 2 and not house:
        if footprint > n("br3_area"):
            return 2, f"two storeys and a footprint of {footprint:.0f} m², more than {n('br3_area'):.0f}"
        return 3, f"two storeys and a footprint of at most {n('br3_area'):.0f} m²"
    return 3, "two storeys in a one- or two-family house" if above == 2 else "one storey above ground"


def compartment_ei(br: int, use_a: str, use_b: str = "", house_garage: bool = False, load: float = 600.0, sprinkler: bool = False) -> int:  # fmt: skip
    """The EI minutes of the boundary between two compartments. The strictest demand wins (1 kap. 11 §).
    load: MJ/m² of the design fire load (2 kap. 3 §: 600 for homes, offices, schools, hotels, restaurants and garages for cars,
    1200 shopping centres, 1600 storage). house_garage: between a one-family house and its own garage."""
    if house_garage and br in (2, 3):
        return int(n("ei_house_garage"))
    if br in (2, 3):
        ei = n("ei_br23")
    else:
        ei = n("ei_br1") if load <= 800 else n("ei_br1_1600") if load <= 1600 else n("ei_br1_over")
        if sprinkler:  # two classification periods less, never below EI 60
            ei = {60: 60, 120: 60, 180: 90}[int(ei)]
    if use_a in SLEEPING or use_b in SLEEPING:
        ei = max(ei, n("ei_sleeping"))
    return int(ei)


@dataclass(frozen=True)
class DoorDemand:
    minutes: int
    insulated: bool
    smoke: str  # "", "Sa", "S200"
    closer: bool

    @property
    def text(self) -> str:
        smoke = {"": "", "Sa": "-Sa", "S200": "-S200"}[self.smoke]
        return f"{'EI2' if self.insulated else 'E'} {self.minutes}{smoke}{'-C' if self.closer else ''}"


def door_demand(ei: int, to_escape: bool = False, both_escape: bool = False, to_stair: bool = False, home: bool = False) -> DoorDemand:  # fmt: skip
    """5 kap. 43-45 §§. to_escape: one side is an escape route or access route (tillträdesväg; the two are taken as the same
    place). both_escape: both sides are. to_stair: one side is a stairwell. home: the door to a dwelling (3A, 3B, 3C)."""
    least = int(n("door_least"))
    half = max(ei // 2, least) if to_escape else ei
    smoke = "S200" if to_stair else "Sa" if to_escape else ""
    return DoorDemand(half, not both_escape, smoke, not home)


def bearing_r(br: int, above: int, use: str, storey: int = 1) -> int | None:
    """R minutes of the main load-bearing system (huvudsystem), 3 kap. 9-17 §§. None: no class. storey: 1 = ground floor, -1, -2 below."""
    r = 0
    if br == 2:
        r = 30
    elif br == 1:
        r = 60 if above <= 4 else 90
    if storey < -1:
        r = max(r, 90)
    if use in ("3A", "3B", "3C", "4", "5A"):
        r = max(r, 15)
    elif use in ("5B", "5C"):
        r = max(r, 30)
    elif use in ("2B", "2C"):
        r = max(r, 30 if storey == 1 else 60)
    return r or None


@dataclass(frozen=True)
class Reach:
    """The longest walking distances in metres before anything is taken off for stairs."""

    total: float
    shared: float


def reach(use: str, sprinkler: bool = False, fast_fire: bool = False, clear_garage: bool = False) -> Reach:
    """7 kap. 19-21 §§: to an escape door, and along the part where there is only one way to go."""
    if use == "2C":
        total, shared = 15.0, 7.5
    elif use in ("2A", "2B", "4", "5A", "5C"):
        total, shared = (45.0, 30.0) if clear_garage and use in ("2A", "2B") else (30.0, 15.0)
    elif use in USES:
        total, shared = 45.0, 30.0
    else:
        raise ValueError(f"No distance for class {use}: analytical design")
    if fast_fire:
        total, shared = total * 2 / 3, shared * 2 / 3
    if sprinkler:
        more = 2.0 if use == "2C" else n("sprinkler")
        total, shared = total * more, shared * more
    return Reach(round(total, 2), round(shared, 2))


def after_stairs(limit: float, level_difference: float) -> float:
    """7 kap. 22 §: the distance is shortened by four times the difference in level."""
    return limit - n("stair_factor") * abs(level_difference)


def old_distance(use: str, total: float, shared: float, stairs: float, one_door: bool) -> tuple[float, float]:
    """(measured, limit) as BBR 5:331 counted it, to put beside the new rule: the shared part weighs 1.5 or 2 times,
    stairs four times their height are part of the way. total, shared: metres on the flat; stairs: metres of height."""
    weight = 1.0 if one_door else 1.5 if use[:1] in "13" else 2.0
    limit = {"2C": 15.0}.get(use, 45.0 if use[:1] in "13" or use == "5B" else 30.0)
    return total + (weight - 1.0) * shared + n("stair_factor") * stairs, limit


def doors_needed(persons: int) -> int:
    """7 kap. 9 §, before the exceptions in 11-15 §§."""
    return 4 if persons > n("doors_4") else 3 if persons > n("doors_3") else 2


def one_door_out(use: str, persons: int) -> bool:
    """7 kap. 11 §: is a single door straight to the open enough?"""
    if use in ("2B", "2C"):
        return False
    return persons <= (n("one_door_sleeping") if use in KNOWS else n("one_door_other"))


def one_stair(use: str, storeys: int, stair: str) -> bool:
    """7 kap. 11 §: may one stairwell of this kind ("", "Tr2", "Tr1") be the only way out? At most 50 persons per door."""
    home = use in ("3A", "3B", "3C")
    if stair == "Tr1":
        return storeys <= (20 if home else 16 if use == "1" else 0)
    if stair == "Tr2":
        return storeys <= (16 if home else 8 if use == "1" else 0)
    return False


def stairwell(storeys: int) -> str:
    """5 kap. 40 §: the stairwell that rooms on the top storey must reach, "" for an ordinary one."""
    return "Tr1" if storeys > n("tr1_above") else "Tr2" if storeys > n("tr2_above") else ""


@dataclass(frozen=True)
class WindowSize:
    holds: bool
    sure: bool
    """False: the answer turns on how thick frame and casement are, which is a guess."""
    faults: tuple[str, ...] = ()


def _size_faults(w: float, h: float, sill: float) -> tuple[str, ...]:
    eps, out = 1e-6, []
    if w < n("window_w") - eps:
        out.append(f"{w:.2f} m wide, needs {n('window_w'):.2f}")
    if h < n("window_h") - eps:
        out.append(f"{h:.2f} m high, needs {n('window_h'):.2f}")
    if w + h < n("window_sum") - eps:
        out.append(f"width + height {w + h:.2f} m, needs {n('window_sum'):.2f}")
    if sill > n("window_sill") + eps:
        out.append(f"{sill:.2f} m above the floor, at most {n('window_sill'):.2f}")
    return tuple(out)


def window_size(width: float, height: float, sill: float, side: float | None = None) -> WindowSize:
    """2 kap. 26 §. width, height, sill: of the part that opens, frame included. side: frame and casement on each side.
    When the hole itself is too small the answer is sure; when it is only the frame that spoils it, it is not."""
    side = n("frame_side") if side is None else side
    clear = _size_faults(width - 2 * side, height - 2 * side, sill + side)
    if not clear:
        return WindowSize(True, True)
    hole = _size_faults(width, height, sill)
    return WindowSize(False, bool(hole), hole or clear)


def window_height(above_ground: float, use: str, br: int, rescue: bool = False, ladder: bool = False) -> tuple[str, str]:  # fmt: skip
    """(way, why): "SELF" people get out by themselves, "RESCUE" with the fire brigade's ladder, "" not at all. 7 kap. 13-15 §§."""
    if use not in KNOWS:
        return "", "Windows do not count as a way out in this use"
    if above_ground <= n("ground_any") + 1e-6:
        return "SELF", f"at most {n('ground_any'):.0f} m above the ground"
    if use == "3A" and br in (2, 3):
        most = n("ground_ladder") if ladder else n("ground_house")
        if above_ground <= most + 1e-6:
            return "SELF", f"at most {most:.0f} m above the ground, from a room that can be shut"
        return "", f"{above_ground:.1f} m above the ground, at most {most:.0f}" + ("" if ladder else ", or 8 with a fixed ladder")  # fmt: skip
    if br == 1 and above_ground <= n("ground_rescue") + 1e-6:
        if rescue:
            return "RESCUE", "with the help of the fire brigade"
        return "", f"{above_ground:.1f} m above the ground: only with the help of the fire brigade"
    return "", f"{above_ground:.1f} m above the ground"


def clear_door(hole: float) -> float:
    """Clear width of a door from its hole: frame on both sides, a guess."""
    return hole - 2 * n("frame_side")


def door_width(persons: int) -> float:
    return n("door_w_many") if persons > n("many") else n("door_w")


def total_width(persons: int, widths: list[float]) -> tuple[float, float, bool]:
    """7 kap. 29 §: (needed with all open, needed with the widest blocked, holds)."""
    need, need_blocked = persons / 150.0, persons / 300.0
    left = sum(widths) - max(widths, default=0.0)
    return need, need_blocked, sum(widths) >= need - 1e-9 and (len(widths) < 2 or left >= need_blocked - 1e-9)


def persons_of(area: float, kind: str) -> int:
    """2 kap. 4 §, when the number is not known: SHOP, PUB, ASSEMBLY."""
    return math.ceil(area * {"SHOP": 0.5, "PUB": 3.0, "ASSEMBLY": 2.5}[kind] - 1e-9)


def facing_buildings(distance: float, br_a: int, br_b: int) -> str:
    """6 kap. 5-7 §§, what a distance between two buildings leads to, in plain words."""
    if distance >= n("between") - 1e-6:
        return "No fire class needed for the distance's sake"
    if distance < 0.05:
        return "Built together: a fire wall EI 90-M" if 1 in (br_a, br_b) else "Built together: as between compartments"
    if br_a in (2, 3) and br_b in (2, 3):
        free = "no unclassed area" if distance < 2 else "at most 1 m² unclassed area" if distance < 5 else "at most 4 m² unclassed area"  # fmt: skip
        return f"One facing wall in the full class of the compartments, or both EI 30 with {free} each"
    return "One of the facing walls needs the full class of the compartments"


def smoke_alarms(areas: list[float]) -> int:
    """2 kap. 35 §: the least number in a dwelling with these storey areas. Bedrooms and stairs may need more."""
    return sum(max(1, math.ceil(a / n("alarm_area") - 1e-9)) for a in areas)


def surfaces(br: int) -> list[tuple[str, str, str]]:
    """(part, demand, source) for facade, roof covering and linings."""
    if br == 1:
        facade = "Not combustible (A2-s1,d0), with exceptions for up to 8 storeys, the ground floor or a tested facade"
        inside = "Ceilings B-s1,d0, walls C-s2,d0; in escape routes both B-s1,d0 and floor Cfl-s1"
    else:
        facade = "At least D-s2,d2, for example ordinary wood panel"
        inside = {
            2: "Ceilings C-s2,d0; in escape routes ceiling and walls B-s1,d0 and floor Cfl-s1",
            3: "At least D-s2,d0; in escape routes ceiling B-s1,d0, walls C-s2,d0, floor Dfl-s1",
        }.get(br, "")
    roof = "Not combustible, or BROOF(t2) on an approved base"
    if br in (1, 2):
        roof += "; the base not combustible within 8 m of another building"
    return [
        ("Facade", facade, "5 kap. 48-49 §§"),
        ("Roof covering", roof, "5 kap. 50 § and 6 kap. 11 §"),
        ("Linings", inside, "5 kap. 9-13 §§"),
    ]


_CLASS = re.compile(r"\b(REI|EI|RE|EW|E|R)\s*(?:2\s+|2(?=\s)|₂\s*)?(\d{2,3})\b", re.IGNORECASE)
_TWO = re.compile(r"\bEI\s*2\s*[- ]?\s*(\d{2,3})\b", re.IGNORECASE)


def parse_class(text) -> tuple[str, int] | None:
    """("EI", 60) from "EI60", "EI 60", "REI 60-M", "EI2 30-C", "EI230-S200". None when nothing is said."""
    text = str(text or "").strip()
    two = _TWO.search(text)
    if two and int(two.group(1)) in PERIODS:
        return "EI", int(two.group(1))
    found = _CLASS.search(text)
    return (found.group(1).upper(), int(found.group(2))) if found else None


PERIODS = (10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360)  # 1 kap. 6 §


def manages(stated, minutes: int, insulated: bool = True) -> bool | None:
    """Does a stated class reach EI (or E) this many minutes? None when no class is stated."""
    found = parse_class(stated)
    if found is None:
        return None
    letters, time = found
    return time >= minutes and "E" in letters and ("I" in letters or not insulated)
