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
"""Sheets of stairs, what goes on them and where (fork, Martin 2027-01-02; the look is that of the office's own sheets
A-45-4-501 to 503). No bpy.

The stairs that stand over each other are one shaft. It is drawn as a section through the whole of it, cut through the
lowest flight and seen towards the other ones, and as a plan of every storey, which stands as it does in the building's
own plans. The flights are numbered from below: TL1, TL2 ...

Lengths are metres in the building until they become notes, which are in millimetres on paper from the lower left corner
of the stairwell, y up."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from bonsai.bim.module.cad2.stair_runs import Run
from bonsai.bim.module.rumsuppstallning import logic
from bonsai.bim.module.rumsuppstallning.marks import DIM, FIRST, WIDE, Note

SHARED = 0.5  # of the smaller one's ground that two stairs share to stand over each other
BETWEEN = 4.5  # m: how far apart in height they may be
GROWN = 3.0  # m past the stairs that is drawn of a large room
LOOSE = 0.04  # m from a stair to its walls, where no room says where they are
AROUND = 0.2  # m of the walls around it
FLOOR = 0.35  # m under the lowest floor, and how far from a storey's floor a stair may begin and end
OVER = 3.5  # m over the highest floor
BEHIND = 0.05  # m past the wall looked at
LEAST = 0.03  # m: a shorter end of a handrail gets no dimension
STEP_OFF = 1.2  # m of floor shown where a stair begins and ends, where no room says how much there is
ROW = 8.0  # mm between a plan and the title of the one over it
FIGURE = 2.03  # mm that one figure of a dimension takes up
LETTER = 2.35  # mm of a capital in such a text
COLUMN = 12.0  # mm between the section and the plans, and between two columns of plans
ARROW = 3.7  # mm from the edge of a landing to the arrow that says how high it is


@dataclass(eq=False)
class Flight:
    run: Run
    element: object
    stair: str  # which stair it is of
    source: str = ""
    matrix: np.ndarray | None = None  # its own axes in the 3D view
    name: str = ""  # TL1
    box: tuple = ()  # x0, y0, x1, y1 in the shaft: between its first and last riser
    way: str = ""  # X or Y: along which axis of the shaft it runs; "" when it turns
    rails: tuple[float, float] | None = None  # from where to where its handrails go, along it

    @property
    def size(self) -> float:
        return self.box[2] - self.box[0] if self.way == "X" else self.box[3] - self.box[1]

    @property
    def goings(self) -> int:
        return self.run.risers - 1

    @property
    def sum(self) -> str:
        """8x250 = , before the whole length"""
        each = 1000 * self.size / max(self.goings, 1)
        # 7x250 is 1750: what isn't a whole number of millimetres would say something else than the figure after it
        return f"{self.goings}x{round(each)} = " if abs(each - round(each)) * self.goings < 1.0 else ""


@dataclass(eq=False)
class Landing:
    corners: np.ndarray  # (n, 2) in the building
    top: float
    stair: str
    box: tuple = ()


@dataclass(eq=False)
class Stair:
    key: str
    name: str
    flights: list[Flight]
    landings: list[Landing]
    bounds: tuple[float, float, float, float]  # its ground in the building
    foot: float
    top: float
    storey: str = ""  # the name of the storey it stands on
    element: object = None


@dataclass
class Frame:
    """The axes of a shaft: u to the right, v away from the one who looks at the section."""

    u: np.ndarray
    v: np.ndarray
    origin: np.ndarray = field(default_factory=lambda: np.zeros(2))

    def to(self, points) -> np.ndarray:
        p = np.asarray(points, float).reshape(-1, 2) - self.origin
        return np.column_stack((p @ self.u, p @ self.v))

    def box(self, points) -> tuple[float, float, float, float]:
        p = self.to(points)
        return tuple(float(x) for x in (*p.min(0), *p.max(0)))

    def world(self, x: float, y: float) -> np.ndarray:
        return self.origin + self.u * x + self.v * y


def shafts(stairs: list[Stair]) -> list[list[Stair]]:
    """Those that stand over each other together, from the lowest up."""
    group = list(range(len(stairs)))

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    area = lambda b: max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    for i, a in enumerate(stairs):
        for j in range(i):
            b = stairs[j]
            both = area((*np.maximum(a.bounds[:2], b.bounds[:2]), *np.minimum(a.bounds[2:], b.bounds[2:])))
            near = max(a.foot, b.foot) - min(a.top, b.top) < BETWEEN
            if near and both >= SHARED * min(area(a.bounds), area(b.bounds)) > 0:
                group[root(i)] = root(j)
    out: dict[int, list[Stair]] = {}
    for i in sorted(range(len(stairs)), key=lambda i: (stairs[i].foot, stairs[i].key)):
        out.setdefault(root(i), []).append(stairs[i])
    return sorted(out.values(), key=lambda s: (_natural(s[0].name), s[0].foot, s[0].key))


def _natural(text: str) -> tuple:
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", text) if t)


def numbered(shaft: list[Stair]) -> list[Flight]:
    flights = sorted((f for s in shaft for f in s.flights), key=lambda f: (round(f.run.foot, 2), f.stair))
    for n, f in enumerate(flights, 1):
        f.name = f"TL{n}"
    return flights


def _direction(run: Run) -> np.ndarray:
    if run.axis is not None:
        return run.axis
    way = run.path[1] - run.path[0]
    return way / max(float(np.linalg.norm(way)), 1e-9)


def frame_of(flights: list[Flight]) -> Frame:
    """Cut through the lowest flight, seen towards the others. It climbs to the left, unless the others lie on the side
    where that would turn one's back to them."""
    first = flights[0].run
    a = _direction(first)
    left = np.array((-a[1], a[0]))  # of one who climbs it
    middle = first.path.mean(0)
    aside = [float((f.run.path.mean(0) - middle) @ left) for f in flights[1:]]
    aside = next((x for x in aside if abs(x) > 0.3), 0.0)
    if aside > 0:  # seen towards the left: what climbs goes to the right
        return Frame(a, left)
    return Frame(-a, -left)


