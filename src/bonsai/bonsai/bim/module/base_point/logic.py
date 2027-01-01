# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""The shape of a base point: a slice of a pie with its tip in the model's origin, in mm. North is up.

Each discipline has its own eighth. Where models lie right the slices make a whole pie; one that lies wrong is seen
at once, in any program."""

import math

# letter: (what it is, which eighth anticlockwise from the left, colour)
DISCIPLINES = {
    "A": ("Architecture", 7, (0.82, 0.30, 0.20)),
    "K": ("Structure", 6, (0.25, 0.42, 0.68)),
    "V": ("Ventilation", 5, (0.30, 0.62, 0.45)),
    "W": ("Plumbing", 4, (0.25, 0.62, 0.72)),
    "E": ("Electrical", 3, (0.88, 0.66, 0.20)),
    "S": ("Controls", 2, (0.55, 0.40, 0.66)),
    "L": ("Landscape", 1, (0.48, 0.62, 0.25)),
    "M": ("Ground", 0, (0.58, 0.46, 0.36)),
}
# the map systems of Sweden: EPSG code, name
SYSTEMS = (
    ("EPSG:3006", "SWEREF 99 TM"),
    ("EPSG:3007", "SWEREF 99 12 00"),
    ("EPSG:3008", "SWEREF 99 13 30"),
    ("EPSG:3012", "SWEREF 99 14 15"),
    ("EPSG:3009", "SWEREF 99 15 00"),
    ("EPSG:3013", "SWEREF 99 15 45"),
    ("EPSG:3010", "SWEREF 99 16 30"),
    ("EPSG:3014", "SWEREF 99 17 15"),
    ("EPSG:3011", "SWEREF 99 18 00"),
    ("EPSG:3015", "SWEREF 99 18 45"),
    ("EPSG:3016", "SWEREF 99 20 15"),
    ("EPSG:3017", "SWEREF 99 21 45"),
    ("EPSG:3018", "SWEREF 99 23 15"),
)
RADIUS = 500.0
DEEP = 300.0  # below the origin: the top is the level +0
RAISED = 5.0  # the letters
EIGHTH = math.pi / 4


def number(text: str) -> float:
    """What was typed: 6 612 920,000 as well as 6612920.0. ValueError when it is no number."""
    try:
        found = float("".join(text.split()).replace("\u2212", "-").replace(",", "."))
    except ValueError:
        found = math.nan
    if not math.isfinite(found):
        raise ValueError(text)
    return found


def middle(letter: str) -> float:
    """The direction from the tip, anticlockwise from east. A lies in the north-west next to west, then clockwise."""
    return math.pi - EIGHTH * (7 - DISCIPLINES[letter][1] + 0.5)


def outline(letter: str, steps: int = 12) -> list[tuple[float, float]]:
    start = middle(letter) - EIGHTH / 2
    angles = [start + EIGHTH * i / steps for i in range(steps + 1)]
    return [(0.0, 0.0), *((RADIUS * math.cos(a), RADIUS * math.sin(a)) for a in angles)]


def lines(letter: str, date: str, place: tuple[float, float] | None) -> list[tuple[str, float, float]]:
    """(text, distance from the tip to its middle, height)"""
    found = [(letter, 245.0, 120.0), (date, 365.0, 38.0)]
    if place:
        found += [(f"N {place[1]:.3f}", 417.0, 24.0), (f"E {place[0]:.3f}", 452.0, 24.0)]
    return found


def set_out(letter: str, x: float, y: float, away: float) -> tuple[float, float]:
    """A point of a text (x along it, y up from its middle) where it stands: its top points at the tip."""
    at = middle(letter)
    out, along = (math.cos(at), math.sin(at)), (-math.sin(at), math.cos(at))
    return out[0] * (away - y) + along[0] * x, out[1] * (away - y) + along[1] * x


def nested(rings: list[list[tuple[float, float]]]) -> list[tuple[list, list]]:
    """[(outline, its holes)] of the rings of a text."""

    def inside(point, ring) -> bool:
        x, y = point
        hit = False
        for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], ring[0]]):
            if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
                hit = not hit
        return hit

    depth = [sum(inside(ring[0], other) for other in rings if other is not ring) for ring in rings]
    found = [(ring, []) for ring, deep in zip(rings, depth) if deep % 2 == 0]
    for ring, deep in zip(rings, depth):
        if deep % 2:
            around = [f for f in found if inside(ring[0], f[0])]
            min(around, key=lambda f: max(p[0] for p in f[0]) - min(p[0] for p in f[0]))[1].append(ring)
    return found
