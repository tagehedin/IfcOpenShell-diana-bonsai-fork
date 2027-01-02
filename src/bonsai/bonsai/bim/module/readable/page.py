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

"""Finds texts of a drawing that stand on each other, and better places for them (fork, 2027-01-02).

Everything is in mm on the paper, x to the right and y down; angles are turned the same way. Only numpy, no bpy."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import numpy as np

CELL = 0.5  # mm, as in drawing_tags/white.py
TOUCH = 0.1  # mm that two texts may share
THROUGH = 0.3  # mm of a line in a text before it is seen to cross it
ON_TEXT, DEEPER = 20.0, 10.0  # what it costs to stand on another text, and for every mm of it
ON_LINE, LONGER = 5.0, 0.5  # the same for the line of a dimension or a leader
ON_INK = 0.03  # for every cell of the building's own lines
ON_CABINET = 6.0  # a mark on a cabinet is read as the cabinet's own
LEADER_ON_TEXT = 12.0
LOOK_UNDER = 60  # places
BETTER = 2.0  # a text only moves for this much
LIMITS = (3.0, 8.0, np.inf, np.inf, np.inf)  # first everybody takes the small steps, then the larger ones
SLOTS = 3  # strokes a note may have


@dataclass(eq=False)
class Places:
    """Where a note could stand, one row for each place."""

    boxes: np.ndarray  # (places, its texts, 5): middle x and y, width, height, angle
    strokes: np.ndarray  # (places, SLOTS, 2, 2): its leader, nan where there is none
    cost: np.ndarray  # (places,)
    what: list  # what the place is called by whoever asked

    def __len__(self) -> int:
        return len(self.cost)


@dataclass(eq=False)
class Note:
    """Texts that move together. places: asked for when the note stands badly; without it the note never moves."""

    boxes: np.ndarray  # (its texts, 5)
    strokes: np.ndarray = field(default_factory=lambda: no_strokes())  # (SLOTS, 2, 2)
    places: Callable[[Page, int], Places] | None = None
    rank: int = 0  # who moves first
    shuns: bool = False  # cabinets
    chain: int = -1  # the lines of its own dimension don't count
    what: object = None  # its place now, None if it has not been moved
    key: object = None


def no_strokes(places: int | None = None) -> np.ndarray:
    return np.full((SLOTS, 2, 2) if places is None else (places, SLOTS, 2, 2), np.nan)


def stroke(*points) -> np.ndarray:
    """The strokes of one line through these points."""
    out = no_strokes()
    for i, (a, b) in enumerate(zip(points[:-1], points[1:])):
        out[i] = a, b
    return out


def depth(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """How far into each other two boxes reach, mm; negative when they stand apart."""
    d = b[..., :2] - a[..., :2]
    turn = b[..., 4] - a[..., 4]
    c, s = np.abs(np.cos(turn)), np.abs(np.sin(turn))
    aw, ah, bw, bh = a[..., 2] / 2, a[..., 3] / 2, b[..., 2] / 2, b[..., 3] / 2
    ca, sa, cb, sb = np.cos(a[..., 4]), np.sin(a[..., 4]), np.cos(b[..., 4]), np.sin(b[..., 4])
    x, y = d[..., 0], d[..., 1]
    along = aw + bw * c + bh * s - np.abs(x * ca + y * sa)
    across = ah + bw * s + bh * c - np.abs(y * ca - x * sa)
    other_along = bw + aw * c + ah * s - np.abs(x * cb + y * sb)
    other_across = bh + aw * s + ah * c - np.abs(y * cb - x * sb)
    return np.minimum(np.minimum(along, across), np.minimum(other_along, other_across))


def inside(strokes: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """How many mm of each stroke (..., 2, 2) lie in each box (..., 5). None of a stroke that is nan."""
    c, s = np.cos(boxes[..., 4]), np.sin(boxes[..., 4])
    p = strokes - boxes[..., None, :2]
    x = p[..., 0] * c[..., None] + p[..., 1] * s[..., None]
    y = p[..., 1] * c[..., None] - p[..., 0] * s[..., None]
    first, last = np.zeros(x.shape[:-1]), np.ones(x.shape[:-1])
    for v, half in ((x, boxes[..., 2] / 2 - TOUCH), (y, boxes[..., 3] / 2 - TOUCH)):
        start, way = v[..., 0], v[..., 1] - v[..., 0]
        flat = np.abs(way) < 1e-9
        step = np.where(flat, 1.0, way)
        t0, t1 = (-half - start) / step, (half - start) / step
        low, high = np.minimum(t0, t1), np.maximum(t0, t1)
        out = np.abs(start) > half
        first = np.maximum(first, np.where(flat, np.where(out, 2.0, 0.0), low))
        last = np.minimum(last, np.where(flat, np.where(out, -1.0, 1.0), high))
    length = np.hypot(x[..., 1] - x[..., 0], y[..., 1] - y[..., 0])
    return np.nan_to_num(np.maximum(last - first, 0.0) * length)


class Page:
    def __init__(self, ink: np.ndarray, lines: np.ndarray = (), chains: np.ndarray = (), cabinets: np.ndarray = ()):
        """ink: how dark the building's own lines are, cell by cell. lines: (n, 2, 2) of dimensions, chains: whose.
        cabinets: boxes of those that have a letter"""
        self.cabinets = np.asarray(cabinets, float).reshape(-1, 5)
        self.ink = ink
        self.lines = np.asarray(lines, float).reshape(-1, 2, 2)
        self.chains = np.asarray(chains, int).reshape(-1)
        self.notes: list[Note] = []

    def add(self, note: Note) -> Note:
        self.notes.append(note)
        return note

    def _gather(self) -> None:
        owners = [np.full(len(n.boxes), i) for i, n in enumerate(self.notes)]
        self._owner = np.concatenate(owners) if owners else np.zeros(0, int)
        self._boxes = np.concatenate([n.boxes for n in self.notes]) if owners else np.zeros((0, 5))
        self._first = np.cumsum([0, *(len(n.boxes) for n in self.notes)])
        leaders = np.concatenate([n.strokes for n in self.notes]) if owners else np.zeros((0, 2, 2))
        self._strokes = np.concatenate([self.lines, leaders])
        self._whose = np.concatenate([np.full(len(self.lines), -1), np.repeat(np.arange(len(self.notes)), SLOTS)])
        self._chain = np.concatenate([self.chains, np.full(len(leaders), -2)])
        self._reach = _bounds_of_boxes(self._boxes)
        self._span = _bounds_of_strokes(self._strokes)
        self._badly = np.full(len(self.notes), np.nan)  # what was found for a note, until somebody near it moves

    def _put(self, i: int, boxes: np.ndarray, strokes: np.ndarray, what) -> None:
        note = self.notes[i]
        mine = slice(self._first[i], self._first[i + 1])
        lines = slice(len(self.lines) + i * SLOTS, len(self.lines) + (i + 1) * SLOTS)
        self._look_again(mine, lines)  # those who were near it
        note.boxes, note.strokes, note.what = boxes, strokes, what
        self._boxes[mine], self._strokes[lines] = boxes, strokes
        self._reach[mine], self._span[lines] = _bounds_of_boxes(boxes), _bounds_of_strokes(strokes)
        self._look_again(mine, lines)  # and those who are

    def _look_again(self, mine: slice, lines: slice) -> None:
        around = np.concatenate([self._reach[mine], self._span[lines]])
        low, high = around[:, :2].min(0), around[:, 2:].max(0)
        self._badly[self._owner[_meets(self._reach, low, high)]] = np.nan
        self._badly[self._whose[_meets(self._span, low, high) & (self._whose >= 0)]] = np.nan

    def within(self, i: int, low, high) -> tuple[np.ndarray, np.ndarray]:
        """The texts and the lines of the others that come near this part of the paper."""
        texts = _meets(self._reach, low, high) & (self._owner != i)
        chain = self.notes[i].chain
        lines = _meets(self._span, low, high) & (self._whose != i) & (self._chain != (chain if chain >= 0 else -3))
        return self._boxes[texts], self._strokes[lines]

    def judge(self, i: int, boxes: np.ndarray, strokes: np.ndarray) -> np.ndarray:
        """What it costs to stand on others, for each place (places, texts, 5)."""
        span = np.concatenate([boxes[..., :2].reshape(-1, 2), strokes.reshape(-1, 2)])
        margin = np.hypot(boxes[..., 2], boxes[..., 3]).max() / 2
        theirs, lines = self.within(i, np.nanmin(span, 0) - margin, np.nanmax(span, 0) + margin)
        hard = np.zeros(len(boxes))
        texts = boxes.reshape(-1, 5)
        place = np.repeat(np.arange(len(boxes)), boxes.shape[1])

        def add(which: np.ndarray, cost: np.ndarray) -> None:
            np.add.at(hard, which, cost)

        a, b = _close(texts, theirs)
        d = depth(texts[a], theirs[b])
        add(place[a], np.where(d > TOUCH, ON_TEXT + DEEPER * d, 0.0))
        if self.notes[i].shuns:
            a, b = _close(texts, self.cabinets)
            add(place[a], np.where(depth(texts[a], self.cabinets[b]) > 0.7, ON_CABINET, 0.0))
        a, b = _close_lines(texts, lines)
        through = inside(lines[b], texts[a])
        add(place[a], np.where(through > THROUGH, ON_LINE + LONGER * through, 0.0))
        leaders = strokes.reshape(-1, 2, 2)
        if not np.isnan(leaders).all():
            a, b = _close_lines(theirs, leaders)
            through = inside(leaders[b], theirs[a])
            add(b // SLOTS, np.where(through > THROUGH, LEADER_ON_TEXT + through, 0.0))
        return hard

    def covered(self, boxes: np.ndarray) -> np.ndarray:
        """The ink under each place, over all its texts. Outside the paper is worst."""
        out = np.zeros(len(boxes))
        for k in range(boxes.shape[1]):
            one = boxes[:, k]
            w, h = one[:, 2].max(), one[:, 3].max()  # all places of a text have its size
            u, v = (
                g.ravel()
                for g in np.meshgrid(np.arange(-w / 2, w / 2 + 0.01, CELL), np.arange(-h / 2, h / 2 + 0.01, CELL))
            )
            c, s = np.cos(one[:, 4])[:, None], np.sin(one[:, 4])[:, None]
            column = np.floor((one[:, 0, None] + u * c - v * s) / CELL).astype(int)
            row = np.floor((one[:, 1, None] + u * s + v * c) / CELL).astype(int)
            ok = (row >= 0) & (column >= 0) & (row < self.ink.shape[0]) & (column < self.ink.shape[1])
            cells = self.ink[np.where(ok, row, 0), np.where(ok, column, 0)]
            out += np.where(ok, cells, 100.0).sum(1)
        return out

    def stands_badly(self, i: int) -> float:
        if np.isnan(self._badly[i]):
            note = self.notes[i]
            self._badly[i] = self.judge(i, note.boxes[None], note.strokes[None])[0]
        return float(self._badly[i])

    def troubled(self, least: float = 0.0) -> list[int]:
        """Notes that stand on something. least: ON_TEXT for those that stand on another text."""
        if not hasattr(self, "_badly"):
            self._gather()
        return [i for i in range(len(self.notes)) if self.stands_badly(i) > least]

    def settle(self, limits: Iterable[float] = LIMITS) -> list[Note]:
        """Gives notes that stand badly better places, until nothing gets better. Returns those that have moved."""
        self._gather()
        moved: dict[int, Note] = {}
        can = sorted((i for i, n in enumerate(self.notes) if n.places), key=lambda i: self.notes[i].rank)
        for limit in limits:
            changed = False
            for i in can:
                if not (now := self.stands_badly(i)):
                    continue
                note = self.notes[i]
                places = note.places(self, i)
                if not len(places):
                    continue
                hard = self.judge(i, places.boxes, places.strokes)
                total = np.where(places.cost <= limit, hard + places.cost, np.inf)
                good = np.argsort(total, kind="stable")[
                    :LOOK_UNDER
                ]  # the lines of the building only tell the best apart
                total[good] += ON_INK * self.covered(places.boxes[good])
                best = int(good[np.argmin(total[good])])
                here = now + float(ON_INK * self.covered(note.boxes[None])[0])
                if total[best] < here - BETTER and hard[best] < now - 1e-6:
                    self._put(i, places.boxes[best].copy(), places.strokes[best].copy(), places.what[best])
                    moved[i] = note
                    changed = True
            if not changed and limit == np.inf:
                break
        return list(moved.values())


def _bounds_of_boxes(boxes: np.ndarray) -> np.ndarray:
    c, s = np.abs(np.cos(boxes[:, 4])), np.abs(np.sin(boxes[:, 4]))
    x, y = (boxes[:, 2] * c + boxes[:, 3] * s) / 2, (boxes[:, 2] * s + boxes[:, 3] * c) / 2
    return np.stack([boxes[:, 0] - x, boxes[:, 1] - y, boxes[:, 0] + x, boxes[:, 1] + y], axis=1)


def _bounds_of_strokes(strokes: np.ndarray) -> np.ndarray:
    """Where there is no stroke: somewhere that nothing meets."""
    low, high = np.minimum(strokes[:, 0], strokes[:, 1]), np.maximum(strokes[:, 0], strokes[:, 1])
    return np.concatenate([np.where(np.isnan(low), 1e9, low), np.where(np.isnan(high), -1e9, high)], axis=1)


def _close(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Which of these boxes are near enough to each other to touch."""
    a, b = _bounds_of_boxes(a).astype(np.float32)[:, None], _bounds_of_boxes(b).astype(np.float32)[None]
    near = (b[..., 2] > a[..., 0]) & (b[..., 0] < a[..., 2])
    near &= b[..., 3] > a[..., 1]
    near &= b[..., 1] < a[..., 3]
    return np.nonzero(near)