def plan_frame(flights: list[Flight], across: np.ndarray) -> Frame:
    """The plans stand as the building does on its own plans, whose axis to the right this is, turned no more than it
    takes to have the lowest flight level or upright."""
    a = _direction(flights[0].run)
    angle = np.arctan2(a[1], a[0]) - np.arctan2(across[1], across[0])
    angle = (angle + np.pi / 4 - 1e-6) % (np.pi / 2) - np.pi / 4 + 1e-6 + np.arctan2(across[1], across[0])
    c, d = float(np.cos(angle)), float(np.sin(angle))
    return Frame(np.array((c, d)), np.array((-d, c)))


def place(frame: Frame, flights: list[Flight], landings: list[Landing], room: np.ndarray | None) -> tuple[float, float]:
    """Sets the frame's origin to the lower left corner of the stairwell, and the boxes of everything in it. room: the
    corners of the room it stands in. Returns (width, depth)."""
    ground = np.concatenate([*(_corners(f.run) for f in flights), *(l.corners for l in landings)])
    box = frame.box(ground)
    along = {0 if abs(d @ frame.u) > abs(d @ frame.v) else 1 for d in (_direction(f.run) for f in flights)}
    low, high = [box[0] - LOOSE, box[1] - LOOSE], [box[2] + LOOSE, box[3] + LOOSE]
    if room is not None:  # as far as it goes straight on from the stairs, not round the corner
        import shapely

        beside = [*low, *high]
        for a in along:
            beside[a], beside[a + 2] = box[a] - GROWN, box[a + 2] + GROWN
        r = shapely.Polygon(frame.to(room)).buffer(0).intersection(shapely.box(*beside)).bounds
        if r and not np.isnan(r[0]):
            for a in along:
                low[a], high[a] = min(r[a], low[a]), max(r[a + 2], high[a])
    else:  # room to step off it, where it begins or ends
        covered = [frame.box(one.corners) for one in landings]
        for f in flights:
            way = np.array((_direction(f.run) @ frame.u, _direction(f.run) @ frame.v))
            for q, sign in ((f.run.path[0], -1), (f.run.path[-1], 1)):
                x, y = frame.to(q)[0]
                if any(b[0] - 0.05 < x < b[2] + 0.05 and b[1] - 0.05 < y < b[3] + 0.05 for b in covered):
                    continue
                for a in along:
                    if sign * way[a] < -0.5:
                        low[a] = min(low[a], (x, y)[a] - STEP_OFF)
                    elif sign * way[a] > 0.5:
                        high[a] = max(high[a], (x, y)[a] + STEP_OFF)
    frame.origin = frame.world(*low)
    for f in flights:
        f.box = frame.box(_corners(f.run))
        along = np.abs(frame.to(frame.origin + _direction(f.run))[0])
        f.way = "" if f.run.axis is None else "X" if along[0] > 0.99 else "Y" if along[1] > 0.99 else ""
    for one in landings:
        one.box = frame.box(one.corners)
    return float(high[0] - low[0]), float(high[1] - low[1])


