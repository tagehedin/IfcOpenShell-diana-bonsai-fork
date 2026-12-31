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
"""Does a railing keep the Swedish building rules? (fork, 2026-12-31)

BFS 2024:9, chapter 2, §§ 10-13: the rules on safety in use that replaced BBR on 1 July 2025 (alone since 1 July 2026).
They name no height for a railing and no length for a handrail past a stair; there the numbers of BBR 8:232 are used,
and the text says so. What is measured is the finished shape, seen from the side, so any mix of parts is judged alike.
No Blender here. What cannot be measured (strength, the drop, what stands beside the railing) is said in ABOUT."""

from __future__ import annotations

import functools
import json
import math
from typing import NamedTuple

import numpy as np

from . import logic

OPENING = 100.0  # § 11, 2 and 4
FOOT = 50.0  # § 11, 3
CLIMB = 800.0  # § 11, 1
HEAD = (110.0, 230.0)  # § 11, 5
HEIGHT, HEIGHT_STAIR = 1100.0, 900.0  # BBR 8:2321
PAST = 300.0  # BBR 8:2322
GRIP = 60.0  # our own: wider than this is hard to hold on to
TOE = 30.0  # our own: a hole or a ledge smaller than this gives no foothold
ROW = 5.0  # mm between the lines that are looked along
SLACK = 0.6

LAW, OLD, OWN = "BFS 2024:9", "BBR", "our own limit"
ABOUT = (
    "Measured by Boverket's BFS 2024:9, chapter 2, 10-13 §§, where children under six may be. Heights are from BBR: the new "
    "rules name none. Not measured: strength, what one can climb beside it, gaps to walls, glass (laminated, 30 §)"
)


class Fault(NamedTuple):
    short: str  # a few words
    text: str  # what is wrong, with numbers, and what is allowed
    source: str


def check(design: dict, line: dict | None = None, extended: tuple = ()) -> list[Fault]:
    """What is wrong, the worst first. Without a line: a level railing and one on a stair are not known, so level only.
    `extended`: ends of handrails that go on in a piece of their own (START, END)."""
    return list(_check(json.dumps(design, sort_keys=True), json.dumps(line, sort_keys=True), tuple(extended)))


@functools.lru_cache(maxsize=256)
def _check(design_text: str, line_text: str, extended: tuple) -> tuple:
    design, line = logic.complete(json.loads(design_text)), json.loads(line_text)
    out: dict = {}
    for fault in _faults(design, line, extended):
        out.setdefault(fault.short, fault)  # the same fault in several places is said once
    return tuple(out.values())


def is_guard(design: dict) -> bool:
    return bool(design["posts"]["on"] or design["rails"] or design["infill"]["kind"] != "NONE")


def _faults(design, line, extended):
    kinds, whole = _kinds(line), None
    if line is not None:
        whole = logic.Railing(design, line)
    if is_guard(design):
        said = set()
        for slope, step in kinds:
            for fault in _guard(design, slope, step, line):
                said.add(fault.short)
                yield fault
        for g in whole.gates if whole is not None else ():
            leaf = whole.leaf((g["to"] - g["from"]) / (2 if g["double"] else 1), g["under"])
            for fault in _guard(dict(leaf, edge=design["edge"]), 0.0, None, line):  # the profile goes on under it
                if fault.short not in said:
                    yield Fault(f"Gate: {fault.short.lower()}", f"The gate: {fault.text}", fault.source)
    if whole is not None and any(step or abs(slope) > 0.02 for slope, step in kinds):
        yield from _holding(design, whole, extended)


def _kinds(line) -> list:
    """The different sides: (slope, step)."""
    if line is None:
        return [(0.0, None)]
    own = logic.Line(logic.drawn_path(logic.complete_line(line)))
    found = {}
    for i in range(own.n):
        step = own.steps[i] if i < len(own.steps) else None
        slope = abs(own.slopes[i])
        found.setdefault((round(slope, 2), bool(step)), (slope, [*step[:2]] if step else None))
    return [found[k] for k in sorted(found)]


