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

from dataclasses import dataclass, field, replace

import numpy as np

from bonsai.bim.module.analysis.answer import Answer, Row
from bonsai.bim.module.rooms.rooms_core import function_label

from . import glass
from .factor import Setup
from .rules import MEASURES, Limit, Rules

NEAR = 1.2
"""CLOSE below this times the limit, and "so near" above the limit divided by it. Against Radiance (test x02 of
daylight_fix, 15 rooms) the median lay from 4 % under to 10 % over and the mean up to 14 % over; the rest is for what is not known
about the real building."""
WORSE = 0.02  # of the floor, or of the light: less than this is negligible
UNACCEPTABLE = "Not acceptable"
ORDER = ("BAD", "CLOSE", "MISSING", "OK", "FACT")
GROUPS = {
    "BAD": "Too little daylight",
    "CLOSE": "Enough, but close to the limit",
    "MISSING": "Cannot be judged",
    "OK": "Enough daylight",
    "FACT": "Not judged",
}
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
    lighter: np.ndarray | None = None  # the points once more, with lighter surfaces
    point_lighter: float | None = None
    by_glass: np.ndarray | None = None  # (points, glass.LEVELS, surfaces); None without glass
    point_by_glass: np.ndarray | None = None
    windows: list = field(default_factory=list)  # GlobalIds of what its own glass sits in
    types: dict = field(default_factory=dict)  # window type: key -> name
    lets: dict = field(default_factory=dict)  # the same key -> what its glass lets through now
    dark: str = ""  # "NONE": no glass at all. "OPENING": only what comes from the next room
    furnished: float = 0.0  # m2 under fixed furnishing, left out
    before: np.ndarray | None = None  # the points before the alteration
    rebuilt: bool = False  # its walls are changed: nothing to compare with

    @property
    def median(self) -> float:
        return float(np.median(self.points)) if len(self.points) else 0.0

    def of(self, lighter: bool) -> np.ndarray:
        return self.lighter if lighter and self.lighter is not None else self.points

    def over(self, level: float, lighter: bool = False) -> float:
        """m2 with at least this daylight factor"""
        points = self.of(lighter)
        return float((points >= level).mean()) * self.measured if len(points) else 0.0

    def value(self, measure: str, lighter: bool = False) -> float | None:
        if measure == "GLASS":
            return self.glass / self.floor if self.floor else None
        if measure == "POINT":
            return self.point_lighter if lighter and self.point_lighter is not None else self.point
        points = self.of(lighter)
        return float(np.median(points)) if len(points) else 0.0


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
    beside: list[Found] = field(default_factory=list)  # a study: told, not counted
    need: glass.Need | None = None  # what its glass must let through
    too_dark: bool = False  # the floor falls short, whatever else is wrong


def percent(value: float) -> str:
    return f"{value * 100:.1f} %"


def judged(room: Found, rules: Rules) -> bool:
    return bool(rules.limits) and (not room.function or room.function in rules.rooms)


def needs(room: Found, rules: Rules) -> bool:
    """It is worked out."""
    return not rules.limits or judged(room, rules) or room.function in (*rules.free, *rules.beside)


# ---------------------------------------------------------------- a home as a whole


def share(rooms: list[Found], level: float, lighter: bool = False) -> float:
    """The part of the floor of all these rooms together that has at least this daylight factor."""
    whole = sum(r.measured for r in rooms)
    return sum(r.over(level, lighter) for r in rooms) / whole if whole else 0.0


def _bounds(known: list[Found], unknown: list[Found], limit: Limit, level: float, lighter: bool = False) -> tuple[float, float]:  # fmt: skip
    """(least, most) share, whichever of the rooms without a function turn out to count."""
    dark = [r for r in unknown if share([r], level, lighter) < limit.part]
    light = [r for r in unknown if share([r], level, lighter) >= limit.part]
    return share([*known, *dark], level, lighter), share([*known, *light], level, lighter)


def whole_percent(value: float, limit: float) -> str:
    """Rounded, but never to the other side of the limit."""
    out = round(value * 100)
    if value < limit <= out / 100:
        out -= 1
    return f"{out} %"


