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
"""What is written on the plan and the views of a room, and where (fork, Martin 2027-01-02; the look is that of the
office's own sheets A-46-4-401 and 402). No bpy.

Everything here is in millimetres on paper, from the lower left corner of the room, y up. In the plan: the room's width
over it and its depth to the left, and the middle of each basin and toilet from the wall. In a view: how high what hangs
on the wall hangs, how far it is from the corner, and the letters of everything that stands at that wall, on it when
there is room and else above it with a line. A row of cabinets is drawn as on A-46-4-201: the widths in a chain over and
under it with the letters in rings outside them, and the heights beside it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

TEXT = 2.5
DIM = 5.0  # between two rows of dimensions
FIRST = 1.8  # from the edge of a plan's lines to its first row of dimensions
UNDER = 4.7  # from the floor to the dimensions under it
WIDE = 4.4  # what an upright dimension takes up to the left of its line
LARGE = 7.5  # so high that its letters stand on it
RING = 3.5  # radius
FULL = (RING + 0.1) * 2  # from ring to ring at least
NARROW = 6.0  # mm on paper: a dimension that has no room for its figure
SMALL = 400.0  # mm in the building: what is wider gets no dimension to its middle in a view


@dataclass
class Thing:
    code: str
    box: tuple[float, float, float, float]  # x0, y0, x1, y1
    level: float | None = None  # how high it hangs: the y that is dimensioned; None when it stands on the floor
    in_plan: bool = False  # its place along the wall is dimensioned in the plan
    wide: float = 0.0  # mm in the building
    what: object = None  # what the dimension measures
    part: str = ""  # of a row of cabinets: BASE, WALL, TALL or WORKTOP
    round: bool = False  # a toilet, a basin: no flat side for letters

    @property
    def middle(self) -> float:
        return (self.box[0] + self.box[2]) / 2


@dataclass
class Note:
    # DIMENSION, TEXT, LEADER, RING, in a plan MARK or DOOR, in a section LEVEL or HEIGHT, LINE, and round an object
    # SECTION (a line from above to below is looked at from the left), VIEW and AXIS
    kind: str
    points: list[tuple[float, float]]  # a text's middle, then where its line goes; or what a dimension measures
    text: str = ""
    measures: list = field(default_factory=list)  # what each point of a dimension is on, or None
    turned: float = 0.0  # degrees
    name: str = (
        ""  # what it is, when what it measures or says doesn't tell; the text of a dimension replaces its figure
    )
    before: str = ""  # of a dimension: written before its figure
    storey: object = None  # of a level
    align: str = "center"  # of a text: what of it stands at its point
    pen: str = "thin"  # of a LINE: a class in the style sheet

    def box(self, measure: Callable) -> tuple[float, float, float, float]:
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        if self.kind == "DIMENSION":
            level = max(ys) - min(ys) < max(xs) - min(xs)
            over = (2.5, 1.5, 2.5, WIDE) if level else (WIDE, 2.0, 1.2, 2.0)
        elif self.kind == "LEVEL":  # its outer end first
            over = (0.0, 0.5, 0.0, 7.0)
        elif self.kind == "HEIGHT":
            over = (1.5, 0.5, max(8.8, measure(self.text) - 1.0), 8.5)
        elif self.kind == "LINE":
            over = (0.1, 0.1, 0.1, 0.1)
        elif self.kind == "SECTION":  # its arrows on one side and its words on the other
            over = (15.0, 2.0, measure(self.text) + 2.5, 4.0)
        elif self.kind == "AXIS":  # its ring at the left or at the top
            over = (12.5, 6.2, 0.2, 6.2) if ys[0] == ys[-1] else (6.2, 0.2, 6.2, 12.5)
        elif self.kind == "VIEW":
            over = (7.5, 5.0, 7.5, 7.5)
        elif self.kind == "RING":
            over = (RING, RING, RING, RING)
        else:
            half, high = measure(self.text) / 2 + 0.6, TEXT / 2 + 0.6
            over = (high, half, high, half) if abs(self.turned) > 45 else (half, high, half, high)
            if self.align == "middle-left":
                over = (0.1, high, 2 * half, high)
            xs, ys = xs[:1], ys[:1]
        return min(xs) - over[0], min(ys) - over[1], max(xs) + over[2], max(ys) + over[3]


def _shared(a: tuple, b: tuple) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _around(boxes: list[tuple]) -> tuple:
    return min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)


def plan_notes(size: tuple[float, float], crop: tuple, things: dict[str, list[Thing]]) -> list[Note]:
    """crop: (x0, y0, x1, y1) of the plan's lines. things: {side: what has its middle dimensioned on that side, with
    its place along the side as the middle of its box: to the right on A and C, up on B and D}."""
    w, h = size
    out = []
    for side in "ABCD":
        level = side in "AC"
        far = {"A": crop[3], "B": crop[2], "C": crop[1], "D": crop[0]}[side]
        away = 1.0 if side in "AB" else -1.0
        # the texts stand over the line, so to the left of an upright one: a row under or right of the plan needs room
        row = far + away * (FIRST if side == "A" else FIRST + 0.7 if side == "D" else FIRST + WIDE - 1.0)
        mine = sorted(things.get(side, ()), key=lambda t: t.middle if level else -t.middle)
        rows = []
        if mine:
            start = 0.0 if level else h
            rows.append(([start, *(t.middle for t in mine)], [None, *(t.what for t in mine)]))
        if side in "AD":
            rows.append(([0.0, w] if level else [h, 0.0], [None, None]))
        for places, measures in rows:
            if not level:  # from below and up, so that it is read from the right
                places, measures = places[::-1], measures[::-1]
            points = [(p, row) if level else (row, p) for p in places]
            out.append(Note("DIMENSION", points, measures=measures))
            row += away * DIM
    return out


def _apart(places: list[float], least: float) -> list[float]:
    """The same places in the same order, moved no more than needed to stand at least so far from each other."""
    groups: list[list[float]] = []  # [sum of where the first of the group wants to be, how many]
    for i, p in enumerate(places):
        groups.append([p - i * least, 1])
        while len(groups) > 1 and groups[-2][0] / groups[-2][1] > groups[-1][0] / groups[-1][1]:
            last = groups.pop()
            groups[-1] = [groups[-1][0] + last[0], groups[-1][1] + last[1]]
    firsts = [g[0] / g[1] for g in groups for _ in range(g[1])]
    return [f + i * least for i, f in enumerate(firsts)]


def _edges(things: list[Thing], axis: int) -> list[float]:
    """Where they begin and end, from the left or from below; what is nearer than 5 mm in the building is one place."""
    out: list[float] = []
    for v in sorted(v for t in things for v in (t.box[axis], t.box[axis + 2])):
        if not out or v - out[-1] > 0.1:
            out.append(v)
    return out


def cabinet_notes(size: tuple[float, float], things: list[Thing], under: float) -> tuple[list[Note], list[Thing]]:
    """(what is written round a row of cabinets, which things have got their letters and heights by that). under: from
    the floor to the chain below it."""
    w, h = size
    row = [t for t in things if t.part]
    if sum(t.part != "WORKTOP" for t in row) < 2 or all(t.part == "WALL" for t in row):
        return [], []
    tall = [t for t in row if t.part == "TALL"]
    base = [t for t in row if t.part == "BASE"]
    shared = lambda a, b: min(a.box[2], b.box[2]) - max(a.box[0], b.box[0])
    hung = [t for t in row if t.part == "WALL"]
    over = [t for t in hung if any(shared(t, o) > 0.5 * (t.box[2] - t.box[0]) for o in tall)]
    hung = [t for t in hung if t not in over]
    notes = []

    def level(places: list[float], y: float) -> None:
        # from the nearer wall, so that it says where the row stands
        ends = [p for p in (0.0, w) if min(abs(p - places[0]), abs(p - places[-1])) > 0.1]
        if len(ends) == 2:
            places = sorted([*places, min(ends, key=lambda p: min(abs(p - places[0]), abs(p - places[-1])))])
        notes.append(Note("DIMENSION", [(p, y) for p in places], measures=[None] * len(places)))

    for group, chain, rings in (
        ([*hung, *tall], h + FIRST + 1.2, h + FIRST + 1.2 + WIDE + 0.8 + RING),
        (base, -under, -under - 2.0 - RING),
    ):
        if not group:
            continue
        edges = _edges([*group, *tall], 0)
        level(edges, chain)
        if group is base and any(b - a < NARROW for a, b in zip(edges, edges[1:])):
            rings -= 4.0  # the figure of a narrow one stands under the line
        marked = sorted((t for t in group if t.code), key=lambda t: t.middle)
        for t, x in zip(marked, _apart([t.middle for t in marked], FULL)):
            notes.append(Note("RING", [(x, rings)], t.code, [t.what]))
    # the heights beside it, on the side that is nearer, close to it where nothing stands
    levels = [0.0]
    worktops = [t for t in row if t.part == "WORKTOP"] or base
    tops = [max(t.box[3] for t in worktops)] if worktops else []
    wall_edges = [v for t in (*hung, *over) for v in (t.box[1], t.box[3])]
    for v in sorted((*tops, *wall_edges, *(t.box[3] for t in tall))):
        if v - levels[-1] > 0.1:
            levels.append(v)
    left, right = min(t.box[0] for t in row), max(t.box[2] for t in row)
    others = [t for t in things if t not in row]
    need = 2 * DIM + 3.0
    free = lambda a, b: a > 0.0 and b < w and not any(t.box[2] > a and t.box[0] < b for t in others)
    if left <= w - right:
        x, step = (left - 3.0 if free(left - need, left) else -3.0), -DIM
    else:
        x, step = (right + WIDE + 0.6 if free(right, right + need + WIDE) else w + WIDE + 0.6), DIM
    notes.append(Note("DIMENSION", [(x, v) for v in levels], measures=[None] * len(levels)))
    if len(levels) > 2:
        notes.append(Note("DIMENSION", [(x + step, 0.0), (x + step, levels[-1])], measures=[None, None]))
    return notes, [t for t in row if t not in over]


def _levels(things: list[Thing]) -> list[list[Thing]]:
    """What hangs side by side at the same height gets one dimension."""
    groups: list[list[Thing]] = []
    for t in sorted((t for t in things if t.level is not None), key=lambda t: t.box[0]):
        for g in groups:
            if abs(g[-1].level - t.level) < 0.11 and t.box[0] - max(o.box[2] for o in g) < 1.0:
                g.append(t)
                break
        else:
            groups.append([t])
    return groups


def view_notes(size: tuple[float, float], things: list[Thing], measure: Callable) -> list[Note]:
    w, h = size
    notes: list[Note] = []
    taken: list[tuple] = []

    def put(note: Note) -> None:
        notes.append(note)
        taken.append(note.box(measure))

    # the middles of the small ones, from the nearer corner, under the floor
    small = [t for t in things if t.level is not None and t.wide <= SMALL and not t.in_plan and not t.part]
    planned = [t.middle for t in things if t.in_plan]
    small = [t for t in small if all(abs(t.middle - m) > 0.3 for m in planned)]
    chains = [sorted((t for t in small if t.middle <= w / 2), key=lambda t: t.middle)]
    chains.append(sorted((t for t in small if t.middle > w / 2), key=lambda t: t.middle))
    for left, chain in zip((True, False), chains):
        places, last = [], None
        for t in chain:
            if last is None or t.middle - last > 0.3:
                places.append(t)
                last = t.middle
        if places:
            ends = [((0.0, -UNDER), None)] if left else [((w, -UNDER), None)]
            middles = [((t.middle, -UNDER), t.what) for t in places]
            both = ends + middles if left else middles + ends
            put(Note("DIMENSION", [p for p, _m in both], measures=[m for _p, m in both]))

    under = UNDER + (DIM if notes else 0.0)
    written, done = cabinet_notes(size, things, under + 1.0)
    for note in written:
        put(note)
    everything, things = things, [t for t in things if t not in done]

    # letters on what is large enough for them
    left_over = []
    for t in sorted(things, key=lambda t: -(t.box[2] - t.box[0])):
        if not t.code:
            continue
        x0, y0, x1, y1 = t.box
        long = measure(t.code)
        if not t.round and x1 - x0 >= long + 1.5 and y1 - y0 >= (4.0 if t.part else LARGE):
            put(Note("TEXT", [(t.middle, (y0 + y1) / 2)], t.code))
        else:
            left_over.append(t)

    # how high things hang: a line from the floor at the thing's middle, or as near it as there is room
    hang = [t for t in things if not t.part] if written else things
    for group in sorted(_levels(hang), key=lambda g: g[0].level):
        box = _around([t.box for t in group])
        level, middle = group[0].level, min((t.middle for t in group), key=lambda m: abs(m - (box[0] + box[2]) / 2))
        places = [middle + s * d for d in [i * 0.7 for i in range(40)] for s in (1, -1)]
        places += [-3.0, -3.0 - DIM, w + WIDE, w + WIDE + DIM]
        best = None
        for x in places:
            inside = 1.5 <= x <= w - 1.5
            if not inside and x not in places[-4:]:
                continue
            note = Note("DIMENSION", [(x, 0.0), (x, level)], measures=[None, group[0].what])
            mine = note.box(measure)
            if any(_shared(mine, other) > 0.05 for other in taken):
                continue
            # the figure stands halfway up, to the left of the line: it should not lie on anything, the line may
            half = measure(f"{level * 100:.0f}") / 2 + 0.4
            figure = (x - WIDE + 0.5, level / 2 - half, x - 0.5, level / 2 + half)
            line = (x - 0.1, 1.0, x + 0.1, level - 0.5)
            others = [t for t in everything if t not in group]
            cost = sum(9.0 for t in others if _shared(figure, t.box) > 0.5)
            cost += sum(3.0 for t in others if t.box[0] < x < t.box[2] and _shared(line, t.box) > 0.01)
            if inside:
                cost += abs(x - middle) * 0.5 + max(box[0] - x, x - box[2], 0.0) * 1.5
            else:  # beside the picture: it must be plain which thing it belongs to
                between = (min(x, middle), level - 1.0, max(x, middle), level + 1.0)
                cost += 5.0 + abs(x - middle) * 0.3 + sum(4.0 for t in others if _shared(between, t.box) > 0.2)
            if best is None or cost < best[0]:
                best = cost, note
        if best:
            put(best[1])

    # the letters of the small ones stand over them, with a line down to them
    for t in sorted(left_over, key=lambda t: t.box[3]):
        x0, _y0, x1, y1 = t.box
        long = measure(t.code)
        best = None
        for up in [3.6 + 1.2 * i for i in range(18)]:
            for side in (0.0, 1.5, -1.5, 3.0, -3.0, 5.0, -5.0, 8.0, -8.0):
                x, y = t.middle + side, y1 + up
                if x - long / 2 < 0.4 or x + long / 2 > w - 0.4 or y + TEXT > h:
                    continue
                target = (min(max(x, x0), x1), (t.box[1] + y1) / 2 if y1 - t.box[1] < 3.0 else y1 - 0.8)
                note = Note("LEADER", [(x, y), target], t.code)
                mine = note.box(measure)
                line = (min(x, target[0]) - 0.3, target[1], max(x, target[0]) + 0.3, mine[1])
                if any(_shared(mine, other) > 0.05 for other in taken):
                    continue
                cost = up * 0.5 + abs(side) * 0.8
                cost += sum(6.0 for o in taken if _shared(line, o) > 0.05)
                cost += sum(5.0 for o in everything if o is not t and _shared(mine, o.box) > 0.5)
                cost += sum(2.0 for o in everything if o is not t and _shared(line, o.box) > 0.1)
                if best is None or cost < best[0]:
                    best = cost, note
        if best:
            put(best[1])
    return notes