# ---------------------------------------------------------------- seen from the side


class Seen:
    """One bay from the side: x along it, y above the line. On a stair everything is pushed down by the slope, so the
    line along the front edges of the steps is level."""

    def __init__(self, design, slope, step):
        posts = design["posts"]
        length = min(posts["spacing"], 2500.0) + posts["width"] if posts["on"] else 2000.0
        length = max(length, 600.0)
        line = {"path": [[0, 0, 0], [length, 0, length * slope]], "steps": [step]}
        made = logic.Railing(design, line)
        self.length, self.railing = length, made
        roles = ("POST", "RAIL", "INFILL", "FIXING")
        parts = [self._triangles(p, slope) for p in made.pieces if p.role in roles]
        self.shape = np.concatenate(parts) if parts else np.zeros((0, 3, 2))
        lower = [self._triangles(p, slope) for p in made.pieces if p.role in roles[1:]]
        self.filling = np.concatenate(lower) if lower else np.zeros((0, 3, 2))
        ends = self.filling if len(self.filling) else self.shape  # posts may stand higher
        self.top = float(ends[:, :, 1].max()) if len(ends) else 0.0
        posts = [self._triangles(p, slope) for p in made.pieces if p.role == "POST"]
        self.posts = np.concatenate(posts) if posts else np.zeros((0, 3, 2))
        self.rows = np.arange(ROW / 2, max(self.top, ROW), ROW)
        self.solid = _across(self.shape, self.rows, 0)  # for every row the solid parts along it

    @staticmethod
    def _triangles(piece, slope) -> np.ndarray:
        points, faces = piece.mesh()
        flat = np.array([(p[0], p[2] - slope * p[0]) for p in points], dtype=float)
        return flat[np.array([(f[0], f[i], f[i + 1]) for f in faces for i in range(1, len(f) - 1)])]


def _across(triangles, at, axis) -> list[np.ndarray]:
    """For every value in `at` the parts (from, to) of that line that the triangles cover, joined."""
    if not len(triangles):
        return [np.zeros((0, 2)) for _ in at]
    along, over = triangles[:, :, axis], triangles[:, :, 1 - axis]
    low, high = over.min(axis=1), over.max(axis=1)
    order = np.argsort(low)
    along, over, low, high = along[order], over[order], low[order], high[order]
    out = []
    for value in at:
        n = np.searchsorted(low, value, side="right")
        hit = np.flatnonzero(high[:n] >= value)
        a, o = along[hit], over[hit]
        start, end = np.full(len(hit), np.inf), np.full(len(hit), -np.inf)
        for i in range(3):
            j = (i + 1) % 3
            rise = o[:, j] - o[:, i]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (value - o[:, i]) / rise
                x = a[:, i] + (a[:, j] - a[:, i]) * t
            crosses = (np.abs(rise) > 1e-9) & (t >= 0) & (t <= 1)
            start = np.where(crosses, np.minimum(start, x), start)
            end = np.where(crosses, np.maximum(end, x), end)
        fine = end >= start
        out.append(_join(np.column_stack((start[fine], end[fine]))))
    return out


def _join(parts: np.ndarray) -> np.ndarray:
    """Overlapping parts become one."""
    if len(parts) < 2:
        return parts
    parts = parts[np.argsort(parts[:, 0])]
    ends = np.maximum.accumulate(parts[:, 1])
    new = np.concatenate(([True], parts[1:, 0] > ends[:-1] + 0.05))
    first = np.flatnonzero(new)
    return np.column_stack((parts[first, 0], ends[np.append(first[1:] - 1, len(parts) - 1)]))


def _gaps(solid: np.ndarray, low: float, high: float) -> list[tuple[float, float]]:
    out, at = [], low
    for a, b in solid:
        if a > at:
            out.append((at, min(a, high)))
        at = max(at, b)
        if at >= high:
            return out
    return [*out, (at, high)] if at < high else out


