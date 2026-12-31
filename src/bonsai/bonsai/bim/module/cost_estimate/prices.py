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
"""Prices, a cost index, statistics and climate data: tables that open in Excel (fork, 2026-12-31). No Blender here.

Which tables: that is said by the rule set (rules/). This file only knows how to read them. All prices are without VAT and without
the contractor's fee, for finished work: material and labour. "Guess" marks a price that nobody has published or offered.
Words in the price list may be Swedish or English (words.py).

The user's own list goes before ours (Own). One row is enough. A list that began as a copy of ours is no burden either: rows that
nobody has changed are read from ours of today."""

from __future__ import annotations

import csv
import fnmatch
from dataclasses import dataclass, replace
from pathlib import Path

from bonsai.bim.module.cost_estimate import words

HEADER = ("Building part", "Type or littera", "Code", "Layers", "Description", "Unit", "Price", "Of which frame material", "Guess", "Source", "Date", "Kind of house")  # fmt: skip
"""The two prices may have the currency after them. A list from before the last column was added is as good."""


class BadPrices(Exception):
    """The list cannot be read. The text is shown as it is."""


def number(text: str) -> float:
    """ "1 234,50" or "1234.50"."""
    text = (text or "").replace("\xa0", "").replace("\u202f", "").replace(" ", "").replace(",", ".")
    return float(text) if text else 0.0


def read_table(path) -> list[list[str]]:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = Path(path).read_text(encoding="cp1252")  # saved by Excel
    return list(csv.reader(text.splitlines(), delimiter=";"))


@dataclass(frozen=True)
class Price:
    part: str
    kind: str  # type name or littera, * stands for anything
    code: str
    layers: tuple
    name: str
    unit: str
    each: float
    frame: float  # how much of it is the material of the frame
    guess: bool
    source: str
    month: str  # "2026-12"
    homes: str = ""  # HOUSE or FLATS when it is only for them
    own: bool = False  # from the user's own list

    def is_type(self, name: str) -> bool:
        bare = self.kind.strip("*")
        return any(fnmatch.fnmatchcase(name, self.kind.replace(bare, w) if bare else self.kind) for w in words.alike(bare))  # fmt: skip

    def has_layers(self, layers) -> bool:
        """layers [(name, mm)]. What a wall stands with is looked for in the layer that carries, everything else in all of them."""
        bearing = words.carrier(layers)
        return all(
            any(words.is_in(word, name) for name, _mm in layers)
            if bearing is None or not words.bears(word)
            else words.is_in(word, bearing)
            for word in self.layers
        )

    def key(self) -> tuple:
        """The same row in another list."""
        return tuple(getattr(self, f) for f in self.__dataclass_fields__ if f != "own")


class Prices:
    def __init__(self, path):
        self.rows: list[Price] = []
        table = read_table(path)
        first = [c.strip().lower() for c in table[0][:7]] if table else []
        if len(first) < 7 or not all(c.startswith(h.lower()) for c, h in zip(first, HEADER)):
            raise BadPrices("The first row of the price list is not as it was. Its columns must keep their order.")
        for n, row in enumerate(table[1:], 2):
            if not any(c.strip() for c in row):
                continue
            part, pattern, code, layers, name, unit, each, frame, guess, source, month, homes = [c.strip() for c in [*row, *[""] * 12][:12]]  # fmt: skip
            try:
                if (key := words.part_of(part)) is None:
                    raise ValueError(f"the building part {part or '(none)'} is not one of {', '.join(p[1] for p in words.PARTS.values())}")  # fmt: skip
                if (measure := words.unit_of(unit)) is None:
                    raise ValueError(f"the unit {unit or '(none)'} is not one of {', '.join(words.UNITS)}")
                price, share = number(each), number(frame)
                if not 0 < price < float("inf") or not 0 <= share <= price:
                    raise ValueError("a price above 0 is needed, and the frame is a part of the price")
                if (when := words.month_of(month)) is None:
                    raise ValueError(f"the date {month} is not written as 2026-12")
                if (kind := words.kind_of(homes)) is None:
                    raise ValueError(f"the kind of house {homes} is not House, Flats or empty")
            except ValueError as error:
                raise BadPrices(f"Row {n} of the price list cannot be read: {error}") from None
            wanted = tuple(w.strip().lower() for w in layers.split(",") if w.strip())
            self.rows.append(Price(key, pattern.lower(), code.lower(), wanted, name, measure, price, share, words.is_yes(guess), source, when, kind))  # fmt: skip

    def find(self, part: str, units, names=(), codes=(), layers=(), kind: str = "", carries: str = "") -> Price | None:
        """By type name or littera, then by code, then by layers, then the row for the whole building part.

        layers: names, or (name, mm). carries: the name of the layer that the model says is load-bearing. kind: HOUSE or FLATS."""
        found = self.hit(part, units, names, codes, layers, kind, carries)
        return found[1] if found else None

    def hit(self, part, units, names=(), codes=(), layers=(), kind="", carries="") -> tuple[tuple, Price] | None:
        """(how exactly it fits, the smallest is the best; the row)"""
        names = [n.lower() for n in names if n]
        codes = [c.lower() for c in codes if c]
        layers = [(l, 0.0) if isinstance(l, str) else l for l in layers if l]
        if carries:  # nothing else can carry then
            layers = [(n, mm if n == carries or not words.structure(n) else 0.0) for n, mm in layers]
            layers = [(n, max(mm, words.SOLID) if n == carries else mm) for n, mm in layers]
        bearing = words.carrier(layers)
        best = None
        for row in self.rows:
            if row.part != part or row.unit not in units or row.homes not in ("", kind):
                continue
            general = row.homes == ""
            if row.kind:
                fits = any(row.is_type(n) for n in names) and row.has_layers(layers)
                rank = (0, not row.layers, general)
            elif row.code:
                fits, rank = any(c.startswith(row.code) for c in codes), (1, -len(row.code), general)
            elif row.layers:
                fits = row.has_layers(layers)
                carried = bearing is not None and any(words.is_in(w, bearing) for w in row.layers)
                rank = (2, not carried, -len(row.layers), general)
            else:
                fits, rank = True, (3, general)
            if fits and (best is None or rank < best[0]):
                best = rank, row
        return best


