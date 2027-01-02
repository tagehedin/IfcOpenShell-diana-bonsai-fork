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
"""Balconies and patios: how large they are, which ones are of the same type, what the types are called, and the sheet with
a figure of each type and how many there are (fork, Martin 2027-01-02; the look is that of the office's own sheet
A-45-4-101). No bpy. Metres in the 3D view, and millimetres on paper."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from bonsai.bim.module.rumsuppstallning import logic as paper
from bonsai.bim.module.rumsuppstallning.marks import Note

ALIKE = 0.01  # metres between the sizes of two balconies of the same type
BALCONY = "Balkong"
NAMED = re.compile(r"^(.*\S)\s+([A-Z])(\d+)$")
AROUND = 0.25  # metres outside the balcony's edge that are drawn: its railing stands there
ROW = 4.0  # mm from the railing to the dimensions
CHAIN = 5.5  # from one row of dimensions to the next
GAP = 24.0  # between two figures beside each other
UNDER = 9.0  # from a row's titles to the next row
INDENT = 24.0  # of the figures from the edge of the sheet's own area
INWARDS, OUTWARDS = 1.25, 0.35  # metres from the edge that a section through a railing shows
BELOW, OVER = 0.45, 0.10  # metres under the floor, and over the railing
SCALE = 10  # of such a section


@dataclass(eq=False)
class Balcony:
    outline: np.ndarray  # (N, 2) its corners
    facade: np.ndarray  # (2, 2) the side at the house
    floor: float
    railing: str = ""  # the name of the railing's type
    name: str = ""  # of its type: "Balkong A3"
    rails: list = field(default_factory=list)  # the railings
    space: object = None  # its room
    storey: object = None
    laid: bool = True  # its room has the outline that it was given here

    def __post_init__(self):
        a, b = self.facade
        along = (b - a) / np.linalg.norm(b - a)
        out = np.array((-along[1], along[0]))
        if (self.outline.mean(0) - a) @ out < 0:
            out = -out
        self.v, self.u = out, np.array((out[1], -out[0]))  # out from the house, and to the right when one looks out
        own = (self.outline - a) @ np.stack((self.u, self.v), axis=1)
        self.corner = a + self.u * own[:, 0].min()  # on the house, to the left
        self.own = own - (own[:, 0].min(), 0.0)  # its corners from there
        self.length, self.depth = (round(float(x), 3) for x in self.own.max(0))

    @property
    def area(self) -> float:
        x, y = self.outline.T
        return abs(float(x @ np.roll(y, -1) - y @ np.roll(x, -1))) / 2

    def world(self, x: float, y: float) -> np.ndarray:
        """Metres to the right of its left corner and out from the house -> the building."""
        return self.corner + self.u * x + self.v * y

    def is_like(self, other) -> bool:
        sizes = abs(self.length - other.length), abs(self.depth - other.depth)
        same = not self.railing or not other.railing or self.railing == other.railing
        return same and max(sizes) < ALIKE + 1e-6 and abs(self.area - other.area) < 0.05


@dataclass(eq=False)
class Kind:
    """A type: all balconies with one name, or that are alike and have none yet."""

    name: str
    places: list[Balcony]
    first: Balcony = None  # the one that is drawn

    @property
    def size(self) -> str:
        return f"{self.first.length * 1000:.0f} × {self.first.depth * 1000:.0f}"


def house_side(outline: np.ndarray, rails: list[np.ndarray]) -> np.ndarray:
    """The longest stretch of the outline that no railing stands at."""
    import shapely

    near = shapely.union_all([shapely.LineString(r[:, :2]).buffer(0.2) for r in rails if len(r) > 1])
    best, long = outline[:2], -1.0
    for a, b in zip(outline, np.roll(outline, -1, axis=0)):
        side = shapely.LineString((a, b))
        bare = side.length - side.intersection(near).length
        if bare > long + 0.01:
            best, long = np.array((a, b)), bare
    if long < 0.3:  # a railing all round: at the longest side
        best = max(zip(outline, np.roll(outline, -1, axis=0)), key=lambda s: np.linalg.norm(s[1] - s[0]))
    return np.array(best, float)


def joined(lines: list[np.ndarray], near: float = 0.3) -> list[tuple[np.ndarray, list[int]]]:
    """Railings that meet end to end as one line each, and which ones they are made of."""
    chains = [(np.asarray(line, float), [n]) for n, line in enumerate(lines)]
    i = 0
    while i < len(chains):
        a, mine = chains[i]
        for j in range(i + 1, len(chains)):
            b, theirs = chains[j]
            if abs(a[0, 2] - b[0, 2]) > 0.05:
                continue
            ends = [
                (np.linalg.norm(x[-1, :2] - y[0, :2]), n, x, y)
                for n, (x, y) in enumerate(((a, b), (a, b[::-1]), (a[::-1], b), (b, a)))
            ]
            off, _n, x, y = min(ends, key=lambda e: e[:2])
            if off < near:
                whole = np.concatenate((x, y if off > 0.005 else y[1:]))
                chains[i] = whole, mine + theirs
                del chains[j]
                break
        else:
            i += 1
    return chains


# ---------------------------------------------------------------- types and their names


def natural(text: str) -> list:
    return [(0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.split(r"(\d+)", text) if t]


def kinds(places: list[Balcony]) -> tuple[list[Kind], list[str]]:
    """(the types, those without a name last; what is odd)"""
    named: dict[str, Kind] = {}
    told = []
    for one in places:
        if one.name:
            named.setdefault(one.name, Kind(one.name, [])).places.append(one)
    for kind in named.values():
        alike = [sum(a.is_like(b) for b in kind.places) for a in kind.places]
        kind.first = kind.places[alike.index(max(alike))]
        if others := [p for p in kind.places if not kind.first.is_like(p)]:
            size = Counter(f"{p.length * 1000:.0f} × {p.depth * 1000:.0f}" for p in others).most_common(1)[0][0]
            told.append(f"{kind.name}: {len(others)} of {len(kind.places)} differ from the others, such as {size}")
    out = sorted(named.values(), key=lambda k: natural(k.name))
    fresh: list[Kind] = []
    for one in places:
        if one.name:
            continue
        there = [k for k in (*out, *fresh) if k.first.is_like(one)]
        if there:
            max(there, key=lambda k: (k.name != "", len(k.places))).places.append(one)
        else:
            fresh.append(Kind("", [one], one))
    _name(out, fresh)
    return sorted((*out, *fresh), key=lambda k: natural(k.name)), told


def _name(named: list[Kind], fresh: list[Kind]) -> None:
    """Balkong A1, A2 ...: a letter for each length, the most common first, and a number for each depth."""
    taken = {k.name.lower() for k in named}
    letters: dict[str, float] = {}
    for kind in named:
        if (found := NAMED.match(kind.name)) and found[1] == BALCONY:
            letters.setdefault(found[2], kind.first.length)
    groups: list[list[Kind]] = []
    for kind in fresh:
        group = next((g for g in groups if abs(g[0].first.length - kind.first.length) < ALIKE), None)
        groups.append([kind]) if group is None else group.append(kind)
    groups.sort(key=lambda g: (-sum(len(k.places) for k in g), -g[0].first.length))
    for group in groups:
        length = group[0].first.length
        letter = next((c for c, size in letters.items() if abs(size - length) < ALIKE), None)
        if letter is None:
            letter = next((c for c in map(chr, range(65, 91)) if c not in letters), "Z")
            letters[letter] = length
        n = 0
        for kind in sorted(group, key=lambda k: (k.first.depth, k.first.railing)):
            while (name := f"{BALCONY} {letter}{(n := n + 1)}").lower() in taken:
                pass
            kind.name = name
            taken.add(name.lower())


def row_of(name: str) -> tuple:
    """Types with the same letter stand in a row."""
    found = NAMED.match(name)
    return (found[1], found[2]) if found else (name, "")


# ---------------------------------------------------------------- what is written on a figure


def figure_notes(one: Balcony, reach: float, k: float) -> list[Note]:
    """Its length over it and its depth to the left, and where it has more corners, those too. reach: metres that the
    railing stands out from the edge."""
    out = []
    for axis, far in ((0, one.depth), (1, 0.0)):
        stops = sorted({round(float(v), 3) for v in one.own[:, axis]} | {0.0})
        stops = [s for n, s in enumerate(stops) if n == 0 or s - stops[n - 1] > 0.02]
        rows = [[stops[0], stops[-1]]]
        if len(stops) > 2:
            rows.insert(0, stops)
        for n, row in enumerate(rows):
            at = ROW + CHAIN * n
            for a, b in zip(row, row[1:]):
                level = (far + reach) / k + at if axis == 0 else -reach / k - at
                points = [(a / k, level), (b / k, level)] if axis == 0 else [(level, a / k), (level, b / k)]
                name = f"{'längd' if axis == 0 else 'djup'} {a * 1000:.0f}-{b * 1000:.0f}"
                out.append(Note("DIMENSION", points, name=name, measures=[None, None]))
    return out


def railing_notes(edge: float, height: float, inner: float | None, outer: float, k: float) -> list[Note]:
    """How high the railing is over the floor, and how far from the edge it stands when that is something to speak of.
    edge: metres to the balcony's edge from the left of the picture; inner, outer: of the railing, from the edge."""
    x = (edge + max(outer, 0.0)) / k + ROW + 2.0
    out = [Note("DIMENSION", [(x, 0.0), (x, height / k)], name="höjd", measures=[None, None])]
    if inner is not None and inner > 0.015:
        y = 8.0
        out.append(Note("DIMENSION", [(edge / k, y), ((edge + inner) / k, y)], name="avstånd", measures=[None, None]))
    return out