def _openings(seen: Seen) -> list[tuple[float, float, float, float]]:
    """Holes a cube with sides a little over 100 mm goes through: (from, to, lower end, upper end)."""
    n, found = math.floor(OPENING / ROW) + 1, []  # so many rows are more than 100 mm
    for k in range(len(seen.rows) - n + 1):
        solid = _join(np.concatenate(seen.solid[k : k + n]))
        for a, b in _gaps(solid, 0.0, seen.length):
            if b - a > OPENING + SLACK:
                found.append((a, b, seen.rows[k] - ROW / 2, seen.rows[k + n - 1] + ROW / 2))
    holes: list = []
    for a, b, low, high in found:  # one above the other: the same hole
        for hole in holes:
            if a < hole[1] and b > hole[0] and low <= hole[3]:
                hole[0], hole[1], hole[3] = min(hole[0], a), max(hole[1], b), high
                break
        else:
            holes.append([a, b, low, high])
    return [tuple(h) for h in holes]


def _footholds(seen: Seen) -> list[float]:
    """Heights where there is something level enough to stand on, with room for a toe above it."""
    step = 10.0
    columns = np.arange(step / 2, seen.length, step)
    before, out = {}, []
    for solid in _across(seen.shape, columns, 1):
        now = {}
        ends = [*solid[1:, 0], math.inf] if len(solid) else []
        for (_low, top), above in zip(solid, ends):
            if above - top < TOE or top < 5:
                continue
            near = [(z, run) for z, run in before.items() if abs(z - top) <= step]
            now[float(top)] = max((run for _z, run in near), default=0) + 1
            if now[float(top)] * step >= TOE:
                out.append(float(top))
        before = now
    return sorted(set(round(z) for z in out))


def _ledges(design: dict) -> list[float]:
    """What sticks out on the inner side of a filling one cannot see through, or in front of the whole."""
    f, out = design["infill"], []
    if f["kind"] in logic.PANELS:
        face = f["offset"] + f["thickness"] / 2
        out += [r["top"] for r in design["rails"] if r["offset"] + r["width"] / 2 - face >= 10]
    return out + [h["top"] for h in design["handrails"]]


# ---------------------------------------------------------------- the rules


def _guard(design, slope, step, line):
    try:
        seen = Seen(design, slope, step)
    except logic.RailingError:
        return
    stair = slope > 0.02
    where = " on the stair" if stair else ""
    need = HEIGHT_STAIR if stair else HEIGHT
    if seen.top < need - SLACK:
        yield Fault(
            f"Too low{where}",
            f"{seen.top:.0f} mm high{where}: at least {need:.0f}"
            + ("" if stair else f" ({HEIGHT_STAIR:.0f} on a stair)"),
            f"{OLD} 8:2321; {LAW} 2:11 names no height",
        )
    if not design["children"]:
        return
    front = 0.0
    holds = sorted({*_footholds(seen), *(z for z in _ledges(design) if z > 0)})
    marks = [0.0, *[z for z in holds if z < seen.top - 1], seen.top]
    free, front = max((b - a, b) for a, b in zip(marks, marks[1:]))
    if free < CLIMB - SLACK and seen.top >= CLIMB:
        at = ", ".join(f"{z:.0f}" for z in marks[1:-1][:4]) + (" ..." if len(marks) > 6 else "")
        yield Fault(
            "Can be climbed",
            f"There are footholds {at} mm up: {CLIMB:.0f} mm of the height has to be without, now {free:.0f}",
            f"{LAW} 2:11, 1",
        )
    said = set()
    for a, b, low, high in _openings(seen):
        wide, tall = b - a, high - low
        if wide <= tall:
            if "wide" not in said:
                said.add("wide")
                yield Fault(
                    "Opening too wide", f"An opening is {wide:.0f} mm wide: at most {OPENING:.0f}", f"{LAW} 2:11, 2"
                )
        elif low >= CLIMB - SLACK and free >= CLIMB - SLACK:
            if HEAD[0] - ROW <= tall <= HEAD[1] and "head" not in said:
                said.add("head")
                yield Fault(
                    "A head can get stuck",
                    f"An opening {tall:.0f} mm high under the rail: not between {HEAD[0]:.0f} and {HEAD[1]:.0f}",
                    f"{LAW} 2:11, 5",
                )
        elif "through" not in said:
            said.add("through")
            yield Fault(
                "A child can fall through",
                f"An opening is {wide:.0f} x {tall:.0f} mm: at most {OPENING:.0f}",
                f"{LAW} 2:11",
            )
    f = design["infill"]
    if f["kind"] in ("BALUSTERS", "SCROLLS") and "wide" not in said and f["gap"] > OPENING + SLACK:
        yield Fault(
            "Opening too wide", f"Openings may become {f['gap']:.0f} mm wide: at most {OPENING:.0f}", f"{LAW} 2:11, 2"
        )
    gap = _below(design, seen, line)
    if gap > FOOT + SLACK:
        under = "the front edges of the steps" if stair else "the floor"
        yield Fault(
            "Too far from the " + ("steps" if stair else "floor"),
            f"{gap:.0f} mm between the railing and {under}: at most {FOOT:.0f}",
            f"{LAW} 2:11, 3",
        )


