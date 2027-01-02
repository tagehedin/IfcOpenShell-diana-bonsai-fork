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

# This file was generated with the assistance of an AI coding tool.
"""Where the structural engineer's walls run into ours (fork, 2027-01-02).

A concrete wall between two flats goes some way into the architect's facade, so a plan had the end of it drawn across the
insulation, and the facade's inner face drawn across the concrete. What lies inside the other one goes, on both sides:
the concrete stops at the facade, and the face of the facade is open where the concrete meets it. The thin lines between
the facade's layers go on, as they do in a Revit plan."""

from __future__ import annotations

import numpy as np

from . import fire_lines

FACE = 0.0015  # m: a line this close to the other wall's face is no line inside it
LEAST = 0.002  # m
SLIVER = 0.01  # m


def _outside(segments: np.ndarray, region, point, axis_x, axis_y) -> np.ndarray:
    """What is left (M, 2, 3) of the lines (N, 2, 3) outside the region."""
    import shapely

    off = segments - point
    flat = np.stack((off @ axis_x, off @ axis_y), axis=2)
    lines = shapely.linestrings(flat)
    hit = shapely.intersects(region, lines)
    if not hit.any():
        return segments
    rest = shapely.get_parts(shapely.difference(lines[hit], region))
    rest = rest[shapely.length(rest) > LEAST]
    new = np.array([np.asarray(r.coords)[[0, -1]] for r in rest]).reshape(-1, 2, 2)
    return np.concatenate((segments[~hit], point + new[:, :, :1] * axis_x + new[:, :, 1:] * axis_y))


def trim(own: list, linked: list, point, axis_x, axis_y) -> tuple[list, list]:
    """own, linked: [(what it is, its cut lines (N, 2, 3))], given back with the lines that are to be drawn."""
    import shapely

    if not own or not linked:
        return own, linked
    solids = []
    for parts in (own, linked):
        off = np.concatenate([seg for _what, seg in parts]).reshape(-1, 2, 3) - point
        solids.append(fire_lines.solid(np.stack((off @ axis_x, off @ axis_y), axis=2)))
    both = shapely.intersection(*solids).buffer(-SLIVER)  # two walls that should have been edge to edge are left alone
    if both.is_empty:
        return own, linked
    both = both.buffer(1.5 * SLIVER)
    drawn = []
    for parts, other in ((own, solids[1]), (linked, solids[0])):
        region = shapely.intersection(other.buffer(-FACE), both)
        shapely.prepare(region)
        drawn.append([(what, _outside(seg.reshape(-1, 2, 3), region, point, axis_x, axis_y)) for what, seg in parts])
    return drawn[0], drawn[1]
