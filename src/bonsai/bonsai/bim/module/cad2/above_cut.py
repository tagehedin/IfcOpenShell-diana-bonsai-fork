# Bonsai fork: CAD2 lines of what lies above the cut plane.
#
# A plan shows some things above the cut as a dashed-dotted outline: wall cabinets, beams, suspended ceilings
# (Plan 11 test 2026-12-11; Martin's Revit DXF A-40-P-08-11 draws them with the line type "Punktstreckad"). CAD2 skipped everything above the cut. These elements now give the outline of their shape
# laid flat in the drawing plane, on the "<stem>-above" layer (CENTER linetype).
from __future__ import annotations

import numpy as np

# How far above the cut an element may start and still be drawn: a storey height above the usual 1.2 m cut.
ABOVE_RANGE = 2.5  # m
# Classes drawn above the cut. Coverings only as ceilings: window trim and claddings above the cut are not drawn.
ABOVE_CLASSES = ("IfcBeam", "IfcFurnishingElement", "IfcFurniture", "IfcSystemFurnitureElement", "IfcStairFlight")
# diana-bonsai-fork 2026-12-11: a stair flight above the cut (the upper run in a stairwell) shows its steps, as the
# A-40 Revit plans draw it (A-45C---EL): every tread's outline, not only the flight's.
STEPPED_CLASSES = ("IfcStairFlight",)


def is_drawn_above(entity) -> bool:
    if entity is None:
        return False
    if entity.is_a("IfcCovering"):
        return entity.PredefinedType == "CEILING"
    from bonsai.bim.module.furniture import symbols

    if entity.is_a("IfcMember"):  # the rafters of a roof; not the studs in a wall
        from bonsai.bim.module.rafters import drawing as rafters

        return rafters.is_ours(entity)
    return any(entity.is_a(c) for c in ABOVE_CLASSES) or symbols.hangs_above(entity)


def stands_above(entity, cut_height: float) -> bool:
    """Furniture on a storey whose floor lies above the cut is not this plan's: a loft's armchair was drawn dash-dotted
    in the hall below it. A wall cabinet belongs to the storey it hangs in, so it stays."""
    from bonsai.bim.module.furniture import symbols

    if not entity.is_a("IfcFurnishingElement") and not symbols.hangs_above(entity):
        return False
    import ifcopenshell.util.element

    import bonsai.tool as tool

    storey = ifcopenshell.util.element.get_container(entity, ifc_class="IfcBuildingStorey")
    obj = tool.Ifc.get_object(storey) if storey else None
    return obj is not None and obj.matrix_world.translation.z >= cut_height


def steps(
    wco: np.ndarray, tris: np.ndarray, point: np.ndarray, normal: np.ndarray, axis_x: np.ndarray, axis_y: np.ndarray
) -> np.ndarray:
    """Outline of each tread of a stair flight: its faces that look up (towards the viewer below the cut, i.e.
    against the drawing's view direction), grouped by height, each group laid flat."""
    t = wco[tris]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    length = np.linalg.norm(n, axis=1)
    keep = length > 1e-12
    up = np.zeros(len(t), bool)
    up[keep] = (n[keep] @ normal) / length[keep] < -0.9
    if not up.any():
        return np.zeros((0, 2, 3))
    height = np.round((t[up].mean(axis=1) - point) @ normal, 3)
    parts = [outline(wco, tris[up][height == h], point, normal, axis_x, axis_y) for h in np.unique(height)]
    parts = [p for p in parts if len(p)]
    return np.concatenate(parts) if parts else np.zeros((0, 2, 3))


def outline(
    wco: np.ndarray, tris: np.ndarray, point: np.ndarray, normal: np.ndarray, axis_x: np.ndarray, axis_y: np.ndarray
) -> np.ndarray:
    """World segments (S,2,3), on the cut plane, of the outline of a mesh laid flat in the drawing plane."""
    import shapely
    from shapely.ops import unary_union

    rel = wco - point
    xy = np.column_stack((rel @ axis_x, rel @ axis_y))
    txy = xy[tris]
    area = 0.5 * np.abs(
        (txy[:, 1, 0] - txy[:, 0, 0]) * (txy[:, 2, 1] - txy[:, 0, 1])
        - (txy[:, 2, 0] - txy[:, 0, 0]) * (txy[:, 1, 1] - txy[:, 0, 1])
    )
    txy = txy[area > 1e-8]
    if not len(txy):
        return np.zeros((0, 2, 3))
    # 0.5 mm buffer closes the hairline gaps between triangles of separate parts (doors and body of a cabinet)
    merged = unary_union(list(shapely.polygons(txy))).buffer(0.0005, join_style="mitre").buffer(-0.0005)
    out = []
    for geom in getattr(merged, "geoms", [merged]):
        if geom.geom_type != "Polygon" or geom.is_empty:
            continue
        for ring in (geom.exterior, *geom.interiors):
            r = np.array(ring.simplify(0.001).coords)
            out.extend(zip(r[:-1], r[1:]))
    if not out:
        return np.zeros((0, 2, 3))
    seg = np.array(out, np.float64)  # (S,2,2)
    return point + seg[..., :1] * axis_x + seg[..., 1:2] * axis_y
