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
"""What the glass has to be: the least light transmittance (LT) with which the rule is met, for ordering windows.

Every room was worked out with all its own glass at some levels of LT (factor.Setup.levels). In between, a curve through
the levels gives the rest: the light follows LT smoothly, also through two panes. No Blender."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from . import rules

LEVELS = (0.05, 0.20, 0.35, 0.50, 0.65, 0.80, 0.95)
MOST = 0.80  # no ordinary triple glass lets more through (rules/glass.csv: 0.76 at the most)
MOST_GLASS = 0.5  # of the floor: more glass than this is no advice


@dataclass
class Need:
    """What a home, or a room judged by itself, needs."""

    name: str
    lt: float | None  # None: more than any glass lets through
    grow: float | None = None  # m2 of glass more, at MOST, when lt is over it; None there: more glass will not do
    has: tuple[float, float] = (0.0, 0.0)  # what its glass has now: the darkest and the clearest
    holds: bool = False  # with that
    windows: list = field(default_factory=list)  # GlobalIds
    types: dict = field(default_factory=dict)  # key -> name of its window types


def at(every: np.ndarray, lt: float) -> np.ndarray:
    """(points, surfaces) from (points, levels, surfaces)."""
    x = LEVELS
    weights = [np.prod([(lt - b) / (a - b) for b in x if b != a]) for a in x]
    return np.einsum("ijk,j->ik", every, np.array(weights))


def _reaches(rooms: list, limit: rules.Limit, lt: float, more: float = 1.0) -> bool:
    """With every set of surfaces."""
    if limit.measure == "SHARE":
        whole = sum(r.measured for r in rooms)
        over = sum((at(r.by_glass, lt) * more >= limit.least).mean(0) * r.measured for r in rooms if len(r.by_glass))
        return bool(whole and np.min(over) >= limit.part * whole - 1e-9)
    return all((_one(r, limit, lt) * more >= limit.least).all() for r in rooms)


def _holds(rooms: list, limit: rules.Limit) -> bool:
    """With the glass as it is."""
    if limit.measure == "SHARE":
        return sum(r.over(limit.least) for r in rooms) >= limit.part * sum(r.measured for r in rooms) - 1e-9
    values = [r.value(limit.measure) for r in rooms]
    return all((r.median if v is None else v) >= limit.least for r, v in zip(rooms, values))


def _one(room, limit: rules.Limit, lt: float) -> np.ndarray:
    if limit.measure == "POINT" and room.point_by_glass is not None:
        return at(room.point_by_glass, lt).min(0)
    return np.median(at(room.by_glass, lt), 0)


def need(name: str, rooms: list, limit: rules.Limit) -> Need | None:
    """rooms: those that are judged, together. None: they have no glass at all."""
    lit = [r for r in rooms if r.by_glass is not None]
    if not lit:
        return None
    now = [v for r in lit for v in r.lets.values()] or [0.0]
    out = Need(name, None, has=(min(now), max(now)), holds=_holds(rooms, limit))
    out.windows = sorted({w for r in lit for w in r.windows})
    out.types = {key: text for r in lit for key, text in r.types.items()}
    rooms = [r if r.by_glass is not None else _dark(r, lit[0]) for r in rooms]
    steps = range(5, 96)  # hundredths
    found = next((i for i in steps if _reaches(rooms, limit, i / 100)), None)
    out.lt = None if found is None else found / 100
    if out.lt is None or out.lt > MOST:
        glass, floor = sum(r.glass for r in rooms), sum(r.floor for r in rooms)
        times = next((t for t in np.arange(1.0, 6.0, 0.02) if _reaches(rooms, limit, MOST, t)), None)
        if times is not None and glass * times <= MOST_GLASS * floor:
            out.grow = max(glass * (times - 1), 0.1)
    return out


def _dark(room, like):
    return replace(room, by_glass=np.zeros((max(len(room.points), 1), *like.by_glass.shape[1:])))


def by_type(needs: list[Need]) -> dict[str, tuple[str, float | None]]:
    """What each window type needs: the most of what the homes it is used in need. {key: (name, LT)}"""
    out: dict[str, tuple[str, float | None]] = {}
    for one in needs:
        for key, name in one.types.items():
            before = out.get(key)
            if before is None or one.lt is None or before[1] is not None and one.lt > before[1]:
                out[key] = name, one.lt
    return out


def solar_control(lt: float) -> rules.Kind | None:
    """The kind of glass with solar control that keeps most of the sun's heat out, and still lets enough light in."""
    fit = [kind for kind in rules.kinds_of_glass() if kind.solar_control and kind.lt >= lt]
    return min(fit, key=lambda kind: kind.g) if fit else None