def judge_home(rooms: list[Found], rules: Rules, beside: list[Found] = ()) -> Verdict:
    limit = rules.deciding
    known, unknown = [r for r in rooms if r.function], [r for r in rooms if not r.function]
    if not known:
        return Verdict("MISSING", "Its rooms have no function. Choose them under Spaces, then it is judged.", share(rooms, limit.least), "SHARE")  # fmt: skip
    value, lighter = share(known, limit.least), share(known, limit.least, True)
    said = [
        f"{limit.part * 100:.0f} % of the floor must have a daylight factor of {percent(limit.least)} ({limit.source})."
    ]
    verdict = Verdict("OK", "", value, "SHARE")
    least, most = _bounds(known, unknown, limit, limit.least)
    if (kitchens := sum(r.function == "Kök" for r in known)) > 1:
        verdict.state = "MISSING"
        said = [f"There are {kitchens} kitchens, so this is more than one home. Make apartments of the rooms under Spaces."]  # fmt: skip
    elif (least < limit.part <= most) or (unknown and _bounds(known, unknown, limit, limit.least, True)[1] >= limit.part > most):  # fmt: skip
        verdict.state = "MISSING"
        said.append("It depends on the rooms without a function: choose it under Spaces.")
    elif most < limit.part:
        if _bounds(known, unknown, limit, limit.least, True)[1] >= limit.part:
            verdict.state = "CLOSE"
            said.append(f"It depends on the colours: {whole_percent(value, limit.part)} with ordinary floor, walls and ceiling, {whole_percent(lighter, limit.part)} with light ones.")  # fmt: skip
        else:
            verdict.state = "BAD"
            said.append("The dark rooms are marked below.")
            if _bounds(known, unknown, limit, limit.least / NEAR, True)[1] >= limit.part:
                said.append("It is so near that a full calculation may say otherwise.")
    elif _bounds(known, unknown, limit, limit.least * NEAR)[0] < limit.part:
        verdict.state = "CLOSE"
        said.append("A full calculation may give less.")
    elif any(r.guessed for r in rooms):
        verdict.state = "CLOSE"
        said.append("Some of the glass is guessed from the hole.")
    if verdict.state != "MISSING":
        for room in beside:
            with_it = share([*known, room], limit.least)
            said.append(f"Without the {_what(room)} {room.name}; with it {whole_percent(with_it, limit.part)}.")
        if none := [r for r in known if r.dark == "NONE" and rules.no_window]:
            verdict.state = "BAD"
            said.append(f"{_list(none)} no window: {rules.no_window}.")
        elif any(r.dark == "OPENING" for r in known) and rules.no_window and verdict.state == "OK":
            verdict.state = "CLOSE"
            said.append(f"{_list([r for r in known if r.dark == 'OPENING'])} no window of its own.")
        if rules.no_worse:
            _compare(verdict, known, limit, rules, said)
    verdict.note = " ".join(said)
    return verdict


def _list(rooms: list[Found]) -> str:
    names = [r.name for r in rooms]
    text = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"{text} {'has' if len(names) == 1 else 'have'}"


def _what(room: Found) -> str:
    return function_label(room.function).lower()


def _compare(verdict: Verdict, known: list[Found], limit: Limit, rules: Rules, said: list[str]) -> None:
    """Before and after an alteration."""
    if any(r.before is None or r.rebuilt for r in known):
        if any(r.rebuilt for r in known):
            text = f"walls are new or demolished at {', '.join(r.name for r in known if r.rebuilt)}, so there is no such room to compare with"  # fmt: skip
        else:
            text = "nothing in the model is marked New or Demolished (under Status)"
        said.append(f"Before and after are not checked: {text}.")
        return
    old = [replace(r, points=r.before, lighter=None) for r in known]
    was, now = share(old, limit.least), share(known, limit.least)
    light, lit = (sum(r.points.mean() * r.measured for r in rooms) for rooms in (old, known))
    said.append(f"Before {was * 100:.0f} %, after {now * 100:.0f} %; the light as a whole {(lit / light - 1) * 100 if light else 0:+.0f} %.")  # fmt: skip
    worse = now < was - WORSE or lit < light * (1 - WORSE)
    if verdict.state in ("OK", "CLOSE"):
        said.append(
            f"Less light than before is allowed as long as the rule is met ({rules.no_worse})." if worse else ""
        )
    elif worse:
        said.append(f"It becomes worse: only allowed on the grounds in {rules.no_worse}.")
    else:
        verdict.state = "MISSING" if not any(r.dark == "NONE" for r in known) else verdict.state
        said.append(f"It does not become worse. The altered part must still reach it, unless one of the grounds in {rules.grounds} applies: that is for you to judge.")  # fmt: skip


