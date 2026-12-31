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
"""Prices, the cost index, SCB's statistics and Boverket's climate data: four tables that open in Excel (fork, 2026-12-31).
No Blender here.

prices.csv is written for this add-on: nothing in it comes from Wikells or Bidcon. All prices are in kronor without VAT and
without the contractor's fee, for finished work: material and labour. "Uppskattat" marks a guess.
index.csv: SCB, Byggkostnadsindex excluding wage drift and VAT, 2015 = 100, "entreprenörens kostnad" (table TAB4410, CC0).
statistics.csv: SCB, Priser för nyproducerade bostäder (tables TAB1626 and TAB5383, CC0).
climate.csv: a selection of Boverket's klimatdatabas, version 02.07.000 (free to use when Boverket is named as the source)."""

from __future__ import annotations

import csv
import fnmatch
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).parent
SHIPPED = HERE / "prices.csv"
UNITS = ("m²", "m", "m³", "st", "m² BTA")
HEADER = ("byggdel", "typ eller littera", "kod", "skikt", "benämning", "enhet", "pris kr")


class BadPrices(Exception):
    """The list cannot be read. The text is shown as it is."""


def number(text: str) -> float:
    """A Swedish number: "1 234,50"."""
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
    kr: float
    frame: float  # kr of it that is the material of the frame
    guess: bool
    source: str
    month: str  # "2026-12"


class Prices:
    def __init__(self, path=SHIPPED):
        self.rows: list[Price] = []
        table = read_table(path)
        if not table or tuple(c.strip().lower() for c in table[0][:7]) != HEADER:
            raise BadPrices("The first row of the price list is not as it was. Its columns must keep their order.")
        for n, row in enumerate(table[1:], 2):
            if not any(c.strip() for c in row):
                continue
            part, kind, code, layers, name, unit, kr, frame, guess, source, month = [c.strip() for c in [*row, *[""] * 11][:11]]  # fmt: skip
            unit = unit.replace("m2", "m²").replace("m3", "m³")
            try:
                if unit not in UNITS:
                    raise ValueError(f"the unit {unit or '(none)'} is not one of {', '.join(UNITS)}")
                price, share = number(kr), number(frame)
                if not part or price <= 0 or not 0 <= share <= price:
                    raise ValueError(
                        "a building part and a price above 0 are needed, and the frame is a part of the price"
                    )
                if month and not (len(month) >= 4 and month[:4].isdigit()):
                    raise ValueError(f"the date {month} is not written as 2026-12")
            except ValueError as error:
                raise BadPrices(f"Row {n} of the price list cannot be read: {error}") from None
            words = tuple(w.strip().lower() for w in layers.split(",") if w.strip())
            self.rows.append(Price(part.upper(), kind.lower(), code.lower(), words, name, unit, price, share, bool(guess), source, month))  # fmt: skip

    def find(self, part: str, units, names=(), codes=(), layers=()) -> Price | None:
        """By type name or littera, then by code, then by layers, then the row for the whole building part."""
        rows = [r for r in self.rows if r.part == part and r.unit in units]
        names = [n.lower() for n in names if n]
        codes = [c.lower() for c in codes if c]
        layers = [l.lower() for l in layers if l]
        for row in rows:
            if row.kind and any(fnmatch.fnmatchcase(n, row.kind) for n in names):
                return row
        with_code = [r for r in rows if r.code and not r.kind and any(c.startswith(r.code) for c in codes)]
        if with_code:
            return max(with_code, key=lambda r: len(r.code))  # the most exact one
        for row in rows:
            if row.layers and not row.kind and not row.code and all(any(w in l for l in layers) for w in row.layers):
                return row
        return next((r for r in rows if not (r.kind or r.code or r.layers)), None)


class Index:
    """Moves a price from the month it was found to the latest month of SCB's index."""

    def __init__(self, path=HERE / "index.csv"):
        table = read_table(path)
        self.months = {row[0]: {k: number(v) for k, v in zip(table[0][1:], row[1:])} for row in table[1:] if row}
        self.last = max(self.months)

    def at(self, month: str, kind: str) -> float | None:
        """A month, or the middle of a year when only the year is given. After the last month: the last one."""
        if month > self.last:
            return self.months[self.last][kind]
        if len(month) == 4:
            values = [v[kind] for m, v in self.months.items() if m.startswith(month)]
            return sum(values) / len(values) if values else None
        return self.months.get(month[:7], {}).get(kind)

    def factor(self, month: str, kind: str) -> float | None:
        """None when the month is not in the table. No date: the price is taken as today's."""
        if not month:
            return 1.0
        then = self.at(month, kind)
        return self.months[self.last][kind] / then if then else None


def statistics(path=HERE / "statistics.csv") -> dict[tuple[str, str], tuple[str, float, int, str]]:
    """(kind of house, region) -> (year, kr per m2 with VAT without land, projects behind it, source)"""
    return {(r[0], r[1]): (r[2], number(r[3]), int(r[4]), r[5]) for r in read_table(path)[1:] if r}


@dataclass(frozen=True)
class Material:
    word: str
    product: str
    share: float
    density: float
    unit: str
    co2: float  # kg CO2e per kg, A1-A3 (conservative), A4 and waste in A5
    guess: bool


class Climate:
    def __init__(self, path=HERE / "climate.csv"):
        self.rows = [
            Material(
                r[0].lower(),
                r[2],
                number(r[3]),
                number(r[4]),
                r[5],
                number(r[6]) + number(r[7]) + number(r[8]),
                bool(r[9]),
            )
            for r in read_table(path)[1:]
            if r
        ]

    def material(self, name: str) -> list[Material]:
        """The first word in the table that is in the name wins, with all products under that word."""
        name = name.lower()
        word = next((r.word for r in self.rows if r.word in name), None)
        return [r for r in self.rows if r.word == word] if word else []

    def per_m2(self, layers) -> tuple[float, bool, list[str]]:
        """layers [(name, mm)] -> (kg CO2e per m2, is a guess in it, layers without data)"""
        total, guess, missing = 0.0, False, []
        for name, mm in layers:
            if "luft" in name.lower():
                continue  # an air gap weighs nothing
            found = self.material(name)
            if not found:
                missing.append(name)
            for m in found:
                total += m.co2 * m.share * m.density * (mm / 1000 if m.unit == "kg/m³" else 1.0)
                guess |= m.guess
        return total, guess, missing
