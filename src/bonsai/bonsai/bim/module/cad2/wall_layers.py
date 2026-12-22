# Bonsai fork: CAD2 wall layer lines.
#
# A cut through a layered wall (IfcMaterialLayerSetUsage along AXIS2, the wall thickness) shows the thin lines
# between its material layers - gypsum, studs, insulation - inside the wall's cut outline, as plans drawn in
# Revit do (Plan 11 test, 2026-12-11). CAD2 drew only the outline. The lines come from the IFC layer set, not
# from the mesh: the boundaries sit at OffsetFromReferenceLine + the summed layer thicknesses, in the wall's
# own y direction, and are clipped to the cut outline so they stop at openings and wall ends.
from __future__ import annotations

import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.file_token import file_token

_unit_cache: dict[int, float] = {}


def _boundaries(entity: ifcopenshell.entity_instance) -> list[float] | None:
    """Layer boundary offsets (metres, wall local y) between the layers, or None for a wall without layers."""
    usage = ifcopenshell.util.element.get_material(entity, should_skip_usage=False)
    if not usage or not usage.is_a("IfcMaterialLayerSetUsage") or usage.LayerSetDirection != "AXIS2":
        return None
    layers = usage.ForLayerSet.MaterialLayers
    if len(layers) < 2:
        return None
    ifc_file = tool.Ifc.get()
    # file_token, not id(): a newly loaded file in other units could reuse a freed file's address.
    unit = _unit_cache.get(key := file_token(ifc_file))
    if unit is None:
        unit = _unit_cache[key] = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    sense = 1.0 if usage.DirectionSense == "POSITIVE" else -1.0
    y = (usage.OffsetFromReferenceLine or 0.0) * unit
    out = []
    for layer in layers[:-1]:
        y += sense * (layer.LayerThickness or 0.0) * unit
        out.append(y)
    return out


def layer_lines(entity: ifcopenshell.entity_instance, cut: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """World segments (S,2,3) of the layer boundaries inside a wall's cut outline.

    cut: the wall's world cut segments (S,2,3) from slice_mesh; matrix: the wall object's world matrix."""
    if entity is None or not entity.is_a("IfcWall") or not len(cut):
        return np.zeros((0, 2, 3))
    ys = _boundaries(entity)
    if not ys:
        return np.zeros((0, 2, 3))
    import shapely
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    from bonsai.bim.module.model.curved_wall import arc_of, curve_line

    inv = np.linalg.inv(matrix)
    local = cut.reshape(-1, 3) @ inv[:3, :3].T + inv[:3, 3]
    arc = arc_of(entity)
    if arc:  # a curved wall is straight in these coordinates (model/curved_wall.py)
        local[:, :2] = arc.to_flat(local[:, :2])
    z = float(np.mean(local[:, 2]))
    local = local.reshape(-1, 2, 3)
    lines = [LineString([(a[0], a[1]), (b[0], b[1])]) for a, b in local if np.hypot(*(b[:2] - a[:2])) > 1e-6]
    if not lines:
        return np.zeros((0, 2, 3))
    # snap to 0.1 mm so the outline closes into faces even with float noise from the slice
    merged = unary_union([shapely.set_precision(line, 1e-4) for line in lines])
    area = unary_union(list(polygonize(merged)))
    if area.is_empty:
        return np.zeros((0, 2, 3))
    x0, _, x1, _ = area.bounds
    out = []
    for y in ys:
        inside = area.intersection(LineString([(x0 - 1.0, y), (x1 + 1.0, y)]))
        for part in getattr(inside, "geoms", [inside]):
            if part.geom_type != "LineString" or part.length < 1e-4:
                continue
            (ax, ay), (bx, by) = part.coords[0], part.coords[-1]
            if arc:
                out += [((*p, z), (*q, z)) for p, q in curve_line(arc, *sorted((ax, bx)), y)]
                continue
            out.append(((ax, ay, z), (bx, by, z)))
    if not out:
        return np.zeros((0, 2, 3))
    seg = np.array(out, np.float64).reshape(-1, 3)
    return (seg @ matrix[:3, :3].T + matrix[:3, 3]).reshape(-1, 2, 3)
