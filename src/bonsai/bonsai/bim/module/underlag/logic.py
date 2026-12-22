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
"""Underlägg: a DXF drawn under the model as a reference (fork, 2026-12-22; audit gap 30). No bpy.
read_dxf() flattens a DXF's model space (blocks exploded, arcs/circles/splines as short lines, hatch boundaries
kept, texts skipped) into line segments per layer, in metres."""

from __future__ import annotations

import numpy as np

# $INSUNITS -> metres; 0 (unitless) is read as millimetres, the Swedish CAD default
UNITS = {0: 0.001, 1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 14: 0.1}
SKIP = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "VIEWPORT", "IMAGE", "WIPEOUT", "OLE2FRAME", "POINT"}


def read_dxf(path: str, units: str = "AUTO", layers: set | None = None) -> tuple[dict, float]:
    """({layer: (N,2,2) segments in metres}, metres per DXF unit)."""
    import ezdxf
    from ezdxf import disassemble, recover

    try:
        doc = ezdxf.readfile(path)
    except ezdxf.DXFStructureError:
        doc, _auditor = recover.readfile(path)
    if units == "MM":
        scale = 0.001
    elif units == "M":
        scale = 1.0
    else:
        scale = UNITS.get(int(doc.header.get("$INSUNITS", 0) or 0), 0.001)
    out: dict[str, list] = {}
    entities = (e for e in doc.modelspace() if e.dxftype() not in SKIP)
    flatten = 0.005 / scale  # arcs and curves as lines at most 5 mm off, in the DXF's units
    for prim in disassemble.to_primitives(disassemble.recursive_decompose(entities)):
        prim.max_flattening_distance = flatten
        entity = prim.entity
        if entity is None or entity.dxftype() in SKIP:
            continue
        layer = entity.dxf.get("layer", "0")
        if layers and layer not in layers:
            continue
        try:
            pts = [(v.x, v.y) for v in prim.vertices()]
        except Exception:
            continue
        if len(pts) < 2:
            continue
        a = np.array(pts, float)
        out.setdefault(layer, []).append(np.stack((a[:-1], a[1:]), axis=1))
    return {k: np.concatenate(v) * scale for k, v in out.items()}, scale


def layer_names(path: str) -> list[str]:
    import ezdxf
    from ezdxf import recover

    try:
        doc = ezdxf.readfile(path)
    except ezdxf.DXFStructureError:
        doc, _auditor = recover.readfile(path)
    return sorted({e.dxf.get("layer", "0") for e in doc.modelspace()})
