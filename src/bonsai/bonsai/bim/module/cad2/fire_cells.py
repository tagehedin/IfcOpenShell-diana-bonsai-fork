# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Fire compartment boundaries in linked walls (fork, 2027-01-02).

An architect's walls carry their own fire class (fire_lines.py). The concrete walls between the flats stand in the
structural engineer's linked file, which says nothing about compartments. The rooms do: where a linked wall stands
between two flats, or between a flat, a stairwell and a walkway, a boundary runs along its middle. It gets the class that the
project's own boundary walls in the same drawing have; without any of those nothing is drawn."""

from __future__ import annotations

import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.rooms.rooms_core import is_outdoor

from . import fire_lines, room_lines

NEAR, APART = 0.05, 0.75  # m between two rooms with one wall between them
SAME_LINE = 0.10  # m: linings make one room a little narrower than the next
GAP = 0.6  # m between two stretches of the same boundary: a partition that meets the wall
SHORT = 0.15  # m
RUN = 3.0  # m that a boundary goes on in the same wall, past one boundary to the next


def cell_of(space) -> tuple | None:
    """Which compartment a room belongs to, as far as it is certain. None: nobody knows."""
    from bonsai.bim.module.fire_check import compartments as c
    from bonsai.bim.module.fire_check import read

    if home := read.home_of(space):
        return "home", home.id()
    text = c.plain(" ".join(t for t in (space.Name, space.LongName) if t))
    if c.STAIR_WORDS.search(text) or c.LIFT_WORDS.search(text):
        return ("stairwell",)
    if c.ROUTE_WORDS.search(text):  # a walkway or corridor outside the stairwell, which is a compartment of its own
        return ("escape",)
    if c.GARAGE_WORDS.search(text):
        return ("garage",)
    return None


def _edges(point, normal) -> tuple[np.ndarray, np.ndarray, list, list]:
    """The sides of the rooms that the plan cuts: (from, to) (N, 2, 2), which way is out (N, 2), their compartments; and
    the rooms as [(outline, compartment)]."""
    import shapely

    sides, cells, rooms = [], [], []
    for space in tool.Ifc.get().by_type("IfcSpace"):
        obj = tool.Ifc.get_object(space)
        if obj is None or (cell := cell_of(space)) is None or (is_outdoor(space) and cell != ("escape",)):
            continue
        for part in room_lines.outline_at(obj, point, normal):
            ring = np.asarray(shapely.geometry.polygon.orient(part.simplify(0.002)).exterior.coords)[:, :2]
            new = np.stack((ring[:-1], ring[1:]), axis=1)
            new = new[np.linalg.norm(new[:, 1] - new[:, 0], axis=1) > 0.05]
            sides.append(new)
            rooms.append((part, cell))
            cells += [cell] * len(new)
    if not sides:
        return np.zeros((0, 2, 2)), np.zeros((0, 2)), [], []
    sides = np.concatenate(sides)
    way = sides[:, 1] - sides[:, 0]
    way /= np.linalg.norm(way, axis=1)[:, None]
    return sides, np.column_stack((way[:, 1], -way[:, 0])), cells, rooms


def between(sides: np.ndarray, out: np.ndarray, cells: list) -> list[np.ndarray]:
    """Lines (2, 2) halfway between rooms of different compartments that face each other through a wall."""
    found: dict[tuple, list] = {}
    for i, cell in enumerate(cells):
        d = (sides[i + 1 :].mean(axis=1) - sides[i, 0]) @ out[i]
        for j in np.flatnonzero((out[i + 1 :] @ out[i] < -0.9998) & (d > NEAR) & (d < APART)) + i + 1:
            if cells[j] == cell:
                continue
            way = np.array((-out[i][1], out[i][0]))
            a, b = np.sort((sides[i] - sides[i, 0]) @ way), np.sort((sides[j] - sides[i, 0]) @ way)
            low, high = max(a[0], b[0]), min(a[1], b[1])
            if high - low < 0.02:
                continue
            middle = sides[i, 0] + out[i] * ((sides[j].mean(axis=0) - sides[i, 0]) @ out[i]) / 2
            if way[0] < -1e-6 or abs(way[0]) <= 1e-6 and way[1] < 0:  # one direction for both sides of a line
                way, low, high = -way, -high, -low
            across = np.array((-way[1], way[0]))
            key = tuple(sorted((str(cell), str(cells[j]))))
            start = middle @ way
            found.setdefault(key, []).append((way, middle @ across, start + low, start + high))
    lines = []
    for parts in found.values():
        while parts:
            way, at, low, high = max(parts, key=lambda p: p[3] - p[2])
            across = np.array((-way[1], way[0]))
            grown = True
            parts = [p for p in parts if not (p[0] is way and p[1] == at)]
            while grown:
                grown = False
                for p in list(parts):
                    if abs(p[0] @ across) < 0.005 and abs(p[1] - at) < SAME_LINE and p[2] < high + GAP and p[3] > low - GAP:  # fmt: skip
                        low, high, grown = min(low, p[2]), max(high, p[3]), True
                        parts = [q for q in parts if q is not p]
            if high - low > SHORT:
                lines.append(np.array([way * low + across * at, way * high + across * at]))
    return lines