def gate_gap(design: dict, line: dict) -> float:
    """The largest gap under the first gate of a level line."""
    whole = logic.Railing(design, line)
    g = whole.gates[0]
    leaf = dict(whole.leaf(g["to"] - g["from"], g["under"]), edge=design["edge"])
    return _below(leaf, Seen(leaf, 0.0, None), line)


def _below(design, seen: Seen, line) -> float:
    """The largest gap between the floor and what fills the railing. Outside the edge of the floor: slantwise."""
    if not len(seen.filling):
        return 0.0
    columns = np.arange(10.0, seen.length - 5, 10.0)
    lowest = np.array([s[0, 0] if len(s) else math.inf for s in _across(seen.filling, columns, 1)])
    behind = np.array([len(s) > 0 for s in _across(seen.posts, columns, 1)])
    reach = 7  # columns on each side: bars stand up to 100 mm apart
    padded = np.pad(lowest, reach, constant_values=math.inf)
    near = np.array([padded[i : i + 2 * reach + 1].min() for i in range(len(lowest))])
    near = near[np.isfinite(near) & ~behind]
    if not len(near):
        return 0.0
    up = max(float(near.max()), 0.0)
    made, f = seen.railing, design["infill"]
    deep = f["thickness"] if f["kind"] in logic.PANELS else f["depth"]
    across = made.d["offset"] + f["offset"] + (line or {}).get("offset", 0.0) * (-1 if (line or {}).get("flip") else 1)
    outside = -(across + deep / 2)
    if outside <= 0:
        return up
    e = design["edge"]
    if e["on"] and e["below"] <= FOOT:  # the profile fills some of the way
        _height, width, _web, _flange = made.profile()
        covered = e["gap"] + width
        beside = max(e["gap"], outside - covered)
        return max(math.hypot(outside - covered, up + e["below"]) if outside > covered else up, beside)
    return math.hypot(outside, up)


def _holding(design, whole, extended):
    """Handrails of a stair."""
    bar = (design["handrails"] or [None])[0]
    if bar is None:
        top = whole.rails[0] if whole.rails else None
        if top is None or top["width"] > GRIP:
            why = f"the top rail is {top['width']:.0f} mm wide" if top else "there is no rail"
            yield Fault("No handrail", f"Nothing to hold on to on the stair: {why}", f"{LAW} 2:12-13; width: {OWN}")
            return
        bar = top
    line, short = whole.line, []
    for end, i in (("START", 0), ("END", line.n - 1)):
        if abs(line.slopes[i]) <= 0.02 or end in extended:
            continue
        if bar.get("extend", 0.0) < PAST - SLACK:
            short.append("start" if end == "START" else "end")
    if short:
        yield Fault(
            "Handrail too short",
            f"It does not go past the stair at the {' and '.join(short)}: {PAST:.0f} mm",
            f"{LAW} 2:13, 3; {PAST:.0f} from {OLD} 8:2322",
        )
