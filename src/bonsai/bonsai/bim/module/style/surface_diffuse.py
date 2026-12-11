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

# This file was generated with the assistance of an AI coding tool.
"""Surface colour as Diffuse (diana-bonsai-fork, Martin 2026-12-11).

An IfcSurfaceStyleRendering whose DiffuseColour is missing or plain white shows white in Material Preview and
Rendered mode although its SurfaceColour (used in Solid mode and by other software) has a real colour. The
"Copy Surface Colour to Diffuse" button fixed that by hand. Now, when Bonsai builds a Blender material (own
project and linked models), an unset Diffuse shows the Surface colour. The IFC file is not changed (a missing
Diffuse is valid IFC); the style editor starts a newly switched-on Diffuse at the Surface colour (tool/style.py),
and the button still writes it into the file when wanted (Martin 2026-12-11).
Judgment call (Claude): only a missing or exactly white Diffuse counts as unset. A deliberate other Diffuse
colour, or a factor (IfcNormalisedRatioMeasure), is kept; the button still copies all.
"""

from __future__ import annotations

WHITE = 0.999


def _is_white(rgb) -> bool:
    return all(c >= WHITE for c in rgb)


def unset_diffuse(diffuse, surface) -> bool:
    """diffuse: None or ("IfcColourRgb", rgb) / ("IfcNormalisedRatioMeasure", f) as Loader.surface_style_to_dict
    gives it; surface: rgb tuple. True if the Surface colour should stand in for the Diffuse colour."""
    if not surface or _is_white(surface):
        return False
    if diffuse is None:
        return True
    kind, value = diffuse
    return kind == "IfcColourRgb" and _is_white(value)
