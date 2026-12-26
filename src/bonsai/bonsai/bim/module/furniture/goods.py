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
"""What lies on the counters of a market stall (fork, 2026-12-26): crates of fruit and vegetables, each of one kind.
The same shape for every stall of a size, so that a whole hall of them stays light."""

from __future__ import annotations

import math
import random

SHAPE = 2  # raise when the shapes change
CRATE = 520.0  # mm along the counter
KINDS = (  # part, across, how flat, how long
    ("goods red", 108, 0.95, 1.0),
    ("goods orange", 116, 1.0, 1.0),
    ("goods yellow", 102, 0.9, 1.35),
    ("goods lime", 108, 0.95, 1.0),
    ("goods green", 175, 0.75, 1.0),
    ("goods dark green", 100, 0.8, 2.0),
    ("goods wine", 105, 0.85, 1.6),
    ("goods white", 120, 0.85, 1.0),
)
NAMES = {
    "goods red": "Varor, röda",
    "goods orange": "Varor, orange",
    "goods yellow": "Varor, gula",
    "goods lime": "Varor, ljusgröna",
    "goods green": "Varor, gröna",
    "goods dark green": "Varor, mörkgröna",
    "goods wine": "Varor, vinröda",
    "goods white": "Varor, vita",
}
COLOURS = {
    "goods red": (0.60, 0.020, 0.018),
    "goods orange": (0.80, 0.17, 0.010),
    "goods yellow": (0.85, 0.53, 0.012),
    "goods lime": (0.36, 0.50, 0.030),
    "goods green": (0.060, 0.22, 0.025),
    "goods dark green": (0.012, 0.075, 0.022),
    "goods wine": (0.13, 0.008, 0.030),
    "goods white": (0.80, 0.74, 0.58),
}


def _ball() -> tuple[list, list]:
    """An icosahedron without the faces it lies on."""
    g = (1 + 5**0.5) / 2
    s = math.hypot(1, g)
    points = [(0, 1, g), (0, -1, g), (0, 1, -g), (0, -1, -g), (1, g, 0), (-1, g, 0), (1, -g, 0), (-1, -g, 0),
              (g, 0, 1), (-g, 0, 1), (g, 0, -1), (-g, 0, -1)]  # fmt: skip
    faces = [(0, 1, 8), (0, 9, 1), (0, 4, 5), (0, 8, 4), (0, 5, 9), (1, 7, 6), (1, 6, 8), (1, 9, 7), (4, 8, 10),
             (8, 6, 10), (5, 11, 9), (9, 11, 7), (4, 10, 2), (4, 2, 5), (5, 2, 11), (6, 7, 3), (6, 3, 10), (7, 11, 3)]  # fmt: skip
    return [tuple(c / s for c in p) for p in points], faces


def meshes(w: float, d: float, counter: tuple[float, float, float, float], ends: float) -> list[tuple]:
    """[(part, points, triangles, uvs)] in mm. counter: (how far in it starts, its height there, how far in it ends,
    its height there), seen from the front and the same from the back. ends: free at both ends."""
    dice = random.Random(f"goods {w:.0f} {d:.0f}")
    ball, faces = _ball()
    out: dict[str, tuple[list, list]] = {}
    near, low, far, high = counter
    slope = math.atan2(high - low, far - near)
    deep = math.hypot(high - low, far - near) / 2
    count = max(1, int((w - 2 * ends) // CRATE))
    wide = (w - 2 * ends) / count
    for side in (1, -1):
        last = None
        for i in range(count):
            for row in (0, 1):
                kind = dice.choice([k for k in KINDS if k is not last])
                last = kind
                part, across, flat, long = kind
                points, triangles = out.setdefault(part, ([], []))
                r, along = across / 2, across * long / 2
                columns, rows = max(2, round((wide - 30) / (1.8 * along))), max(2, round((deep - 20) / (1.75 * r)))
                for layer in (0, 1):
                    for a in range(columns - layer):
                        for b in range(rows - layer):
                            if layer and dice.random() < 0.35:
                                continue
                            size = dice.uniform(0.86, 1.1)
                            x = (a + 0.5 + layer / 2) * wide / columns + dice.uniform(-0.12, 0.12) * r
                            u = (b + 0.5 + layer / 2) * deep / rows + dice.uniform(-0.12, 0.12) * r + row * deep
                            up = r * flat * (0.75 + 1.25 * layer)
                            turn = dice.uniform(-0.5, 0.5)
                            c, s = math.cos(turn), math.sin(turn)
                            y = near + u * math.cos(slope) - up * math.sin(slope)
                            z = low + u * math.sin(slope) + up * math.cos(slope)
                            first = len(points)
                            for px, py, pz in ball:
                                px, py, pz = px * along * size, py * r * size, pz * r * flat * size
                                px, py = px * c - py * s, px * s + py * c
                                at = -w / 2 + ends + i * wide + x + px
                                back = y + py
                                points.append((at, -d + back, z + pz) if side == 1 else (-at, -back, z + pz))
                            triangles += [tuple(first + k for k in f) for f in faces]
    return [(part, points, triangles, None) for part, (points, triangles) in sorted(out.items())]
