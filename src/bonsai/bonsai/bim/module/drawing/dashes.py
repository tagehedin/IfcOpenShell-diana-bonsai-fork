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

"""Dashed lines of a drawing's own (fork, 2027-01-02).

A dashed circle is many short edges: written one by one, each would begin its dashes anew and the circle would look
whole. Here edges that go on from each other become one line, on paper and in the DXF, and the view shows the dashes
that will be printed."""

from __future__ import annotations

import numpy as np

# class of the annotation -> mm on paper: dash, gap; and the pen
LOOKS = {"turning-circle": (3.0, 0.75, 0.18), "possible-door": (0.53, 1.0, 0.18)}
PLAIN = (3.0, 2.0)  # "dashed" alone, as in the style sheet
CSS = "\n".join(
    f".PredefinedType-LINEWORK.{name} {{ stroke-dasharray: {dash}, {gap}; stroke-width: {pen}; }}"
    for name, (dash, gap, pen) in LOOKS.items()
)


def pattern(classes) -> tuple[float, float]:
    return next((LOOKS[c][:2] for c in classes if c in LOOKS), PLAIN)


def chains(edges) -> list[list[int]]:
    """Edges [(a, b)] as lines through all the points that only two edges meet in."""
    beside: dict[int, list[int]] = {}
    for a, b in edges:
        beside.setdefault(a, []).append(b)
        beside.setdefault(b, []).append(a)
    left = {(min(e), max(e)) for e in edges if e[0] != e[1]}
    lines = []

    def follow(a: int, b: int) -> list[int]:
        line = [a, b]
        left.discard((min(a, b), max(a, b)))
        while len(beside[line[-1]]) == 2:
            ahead = next((p for p in beside[line[-1]] if (min(p, line[-1]), max(p, line[-1])) in left), None)
            if ahead is None:
                break
            left.discard((min(ahead, line[-1]), max(ahead, line[-1])))
            line.append(ahead)
        return line

    for a, ahead in beside.items():
        if len(ahead) != 2:
            lines += [follow(a, b) for b in ahead if (min(a, b), max(a, b)) in left]
    while left:  # rings
        lines.append(follow(*min(left)))
    return lines


def cut(points, dash: float, gap: float) -> np.ndarray:
    """The pieces (N, 2, D) of a line through these points that are drawn."""
    points = np.asarray(points, float)
    along = np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))))
    if along[-1] <= 0 or dash + gap <= 0:
        return np.zeros((0, 2, points.shape[1]))
    starts = np.arange(0.0, along[-1], dash + gap)
    pieces = []
    for s in starts[:5000]:
        e = min(s + dash, along[-1])
        stops = np.concatenate(([s], along[(along > s) & (along < e)], [e]))
        at = np.column_stack([np.interp(stops, along, points[:, i]) for i in range(points.shape[1])])
        pieces.append(np.stack((at[:-1], at[1:]), axis=1))
    return np.concatenate(pieces)