def _close_lines(boxes: np.ndarray, lines: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a, b = _bounds_of_boxes(boxes)[:, None], _bounds_of_strokes(lines)[None]
    return np.nonzero((b[..., 2] > a[..., 0]) & (b[..., 0] < a[..., 2]) & (b[..., 3] > a[..., 1]) & (b[..., 1] < a[..., 3]))  # fmt: skip


def _meets(bounds: np.ndarray, low, high) -> np.ndarray:
    return (bounds[:, 2] > low[0]) & (bounds[:, 0] < high[0]) & (bounds[:, 3] > low[1]) & (bounds[:, 1] < high[1])


# ---------------------------------------------------------------- places


def joined(parts: Iterable[Places]) -> Places:
    parts = [p for p in parts if len(p)]
    if not parts:
        return Places(np.zeros((0, 1, 5)), no_strokes(0), np.zeros(0), [])
    return Places(
        np.concatenate([p.boxes for p in parts]),
        np.concatenate([p.strokes for p in parts]),
        np.concatenate([p.cost for p in parts]),
        [w for p in parts for w in p.what],
    )


@dataclass(eq=False)
class Stretch:
    """One stretch of a dimension with its figure."""

    start: np.ndarray  # mm on the paper
    way: np.ndarray  # unit, from its start to its end
    length: float
    width: float  # of the figure
    height: float
    fits: bool

    @property
    def up(self) -> np.ndarray:
        """Where the figure stands, seen from the line."""
        return np.array((self.way[1], -self.way[0]))

    @property
    def angle(self) -> float:
        return float(np.arctan2(self.way[1], self.way[0]))

    def box(self, along: float, across: float, lift: float = 1.0) -> np.ndarray:
        middle = self.start + self.way * along + self.up * (across + lift + self.height / 2)
        return np.array((*middle, self.width, self.height, self.angle))

    def bent(self, points) -> np.ndarray:
        return stroke(*(self.start + self.way * a + self.up * b for a, b in points)) if points else no_strokes()


def figure_places(one: Stretch, spot: Callable, drop: float, step: float, slant: float) -> Places:
    """Along its stretch, or beside it with a bent line. spot: what it is called -> (along, across, bent line)"""
    names, cost = [], []
    if one.fits:
        slack = max(0.0, (one.length - one.width) / 2)
        for shift in np.arange(1.0, slack + 0.001, 1.0):
            for sign in (1, -1):
                names.append([round(float(sign * shift), 1)])
                cost.append(0.12 * shift)
    first = 14.0 if one.fits else 0.0
    for level in range(3):
        away = drop + level * step
        for k, (across, way) in enumerate(((-away, -1), (-away, 1), (away, -1), (away, 1))):
            for further in (0.0, 3.0, 6.0, 10.0):
                names.append([round(across, 1), round(way * (away * slant + further), 1)])
                cost.append(first + 0.5 * k + 4.0 * level + 0.5 * further)
    spots = [spot(n) for n in names]
    return Places(
        np.array([[one.box(a, b)] for a, b, _l in spots]),
        np.array([one.bent(line) for _a, _b, line in spots]),
        np.array(cost),
        names,
    )
