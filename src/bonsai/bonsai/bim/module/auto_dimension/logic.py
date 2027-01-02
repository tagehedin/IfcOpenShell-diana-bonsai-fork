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

"""Which dimensions set out the rooms and partitions of a plan, as an architect's office does it (fork, 2027-01-02).

One line gives as many rooms as possible their length, one their width; partitions get their place from the building's
structure; doors and free wall ends are told beside them; nothing is told twice. Metres on the paper, no bpy."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import shapely

from .way import CLEAR, SAME, Body, Room, Stop, Way, closed, in_order, ring_of

BESIDE = 0.65  # m from a partition to the chain along it
LINES = 0.45  # m from a line to the next one: 9 mm in 1:50
PAST = 0.25  # m that a line may lie beyond the free end of the partition it measures to
SHORT = 0.5  # m: what is left between a door and the next wall is told when it is shorter
NEAR = 1.5  # m: a figure that stands this near needn't be written again
GAP = 2.2  # m: a wider opening between two partitions is a room and no opening
BEST = 0.5  # m: there it stands clear of the wall, and of what is written in the middle of the room


@dataclass(eq=False)
class Chain:
    way: np.ndarray  # its direction
    across: float  # its place, measured at right angles to it
    stops: list[Stop]
    kind: str = "ACROSS"
    rooms: list = field(default_factory=list)
    crossed: int = 0  # walls in its way
    up: int = 1  # the side of its partition

    def points(self) -> np.ndarray:
        side = np.array((-self.way[1], self.way[0]))
        return np.array([self.way * s.at + side * self.across for s in self.stops])


def _angles(pieces: np.ndarray) -> list[tuple[float, float]]:
    """(degrees from 0 to 90, metres) of every piece."""
    step = pieces[:, 1] - pieces[:, 0]
    long = np.linalg.norm(step, axis=1)
    keep = long > 0.02
    return list(zip((np.degrees(np.arctan2(step[keep][:, 1], step[keep][:, 0])) % 90.0).tolist(), long[keep].tolist()))


def _apart(a: float, b: float) -> float:
    return min(abs(a - b), 90 - abs(a - b))


def directions(bodies: list[Body], rooms: list[Room]) -> list[float]:
    """The ways that walls run, in degrees, the most common one first. Only those that a partition or a room has."""
    found: list[list[float]] = []
    pieces = [x for r in rooms for x in _angles(ring_of(r.shape))]
    pieces += [x for b in bodies if not b.fixed and len(b.faces) for x in _angles(b.faces)]
    for angle, long in sorted(pieces, key=lambda p: -p[1]):
        for one in found:
            if _apart(one[0], angle) < 0.3:
                one[1] += long
                break
        else:
            found.append([angle, long])
    found.sort(key=lambda f: -f[1])
    total = sum(f[1] for f in found)
    return [f[0] for f in found if f[1] > 0.05 * total and f[1] > 3.0]


def _main(pieces: np.ndarray, angles: list[float]) -> int:
    """Which of the directions most of it runs along."""
    sums = [0.0] * len(angles)
    for angle, long in _angles(pieces):
        for i, one in enumerate(angles):
            if _apart(one, angle) < 0.3:
                sums[i] += long
    return int(np.argmax(sums))


def _vector(angle: float) -> np.ndarray:
    """To the right on the paper, and level where it can be."""
    angle = np.radians(angle - 90 if angle > 45 else angle)
    return np.array((np.cos(angle), np.sin(angle)))


def _whole(stops: list[Stop], i: int, step: int) -> int:
    """From a face of a partition to its other side."""
    while 0 <= i + step < len(stops) and not stops[i].body.fixed and stops[i + step].body is stops[i].body:
        i += step
    return i


def _trimmed(stops: list[Stop], low: float, high: float) -> list[Stop]:
    """What is needed of a chain to give what lies between two places: with all of the walls there, and as far as to
    the nearest thing that is fixed, where there is one."""
    i = max((n for n, s in enumerate(stops) if s.at <= low + SAME), default=0)
    j = min((n for n, s in enumerate(stops) if s.at >= high - SAME), default=len(stops) - 1)
    i, j = _whole(stops, i, -1), _whole(stops, j, 1)
    if not any(s.body.fixed for s in stops[i : j + 1]):
        before = next((n for n in range(i, -1, -1) if stops[n].body.fixed), None)
        after = next((n for n in range(j, len(stops)) if stops[n].body.fixed), None)
        if before is None and after is None:
            return stops[i : j + 1]
        if after is None or before is not None and stops[i].at - stops[before].at <= stops[after].at - stops[j].at:
            i = before
        else:
            j = after
    return stops[i : j + 1]


# ---------------------------------------------------------------- straight through the rooms


def across(view: Way) -> list[Chain]:
    """As few lines as possible that give every room its length this way."""
    own = view.closed
    out, left = [], set(view.own)
    for on in (False, True):
        lines = []
        for c in _places(view, left):
            for stops, rooms in view.line(c, on):
                if rooms:
                    lines.append((c, stops, rooms))
        while left:
            best = None
            for c, stops, rooms in lines:
                new = [r for r in rooms if r[0] in left and (own[r[0]] or _from_fixed(stops, r) and not on)]
                if not new:
                    continue
                kept = _trimmed(stops, min(r[1] for r in new), max(r[2] for r in new))
                if len(kept) < 2:
                    continue
                clear = view.clear(c, kept[0].at, kept[-1].at)
                if clear < 0.12:
                    continue
                fixed = any(s.body.fixed for s in kept)
                worth = (
                    sum(1.0 if own[r[0]] else 0.5 for r in new) - (0 if fixed else 0.25),
                    -round(abs(min(clear, 1.0) - BEST) + 0.4 * min(view.over(c, kept[0].at, kept[-1].at), 2.0), 2),
                )
                if best is None or worth > best[0]:
                    best = worth, Chain(view.way, c, kept, "ACROSS", [r[0] for r in new])
            if best is None:
                break
            out.append(best[1])
            left -= set(best[1].rooms)
    return out


def _from_fixed(stops: list[Stop], room: tuple) -> bool:
    return any(s.body.fixed and min(abs(s.at - room[1]), abs(s.at - room[2])) < SAME for s in stops)


def _places(view: Way, rooms) -> list[float]:
    """Where a line may cross the rooms."""
    out = set()
    for n in rooms:
        _a, low, _b, high = view.shapes[n].bounds
        clear = min(CLEAR, (high - low) / 4)
        for c in np.linspace(low + clear, high - clear, max(3, int((high - low) / 0.15))):
            out.add(round(float(c), 2))
    return sorted(out)


# ---------------------------------------------------------------- along a partition with openings


@dataclass(eq=False)
class Run:
    """Partitions in one line, with what is open between them."""

    bodies: list[int]
    low: float  # its studs, across
    high: float


def runs(view: Way) -> list[Run]:
    """The partitions that run along the way, those in line taken together."""
    found = []
    for n, body in enumerate(view.bodies):
        if body.fixed or not len(body.faces) or n not in view.mine:
            continue
        s0, s1, _c0, _c1 = view.boxes[n]
        c = body.faces.reshape(-1, 2) @ view.side
        if s1 - s0 > c.max() - c.min():
            found.append([n, s0, s1, float(c.min()), float(c.max())])
    found.sort(key=lambda f: f[1])
    out: list[list] = []
    for one in found:
        for line in out:
            last = line[-1]
            if min(one[4], last[4]) - max(one[3], last[3]) > 0.03 and one[1] - last[2] < GAP:
                line.append(one)
                break
        else:
            out.append([one])
    return [Run([o[0] for o in line], min(o[3] for o in line), max(o[4] for o in line)) for line in out]


def ends(view: Way, run: Run) -> tuple[list[tuple[Stop, Stop]], list[Stop]]:
    """(its doors, each with its two edges; its free ends): where its studs stop and no other wall stands."""
    doors, free = [], []
    for n in run.bodies:
        low, high = view.boxes[n][2], view.boxes[n][3]
        mine = view.faces[(view.faces[:, 3] == n) & (view.faces[:, 2] - view.faces[:, 1] > 0.5 * (high - low))]
        places = sorted({round(float(at), 4) for at in mine[:, 0]})
        stops = [Stop(at, view.bodies[n], (low + high) / 2) for at in places]
        for a, b in zip(stops[1:-1:2], stops[2:-1:2]):
            doors.append((a, b))
        for stop in (stops[:1] + stops[-1:]) if len(stops) > 1 else []:
            if not view.stands(n, stop.at, low, high):
                free.append(stop)
    return doors, free


def facing(other: Way) -> list[tuple[int, float, int]]:
    """Partitions across this way that end freely, seen from the other one: (body, where it ends, which way it points)."""
    out = []
    for run in runs(other):
        for stop in ends(other, run)[1]:
            n = next(i for i, b in enumerate(other.bodies) if b is stop.body)
            out.append((n, stop.at, 1 if stop.at > (other.boxes[n][0] + other.boxes[n][1]) / 2 else -1))
    return out


def beside(view: Way, run: Run, up: int, free_ends=()) -> list[Chain]:
    """The chains on one side of it. up: 1 or -1. free_ends: (body, where across, which way) of walls that end freely"""
    doors, free = ends(view, run)
    if not doors and not free:
        return []
    edge = run.high if up > 0 else run.low
    c = edge + up * BESIDE
    stops = [s for d in doors for s in d] + list(free)
    own = {id(s) for s in stops}
    for at, a, b, n in view.faces:  # what stands across at the partition, on either side of it
        body = view.bodies[int(n)]
        if int(n) not in run.bodies and b - a > 0.15 and a < run.high + 0.05 and b > run.low - 0.05:
            stops.append(Stop(float(at), body, float(np.clip(edge, a, b))))
    lines = view.line(c, True)
    for found, _rooms in lines:
        stops += [s for s in found if s.body.fixed]
    for n in run.bodies:  # its own ends, where nothing at right angles stands
        for at in view.boxes[n][:2]:
            if not any(abs(s.at - at) < 0.15 for s in stops):
                stops.append(Stop(float(at), view.bodies[n], (run.low + run.high) / 2))
    low, high = min(s.at for s in stops), max(s.at for s in stops)
    faced = []
    for n, where, points in free_ends:
        if points == up and 0.1 < (c - where) * up < BESIDE + 0.15 and n not in run.bodies:
            mine = view.faces[(view.faces[:, 3] == n) & (view.faces[:, 2] - view.faces[:, 1] > 0.15)]
            if len(mine) and mine[:, 0].max() > low - 3 and mine[:, 0].min() < high + 3:
                those = [Stop(float(at), view.bodies[n], where) for at in mine[:, 0]]
                there = [s.at for s in those] + [s.at for d in doors for s in d] + [s.at for s in free]
                if view.is_free(c, min(there) - 0.01, max(there) + 0.01):
                    faced += those
    stops += faced
    stops = [s for s in in_order(sorted(stops, key=lambda s: id(s) not in own))]
    out = []

    def nearest(i: int, step: int) -> int | None:
        j = i + step
        if not 0 <= j < len(stops) or stops[i].body.fixed:
            return None
        # not through a wall that stands aslant
        a, b = sorted((stops[i].at, stops[j].at))
        return _whole(stops, j, step) if b - a < 0.05 or view.is_free(c, a + 0.02, b - 0.02) else None

    def index(stop: Stop) -> int:
        return min(range(len(stops)), key=lambda i: abs(stops[i].at - stop.at))

    pieces = []
    for a, b in doors:
        i, j = index(a), index(b)
        left, right = nearest(i, -1), nearest(j, 1)
        if right is None or left is not None and stops[i].at - stops[i - 1].at < stops[j + 1].at - stops[j].at:
            pieces.append((left if left is not None else i, j))
        else:
            pieces.append((i, right))
    for stop in free:
        i = index(stop)
        left, right = nearest(i, -1), nearest(i, 1)
        pieces.append((left if left is not None else i, right if right is not None else i))
    if faced:  # one chain that takes them all
        places = [index(s) for s in faced] + [k for p in pieces for k in p]
        pieces.append((min(places), max(places)))
    for k, (i, j) in enumerate(pieces):  # a short bit that is left to the next wall is told too
        if i > 0 and not stops[i].body.fixed and stops[i].at - stops[i - 1].at < SHORT:
            pieces[k] = (_whole(stops, i - 1, -1), j)
        if j < len(stops) - 1 and not stops[j].body.fixed and stops[j + 1].at - stops[j].at < SHORT:
            pieces[k] = (pieces[k][0], _whole(stops, j + 1, 1))
    pieces.sort()
    joined: list[list[int]] = []
    for i, j in pieces:
        if joined and i <= joined[-1][1]:
            joined[-1][1] = max(joined[-1][1], j)
        else:
            joined.append([i, j])
    for i, j in joined:
        if j > i:
            out.append(Chain(view.way, c, stops[i : j + 1], "BESIDE"))
    if out:  # how many walls stand in the way of the line
        low, high = out[0].stops[0].at, out[-1].stops[-1].at
        out[0].crossed = len({id(s.body) for f, _r in lines for s in f if low + 0.02 < s.at < high - 0.02}) - len(faced)
    return out


# ---------------------------------------------------------------- what is left, and what is too much


def _key(stop: Stop) -> tuple:
    return id(stop.body), round(stop.at, 3)


def completed(view: Way, those: list[Chain]) -> list[Chain]:
    """Every partition must have its place: a chain near one that has none goes on to it, or it gets one of its own."""
    out = list(those)
    told = {_key(s) for c in out for s in c.stops}
    todo, done = [], []
    for n, body in enumerate(view.bodies):
        if body.fixed or not len(body.faces) or n not in view.mine:
            continue
        mine = view.faces[view.faces[:, 3] == n]
        mine = mine[mine[:, 2] - mine[:, 1] > max(0.25, 0.3 * (view.boxes[n][3] - view.boxes[n][2]))]
        if not len(mine) or np.ptp(mine[:, 0]) > 0.5:
            continue  # it runs along
        known = any(abs(s.at - at) < SAME for at in mine[:, 0] for c in out for s in c.stops if s.body is body)
        (done if known else todo).append((n, mine))
    found = True
    while found:  # on the other side of a door the wall goes on: where one piece is, the next one is too
        found = [one for one in todo if any(_goes_on(one[1], other[1]) for other in done)]
        done += found
        todo = [one for one in todo if not any(one is f for f in found)]
    inside = shapely.union_all(view.shapes).buffer(0.2)
    for n, mine in todo:
        stops = [Stop(float(at), view.bodies[n], float((a + b) / 2)) for at, a, b, _n in mine]
        if any(_key(s) in told for s in stops):
            continue
        low, high = float(mine[:, 1].min()), float(mine[:, 2].max())
        best = None
        for chain in out:
            if not low - 0.6 <= chain.across <= high + 0.6:
                continue
            between = _between(view, chain, stops)
            if between is None:
                continue
            length = max(s.at for s in between) - min(s.at for s in between)
            if inside.contains(
                shapely.LineString(((between[0].at, chain.across), (between[-1].at, chain.across))).buffer(0.01)
            ):
                if length < 5.0 and (best is None or length < best[0]):
                    best = length, chain, between
        if best is not None:
            best[1].stops = in_order(best[1].stops + best[2])
            told |= {_key(s) for s in best[1].stops}
            continue
        middle = float(np.clip((low + high) / 2, low + 0.05, high - 0.05))
        for c in (middle, low + 0.3, high - 0.3):
            for found, _rooms in view.line(c, True):
                here = [s for s in found if s.body is view.bodies[n]]
                kept = _trimmed(found, here[0].at, here[-1].at) if here else None
                if kept and len(kept) > 1:
                    out.append(Chain(view.way, c, kept, "WALL"))
                    told |= {_key(s) for s in kept}
                    break
            else:
                continue
            break
    return out


def _goes_on(a: np.ndarray, b: np.ndarray) -> bool:
    """Two walls in line with each other, no further apart than a wide opening. a, b: (at, low, high, body)"""
    gap = max(a[:, 1].min(), b[:, 1].min()) - min(a[:, 2].max(), b[:, 2].max())
    return gap < GAP and all(np.abs(b[:, 0] - at).min() < SAME / 2 for at in a[:, 0])


def _between(view: Way, chain: Chain, stops: list[Stop]) -> list[Stop] | None:
    """What a chain gets when it goes on to a wall: the wall, and all that stands before it."""
    first, last = chain.stops[0], chain.stops[-1]
    low, high = min(s.at for s in stops), max(s.at for s in stops)
    if high < first.at:
        a, b, end = low, first.at, first
    elif low > last.at:
        a, b, end = last.at, high, last
    else:
        return None
    extra = [s for f, _r in view.line(chain.across, True) for s in f if a - SAME < s.at < b + SAME]
    return in_order([end] + stops + extra)


def _bits(view: Way, chain: Chain) -> list[tuple]:
    """What each stretch of a chain says: from where to where, in which room, and where the line is. The room is None for
    a wall's thickness"""
    out = []
    for a, b in zip(chain.stops[:-1], chain.stops[1:]):
        place = shapely.Point((a.at + b.at) / 2, chain.across)
        room = next((n for n, shape in enumerate(view.shapes) if shape.contains(place)), None)
        thick = a.body is b.body and a.body is not None and not a.body.fixed
        out.append((a.at, b.at, None if thick else room, chain.across))
    return out