def homes(rooms: list[Found], rules: Rules) -> list[Home]:
    if not rules.by_home:
        return []
    by_key: dict[str, list[Found]] = {}
    for room in rooms:
        if room.home and judged(room, rules):
            by_key.setdefault(room.home, []).append(room)
    found = []
    for key, members in by_key.items():
        beside = [r for r in rooms if r.home == key and r.function in rules.beside]
        home = Home(key, members[0].home_name, members, judge_home(members, rules, beside), beside)
        home.too_dark = home.verdict.state == "BAD" and share([r for r in members if r.function], rules.deciding.least, True) < rules.deciding.part  # fmt: skip
        if home.verdict.state != "MISSING" or rules.no_worse:
            home.need = glass.need(home.name, [r for r in members if r.function], rules.deciding)
        found.append(home)
    return sorted(found, key=lambda h: (ORDER.index(h.verdict.state), h.verdict.value))


# ---------------------------------------------------------------- a room


def judge(room: Found, rules: Rules, home: Verdict | None = None) -> Verdict:
    """home: how the home that the room is in was judged."""
    if rules.limits and room.function in rules.beside:
        return Verdict("FACT", f"{_facts(room)} A {_what(room)} is not a part of the home by itself, so it is not counted.", room.median)  # fmt: skip
    if not judged(room, rules):
        return Verdict("FACT", " ".join(x for x in (_facts(room), rules.why_free if rules.limits else "") if x), room.median)  # fmt: skip
    limit = rules.deciding
    others = [
        f"{MEASURES[x.measure].capitalize()}: {percent(v)}, {percent(x.least)} asked for."
        for x in rules.limits
        if x is not limit and (v := room.value(x.measure)) is not None
    ]
    if limit.measure == "SHARE":
        return _in_home(room, rules, home)
    value, measure = room.value(limit.measure), limit.measure
    if value is None:  # no window in a wall
        value, measure = room.median, "MEDIAN"
    if not room.function:
        return Verdict("MISSING", " ".join((NO_FUNCTION, *others)), value, measure)
    said = [f"{percent(limit.least)} is asked for ({MEASURES[measure]}, {limit.source})."]
    state = "OK"
    lighter = room.value(measure, True)
    if value < limit.least <= lighter:
        state = "CLOSE"
        said.append(f"It depends on the colours: {percent(value)} with ordinary floor, walls and ceiling, {percent(lighter)} with light ones.")  # fmt: skip
    elif value < limit.least:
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