class Own:
    """The user's own list before ours. Read together: what the user has written wins, row by row, and the rest is ours.

    before: rows that our list had once. In a copy of our list they are not the user's prices but our old ones."""

    def __init__(self, own: Prices, ours: Prices | None, before: Prices | None = None):
        self.ours = ours
        now = {r.key() for r in ours.rows} if ours else set()
        past = {r.key() for r in before.rows} if before else set()
        said = {r.source for r in (*(ours.rows if ours else ()), *(before.rows if before else ())) if r.source}
        self.known = {r.key() for r in own.rows}
        self.old = [r for r in own.rows if r.key() in past - now]
        self.mine: list[Price] = []
        rows = []
        for row in own.rows:
            if row.key() not in now | past:
                # whoever changes a price in a copy often leaves our source beside it
                row = replace(row, own=True, source="Your own price list" if not row.source or row.source in said else row.source)  # fmt: skip
                self.mine.append(row)
            rows.append(row)
        self.is_copy = len(self.mine) < len(rows)
        self.own = own
        self.own.rows = rows

    def find(self, *args, **more) -> Price | None:
        theirs = self.own.hit(*args, **more)
        our = self.ours.hit(*args, **more) if self.ours else None
        if theirs is None or our is None:
            found = theirs or our
            return found[1] if found else None
        if not theirs[1].own:
            return our[1]
        if self.is_copy and our[0] < theirs[0] and our[1].key() not in self.known:
            return our[1]  # a new and more exact row, which the copy could not have
        return theirs[1]


class Index:
    """Moves a price from the month it was found to the latest month of a cost index. Without a table prices stay as they are.
    The columns after the month are kinds of houses (HOUSE, FLATS)."""

    def __init__(self, path=None):
        table = read_table(path) if path else []
        self.months = {row[0]: {k: number(v) for k, v in zip(table[0][1:], row[1:])} for row in table[1:] if row}
        self.last = max(self.months, default="")

    def at(self, month: str, kind: str) -> float | None:
        """A month, or the middle of a year when only the year is given. After the last month: the last one."""
        if month > self.last:
            return self.months[self.last].get(kind)
        if len(month) == 4:
            values = [v[kind] for m, v in self.months.items() if m.startswith(month) and kind in v]
            return sum(values) / len(values) if values else None
        return self.months.get(month[:7], {}).get(kind)

    def factor(self, month: str, kind: str) -> float | None:
        """None when the month is not in the table. No date: the price is taken as today's."""
        if not month or not self.months:
            return 1.0
        then, now = self.at(month, kind), self.months[self.last].get(kind)
        return now / then if then and now else None


def statistics(path=None) -> dict[tuple[str, str], tuple[str, float, int, str]]:
    """(HOUSE or FLATS, region) -> (year, price per m² of home, projects behind it, source)"""
    return {(r[0], r[1]): (r[2], number(r[3]), int(r[4]), r[5]) for r in (read_table(path)[1:] if path else ()) if r}


@dataclass(frozen=True)
class Material:
    words: tuple
    product: str
    share: float
    density: float
    unit: str
    co2: float  # kg CO2e per kg, production, transport and waste
    guess: bool


class Climate:
    def __init__(self, path):
        self.rows = [
            Material(
                tuple(w.strip().lower() for w in r[0].split(",")),
                r[2],
                number(r[3]),
                number(r[4]),
                r[5],
                number(r[6]) + number(r[7]) + number(r[8]),
                words.is_yes(r[9]),
            )
            for r in read_table(path)[1:]
            if r
        ]

    def material(self, name: str) -> list[Material]:
        """The first row with a word that is in the name wins, with all products under the same words."""
        bare = words.UNINSULATED.search(name) is not None
        name = words.UNINSULATED.sub(" ", name).lower()
        found = next((r.words for r in self.rows if any(w in name for w in r.words)), None)
        rows = [r for r in self.rows if r.words == found] if found else []
        return (
            rows[:1] if bare else rows
        )  # the first product is the timber or the steel, the second fills the space between

    def per_m2(self, layers, timber: float = 0.0) -> tuple[float, bool, list[str]]:
        """layers [(name, mm)] -> (kg CO2e per m2, is a guess in it, layers without data)

        timber: m³ per m² in a frame that is drawn. It takes the place of the usual share of studs in the thickest such layer."""
        total, guess, missing = 0.0, False, []
        framed = max((l for l in layers if "STUD" in words.structure(l[0])), key=lambda l: l[1], default=None) if timber > 0 else None  # fmt: skip
        for name, mm in layers:
            if words.AIR.search(name):
                continue  # an air gap weighs nothing
            found = self.material(name)
            if not found:
                missing.append(name)
            if framed is not None and (name, mm) == framed and found and found[0].share < 1 and 0 < timber < mm / 1000:
                share, framed = timber / (mm / 1000), None
                found = [replace(m, share=share if n == 0 else 1 - share, guess=n > 0 and m.guess) for n, m in enumerate(found)]  # fmt: skip
            for m in found:
                total += m.co2 * m.share * m.density * (mm / 1000 if m.unit == "kg/m³" else 1.0)
                guess |= m.guess
        return total, guess, missing