def _is_told(bit: tuple, told: list[tuple], others: list[Chain]) -> bool:
    """It stands in the same room already, or so near that one reads it there, as one figure or as a sum."""
    for t in told:
        if abs(bit[0] - t[0]) < SAME and abs(bit[1] - t[1]) < SAME and (bit[2] == t[2] or abs(bit[3] - t[3]) < NEAR):
            return True
    for chain in others:
        if abs(chain.across - bit[3]) < NEAR and all(any(abs(s.at - at) < SAME for s in chain.stops) for at in bit[:2]):
            return True
    return False


def there_already(view: Way, lines: list[np.ndarray]) -> list[Chain]:
    """Dimensions that somebody has drawn, as chains. lines: (N, 2) points each"""
    out = []
    for points in lines:
        step = points[-1] - points[0]
        if abs(step @ view.side) < 0.01 * max(float(np.linalg.norm(step)), 1e-9):
            stops = [Stop(float(at), None) for at in sorted(points @ view.way)]
            out.append(Chain(view.way, float(np.mean(points @ view.side)), stops, "THERE"))
    return out


def pruned(view: Way, those: list[Chain], there: list[Chain] = ()) -> list[Chain]:
    """Without what stands in another chain already."""
    out = list(those)
    for chain in sorted(those, key=lambda c: (c.kind != "ACROSS", len(c.stops))):
        others = [c for c in (*out, *there) if c is not chain]
        told = [b for other in others for b in _bits(view, other)]
        known = [_is_told(b, told, others) for b in _bits(view, chain)]
        if all(known):
            out.remove(chain)
            continue
        i, j = known.index(False), len(known) - 1 - known[::-1].index(False)
        first, last = _whole(chain.stops, i, -1), _whole(chain.stops, j + 1, 1)
        if i - first > 1 and all(known[first:i]):  # a wall with two rows of studs is told once
            first = i
        if last - j - 1 > 1 and all(known[j + 1 : last]):
            last = j + 1
        chain.stops = chain.stops[first : last + 1]
    return out


