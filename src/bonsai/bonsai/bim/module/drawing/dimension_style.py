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

"""How dimensions look on paper: two ready styles, chosen for the whole project (fork, 2027-01-02).

SMALL is the fork's usual one, for plans at 1:100: figures of 1.8 mm, a 0.18 line and small ticks. LARGE is for working
drawings at 1:50: figures of 2.5 mm, a 0.25 line with 2.5 mm ticks, and a bent line to the figures of a stretch that is
too short for them. The styles are kept here and go into every drawing as it is made, so an older project whose own
stylesheet was copied long ago has them too."""

from __future__ import annotations

import time

import ifcopenshell.util.element

import bonsai.tool as tool

PSET, PROP = "EPset_DrawingLayerStyles", "Dimensions"
SMALL, LARGE = "SMALL", "LARGE"
NAMES = {SMALL: "Figures 1.8 mm, thin line", LARGE: "Figures 2.5 mm, clear line"}
TEXT_MM = {SMALL: 1.8, LARGE: 2.5}
CSS = {
    LARGE: """
.PredefinedType-DIMENSION { marker-start: url(#dimension-tick-large); marker-end: url(#dimension-tick-large); stroke-width: 0.25; }
text.DIMENSION, tspan.DIMENSION { /* 2.5mm */ font-size: 4.13px; }
"""
}
_LINE = '<path d="{}" style="stroke: black; stroke-width: 0.25; fill: none;" />'
MARKER = {
    LARGE: '<marker id="dimension-tick-large" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" refX="4" '
    'refY="4" orient="auto" overflow="visible" style="overflow: visible">'
    + "".join(_LINE.format(d) for d in ("M 2 4 L 6 4", "M 4 2 L 4 6", "M 3.116 4.884 L 4.884 3.116"))
    + "</marker>"
}
# the same in the DXF's dimension style: size of the oblique stroke, past the line across, past the last point
DXF = {SMALL: {}, LARGE: {"dimasz": 1.77, "dimexe": 2.0, "dimdle": 2.0}}

# "min 1200", the least free space there must be: open arrows, see draw_dimension/clear_space.py
CLEAR_CSS = """
.PredefinedType-DIMENSION.clear-space { marker-start: url(#clear-space-start); marker-end: url(#clear-space-end); }
"""
CLEAR_MARKERS = [
    f'<marker id="clear-space-{end}" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" refX="4" refY="4" '
    f'orient="auto" overflow="visible" style="overflow: visible">{_LINE.format("M 4 2 L 4 6")}'
    f"{_LINE.format(f'M {4 + way} 3 L 4 4 L {4 + way} 5')}</marker>"
    for end, way in (("start", 1), ("end", -1))
]

_read: tuple = (0.0, None, SMALL)  # when, which file, what: the view asks once per dimension and redraw


def now() -> str:
    global _read
    file = tool.Ifc.get()
    if file is None:
        return SMALL
    if _read[1] is not file or time.monotonic() - _read[0] > 1.0:
        projects = file.by_type("IfcProject")
        found = ifcopenshell.util.element.get_pset(projects[0], PSET, PROP) if projects else None
        _read = (time.monotonic(), file, found if found in NAMES else SMALL)
    return _read[2]


def set_style(style: str) -> None:
    """Call from a tool.Ifc.Operator."""
    import ifcopenshell.api.pset

    global _read
    file = tool.Ifc.get()
    project = file.by_type("IfcProject")[0]
    found = ifcopenshell.util.element.get_pset(project, PSET)
    pset = file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(file, product=project, name=PSET)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={PROP: style})
    _read = (0.0, None, SMALL)