def _in_home(room: Found, rules: Rules, home: Verdict | None) -> Verdict:
    """Nothing is asked of the room by itself, but that it has a window."""
    limit = rules.deciding
    part = f"{share([room], limit.least) * 100:.0f} % of its floor has {percent(limit.least)}."
    if not room.function:
        return Verdict("MISSING", f"{NO_FUNCTION} {part}", room.median)
    if room.dark == "NONE" and rules.no_window:
        return Verdict("BAD", f"No window, and no light from the next room: {rules.no_window}.", room.median)
    if room.dark == "OPENING" and rules.no_window and (home is None or home.state != "BAD"):
        return Verdict("CLOSE", f"{part} It has no window of its own, only light from the next room. That may do when they are open to each other as one room. With a wall or a door between them it cannot be accepted.", room.median)  # fmt: skip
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
    if room.glass + more <= glass.MOST_GLASS * room.floor:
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
        rows.append(Row(home.name, f"{whole_percent(v.value, rules.deciding.part)} of the floor", v.state, v.note, [r.guid for r in home.rooms], "Homes"))  # fmt: skip
    rows += glass_rows([h.need for h in whole if h.need], True)
    group_of = {home.key: f"Rooms: {home.name}" for home in whole}
    place = {key: i for i, key in enumerate(group_of)}
    if whole:
        done.sort(
            key=lambda x: place.get(
                x[0].home if judged(x[0], rules) or x[0].function in rules.beside else "", len(place)
            )
        )
    unacceptable = [x for x in done if whole and rules.no_window and x[0].dark == "NONE" and x[0].function and judged(x[0], rules)]  # fmt: skip
    rows[:0] = [_row(room, verdict, UNACCEPTABLE) for room, verdict in unacceptable]
    for room, verdict in done:
        if not any(room is other for other, _v in unacceptable):
            theirs = judged(room, rules) or room.function in rules.beside
            rows.append(_row(room, verdict, group_of.get(room.home) if theirs else None))
        said.setdefault(room.guid, (f"DF {percent(verdict.value)}", verdict.state))
    if not whole:
        rows += glass_rows(needs_of_rooms(done, rules), False)
    out, others = list(left_out), [r for r in rooms if not needs(r, rules)]
    if others:
        out.insert(0, Row("Rooms that need no daylight", str(len(others)), "FACT", "Bathrooms, halls, storage and the like", [r.guid for r in others]))  # fmt: skip
    verdicts = [h.verdict for h in whole] if whole else [v for _r, v in done]
    if unacceptable and not any(h.too_dark for h in whole):  # the floor as a whole is light enough
        n = len({r.home for r, _v in unacceptable})
        text, state = f"{n} of {_rooms(len(whole), 'home')} has a room without a window" if len(whole) > 1 else "The home has a room without a window", "BAD"  # fmt: skip
        text = text.replace(" has a room", " have a room") if n > 1 else text
    else:
        text, state = headline(verdicts, rules, bool(whole))
        if unacceptable:
            text += f". {_rooms(len(unacceptable))} ha{'s' if len(unacceptable) == 1 else 've'} no window"
    loose = sum(v.state == "MISSING" for r, v in done) if whole else 0
    if loose and state != "MISSING":
        text += f". {_rooms(loose)} lack{'s' if loose == 1 else ''} a function or an apartment"
        state = "CLOSE" if state == "OK" else state
    return Answer("DAYLIGHT", text, state, rows, rests_on([r for r, _v in done], rules, setup), out, files, said)


def needs_of_rooms(done: list[tuple[Found, Verdict]], rules: Rules) -> list[glass.Need]:
    """Where every room is judged by itself."""
    if rules.deciding is None:
        return []
    return [n for r, v in done if judged(r, rules) and r.function and (n := glass.need(r.name, [r], rules.deciding))]


def _lt(value: float | None) -> str:
    return f"LT {value:.2f}" if value is not None else f"over LT {glass.LEVELS[-1]:.2f}"


def _asked(value: float | None) -> str:
    return _lt(value) if value is None else f"at least {_lt(value)}"


def glass_rows(found: list[glass.Need], by_home: bool) -> list[Row]:
    """What to order: the least light transmittance of the glass."""
    if not found:
        return []
    worst = max(found, key=lambda n: (n.lt is None, n.lt or 0.0))
    out, several, word = [], len(found) > 1, "home" if by_home else "room"
    if several:
        beyond = sum(n.lt is None or n.lt > glass.MOST for n in found)
        if beyond:
            note = f"In {_rooms(beyond, word)} no ordinary triple glass is enough: see below."
        else:
            note = f"The glass needs at least {_lt(worst.lt)} for every {word} to hold, with the windows as they are. {worst.name} decides."  # fmt: skip
        ids = sorted({w for n in found for w in n.windows})
        out.append(Row("The whole building", _asked(worst.lt), _need_state(worst), note, ids, "Glass"))
    order = sorted(found, key=lambda n: (n.lt is not None, -(n.lt or 0.0)))
    out += [Row(n.name, _asked(n.lt), _need_state(n), _need_note(n), n.windows, "Glass") for n in order if by_home or not several or _need_state(n) == "BAD"]  # fmt: skip
    types = glass.by_type(found)
    if len({lt for _name, lt in types.values()}) > 1:
        for key, (name, lt) in sorted(types.items(), key=lambda x: (x[1][1] is not None, -(x[1][1] or 0.0), x[1][0])):
            out.append(Row(f"Window type {name}", _asked(lt), "FACT", f"The most that any {word} with this type needs", [w for n in found if key in n.types for w in n.windows], "Glass"))  # fmt: skip
    return out