def _corners(run: Run) -> np.ndarray:
    if run.axis is None:
        return run.path
    return np.array([run.at(p, s) for p in (run.places[0], run.places[-1]) for s in run.sides])


def rail_ends(frame: Frame, flight: Flight, rails: list[np.ndarray], outer: float) -> tuple[float, float] | None:
    """From where to where the handrails on the outer side of a flight go, along it. rails: the points (n, 3) of each in
    the building. outer: where that side is, across it."""
    a, b = (0, 1) if flight.way == "X" else (1, 0)
    low, high = flight.box[a], flight.box[a + 2]
    found = []
    for points in rails:
        z = points[:, 2]
        mine = points[(z > flight.run.foot - 0.05) & (z < flight.run.top + 1.25)]
        if not len(mine):
            continue
        p = frame.to(mine[:, :2])
        p = p[np.abs(p[:, b] - outer) < 0.15]
        if len(p) and p[:, a].max() > low - 0.1 and p[:, a].min() < high + 0.1:
            found.append((float(p[:, a].min()), float(p[:, a].max())))
    if not found:
        return None
    lo, hi = min(f[0] for f in found), max(f[1] for f in found)
    return (lo, hi) if hi - lo > 0.5 * (high - low) else None


# ---------------------------------------------------------------- what is written


def storey_number(name: str) -> str:
    found = re.search(r"\d+", name or "")
    return found.group() if found else ""


def landing_name(storey: str) -> str:
    return f"VILPLAN {storey_number(storey)}".strip()


class _Rows:
    """The rows of dimensions along one side of a plan, the nearest one first."""

    def __init__(self, side: str, size: tuple):
        w, h, self.k = size
        around = AROUND / self.k
        self.level = side in ("TOP", "BOTTOM")
        # the texts stand over the line, so to the left of an upright one: a row under or right of the plan needs room
        self.at, self.step = {
            "TOP": (h / self.k + around + FIRST, DIM),
            "BOTTOM": (-around - FIRST - WIDE + 1.0, -DIM),
            "LEFT": (-around - FIRST - 0.7, -DIM),
            "RIGHT": (w / self.k + around + FIRST + WIDE - 1.0, DIM),
        }[side]

    def note(self, places: list[float], name: str, text: str = "", **more) -> Note:
        """places: metres along the side"""
        points = [(u / self.k, self.at) if self.level else (self.at, u / self.k) for u in places]
        return Note("DIMENSION", points, text, name=name, **more)

    def beside(self, places: list[float], wide: float) -> tuple[float, float]:
        """The middle of a text that has no room along the line."""
        along, sign = sum(places) / 2 / self.k, 1 if self.step > 0 else -1
        return (along, self.at) if self.level else (self.at + sign * (wide / 2 - WIDE / 2 + 1.5), along)

    def make_room(self, lengths: list[float]) -> None:
        """A figure that has no room in its stretch stands nearer the plan than the line: not on top of its walls."""
        if any(len(str(round(x * 1000))) * FIGURE > x / self.k + 0.1 for x in lengths):
            self.at += self.step * 0.7

    def next(self) -> None:
        self.at += self.step


