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
"""The arithmetic of the fire check. It knows no country: what is asked for comes from a RuleSet (rules/). None: the rules do not say.
No Blender and no IFC here."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


def building_class(rules, above: int, below: int = 0, footprint: float = 0.0, house: bool = False):
    """(BuildingClass or None, why). above, below: storeys that count (not a top storey where nobody stays, not small mezzanines).
    house: a one- or two-family house, or an outbuilding belonging to one."""
    for p in rules.picks:
        if p.above[0] <= above <= p.above[1] and p.below[0] <= below <= p.below[1] and footprint > p.footprint_over and p.house in (None, house):  # fmt: skip
            return rules.classes[p.key], p.why.format(above=above, below=below, footprint=footprint)
    return None, ""


def compartment_ei(rules, kind, use_a: str, use_b: str = "", house_garage: bool = False, load: float = 600.0, sprinkler: bool = False) -> int | None:  # fmt: skip
    """The EI minutes of the boundary between two compartments. The strictest demand wins.
    kind: the BuildingClass. load: MJ/m² of the design fire load. house_garage: between a one-family house and its own garage."""
    if kind is None:
        return None
    if house_garage and kind.garage_apart and rules.n("ei_house_garage"):
        return int(rules.n("ei_house_garage"))
    ei = next((wet if sprinkler else dry for most, dry, wet in kind.boundary if load <= most), 0)
    if any(u in rules.uses and rules.uses[u].own_rooms for u in (use_a, use_b)):
        ei = max(ei, rules.n("ei_sleeping", 0))
    return int(ei) or None


@dataclass(frozen=True)
class DoorDemand:
    minutes: int
    insulated: bool
    smoke: str  # "", "Sa3", "S200"
    closer: bool

    @property
    def text(self) -> str:
        return f"{'EI2' if self.insulated else 'E'} {self.minutes}{'-' + self.smoke if self.smoke else ''}{'-C' if self.closer else ''}"  # fmt: skip


def door_demand(rules, ei: int, to_escape: bool = False, both_escape: bool = False, to_stair: bool = False, home: bool = False) -> DoorDemand:  # fmt: skip
    """to_escape: one side is an escape route or access route (tillträdesväg; the two are taken as the same place).
    both_escape: both sides are. to_stair: one side is a stairwell. home: the door to a dwelling."""
    minutes = max(int(ei * rules.n("door_share", 1.0)), int(rules.n("door_least", 0))) if to_escape else ei
    smoke = rules.smoke_stair if to_stair else rules.smoke_route if to_escape else ""
    return DoorDemand(minutes, not both_escape, smoke, not home)


def bearing_r(rules, kind, above: int, use: str, storey: int = 1) -> tuple[int, str] | None:
    """(R minutes of the main load-bearing system, what else to know). None: no class. storey: 1 = ground floor, -1, -2 below."""
    r, note = next(((r, note) for most, r, note in kind.bearing if above <= most), (0, "")) if kind else (0, "")
    if storey < -1:
        r = max(r, rules.n("r_basement", 0))
    if use in rules.uses:
        r = max(r, rules.uses[use].bearing[0 if storey == 1 else 1])
    return (int(r), note) if r else None


@dataclass(frozen=True)
class Reach:
    """The longest walking distances in metres before anything is taken off for stairs. None: the rules set no limit."""

    total: float | None = None
    shared: float | None = None


def reach(rules, use: str, sprinkler: bool = False, fast_fire: bool = False, clear_garage: bool = False) -> Reach:
    """To an escape door, and along the part where there is only one way to go."""
    u = rules.uses[use]
    total, shared = u.clear_garage if clear_garage and u.clear_garage else (u.way, u.shared)
    times = (2 / 3 if fast_fire else 1.0) * (u.sprinkled if sprinkler else 1.0)
    return Reach(*(None if v is None else round(v * times, 2) for v in (total, shared)))


def after_stairs(rules, limit: float, level_difference: float) -> float:
    """The distance is shortened by some times the difference in level."""
    return limit - rules.n("stair_factor", 0.0) * abs(level_difference)


def old_distance(rules, use: str, total: float, shared: float, one_door: bool, sprinkler: bool = False) -> tuple[float, float] | None:  # fmt: skip
    """(measured, limit) as the older rules counted it, to put beside the new one: the part with one way only weighs more, but not when
    there is a single door. total, shared: metres with the stairs counted in."""
    u = rules.uses[use]
    if u.old_way is None:
        return None
    return total + (0.0 if one_door else u.old_weight - 1.0) * shared, round(u.old_way * (u.old_sprinkled if sprinkler else 1.0), 2)  # fmt: skip


def doors_needed(rules, persons: int) -> int | None:
    """Before the exceptions. None: the rules do not say."""
    if rules.n("doors_3") is None:
        return None
    return 4 if persons > rules.n("doors_4", math.inf) else 3 if persons > rules.n("doors_3") else 2


def one_door_out(rules, use: str, persons: int) -> bool:
    """Is a single door straight to the open enough?"""
    return 0 < rules.uses[use].one_door >= persons


def one_stair(rules, use: str, storeys: int, stair: str) -> bool:
    """May one stairwell of this kind be the only way out?"""
    return storeys <= rules.uses[use].one_stair.get(stair, 0)


def stairwell(rules, storeys: int):
    """The Stairwell that rooms on the top storey must reach, None for an ordinary one."""
    return next((s for s in rules.stairwells if storeys > s.above), None)


@dataclass(frozen=True)
class WindowSize:
    holds: bool
    sure: bool
    """False: the answer turns on how thick frame and casement are, which is a guess."""
    faults: tuple[str, ...] = ()


def _size_faults(rules, w: float, h: float, sill: float) -> tuple[str, ...]:
    eps, out = 1e-6, []
    least = lambda code: rules.n(code, 0.0)
    if w < least("window_w") - eps:
        out.append(f"{w:.2f} m wide, needs {least('window_w'):.2f}")
    if h < least("window_h") - eps:
        out.append(f"{h:.2f} m high, needs {least('window_h'):.2f}")
    if w + h < least("window_sum") - eps:
        out.append(f"width + height {w + h:.2f} m, needs {least('window_sum'):.2f}")
    if sill > rules.n("window_sill", math.inf) + eps:
        out.append(f"{sill:.2f} m above the floor, at most {rules.n('window_sill'):.2f}")
    return tuple(out)


def window_size(rules, width: float, height: float, sill: float, side: float | None = None) -> WindowSize:
    """width, height, sill: of the part that opens, frame included. side: frame and casement on each side.
    When the hole itself is too small the answer is sure; when it is only the frame that spoils it, it is not."""
    side = rules.n("frame_side", 0.0) if side is None else side
    clear = _size_faults(rules, width - 2 * side, height - 2 * side, sill + side)
    if not clear:
        return WindowSize(True, True)
    hole = _size_faults(rules, width, height, sill)
    return WindowSize(False, bool(hole), hole or clear)


def window_height(rules, above_ground: float, use: str, kind, rescue: bool = False, ladder: bool = False) -> tuple[str, str]:  # fmt: skip
    """(way, why): "SELF" people get out by themselves, "RESCUE" with the fire brigade's ladder, "" not at all.
    kind: the BuildingClass."""
    u, eps, up = rules.uses[use], 1e-6, f"{above_ground:.1f} m above the ground"
    if not u.windows:
        return "", "Windows do not count as a way out in this use"
    if above_ground <= rules.n("ground_any", 0.0) + eps:
        return "SELF", f"at most {rules.n('ground_any'):.0f} m above the ground"
    if u.high_windows and kind is not None and kind.high_windows:
        house, longer = rules.n("ground_house", 0.0), rules.n("ground_ladder")
        most = longer if ladder and longer else house
        if above_ground <= most + eps:
            return "SELF", f"at most {most:.0f} m above the ground, from a room that can be shut"
        return "", f"{up}, at most {most:.0f}" + ("" if ladder or not longer else f", or {longer:.0f} with a fixed ladder")  # fmt: skip
    if kind is not None and kind.rescue and above_ground <= rules.n("ground_rescue", 0.0) + eps:
        if rescue:
            return "RESCUE", "with the help of the fire brigade"
        return "", f"{up}: only with the help of the fire brigade"
    return "", up


def clear_door(rules, hole: float) -> float:
    """Clear width of a door from its hole: frame on both sides, a guess."""
    return hole - 2 * rules.n("frame_side", 0.0)


def door_width(rules, persons: int) -> float | None:
    return rules.n("door_w_many") if persons > rules.n("many", math.inf) else rules.n("door_w")


def total_width(rules, persons: int, widths: list[float]) -> tuple[float, float, bool] | None:
    """(needed with all open, needed with the widest blocked, holds)."""
    if rules.n("persons_per_metre") is None:
        return None
    need, need_blocked = persons / rules.n("persons_per_metre"), persons / rules.n("persons_per_metre_blocked", math.inf)  # fmt: skip
    left = sum(widths) - max(widths, default=0.0)
    return need, need_blocked, sum(widths) >= need - 1e-9 and (len(widths) < 2 or left >= need_blocked - 1e-9)


def persons_of(rules, area: float, kind: str) -> int | None:
    """When the number is not known: SHOP, PUB, ASSEMBLY."""
    return math.ceil(area * rules.densities[kind] - 1e-9) if kind in rules.densities else None


def facing_buildings(rules, distance: float, a, b) -> str:
    """What a distance between two buildings leads to, in plain words. a, b: their BuildingClass."""
    if distance >= rules.n("between", 0.0) - 1e-6:
        return "No fire class needed for the distance's sake"
    if distance < 0.05:
        wall = a.fire_wall or b.fire_wall
        return f"Built together: a fire wall {wall}" if wall else "Built together: as between compartments"
    if a.split and b.split and rules.n("ei_facing"):
        area = max((m2 for start, m2 in rules.facing if distance >= start), default=0.0)
        free = f"at most {area:.0f} m² unclassed area" if area else "no unclassed area"
        return f"One facing wall in the full class of the compartments, or both EI {rules.n('ei_facing'):.0f} with {free} each"  # fmt: skip
    return "One of the facing walls needs the full class of the compartments"


def smoke_alarms(rules, areas: list[float]) -> int:
    """The least number in a dwelling with these storey areas. Bedrooms and stairs may need more."""
    return sum(max(1, math.ceil(a / rules.n("alarm_area", math.inf) - 1e-9)) for a in areas)


# --- fire classes as they are written (EN 13501-2), the same in every country that uses them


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


PERIODS = (10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360)


def manages(stated, minutes: int, insulated: bool = True) -> bool | None:
    """Does a stated class reach EI (or E) this many minutes? None when no class is stated."""
    found = parse_class(stated)
    if found is None:
        return None
    letters, time = found
    return time >= minutes and "E" in letters and ("I" in letters or not insulated)


def smoke_rank(text) -> int:
    """How tight against smoke a stated class is: 0 not said, 1 Sa or Sa3, 2 S200. Sa and Sa3 are taken as the same."""
    text = re.sub(r"\s", "", str(text or "")).upper()
    return 2 if re.search(r"S(?:200|M)", text) else 1 if "SA" in text else 0