def aligned(those: list[Chain]) -> None:
    """Pieces beside each other on one line, where walls stand a little before each other."""
    todo = sorted((c for c in those if c.kind == "BESIDE"), key=lambda c: c.across)
    for i, one in enumerate(todo):
        for other in todo[i + 1 :]:
            if not 0.005 < abs(other.across - one.across) < 0.45:
                continue
            a, b = one.stops, other.stops
            if (
                a[-1].at <= b[0].at + SAME
                and b[0].at - a[-1].at < 3
                or b[-1].at <= a[0].at + SAME
                and a[0].at - b[-1].at < 3
            ):
                # away from the walls of both
                one.across = other.across = max(one.across, other.across, key=lambda c: one.up * c)


def anchored(view: Way, those: list[Chain]) -> None:
    """A chain that hangs on nothing fixed, nor on a wall that another chain has set out, goes on to the nearest that is."""
    for _round in range(len(those)):
        safe = {id(c) for c in those if any(s.body.fixed for s in c.stops)}
        grown = True
        while grown:
            known = {(id(s.body), round(s.at / SAME)) for c in those if id(c) in safe for s in c.stops}
            more = {
                id(c)
                for c in those
                if id(c) not in safe and any((id(s.body), round(s.at / SAME)) in known for s in c.stops)
            }
            safe |= more
            grown = bool(more)
        known = {(id(s.body), round(s.at / SAME)) for c in those if id(c) in safe for s in c.stops}
        best = None
        for chain in those:
            if id(chain) in safe:
                continue
            first, last = chain.stops[0].at, chain.stops[-1].at
            for found, _rooms in view.line(chain.across, True):
                for stop in found:
                    far = first - stop.at if stop.at < first else stop.at - last
                    if far < SAME or not (stop.body.fixed or (id(stop.body), round(stop.at / SAME)) in known):
                        continue
                    if (best is None or far < best[0]) and view.is_free(chain.across, *_gap(stop.at, first, last)):
                        best = far, chain, stop
        if best is None:
            return
        best[1].stops = in_order(best[1].stops + [best[2]])