def _need_state(need: glass.Need) -> str:
    return "OK" if need.lt is not None and need.lt <= glass.MOST and need.holds else "BAD"


def _need_note(need: glass.Need) -> str:
    if need.lt is None or need.lt > glass.MOST:
        text = f"No ordinary triple glass lets more than {glass.MOST:.2f} through."
        if need.grow is None:
            return f"{text} Larger windows alone will not do either: make the rooms less deep, or take away what shades them."  # fmt: skip
        return f"{text} The windows have to grow by some {need.grow:.1f} m² of glass in all, with glass of LT {glass.MOST:.2f}."  # fmt: skip
    text = f"The glass needs at least {_lt(need.lt)}."
    low, high = need.has
    if not need.holds:
        now = f"{low:.2f}" if high - low < 0.005 else f"{low:.2f} to {high:.2f}"
        return f"{text} It is worked out with {now} now: too little."
    if need.lt > low + 0.005:
        return f"The windows differ, LT {low:.2f} to {high:.2f}, and it holds with them. The same glass everywhere needs at least {_lt(need.lt)}."  # fmt: skip
    if kind := glass.solar_control(need.lt):
        return f"{text} There is room for solar control glass, for example {kind.name.lower()} (LT {kind.lt:.2f}, g {kind.g:.2f}). Keep a margin: this is an early estimate."  # fmt: skip
    return f"{text} There is no room for solar control glass."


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


def _surfaces(setup: Setup) -> str:
    def words(floor, walls, ceiling) -> str:
        return f"floor {floor * 100:.0f} %, walls {walls * 100:.0f} %, ceiling {ceiling * 100:.0f} %"

    if setup.lighter:
        return f"The colours inside are not known, so two sets are tried: light thrown back by {words(*setup.surfaces[0])}, and by {words(*setup.lighter)}. A yes needs both, a no needs both to fail. The numbers shown are the first set's"  # fmt: skip
    return f"Light thrown back inside: {words(*setup.surfaces[0])} (chosen)"


def rests_on(rooms: list[Found], rules: Rules, setup: Setup) -> list[str]:
    out = [f"{rules.name}. {rules.about}"] if rules.limits else []
    out += rules.notes
    out += [
        f"The glass lets {setup.glass * 100:.0f} % of the light through (assumed), except where a window type says otherwise (VisibleLightTransmittance; Translucency in IFC2X3)",
        f"Dirt takes {(1 - setup.dirt) * 100:.0f} % (assumed)" if setup.dirt < 1 else "The glass is clean",
        _surfaces(setup),
        f"What stands outside throws back {setup.facades * 100:.0f} %, the ground {setup.ground * 100:.0f} % (assumed). Where the model has no ground it goes on, flat, at the lowest floor",
        "Glass is measured in the windows themselves, without frame and bars. Neighbours count when they are in this file or linked",
        "An evenly overcast sky (CIE), and no curtains, furniture or trees. Direct sun is not worked out",
        "Compared with the program Radiance in 15 plain test rooms: the median lay from 4 % too low to 10 % too high, the mean up to 14 % too high with much shade outside. Corner rooms, roof windows and glazed balconies were not compared. What lies within 20 % of the limit is called close. It is not validated for Miljöbyggnad",
    ]  # fmt: skip
    if furnished := [r for r in rooms if r.furnished > 0.05]:
        out.append(f"Under kitchen units and built-in wardrobes {sum(r.furnished for r in furnished):.1f} m² in {_rooms(len(furnished))} are not measured. They count in the floor that the glass is compared with")  # fmt: skip
    if any(r.beside for r in rooms):
        out.append("Where rooms are open to each other, light from the next room's windows is counted too")
    return out
