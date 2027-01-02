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

"""Find a set of things again elsewhere: turned by any angle about the vertical, moved, on any storey. Pure arithmetic.

Every thing has a place (4x4 matrix, metres) and a kind (what it is: class and type). A thing of the set and a thing of
the same kind elsewhere say together where the whole set would stand. Where many of them say the same, it stands.

Some things have no direction of their own: a floor or a room is its outline, wherever its origin is. They are found by
their middle."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import shapely

NEAR = 0.002  # m: so near is the same place
TURNED = math.radians(0.1)  # so little is the same direction
ROUGH = 0.05  # m, before the place of the whole is known exactly
ROUGH_TURN = math.radians(1.0)
CELL, CELL_TURN = 0.1, math.radians(2.0)  # places of the whole that are counted as one
MOST_PAIRS = 60_000
ASKED_TO_FIT = 60  # so many say well enough where the whole stands
ASKED_FIRST = 12  # things of a large set that are looked for before all of it is
LEAST_VOTES = 0.25  # of the things that were asked
LEAST_ALIKE = 0.6  # of the things of the set: below this it is something else
SMALL = 3  # a set of so few things is only found when all of it is there


@dataclass
class Pool:
    """The things of one kind that the set is looked for among."""

    things: list  # what they are, for the caller
    places: np.ndarray  # (n, 4, 4)
    middles: np.ndarray | None = None  # (n, 3): these have no direction

    @classmethod
    def of(cls, things: list, places: list, middles: list | None = None) -> Pool:
        at = None if middles is None else np.array(middles, dtype=np.float64).reshape(-1, 3)
        return cls(things, np.array(places, dtype=np.float64).reshape(-1, 4, 4), at)

    def __post_init__(self):
        self.at = self.places[:, :3, 3] if self.middles is None else self.middles
        self._tree = shapely.STRtree(shapely.points(self.at[:, :2]))

    def near(self, places: np.ndarray, middles: np.ndarray, near: float, angle: float) -> list[tuple[int, int]]:
        """(number of a place, number of the thing that stands there), each only once, the closest first."""
        at = places[:, :3, 3] if self.middles is None else middles
        here, there = self._tree.query(shapely.points(at[:, :2]), predicate="dwithin", distance=near)
        away = np.linalg.norm(at[here] - self.at[there], axis=1)
        good = away <= near
        if self.middles is None:
            turned = np.linalg.norm(places[here, :3, :3] - self.places[there, :3, :3], axis=(1, 2))
            turned = 2 * np.arcsin(np.minimum(1.0, turned / (2 * math.sqrt(2))))
            good &= turned <= angle
            away = away + turned
        here, there, away = here[good], there[good], away[good]
        found, used, taken = [], set(), set()
        for k in np.argsort(away, kind="stable"):
            i, j = int(here[k]), int(there[k])
            if i not in used and j not in taken:
                used.add(i)
                taken.add(j)
                found.append((i, j))
        return found


@dataclass
class Found:
    """The set stands at move @ its own place."""

    move: np.ndarray
    pairs: dict = field(default_factory=dict)  # number in the set -> the thing found for it


def turn(a: np.ndarray, b: np.ndarray) -> float:
    """The angle between two directions (3x3), exact for small ones."""
    return 2 * math.asin(min(1.0, float(np.linalg.norm(a - b)) / (2 * math.sqrt(2))))


def about_vertical(angle: float, shift=(0.0, 0.0, 0.0)) -> np.ndarray:
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, -s, 0, shift[0]], [s, c, 0, shift[1]], [0, 0, 1, shift[2]], [0, 0, 0, 1]], dtype=np.float64)


def fit(own: np.ndarray, there: np.ndarray) -> np.ndarray:
    """The turn about the vertical and the move that bring own places (n, 4, 4) to those there. A few that stand
    elsewhere do not disturb it."""
    relative = there[:, :3, :3] @ own[:, :3, :3].transpose(0, 2, 1)
    angles = np.arctan2(relative[:, 1, 0] - relative[:, 0, 1], relative[:, 0, 0] + relative[:, 1, 1])
    angle = angles[0] + np.median((angles - angles[0] + math.pi) % (2 * math.pi) - math.pi)
    a, b = own[:, :3, 3], there[:, :3, 3]

    def moved(angle: float) -> np.ndarray:
        rotated = a @ about_vertical(angle)[:3, :3].T
        return about_vertical(angle, np.median(b - rotated, axis=0))

    result = moved(angle)
    off = np.linalg.norm(a @ result[:3, :3].T + result[:3, 3] - b, axis=1)
    good = off <= max(0.005, 2 * float(np.median(off)))
    p, q = a[good][:, :2], b[good][:, :2]
    if len(p) > 1 and np.ptp(p, axis=0).max() > 1.0:  # far enough from each other to tell the angle better
        p0, q0 = p - p.mean(axis=0), q - q.mean(axis=0)
        angle = math.atan2(float((p0[:, 0] * q0[:, 1] - p0[:, 1] * q0[:, 0]).sum()), float((p0 * q0).sum()))
        rotated = a[good] @ about_vertical(angle)[:3, :3].T
        result = about_vertical(angle, (b[good] - rotated).mean(axis=0))
    return result


def moves(kinds: list, places: np.ndarray, pools: dict, most: int = 3000) -> list[np.ndarray]:
    """Where the whole set might stand, the likeliest first. kinds: of each thing of the set (None: not asked)."""
    asked = sorted((len(pools[k].things), i) for i, k in enumerate(kinds) if k in pools and len(pools[k].things))
    if not asked:
        return []
    centre = np.append(places[:, :3, 3].mean(axis=0), 1.0)
    rows, whose, total, used = [], [], 0, 0
    for count, i in asked:  # the rare ones first: they say most
        if used >= SMALL and total + count > MOST_PAIRS:
            break
        move = pools[kinds[i]].places @ np.linalg.inv(places[i])
        upright = move[:, 2, 2] > 0.99999
        at = move[upright] @ centre
        rows.append(np.column_stack((at[:, :3], np.arctan2(move[upright, 1, 0], move[upright, 0, 0]))))
        whose.append(np.full(len(at), i))
        total, used = total + count, used + 1
    rows, whose = np.concatenate(rows), np.concatenate(whose)
    if not len(rows):
        return []
    least = max(1, math.ceil(LEAST_VOTES * used))
    found: list[tuple[int, np.ndarray]] = []
    for shift in (0.0, 0.5):  # what lies on the border between two cells in one grid does not in the other
        cells = np.column_stack((rows[:, :3] / CELL, (rows[:, 3] % (2 * math.pi)) / CELL_TURN)) + shift
        cells = np.floor(cells).astype(np.int64)
        cells[:, 3] %= round(2 * math.pi / CELL_TURN)
        name = ((cells[:, 0] * 73856093) ^ (cells[:, 1] * 19349663) ^ (cells[:, 2] * 83492791)) * 180 + cells[:, 3]
        order = np.lexsort((whose, name))
        name, who = name[order], whose[order]
        first = np.r_[True, name[1:] != name[:-1]]
        new = first | np.r_[True, who[1:] != who[:-1]]
        starts = np.flatnonzero(first)
        votes = np.add.reduceat(new.astype(np.int64), starts)
        for start, count in zip(starts[votes >= least], votes[votes >= least]):
            found.append((int(count), rows[order[start]]))
    found.sort(key=lambda f: -f[0])
    result, seen = [], np.empty((0, 4))
    for _count, row in found[:most]:
        if len(seen):
            apart = np.abs(seen - row)
            apart[:, 3] = np.minimum(apart[:, 3], 2 * math.pi - apart[:, 3])
            if ((apart[:, :3] < CELL / 4).all(axis=1) & (apart[:, 3] < CELL_TURN / 4)).any():
                continue
        seen = np.vstack((seen, row))
        move = about_vertical(row[3])
        move[:3, 3] = row[:3] - move[:3, :3] @ centre[:3]
        result.append(move)
    return result


def settle(
    kinds: list, places: np.ndarray, middles: np.ndarray, pools: dict, move: np.ndarray, same: Callable
) -> Found:
    """What stands where the set would have its things, if the whole was moved so. middles: (n, 3), of those without a
    direction. same(number, thing, move): whether it is of the same size."""

    by_kind: dict = {}
    for i, kind in enumerate(kinds):
        if kind in pools:
            by_kind.setdefault(kind, []).append(i)

    def look(near: float, angle: float, step: int = 1) -> dict:
        found = {}
        at, centres = move @ places, middles @ move[:3, :3].T + move[:3, 3]
        for kind, numbers in by_kind.items():
            pool, some = pools[kind], [i for i in numbers if i % step == 0]
            if some:
                found.update({some[i]: (pool, j) for i, j in pool.near(at[some], centres[some], near, angle)})
        return found

    if (step := len(kinds) // ASKED_FIRST) > 1 and len(look(ROUGH, ROUGH_TURN, step)) < ASKED_FIRST // 3:
        return Found(move)
    for _ in range(2):
        rough = {
            i: (pool, j)
            for i, (pool, j) in look(ROUGH, ROUGH_TURN, max(1, len(kinds) // ASKED_TO_FIT)).items()
            if pool.middles is None
        }
        if rough:
            move = fit(places[list(rough)], np.array([pool.places[j] for pool, j in rough.values()]))
    exact = {i: pool.things[j] for i, (pool, j) in look(NEAR, TURNED).items()}
    return Found(move, {i: t for i, t in exact.items() if same(i, t, move)})


def enough(alike: int, count: int) -> bool:
    """Whether so many of count things make it worth telling."""
    return alike == count if count < SMALL else alike >= max(2, math.ceil(LEAST_ALIKE * count))


# --- words -----------------------------------------------------------------------------------------------------


def several(count: int, one: str, many: str) -> str:
    return f"a {one}" if count == 1 else f"{count} {many}"


def listed(words: list[str], most: int = 4) -> str:
    return ", ".join(words[:most]) + (f" and {len(words) - most} more" if len(words) > most else "")