def _in_the_wall(line: np.ndarray, walls) -> np.ndarray | None:
    """The line moved to the middle of the linked wall it runs in, or None when it does not run in one."""
    import shapely

    way = line[1] - line[0]
    length = float(np.linalg.norm(way))
    way = way / length
    across = np.array((-way[1], way[0]))
    at = line[0] + way * np.linspace(0.05, length - 0.05, max(int(length / 0.25), 3))[:, None]
    rays = shapely.linestrings(np.stack((at - across * APART / 2, at + across * APART / 2), axis=1))
    middles = []
    for p, hit in zip(at, shapely.intersection(rays, walls)):
        parts = [g for g in shapely.get_parts(hit) if g.length > 0.05]
        if parts:
            ends = np.asarray(min(parts, key=lambda g: g.distance(shapely.Point(p))).coords)
            middles.append(float((ends.mean(axis=0) - p) @ across))
    if len(middles) < 0.4 * len(at):  # doors are holes in it
        return None
    return line + across * float(np.median(middles))


def _without(line: np.ndarray, others: np.ndarray) -> list[np.ndarray]:
    """What is left of the line where no other boundary is drawn already."""
    way = line[1] - line[0]
    length = float(np.linalg.norm(way))
    way = way / length
    across = np.array((-way[1], way[0]))
    free = [(0.0, length)]
    for a, b in others:
        s, t = (a - line[0]) @ way, (b - line[0]) @ way
        if max(abs((a - line[0]) @ across), abs((b - line[0]) @ across)) > 0.25:
            continue
        low, high = min(s, t), max(s, t)
        free = [(x, y) for u, v in free for x, y in ((u, min(v, low)), (max(u, high), v)) if y - x > SHORT]
    return [np.array([line[0] + way * x, line[0] + way * y]) for x, y in free]


def _run_on(line: np.ndarray, others: list, walls, rooms: list) -> np.ndarray:
    """The line with its ends moved on to the next boundary, where the same wall goes on all the way there and does not
    stand inside one compartment: the wall between two flats that becomes the wall towards an open gallery, which is
    no room in the model."""
    import shapely

    line = line.copy()
    for end, start in ((1, 0), (0, 1)):
        p = line[end]
        way = (p - line[start]) / np.linalg.norm(p - line[start])
        across = np.array((-way[1], way[0]))
        reach = 0.0
        for a, b in others:
            at = fire_lines.meeting(p, way, a, b, RUN)
            if at is None and max(abs((a - p) @ across), abs((b - p) @ across)) < 0.05:  # the same line, past a shaft
                at = min((a - p) @ way, (b - p) @ way)
                at = at if 0 < at < RUN else None
            if at is None or at < fire_lines.CORNER or at <= reach:
                continue
            if shapely.LineString([p, p + way * at]).intersection(walls).length < 0.98 * (at - 0.2):
                continue
            inside = False
            for part in (0.25, 0.5, 0.75):
                q = p + way * at * part
                near = [{c for o, c in rooms if o.distance(shapely.Point(q + across * s)) < 0.1} for s in (0.3, -0.3)]
                inside = inside or bool(near[0] & near[1])
            if not inside:
                reach = at
        line[end] = p + way * reach
    return line


def add_borders(result: dict, linked_cuts: list, point, normal) -> None:
    """Adds the boundaries in linked walls to a plan's lines: {layer key: points (N, 3)}."""
    keys = [k for k in result if fire_lines.ei_of_key(k)]
    if not keys or not linked_cuts or normal[2] > -0.99 or tool.Ifc.get() is None:
        return
    lengths = {k: np.linalg.norm(np.diff(result[k].reshape(-1, 2, 3), axis=1), axis=2).sum() for k in keys}
    key = max(keys, key=lengths.get)
    z = float(result[key][0][2])
    cuts = np.concatenate(linked_cuts).reshape(-1, 2, 3)[:, :, :2]
    cuts = cuts[np.linalg.norm(cuts[:, 1] - cuts[:, 0], axis=1) > 1e-4]
    walls = fire_lines.solid(cuts)
    if walls.is_empty:
        return
    there = np.concatenate([result[k].reshape(-1, 2, 3)[:, :, :2] for k in keys])
    sides, out, cells, rooms = _edges(point, normal)
    lines = [line for raw in between(sides, out, cells) if (line := _in_the_wall(raw, walls)) is not None]
    new = []
    for i, line in enumerate(lines):
        line = _run_on(line, [*there, *lines[:i], *lines[i + 1 :]], walls, rooms)
        new += _without(line, [*there, *new])  # two rooms beside each other give the same line twice
    if new:
        flat = np.concatenate(new)
        more = np.column_stack((flat, np.full(len(flat), z))).astype(np.float32)
        result[key] = np.concatenate((result[key].reshape(-1, 3), more))