def _chain(rows: _Rows, flights: list[Flight], a: int) -> list[Note]:
    """The flights of one side, with what the handrails go past them."""
    out, last, rail = [], None, 0.0
    beyond = [abs(r - f.box[i]) for f in flights if f.rails for r, i in zip(f.rails, (a, a + 2))]
    rows.make_room([x for x in beyond if x > LEAST])
    for f in sorted(flights, key=lambda f: f.box[a]):
        lo, hi = f.box[a], f.box[a + 2]
        ends = f.rails or (lo, hi)
        if last is not None and lo - last > LEAST:
            out.append(rows.note([last, lo], f"före {f.name}"))
        elif last is None and lo - ends[0] > LEAST:
            out.append(rows.note([ends[0], lo], f"ledstång före {f.name}"))
        out.append(rows.note([lo, hi], f"längd {f.name}", before=f.sum, measures=[f, f]))
        last, rail = hi, ends[1]
    if last is not None and rail - last > LEAST:
        out.append(rows.note([last, rail], f"ledstång efter {' '.join(f.name for f in flights)}"))
    return out


def plan_notes(size: tuple, flights: list[Flight], landings: list[Landing], label: str, only_last: bool) -> list[Note]:
    """size: (width, depth, k) k: metres in the building for a millimetre on paper. label: of the landing. only_last:
    the storey where the stair ends, which is seen from above through the hole in the floor.

    Outside each side: the length of the flights there, their steps and what the handrails go past them, and in the next
    row their names and the depth of the landing. Where the landing is: the widths, and its name."""
    w, h, k = size
    last = max(flights, key=lambda f: f.run.top)
    out, sides = [], {}
    for way, a, near, far in (("X", 0, "BOTTOM", "TOP"), ("Y", 1, "LEFT", "RIGHT")):
        mine = [f for f in flights if f.way == way]
        middle = (h if way == "X" else w) / 2
        across = lambda f: (f.box[1 - a] + f.box[3 - a]) / 2
        beyond = [f for f in mine if across(f) > middle - 0.05]
        for side, group in ((near, [f for f in mine if f not in beyond]), (far, beyond)):
            if not group:
                continue
            rows = sides[side] = _Rows(side, size)
            out += _chain(rows, group, a)
            rows.next()
            out += [rows.note([f.box[a], f.box[a + 2]], f"namn {f.name}", f.name) for f in group]
            if last in group and not only_last:
                out += [rows.note([lo, hi], f"vilplan djup {n}") for n, lo, hi in _depths(landings, group, a)]
            rows.next()
    for way, a in (("X", 0), ("Y", 1)):
        mine = [f for f in flights if f.way == way]
        if last not in mine:
            continue
        at_start = not landings or landings[0].box[a] < min(f.box[a] for f in mine)
        side = {"X": ("RIGHT", "LEFT"), "Y": ("TOP", "BOTTOM")}[way][at_start]
        rows = sides.get(side) or _Rows(side, size)  # outside those of a flight that goes along the same side
        if not only_last:
            places = sorted({round(f.box[i], 3) for f in mine for i in (1 - a, 3 - a)})
            rows.make_room([y - x for x, y in zip(places, places[1:])])
            out.append(rows.note(places, "bredd"))
            rows.next()
        for one in landings[:1]:
            places = [one.box[1 - a], one.box[3 - a]]
            if not only_last and len(mine) > 1:
                out.append(rows.note(places, "vilplan bredd"))
                rows.next()
            if (places[1] - places[0]) / k > len(label) * LETTER:
                out.append(rows.note(places, "vilplan namn", label))
            else:  # the landing of a narrow stair
                out.append(Note("TEXT", [rows.beside(places, len(label) * LETTER)], label, name="vilplan namn"))
    for f in flights:
        if not f.way:
            x, y = ((f.box[i] + f.box[i + 2]) / 2 / k for i in (0, 1))
            out.append(Note("TEXT", [(x, y)], f"{f.name}, {f.run.risers} STEG", name=f"namn {f.name}"))
    return out


def _depths(landings: list[Landing], flights: list[Flight], a: int) -> list[tuple]:
    """(number, from, to) of each landing that the flights begin or end at, as far as the flight"""
    out = []
    low, high = min(f.box[a] for f in flights), max(f.box[a + 2] for f in flights)
    for n, one in enumerate(landings):
        start, end = one.box[a], one.box[a + 2]
        if end > high + LEAST and start < high + 0.3:
            out.append((n, high, end))
        elif start < low - LEAST and end > low - 0.3:
            out.append((n, start, low))
    return out


