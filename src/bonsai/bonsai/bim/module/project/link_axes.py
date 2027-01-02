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
"""What a linked model's cache lacks for marks and dimensions (fork): the Tag of every type, and where the axes of every
element lie. The cache holds shapes that are turned and moved already, many elements in one mesh.

Written by the Blender that makes the cache, into the link's .cache.sqlite, in the coordinates of its .cache.blend. A cache
from before 2027-01-02 has no such table: then the mark comes from the type's name, and the axes from the shape."""

from __future__ import annotations

import sqlite3

import ifcopenshell.util.geolocation
import ifcopenshell.util.placement
import numpy as np

TABLE = "fork_axes"  # global_id, tag, axes: 12 numbers (the upper three rows of a matrix, in metres)


def write(ifc_file, path: str, unit: float, georeference) -> int:
    """georeference: the properties with the origin that the cache is made at. Returns how many elements."""
    rows, known = [], {}
    offset = None
    if georeference.has_blender_offset:
        offset = [
            float(getattr(georeference, f"blender_{name}"))
            for name in ("offset_x", "offset_y", "offset_z", "x_axis_abscissa", "x_axis_ordinate")
        ]

    def matrix_of(placement) -> np.ndarray:
        """get_local_placement asks for every storey again for each of its elements."""
        if placement is None or not placement.is_a("IfcLocalPlacement"):
            return np.eye(4)
        if (found := known.get(placement.id())) is None:
            above = matrix_of(placement.PlacementRelTo)
            found = above @ ifcopenshell.util.placement.get_axis2placement(placement.RelativePlacement)
            known[placement.id()] = found
        return found

    for element in ifc_file.by_type("IfcElement"):
        if element.is_a("IfcFeatureElement") or element.ObjectPlacement is None:
            continue
        matrix = matrix_of(element.ObjectPlacement).copy()
        matrix[:3, 3] *= unit
        if offset:
            matrix = ifcopenshell.util.geolocation.global2local(matrix, *(v * unit for v in offset[:3]), *offset[3:])
        rows.append((element.GlobalId, element.Tag, np.asarray(matrix, float)[:3].tobytes()))
    count = len(rows)
    rows += [(t.GlobalId, t.Tag, None) for t in ifc_file.by_type("IfcTypeProduct") if t.Tag]
    db = sqlite3.connect(path)
    try:
        db.execute(f"DROP TABLE IF EXISTS {TABLE}")
        db.execute(f"CREATE TABLE {TABLE} (global_id text PRIMARY KEY, tag text, axes blob)")
        db.executemany(f"INSERT OR IGNORE INTO {TABLE} VALUES (?, ?, ?)", rows)
        db.commit()
    finally:
        db.close()
    return count


def read(db: sqlite3.Connection) -> dict[str, tuple[str | None, bytes | None]]:
    """{GlobalId: (Tag, axes)}, empty when the cache is older than this."""
    try:
        return {g: (tag, axes) for g, tag, axes in db.execute(f"SELECT global_id, tag, axes FROM {TABLE}")}
    except sqlite3.Error:
        return {}


def matrix(axes: bytes | None) -> np.ndarray | None:
    return np.vstack((np.frombuffer(axes, float).reshape(3, 4), (0.0, 0.0, 0.0, 1.0))) if axes else None