# ---------------------------------------------------------------- the sheet


def title_under(picture) -> float:
    """From a figure's lower edge to its title."""
    return paper.title_under([picture])


def short_names(names: list[str], room: float, measure) -> dict[str, str]:
    """{name: what is written}: of "Balkongräcke, fyrkantsprofil, rödbrun" as much as tells it from the others, and no
    more than there is room for."""
    out = {}
    for name in names:
        parts = [p.strip() for p in name.split(",")]
        n = next((n for n in range(1, len(parts)) if sum(", ".join(o.split(", ")[:n]) == ", ".join(parts[:n]) for o in names) == 1), len(parts))  # fmt: skip
        text = ", ".join(parts[:n])
        while measure(text) > room and " " in text:
            text = text.rsplit(" ", 1)[0].rstrip(",")
        out[name] = text
    return out


def arrange(pictures: list, rows: list, listed: tuple | None, area: tuple[float, float]) -> tuple:
    """([(x, y) of the upper left corner of each picture, and of the list], (width, height)). rows: which row each
    picture belongs to; they stand on the same line, and figures under each other begin at the same place. The list
    stands in the upper right corner."""
    groups: list[list[int]] = []
    for n, row in enumerate(rows):
        if groups and rows[groups[-1][0]] == row:
            groups[-1].append(n)
        else:
            groups.append([n])
    wide = lambda p: p.width + p.right
    figures = [g for g in groups if rows[g[0]][0] is not None]
    columns = max((len(g) for g in figures), default=0)
    left = max((p.left for p in pictures), default=0.0)
    widths = [max((wide(pictures[g[c]]) for g in figures if c < len(g)), default=0.0) for c in range(columns)]
    at, y, right = {}, INDENT / 2, 0.0
    for group in groups:
        in_columns = rows[group[0]][0] is not None
        lines = [[]]
        x = INDENT
        for c, n in enumerate(group):
            p = pictures[n]
            free = area[0] - (listed[0] + GAP if listed and y < listed[1] else 0.0)
            if lines[-1] and x + left + wide(p) > free:
                lines.append([])
                x = INDENT
            lines[-1].append((n, x + left - p.left))
            x += left + (widths[c] if in_columns else wide(p)) + GAP
            right = max(right, lines[-1][-1][1] + p.left + wide(p))
        for line in lines:
            over = max(pictures[n].top + pictures[n].height for n, _x in line)
            for n, x in line:
                p = pictures[n]
                at[n] = x, y + over - p.height - p.top
            under = max(title_under(pictures[n]) for n, _x in line)
            y += over + under + paper.TITLE - paper.TITLE_UNDER + UNDER
    places, height = [at[n] for n in range(len(pictures))], y - UNDER
    if listed:
        places.append((area[0] - listed[0] - 1.0, 0.0))
        right, height = max(right, places[-1][0] + listed[0]), max(height, listed[1])
    return places, (right, height)
