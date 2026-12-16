# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin (fork)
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
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

"""Fork (perf batch 2026-12-16, rank 6): cached storey elevations for UI code.

``ifcopenshell.util.placement.get_storey_elevation`` goes through the geometry kernel (map_shape) and
the unit lookup, about 0.15-0.3 ms per storey on the old laptop. The storey dropdowns in the BIM tool
header (enum ``items`` callbacks, evaluated on every header redraw and on every selection) and the
storey N-panel sorted all storeys by it on every call.

This module computes the same values with the same function and keeps them until the IFC changes.
"Changes" means: a different file, a new or undone/redone Bonsai transaction (the same key
``fill_autoregen`` uses, plus the operation count of the open step, so edits inside a running
operator are seen when it ends), or a different set of storeys. Edits made outside any Bonsai
operator are not seen until the next operator; only UI ordering/labels use this, never IFC writes.
"""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.util.placement

import bonsai.tool as tool

_key: tuple | None = None
_storeys: list[ifcopenshell.entity_instance] = []
_elevations: dict[int, float] = {}
_generation = 0  # bumped whenever the cached storeys/elevations are recomputed


def _change_key(ifc_file: ifcopenshell.file) -> tuple:
    from bonsai.bim.ifc import IfcStore

    history = IfcStore.history
    return (
        id(ifc_file),
        IfcStore.last_transaction,
        len(history),
        len(IfcStore.future),
        len(history[-1]["operations"]) if history else 0,
    )


def _refresh(ifc_file: ifcopenshell.file) -> None:
    global _key, _storeys, _elevations, _generation
    storeys = ifc_file.by_type("IfcBuildingStorey")
    key = _change_key(ifc_file) + (tuple(s.id() for s in storeys),)
    if key == _key:
        return
    _elevations = {s.id(): ifcopenshell.util.placement.get_storey_elevation(s) for s in storeys}
    # Sorted exactly as sorted(by_type(...), key=get_storey_elevation) did: stable, by_type order on ties.
    _storeys = sorted(storeys, key=lambda s: _elevations[s.id()])
    _key = key
    _generation += 1


def sorted_storeys(ifc_file: ifcopenshell.file | None = None, reverse: bool = False) -> list:
    """All IfcBuildingStorey of the file sorted by elevation (lowest first), as a new list."""
    ifc_file = ifc_file or tool.Ifc.get()
    if not ifc_file:
        return []
    _refresh(ifc_file)
    if reverse:
        # same order as sorted(..., reverse=True): stable for ties, so not simply reversed()
        return sorted(_storeys, key=lambda s: _elevations[s.id()], reverse=True)
    return list(_storeys)


def generation(ifc_file: ifcopenshell.file | None = None) -> int:
    """A number that changes whenever the cached storeys (order, elevations, names via a transaction) may differ."""
    ifc_file = ifc_file or tool.Ifc.get()
    if ifc_file:
        _refresh(ifc_file)
    return _generation


def clear() -> None:
    global _key, _storeys, _elevations
    _key, _storeys, _elevations = None, [], {}