def section_notes(
    size: tuple, frame: Frame, shaft: list[Stair], flights: list[Flight], storeys: list[tuple], measure
) -> list[Note]:
    """size: (width, k, height 0 in the building). storeys: [(height, name, storey)] that the stairs reach. measure: how
    long a level's line is for a storey's name."""
    w, k, zero = size
    up = lambda z: (z - zero) / k
    row = w / k + AROUND / k + FIRST + WIDE - 1.0
    out, columns = [], []
    for f in flights:  # side by side when two climb at the same time
        n = next((i for i, top in enumerate(columns) if f.run.foot > top - 0.05), len(columns))
        columns[n : n + 1] = [f.run.top]
        ends = [(row + n * DIM, up(f.run.foot)), (row + n * DIM, up(f.run.top))]
        out.append(Note("DIMENSION", ends, f"{f.name}, {f.run.risers} STEG", name=f"steg {f.name}"))
    row += len(columns) * DIM
    if len(storeys) > 1:
        # from the floor that the stair stands on, which may lie a little higher than the storey's level
        foot = min(f.run.foot for f in flights)
        first = foot if abs(foot - storeys[0][0]) < 0.1 else storeys[0][0]
        out.append(
            Note("DIMENSION", [(row, up(z)) for z in (first, *(z for z, _n, _s in storeys[1:]))], name="våningar")
        )
    for z, name, storey in storeys:
        out.append(Note("LEVEL", [(row + 2.0 + measure(name), up(z)), (row + 2.0, up(z))], storey=storey, name=name))
    for stair in shaft:
        for n, landing in enumerate(stair.landings):
            if any(abs(landing.top - z) < 0.05 for z, _n, _s in storeys):
                continue  # written beside the section
            x = landing.box[0] / k + min(ARROW, (landing.box[2] - landing.box[0]) / k / 3)
            note = Note("HEIGHT", [(x, up(landing.top))], level_text(landing.top), name=f"vilplan {stair.key} {n}")
            out.append(note)
        straight = [f for f in stair.flights if f.way == "X"]
        if len(straight) > 1:
            last = max(straight, key=lambda f: f.run.top)
            to_right = float(last.run.axis @ frame.u) > 0
            at = 0.8 if to_right else 0.2
            x = last.box[0] + at * (last.box[2] - last.box[0])
            z = stair.foot + 0.576 * (stair.top - stair.foot)
            steps = sum(f.run.risers for f in stair.flights)
            out.append(Note("TEXT", [(x / k, up(z))], f"{steps} STEG", name=f"steg {stair.key}"))
    return out


def level_text(z: float) -> str:
    z = round(z, 3)
    return (f"{z:+.3f}" if z else "±0.000").replace(".", ",")


# ---------------------------------------------------------------- on the sheet


def stack(section: logic.Picture, plans: list[logic.Picture], area: tuple[float, float]) -> tuple:
    """([(x, y) of the upper left corner of the section's and the plans' pictures], (width, height)): the plans under
    each other to the right of the section, the highest storey at the top, in as many columns as they need."""
    whole = lambda p: (p.left + p.width + p.right, p.top + p.height + p.bottom)
    under = logic.title_under([section, *plans])
    below = lambda p: max(p.bottom, under + logic.TITLE - logic.TITLE_UNDER) - p.bottom  # the title under it
    at = [(0.0, 0.0)]
    w, h = whole(section)
    right, bottom = w, h + below(section)
    left = max((p.left for p in plans), default=0.0)
    column, y, widest = right + COLUMN, 0.0, 0.0
    for p in plans:
        pw, ph = whole(p)
        if y > 0 and y + ph + below(p) > area[1] + 0.01:
            column, y, widest = column + widest + COLUMN, 0.0, 0.0
        at.append((column + left - p.left, y))
        y += ph + below(p)
        widest = max(widest, left - p.left + pw)
        right, bottom = max(right, column + widest), max(bottom, y)
        y += ROW
    return at, (right, bottom)