def _gap(at: float, first: float, last: float) -> tuple[float, float]:
    return (at + 0.02, first - 0.02) if at < first else (last + 0.02, at - 0.02)


def settled(view: Way, those: list[Chain], between: float, there: list[Chain] = ()) -> None:
    """Lines that run along each other stand some way apart, and clear of the walls. between: metres"""
    for chain in sorted(those, key=lambda c: (c.kind == "BESIDE", len(c.stops))):
        low, high = chain.stops[0].at, chain.stops[-1].at
        rest = [
            c for c in (*those, *there) if c is not chain and c.stops[0].at < high + 0.1 and c.stops[-1].at > low - 0.1
        ]

        def worth(c: float) -> float:
            walls = min(view.clear(c, low + 0.05, high - 0.05), BEST)
            lines = min((abs(o.across - c) for o in rest), default=between)
            covered = 0.3 * min(view.over(c, low, high), 2.0)
            return 2 * min(lines / between, 1.0) + walls / BEST - abs(c - chain.across) * 0.1 - covered

        best = worth(chain.across), chain.across
        if best[0] > 2.95:
            continue
        for step in range(1, 31):
            for c in (chain.across + step * 0.1, chain.across - step * 0.1):
                if worth(c) > best[0] + 0.05 and _same_chain(view, chain, c):
                    best = worth(c), c
        chain.across = best[1]


