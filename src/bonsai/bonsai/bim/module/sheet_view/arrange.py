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
"""Lays out a sheet: views keep their scale, pictures become as large as there is room for, and texts go in columns
under them (fork, 2026-12-26). Only sums here, so that it can be tried without a sheet: all in mm, y downwards."""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

EDGE, GAP = 20.0, 12.0
TITLE, HEADING = 20.0, 8.0  # texts this high or higher
SIDE = 0.22  # of the width: a narrower column beside the views is no use
LONGEST = 260.0  # a wider column of text is hard to read


class View(NamedTuple):
    key: object
    w: float
    h: float


class Picture(NamedTuple):
    key: object
    shape: float  # height / width
    under: float = 0.0  # kept free for its caption


class Text(NamedTuple):
    key: object
    h: float


class Layout(NamedTuple):
    views: dict  # key: (left, top)
    pictures: dict  # key: (left, top, width)
    texts: dict  # key: (left, top, column width; 0: as wide as it is)
    left_over: list  # keys of what there was no room for; it is not moved


Measure = Callable[[object, float], float]  # (key of a text, column width) -> its height


def arrange(paper, foot: float, aside: float, views, pictures, texts, measure: Measure) -> Layout:
    """paper: width, height. foot, aside: kept free for the title block, below or at the right.
    views, pictures, texts: in the order they are to come."""
    out = Layout({}, {}, {}, [])
    wide, high = paper
    if not views and len(pictures) == 1 and not aside and all(t.h >= HEADING for t in texts):
        _poster(out, wide, high - foot, pictures[0], texts, measure)
        return out
    x0, y0, x1, y1 = EDGE, EDGE, wide - EDGE - aside, high - foot - GAP / 2
    for t in (t for t in texts if t.h >= TITLE):
        out.texts[t.key] = (x0, y0, 0.0)
        y0 += measure(t.key, 0.0) + GAP
    texts = [t for t in texts if t.h < TITLE]
    views, pictures = sorted(views, key=lambda v: -v.w * v.h), list(pictures)
    if not views and pictures and (len(pictures) > 1 or texts):  # the first picture leads
        first = pictures.pop(0)
        w = min((x1 - x0) * 0.64, (y1 - y0 - first.under) / first.shape)
        out.pictures[first.key] = (x0, y0, w)
        _fill(out, (x0 + w + GAP * 1.5, y0, x1, y1), pictures, texts, measure)
        return out
    bottom, reach = y0, x0  # where the views end
    for v in views:
        if bottom + v.h <= y1 + 0.5 and v.w <= x1 - x0 + 2 * EDGE:
            left = x0 if v.w <= x1 - x0 else (x0 + x1 - v.w) / 2
            out.views[v.key] = (left, bottom)
            bottom, reach = bottom + v.h + GAP, max(reach, left + v.w)
        else:
            out.left_over.append(v.key)
    if x1 - reach - GAP >= SIDE * (x1 - x0):
        _fill(out, (reach + GAP if out.views else x0, y0, x1, y1), pictures, texts, measure)
    else:
        _fill(out, (x0, bottom, x1, y1), pictures, texts, measure)
    return out


def _poster(out: Layout, wide: float, high: float, picture, texts, measure) -> None:
    w = min(wide, high / picture.shape)
    out.pictures[picture.key] = ((wide - w) / 2, high - w * picture.shape, w)  # stands on the line of the title
    y = EDGE * 1.6
    for t in sorted(texts, key=lambda t: -t.h):
        out.texts[t.key] = (EDGE * 1.5, y, 0.0)
        y += measure(t.key, 0.0) + max(6.0, t.h * 0.4)


def _groups(texts) -> list[list]:
    """A heading and what stands under it belong together."""
    out: list[list] = []
    for t in texts:
        if not out or t.h >= HEADING:
            out.append([t])
        else:
            out[-1].append(t)
    return out


def _text_height(texts, width: float, measure) -> float:
    return sum(measure(t.key, width) + _after(t) for t in texts)


def _after(t) -> float:
    return t.h * 1.2 if t.h >= HEADING else GAP


def _columns(texts, width: float, measure):
    """[(offset, column width, its texts)] and how high they become."""
    groups = _groups(texts)
    n = max(1, min(len(groups), 3, int((width + GAP * 2) // (150 + GAP * 2)) if width > LONGEST else 1))
    if len(groups) == 1 and width > LONGEST and len(texts) > 2:  # one heading over texts side by side
        n = min(len(texts) - 1, 2)
        groups = [[texts[0], *texts[1::n]], *([t] for t in texts[2::n])] if n > 1 else groups
    each = min((width - (n - 1) * GAP * 2) / n, LONGEST)
    columns: list[list] = [[] for _ in range(n)]
    for group in groups:  # in reading order, to the column that is shortest
        shortest = min(range(n), key=lambda i: (round(_text_height(columns[i], each, measure)), i))
        columns[shortest] += group
    high = max((_text_height(c, each, measure) for c in columns), default=0.0)
    return [(i * (each + GAP * 2), each, c) for i, c in enumerate(columns)], high


def _grid(pictures, width: float, high: float):
    """(pictures in a row, width of each) that makes them largest. None when there is no room."""
    best = None
    for n in range(1, len(pictures) + 1):
        rows = [pictures[i : i + n] for i in range(0, len(pictures), n)]
        fixed = sum(max(p.under for p in row) for row in rows) + GAP * (len(rows) - 1)
        each = min((width - GAP * (n - 1)) / n, (high - fixed) / sum(max(p.shape for p in row) for row in rows))
        if each > 25 and (best is None or each > best[1]):
            best = n, each
    return best


def _fill(out: Layout, box, pictures, texts, measure) -> None:
    x0, y0, x1, y1 = box
    if x1 - x0 < 40 or y1 - y0 < 15:
        out.left_over.extend(i.key for i in (*pictures, *texts))
        return
    if pictures and texts and x1 - x0 > 1.6 * (y1 - y0):  # low and wide: the texts beside the pictures
        third = min((x1 - x0) * 0.34, LONGEST)
        _fill(out, (x1 - third, y0, x1, y1), [], texts, measure)
        texts, x1 = [], x1 - third - GAP * 1.5
    columns, high = _columns(texts, x1 - x0, measure) if texts else ([], 0.0)
    if high > (y1 - y0) * (0.75 if pictures else 1.0) + 0.5:
        out.left_over.extend(t.key for t in texts)
        columns, high = [], 0.0
    y = y0
    if pictures:
        found = _grid(pictures, x1 - x0, y1 - y0 - (high + GAP if high else 0.0))
        if found is None:
            out.left_over.extend(p.key for p in pictures)
        else:
            n, each = found
            for i in range(0, len(pictures), n):
                row = pictures[i : i + n]
                for k, p in enumerate(row):
                    out.pictures[p.key] = (x0 + k * (each + GAP), y, each)
                y += max(p.shape * each + p.under for p in row) + GAP
            y += GAP / 2 if y + GAP / 2 + high <= y1 else 0.0
    for offset, width, column in columns:
        at = y
        for t in column:
            out.texts[t.key] = (x0 + offset, at, width)
            at += measure(t.key, width) + _after(t)
