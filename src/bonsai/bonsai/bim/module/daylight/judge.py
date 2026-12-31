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
"""From numbers to an answer: which homes and rooms get enough daylight, and what to do about the others. No Blender."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from bonsai.bim.module.analysis.answer import Answer, Row
from bonsai.bim.module.rooms.rooms_core import function_label

from .factor import Setup
from .rules import MEASURES, Limit, Rules

NEAR = 1.2
"""CLOSE below this times the limit, and "so near" above the limit divided by it. Against Radiance (tests t07 and x01, 16
rooms) the median lay from 20 % under to 5 % over: it rather says too little than too much."""
ORDER = ("BAD", "CLOSE", "MISSING", "OK", "FACT")
GROUPS = {
    "BAD": "Too little daylight",
    "CLOSE": "Enough, but close to the limit",
    "MISSING": "Cannot be judged",
    "OK": "Enough daylight",
    "FACT": "Not judged",
}
MOST_GLASS = 0.5  # of the floor: more glass than this is no advice
NO_FUNCTION = "It has no function. Choose one under Spaces, then it is judged."


@dataclass
class Found:
    """What was worked out for one room."""

    guid: str
    name: str
    function: str  # as it is written in the model
    floor: float  # m2
    glass: float = 0.0
    points: np.ndarray = field(default_factory=lambda: np.zeros(0))  # the daylight factor in each
    measured: float = 0.0  # m2 that the points stand for
    point: float | None = None  # the darker one of the two; None without windows in walls
    home: str = ""  # which home it is in; "" when that is not known
    home_name: str = ""
    linked: str = ""  # the linked file it lies in
    beside: bool = False  # light from the next room is in the number
    guessed: bool = False  # its glass is guessed from the hole

    @property
    def median(self) -> float:
        return float(np.median(self.points)) if len(self.points) else 0.0

    def over(self, level: float) -> float:
        """m2 with at least this daylight factor"""
        return float((self.points >= level).mean()) * self.measured if len(self.points) else 0.0

    def value(self, measure: str) -> float | None:
        if measure == "GLASS":
            return self.glass / self.floor if self.floor else None
        return self.point if measure == "POINT" else self.median


@dataclass
class Verdict:
    state: str
    note: str
    value: float
    measure: str = "MEDIAN"


@dataclass
class Home:
    key: str
    name: str
    rooms: list[Found]
    verdict: Verdict


def percent(value: float) -> str:
    return f"{value * 100:.1f} %"


def judged(room: Found, rules: Rules) -> bool:
    return bool(rules.limits) and (not room.function or room.function in rules.rooms)


def needs(room: Found, rules: Rules) -> bool:
    """It is worked out."""
    return not rules.limits or judged(room, rules) or room.function in rules.free


# ---------------------------------------------------------------- a home as a whole


def share(rooms: list[Found], level: float) -> float:
    """The part of the floor of all these rooms together that has at least this daylight factor."""
    whole = sum(r.measured for r in rooms)
    return sum(r.over(level) for r in rooms) / whole if whole else 0.0


def _bounds(known: list[Found], unknown: list[Found], limit: Limit, level: float) -> tuple[float, float]:
    """(least, most) share, whichever of the rooms without a function turn out to count."""
    dark = [r for r in unknown if share([r], level) < limit.part]
    light = [r for r in unknown if share([r], level) >= limit.part]
    return share([*known, *dark], level), share([*known, *light], level)


def judge_home(rooms: list[Found], rules: Rules) -> Verdict:
    limit = rules.deciding
    known, unknown = [r for r in rooms if r.function], [r for r in rooms if not r.function]
    if not known:
        return Verdict("MISSING", "Its rooms have no function. Choose them under Spaces, then it is judged.", share(rooms, limit.least), "SHARE")  # fmt: skip
    value = share(known, limit.least)
    asked = (
        f"{limit.part * 100:.0f} % of the floor must have a daylight factor of {percent(limit.least)} ({limit.source})."
    )
    kitchens = sum(r.function == "Kök" for r in known)
    if kitchens > 1:
        return Verdict("MISSING", f"There are {kitchens} kitchens, so this is more than one home. Make apartments of the rooms under Spaces.", value, "SHARE")  # fmt: skip
    least, most = _bounds(known, unknown, limit, limit.least)
    if least < limit.part <= most:
        return Verdict("MISSING", f"{asked} It depends on the rooms without a function: choose it under Spaces.", value, "SHARE")  # fmt: skip
    if most < limit.part:
        near = _bounds(known, unknown, limit, limit.least / NEAR)[1] >= limit.part
        more = " It is so near that a full calculation may say otherwise." if near else ""
        return Verdict("BAD", f"{asked} The dark rooms are marked below.{more}", value, "SHARE")
    if _bounds(known, unknown, limit, limit.least * NEAR)[0] < limit.part:
        return Verdict("CLOSE", f"{asked} A full calculation may give less.", value, "SHARE")
    if any(r.guessed for r in rooms):
        return Verdict("CLOSE", f"{asked} Some of the glass is guessed from the hole.", value, "SHARE")
    return Verdict("OK", asked, value, "SHARE")


def homes(rooms: list[Found], rules: Rules) -> list[Home]:
    if not rules.by_home:
        return []
    by_key: dict[str, list[Found]] = {}
    for room in rooms:
        if room.home and judged(room, rules):
            by_key.setdefault(room.home, []).append(room)
    found = [Home(key, members[0].home_name, members, judge_home(members, rules)) for key, members in by_key.items()]
    return sorted(found, key=lambda h: (ORDER.index(h.verdict.state), h.verdict.value))


# ---------------------------------------------------------------- a room


def judge(room: Found, rules: Rules, home: Verdict | None = None) -> Verdict:
    """home: how the home that the room is in was judged."""
    if not judged(room, rules):
        return Verdict("FACT", " ".join(x for x in (_facts(room), rules.why_free if rules.limits else "") if x), room.median)  # fmt: skip
    limit = rules.deciding
    others = [
        f"{MEASURES[x.measure].capitalize()}: {percent(v)}, {percent(x.least)} asked for."
        for x in rules.limits
        if x is not limit and (v := room.value(x.measure)) is not None
    ]
    if limit.measure == "SHARE":
        return _in_home(room, limit, home)
    value, measure = room.value(limit.measure), limit.measure
    if value is None:  # no window in a wall
        value, measure = room.median, "MEDIAN"
    if not room.function:
        return Verdict("MISSING", " ".join((NO_FUNCTION, *others)), value, measure)
    said = [f"{percent(limit.least)} is asked for ({MEASURES[measure]}, {limit.source})."]
    state = "OK"
    if value < limit.least:
        state = "BAD"
        said.append(_advice(room, value, limit.least))
    elif value < limit.least * NEAR:
        state = "CLOSE"
        said.append("A full calculation may give less.")
    elif room.guessed:
        state = "CLOSE"
    if room.guessed:
        said.append("Its glass is guessed from the hole.")
    return Verdict(state, " ".join((*said, *others)), value, measure)


def _in_home(room: Found, limit: Limit, home: Verdict | None) -> Verdict:
    """Nothing is asked of the room by itself."""
    part = f"{share([room], limit.least) * 100:.0f} % of its floor has {percent(limit.least)}."
    if not room.function:
        return Verdict("MISSING", f"{NO_FUNCTION} {part}", room.median)
    if home is None:
        return Verdict("MISSING", f"{part} It is in no apartment. Make one of its rooms under Spaces.", room.median)
    if home.state == "BAD" and room.median < limit.least:
        return Verdict("BAD", f"{part} {_advice(room, room.median, limit.least)}", room.median)
    return Verdict("FACT", f"{part} Nothing is asked of one room by itself.", room.median)


def _facts(room: Found) -> str:
    point = f", {percent(room.point)} halfway in" if room.point is not None else ""
    return f"Median {percent(room.median)}{point}. Glass {percent(room.glass / room.floor)} of the floor."


def _advice(room: Found, value: float, least: float) -> str:
    if not room.glass:
        return "It has no window of its own to the outside."
    more = room.glass * (least / max(value, 1e-6) - 1)
    if room.glass + more <= MOST_GLASS * room.floor:
        return f"Some {max(more, 0.1):.1f} m² more glass would do, or less shade outside."
    return "More glass alone will not do: make the room less deep, or take away what shades it."


# ---------------------------------------------------------------- the answer


def judge_all(rooms: list[Found], rules: Rules) -> tuple[list[tuple[Found, Verdict]], list[Home]]:
    found = homes(rooms, rules)
    of = {home.key: home.verdict for home in found}
    return [(room, judge(room, rules, of.get(room.home))) for room in rooms if needs(room, rules)], found


def answer(rooms: list[Found], rules: Rules, setup: Setup, files: list[str], left_out: list[Row]) -> Answer:
    done, whole = judge_all(rooms, rules)
    done.sort(key=lambda x: (ORDER.index(x[1].state), x[1].value))
    rows, said = [], {}
    for home in whole:
        v = home.verdict
        rows.append(Row(home.name, f"{v.value * 100:.0f} % of the floor", v.state, v.note, [r.guid for r in home.rooms], "Homes"))  # fmt: skip
    group_of = {home.key: f"Rooms: {home.name}" for home in whole}
    place = {key: i for i, key in enumerate(group_of)}
    if whole:
        done.sort(key=lambda x: place.get(x[0].home if judged(x[0], rules) else "", len(place)))
    for room, verdict in done:
        rows.append(_row(room, verdict, group_of.get(room.home) if judged(room, rules) else None))
        said.setdefault(room.guid, (f"DF {percent(verdict.value)}", verdict.state))
    out, others = list(left_out), [r for r in rooms if not needs(r, rules)]
    if others:
        out.insert(0, Row("Rooms that need no daylight", str(len(others)), "FACT", "Bathrooms, halls, storage and the like", [r.guid for r in others]))  # fmt: skip
    verdicts = [h.verdict for h in whole] if whole else [v for _r, v in done]
    text, state = headline(verdicts, rules, bool(whole))
    loose = sum(v.state == "MISSING" for r, v in done) if whole else 0
    if loose and state != "MISSING":
        text += f". {_rooms(loose)} lack{'s' if loose == 1 else ''} a function or an apartment"
        state = "CLOSE" if state == "OK" else state
    return Answer("DAYLIGHT", text, state, rows, rests_on([r for r, _v in done], rules, setup), out, files, said)


def _row(room: Found, verdict: Verdict, group: str | None) -> Row:
    what = function_label(room.function)
    name = room.name if not what or what.lower() in room.name.lower() else f"{room.name}  {what}"
    note = f"{verdict.note} In the linked file {room.linked}." if room.linked else verdict.note
    return Row(name, f"DF {percent(verdict.value)}", verdict.state, note, [room.guid], group or GROUPS[verdict.state])


def _rooms(n: int, word: str = "room") -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def headline(verdicts: list[Verdict], rules: Rules, by_home: bool) -> tuple[str, str]:
    """(the headline, its state)"""
    word = "home" if by_home else "room"
    count = {state: sum(v.state == state for v in verdicts) for state in ORDER}
    certain, missing = count["BAD"] + count["CLOSE"] + count["OK"], count["MISSING"]
    if not verdicts:
        return "There are no rooms to work out daylight for", "MISSING"
    if not rules.limits or not certain and not missing:
        return f"The daylight of {_rooms(len(verdicts))}", "FACT"
    without = f"{_rooms(missing, word)} cannot be judged yet" if missing else ""
    if not certain:
        return without, "MISSING"
    if count["BAD"]:
        state = "BAD"
        text = f"{count['BAD']} of {_rooms(certain, word)} get{'s' if count['BAD'] == 1 else ''} too little daylight"
        if certain == 1:
            text = f"The {word} gets too little daylight"
    else:
        state = "CLOSE" if count["CLOSE"] or missing else "OK"
        text = (
            f"The {word} gets enough daylight" if certain == 1 else f"All {_rooms(certain, word)} get enough daylight"
        )
        if count["CLOSE"]:
            text += ", but only just" if certain == 1 else f", {count['CLOSE']} of them only just"
    return f"{text}. {without}" if without else text, state


def rests_on(rooms: list[Found], rules: Rules, setup: Setup) -> list[str]:
    out = [f"{rules.name}. {rules.about}"] if rules.limits else []
    out += rules.notes
    out += [
        f"The glass lets {setup.glass * 100:.0f} % of the light through (assumed), except where a window type says otherwise (VisibleLightTransmittance)",
        f"Dirt takes {(1 - setup.dirt) * 100:.0f} % (assumed)" if setup.dirt < 1 else "The glass is clean",
        f"Light thrown back: floor {setup.floor * 100:.0f} %, walls {setup.walls * 100:.0f} %, ceiling {setup.ceiling * 100:.0f} %, what stands outside {setup.facades * 100:.0f} %, ground {setup.ground * 100:.0f} % (assumed)",
        "Glass is measured in the windows themselves, without frame and bars. Neighbours count when they are in this file or linked",
        "An evenly overcast sky (CIE), and no curtains, furniture or trees. Direct sun is not worked out",
        "Compared with the program Radiance, which consultants use, in 16 rooms: from 20 % too low to 5 % too high. What lies within 20 % of the limit is therefore called close",
    ]  # fmt: skip
    if any(r.beside for r in rooms):
        out.append("Where rooms are open to each other, light from the next room's windows is counted too")
    return out
