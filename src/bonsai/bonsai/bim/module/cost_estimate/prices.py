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
Words in the price list may be Swedish or English (words.py)."""

from __future__ import annotations

import csv
import fnmatch
from dataclasses import dataclass
from pathlib import Path

from bonsai.bim.module.cost_estimate import words

HEADER = ("Building part", "Type or littera", "Code", "Layers", "Description", "Unit", "Price", "Of which frame material", "Guess", "Source", "Date")  # fmt: skip
"""The two prices may have the currency after them."""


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

    def is_type(self, name: str) -> bool:
        bare = self.kind.strip("*")
        return any(fnmatch.fnmatchcase(name, self.kind.replace(bare, w) if bare else self.kind) for w in words.alike(bare))  # fmt: skip

    def has_layers(self, layers) -> bool:
        return all(any(w in layer for w in words.alike(word) for layer in layers) for word in self.layers)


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
            part, kind, code, layers, name, unit, each, frame, guess, source, month = [c.strip() for c in [*row, *[""] * 11][:11]]  # fmt: skip
            try:
                if (key := words.part_of(part)) is None:
                    raise ValueError(f"the building part {part or '(none)'} is not one of {', '.join(p[1] for p in words.PARTS.values())}")  # fmt: skip
                if (measure := words.unit_of(unit)) is None:
                    raise ValueError(f"the unit {unit or '(none)'} is not one of {', '.join(words.UNITS)}")
                price, share = number(each), number(frame)
                if not 0 < price < float("inf") or not 0 <= share <= price:
                    raise ValueError("a price above 0 is needed, and the frame is a part of the price")
                if month and not (len(month) >= 4 and month[:4].isdigit()):
                    raise ValueError(f"the date {month} is not written as 2026-12")
            except ValueError as error:
                raise BadPrices(f"Row {n} of the price list cannot be read: {error}") from None
            wanted = tuple(w.strip().lower() for w in layers.split(",") if w.strip())
            self.rows.append(Price(key, kind.lower(), code.lower(), wanted, name, measure, price, share, words.is_yes(guess), source, month))  # fmt: skip

    def find(self, part: str, units, names=(), codes=(), layers=()) -> Price | None:
        """By type name or littera, then by code, then by layers, then the row for the whole building part."""
        rows = [r for r in self.rows if r.part == part and r.unit in units]
        names = [n.lower() for n in names if n]
        codes = [c.lower() for c in codes if c]
        layers = [l.lower() for l in layers if l]
        for row in rows:
            if row.kind and any(row.is_type(n) for n in names):
                return row
        with_code = [r for r in rows if r.code and not r.kind and any(c.startswith(r.code) for c in codes)]
        if with_code:
            return max(with_code, key=lambda r: len(r.code))  # the most exact one
        for row in rows:
            if row.layers and not row.kind and not row.code and row.has_layers(layers):
                return row
        return next((r for r in rows if not (r.kind or r.code or r.layers)), None)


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
        name = name.lower()
        found = next((r.words for r in self.rows if any(w in name for w in r.words)), None)
        return [r for r in self.rows if r.words == found] if found else []

    def per_m2(self, layers) -> tuple[float, bool, list[str]]:
        """layers [(name, mm)] -> (kg CO2e per m2, is a guess in it, layers without data)"""
        total, guess, missing = 0.0, False, []
        for name, mm in layers:
            if words.AIR.search(name):
                continue  # an air gap weighs nothing
            found = self.material(name)
            if not found:
                missing.append(name)
            for m in found:
                total += m.co2 * m.share * m.density * (mm / 1000 if m.unit == "kg/m³" else 1.0)
                guess |= m.guess
        return total, guess, missing
