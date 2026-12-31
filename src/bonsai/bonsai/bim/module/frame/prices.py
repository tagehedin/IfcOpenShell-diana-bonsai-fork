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
"""The price list: a table that opens in Excel. One's own copy lies among Bonsai's settings (fork, 2026-12-31)."""

from __future__ import annotations

import csv
import math
from collections import Counter
from pathlib import Path

from bonsai.bim.module.frame.timber import GRADES, Section

SHIPPED = Path(__file__).with_name("prices.csv")
NEEDED = ("betong", "armering", "form vägg", "form valv", "form balk och pelare", "beslag bjälkände", "beslag balkände", "beslag stolpe", "beslag regel")  # fmt: skip
JOINED = 1.05  # what is bought by the metre: waste


class BadPrices(Exception):
    """The list cannot be read. The text is shown as it is."""


def _number(text: str) -> float:
    return float(text.replace("\xa0", "").replace(" ", "").replace(",", ".")) if text.strip() else 0.0


class Prices:
    def __init__(self, path=SHIPPED):
        self.rows, self.boards, self.other, self.guessed = [], {}, {}, set()
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            text = Path(path).read_text(encoding="cp1252")  # saved by Excel
        self.stamp = hash(text)
        for n, row in enumerate(csv.reader(text.splitlines(), delimiter=";"), 1):
            if n == 1 or not any(c.strip() for c in row):
                continue
            try:
                kind, b, h, grade, price, _unit, lengths, guess, *_ = [*row, *[""] * 9][:9]
                kind, grade, price, guess = kind.strip().lower(), grade.strip(), _number(price), bool(guess.strip())
                if kind in ("regel", "limträ", "pelare"):
                    if grade not in GRADES:
                        raise ValueError(f"the class {grade} is not known")
                    stock = tuple(sorted(_number(l) for l in lengths.split()))
                    if not stock or price <= 0:
                        raise ValueError("a price and lengths are needed")
                    self.rows.append((kind, Section(_number(b), _number(h), grade, price, 1, guess), stock))
                elif kind == "skiva":
                    self.boards[f"{grade} {h.strip()}"] = price
                else:
                    self.other[f"{kind} {grade}" if kind in ("form", "beslag") else kind] = price
                    if guess:
                        self.guessed.add(kind)
            except ValueError as error:
                raise BadPrices(f"Row {n} of the price list cannot be read: {error}") from None
        if missing := [n for n in NEEDED if n not in self.other]:
            raise BadPrices(f"The price list has no row for {missing[0]}.")
        self._stock = {(s.b, s.h, s.grade): stock for _k, s, stock in self.rows}

    def sections(self, kinds=("regel", "limträ"), pieces=(1,), highest=1e9, lowest=0) -> list[Section]:
        return [
            Section(s.b, s.h, s.grade, s.price, n, s.guess)
            for kind, s, _stock in self.rows
            if kind in kinds and lowest <= s.h <= highest
            for n in (pieces if kind == "regel" else (1,))
        ]

    def board(self, name: str) -> float:
        """kr per m2 with a tenth of waste. A board that is not in the list costs nothing."""
        return self.boards.get(name, 0.0) * 1.1

    def longest(self, s: Section) -> float:
        return self._stock[s.b, s.h + s.planed, s.grade][-1]

    def piece(self, s: Section, length: float) -> float:
        """kr for one of this length (m) with its share of the waste, for all pieces side by side."""
        best = math.inf
        for stock in self._stock[s.b, s.h + s.planed, s.grade]:
            if n := int(stock / (length + 0.004) + 1e-9):
                best = min(best, stock * s.price / n)
        return best * s.pieces

    def total(self, parts) -> float:
        """parts: [(Section, length, may it be joined)]"""
        many = Counter((s, round(l, 3), joined) for s, l, joined in parts)
        return sum((l * s.price * s.pieces * JOINED if j else self.piece(s, l)) * n for (s, l, j), n in many.items())