def _same_chain(view: Way, chain: Chain, c: float) -> bool:
    """A line at c says the same as the chain: every stretch is in the room it was in, and no other wall is between."""
    if chain.kind == "BESIDE" and not 0.25 < (c - chain.across) * chain.up + BESIDE < 1.2:
        return False
    for a, b in zip(chain.stops[:-1], chain.stops[1:]):
        if a.body is b.body and not a.body.fixed:
            continue
        x = (a.at + b.at) / 2
        if view.room_at(x, c) != view.room_at(x, chain.across):
            return False
        if b.at - a.at > 0.1 and not view.is_free(c, a.at + 0.04, b.at - 0.04):
            return False
    if chain.kind != "BESIDE":  # its walls must still stand there
        for stop in chain.stops:
            near = view.faces if not stop.body.fixed else view.outline
            past = 0.02 if stop.body.fixed else PAST
            near = near[(np.abs(near[:, 0] - stop.at) < 0.007) & (near[:, 1] < c + past) & (near[:, 2] > c - past)]
            if not len(near) and not (stop.body.fixed and view.is_filled(stop.at, c)):
                return False
    return True


# ---------------------------------------------------------------- all of it


def chains(
    bodies: list[Body],
    rooms: list[Room],
    filled: list[np.ndarray] = (),
    between: float = LINES,
    drawn: list[np.ndarray] = (),
    lengths: bool = True,
    doors: bool = True,
    fittings: list[np.ndarray] = (),
) -> list[Chain]:
    """filled: pieces of the doors and windows. between: metres from one line to the next, which depends on the scale.
    drawn: points of dimensions that are there and stay. lengths: across the rooms. doors: beside partitions.
    fittings: (4, 2, 2) the outline of each, where lines are rather not put"""
    angles = directions(bodies, rooms)
    which_room = [_main(ring_of(r.shape), angles) for r in rooms]
    which_wall = [_main(b.faces, angles) if not b.fixed and len(b.faces) else -1 for b in bodies]
    none = np.zeros((0, 2, 2))
    walls = np.concatenate([none, *(b.outline for b in bodies)])
    shut = [closed(r.shape, walls, np.concatenate([none, *filled])) for r in rooms]
    out = []
    for k, angle in enumerate(angles):
        own = {n for n, i in enumerate(which_room) if i == k}
        mine = {n for n, i in enumerate(which_wall) if i == k}
        way = _vector(angle)
        ways = [Way(u, bodies, rooms, filled, own, mine, shut, fittings) for u in (way, np.array((-way[1], way[0])))]
        for view, other in zip(ways, ways[::-1]):
            out += _one_way(view, other, between, drawn, lengths, doors)
    return out


def _one_way(view: Way, other: Way, between: float, drawn, lengths: bool, doors: bool) -> list[Chain]:
    turned = float(np.sign(other.way @ view.side))
    free_ends = [(n, at * turned, int(points * turned)) for n, at, points in facing(other)]
    inside = shapely.union_all(view.shapes).buffer(0.2)
    those = []
    there = there_already(view, drawn)
    for run in runs(view) if doors else ():
        sides = []
        for up in (1, -1):
            found = [
                x
                for x in beside(view, run, up, free_ends)
                if inside.contains(shapely.Point((x.stops[0].at + x.stops[-1].at) / 2, x.across))
            ]
            for x in found:
                x.up = up
            if found:
                sides.append((found[0].crossed, -sum(len(x.stops) for x in found), found))
        if sides:
            those += min(sides, key=lambda f: f[:2])[2]
    aligned(those)
    if lengths:
        those = completed(view, across(view) + those)
    those = pruned(view, those, there)
    those = [c for c in those if c.kind == "BESIDE" or len({id(s.body) for s in c.stops}) > 1]  # no lone thickness
    anchored(view, those)
    settled(view, those, between, there)
    return those
