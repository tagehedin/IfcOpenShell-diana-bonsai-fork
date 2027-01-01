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

"""Layer keys of the CAD2 lines: the parts that are not plain IFC class names.

DXF layers are "<IfcClass>-cut" / "<IfcClass>-projection" (Martin 2026-12-21: no national layer standard; an
office renames them in CAD if it wants to). Some elements get a stem of their own, and each line carries the
renovation status of its element, so demolished elements get dashed layers of their own.
"""

from __future__ import annotations

# Betjäningsareor / friytor (SS 91 42 21) are proxies with this ObjectType: a layer stem of their own, drawn
# dashed, so the whole layer can be switched off in a drawing or in CAD.
CLEARANCE_STEM = "IfcClearanceZone"
CLEARANCE_OBJECT_TYPES = frozenset({"betjäningsarea", "friyta"})
# Built-in furniture (Pset_FurnitureTypeCommon.IsBuiltIn) apart from loose furniture.
BUILT_IN_FURNITURE_STEM = "IfcFurnitureBuiltIn"
# Lines of fittings that are dashed: a door that swings (-dashed), and what a worktop hides (-hidden, left out where
# nothing hides it: there the piece's own outline is seen). They have the pen of the projection lines.
DASHED, HIDDEN = "-dashed", "-hidden"
# The line of the ground in sections and elevations (cad2/ground_line.py), apart from trees and plants.
GROUND_STEM = "IfcGeographicElementTerrain"

# IFC Pset_*Common.Status -> one letter in the layer key.
STATUS_CODES = {"NEW": "N", "EXISTING": "E", "DEMOLISH": "R", "TEMPORARY": "T"}
DEFAULT_STATUS = "N"

# The status letter rides along in the layer key after "~": "IfcDoor~R-projection@8" = stem IfcDoor, demolished,
# projection, link colour 8.
TAG = "~"
TAG_LEN = 1


def status_code(value) -> str:
    """IFC Pset_*Common.Status value ("NEW", "EXISTING", ...; may be a list) -> status letter."""
    # diana-bonsai-fork 2026-12-15: also the text of a list ("['DEMOLISH']"), as the link cache stores an
    # enumerated value.
    from bonsai.bim.module.status.status import parse_value

    return STATUS_CODES.get(parse_value(value) or "", DEFAULT_STATUS)


def tag(status: str) -> str:
    return f"{TAG}{status}"
