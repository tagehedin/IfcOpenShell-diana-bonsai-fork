# This file was generated with the assistance of an AI coding tool.

"""2D shapes of furniture and plants (fork, Martin 2026-12-23): a light silhouette in plans, and for plants in
elevations and sections too.

A piece is one calm outline from above. Sofas, armchairs and chairs keep their cushions, seat and back; wash basins,
baths and WCs keep their bowl. The shapes are stored on the types as ordinary IFC representations (Plan/Body/PLAN_VIEW
and Model/Body/ELEVATION_VIEW + SECTION_VIEW), so other programs find them and a shape edited by hand is respected.
A piece of our tools that has none yet is drawn the same way, worked out from its settings."""

from __future__ import annotations

import functools

import numpy as np

SOFT = ("SOFA", "L_SOFA", "ARMCHAIR", "CHAIR", "LOUNGE_CHAIR", "OTTOMAN")
FITTINGS = ("WC", "BASIN", "BATH", "HOB")
MANY_LEAVES = (
    "TREE",
    "SLIM_TREE",
    "FOREST_TREE",
    "CONIFER",
    "BUSH",
    "UNDERGROWTH",
    "FAN_PALM",
)  # small leaves: a calmer outline
DENSE = (
    "TREE",
    "SLIM_TREE",
    "FOREST_TREE",
    "CONIFER",
    "BUSH",
)  # thousands of leaves: worked out from points, not from every face
VIEWS = ("ELEVATION_VIEW", "SECTION_VIEW")
BELOW_CUT = 0.002  # m
CLOSES = 0.012  # m
CLASSES = (
    "IfcSolarDevice",
    "IfcFurnishingElement",
    "IfcGeographicElement",
    "IfcFlowTerminal",
    "IfcBuildingElementProxy",
)
Lines = list  # of (N, 2) arrays in millimetres, the first point repeated when closed


def _polygons(shape) -> list:
    import shapely

    return [g for g in shapely.get_parts(shape) if g.geom_type == "Polygon" and not g.is_empty]


def _outlines(shape) -> Lines:
    return [np.array(g.exterior.coords) for g in _polygons(shape)]


def _merged(polygons, close: float = 3.0):
    """One shape; slits up to twice `close` between parts are filled."""
    import shapely

    whole = shapely.union_all(polygons, grid_size=0.1)
    return whole.buffer(close, join_style="mitre").buffer(-close, join_style="mitre").simplify(0.2)


def furniture_plan(kind: str, solids: list[tuple]) -> Lines:
    """solids: (part, outline, bottom, top, hole), as logic.solids gives them."""
    import shapely

    parts = sorted(((s[3], s[1], s[4]) for s in solids), key=lambda p: -p[0])
    whole = _merged([shapely.Polygon(outline) for _, outline, _ in parts])
    if kind not in SOFT + FITTINGS:
        return _outlines(whole)
    cover, lines = shapely.Polygon(), []
    for _, outline, hole in parts:
        shape = shapely.Polygon(outline, [hole] if hole else None)
        if shape.area < 0.02 * whole.area:  # legs, a tap
            continue
        # a line closer than 9 mm to one already drawn is the same line on paper
        for piece in shapely.get_parts(shapely.line_merge(shape.boundary.difference(cover.buffer(9)))):
            if piece.geom_type == "LineString" and piece.length > 60:
                lines.append(np.array(piece.coords))
        cover = cover.union(shape)
    return lines


def plant(kind: str, meshes: list[tuple], width: float, front: bool) -> Lines:
    """meshes: (part, points, triangles, uvs), as foliage.meshes gives them. front: x and height, not x and y."""
    import shapely

    leaves, rest, dots = [], [], []
    for part, points, triangles, _ in meshes:
        if part == "main" and kind in DENSE:
            corners = np.array(points, float)[:, [0, 2] if front else [0, 1]][np.array(triangles)]
            places = np.concatenate((corners.reshape(-1, 2), corners.mean(axis=1)))
            step = width * 0.0225  # half the reach given to each below: closer ones change nothing
            dots.append(np.unique(np.round(places / step), axis=0) * step)
            continue
        flat = shapely.polygons(np.array(points, float)[:, [0, 2] if front else [0, 1]][np.array(triangles)])
        (leaves if part == "main" else rest).append(shapely.union_all(flat[shapely.area(flat) > 1e-3], grid_size=0.1))
    gap = width * (0.045 if kind in MANY_LEAVES else 0.018)
    if dots:
        crown = shapely.union_all(shapely.buffer(shapely.points(np.concatenate(dots)), gap, quad_segs=2))
    else:
        crown = shapely.union_all(leaves, grid_size=0.1).buffer(gap, quad_segs=3)
    crown = crown.buffer(-1.6 * gap, quad_segs=3).buffer(0.6 * gap, quad_segs=3)
    whole = shapely.union_all([crown, *rest], grid_size=0.1).simplify(width * 0.006)
    kept = _polygons(whole)
    largest = max((g.area for g in kept), default=0.0)
    return [np.array(g.exterior.coords) for g in kept if g.area > 0.04 * largest]


@functools.lru_cache(maxsize=512)
def _of_furniture(kind: str, w: float, d: float, h: float, cord: float, pot: bool, front: bool):
    from bonsai.bim.module.furniture import foliage, logic, side_shapes

    if kind in foliage.KINDS:
        return plant(kind, foliage.meshes(kind, w, d, h, pot), w, front), (0.0, h)
    solids = [side_shapes.flat(s) for s in logic.solids(kind, w, d, h, cord, pot)]
    return (None if front else furniture_plan(kind, solids)), (min(s[2] for s in solids), max(s[3] for s in solids))


@functools.lru_cache(maxsize=512)
def _of_cabinet(kind: str, w: float, d: float, h: float):
    import shapely

    from bonsai.bim.module.cabinets import logic

    boxes = [box for _, box in logic.boxes(kind, w, d, h)]
    shape = _merged([shapely.box(x0, y0, x1, y1) for x0, y0, _, x1, y1, _ in boxes])
    return _outlines(shape), (min(b[2] for b in boxes), max(b[5] for b in boxes))


def of_type(element, front: bool = False) -> tuple[Lines, tuple[float, float]] | None:
    """(lines, (bottom, top)) in millimetres in the type's own axes, for a piece of the furniture or cabinet tool."""
    from bonsai.bim.module.cabinets import builder as cabinets
    from bonsai.bim.module.furniture import builder, foliage

    if data := builder.data_of(element):
        if data["kind"] in foliage.KINDS and data.get("shape") != foliage.shape_of(data["kind"]):
            return None  # made by an older version: its 3D shape is another plant
        size = (data["width"], data["depth"], data["height"], data.get("cord", 0.0), bool(data.get("pot", True)))
        lines, heights = _of_furniture(data["kind"], *size, front)
        return (lines, heights) if lines else None
    if not front and (data := cabinets.data_of(element)):
        return _of_cabinet(data["kind"], data["width"], data["depth"], data["height"])
    if not front and element.is_a("IfcFurnishingElement") and (box := _box(element)) is not None:
        (x0, y0, z0), (x1, y1, z1) = box
        return [np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])], (z0, z1)
    return None


def _box(element) -> np.ndarray | None:
    """(lowest, highest) corner in millimetres of a piece without a type that is one plain box: the filler and the
    worktop of a run of cabinets. Read from its shape, as it can have been stretched since it was made."""
    import ifcopenshell.util.placement
    import ifcopenshell.util.representation
    import ifcopenshell.util.unit

    body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    if body is None or len(body.Items) != 1 or not body.Items[0].is_a("IfcExtrudedAreaSolid"):
        return None
    solid = body.Items[0]
    if not solid.SweptArea.is_a("IfcArbitraryClosedProfileDef") or solid.SweptArea.is_a(
        "IfcArbitraryProfileDefWithVoids"
    ):
        return None
    curve = solid.SweptArea.OuterCurve
    if curve.is_a("IfcPolyline"):
        points = [p.Coordinates for p in curve.Points]
    elif curve.is_a("IfcIndexedPolyCurve") and not any(s.is_a("IfcArcIndex") for s in curve.Segments or ()):
        points = curve.Points.CoordList
    else:
        return None
    low = np.array([(p[0], p[1], 0.0) for p in points], float)
    corners = np.vstack((low, low + np.array(solid.ExtrudedDirection.DirectionRatios) * solid.Depth))
    if solid.Position:
        place = np.array(ifcopenshell.util.placement.get_axis2placement(solid.Position))
        corners = corners @ place[:3, :3].T + place[:3, 3]
    corners *= ifcopenshell.util.unit.calculate_unit_scale(element.file) * 1000
    box = np.array((corners.min(0), corners.max(0)))
    # all of them in the corners of the box, and all eight taken: nothing cut off, nothing turned
    is_high = np.abs(corners - box[1]) < 0.1
    if not np.all(is_high | (np.abs(corners - box[0]) < 0.1)) or len(np.unique(is_high, axis=0)) != 8:
        return None
    return box


@functools.lru_cache(maxsize=256)
def _faces(kind: str, w: float, d: float, h: float, pot: bool) -> list[tuple[bool, np.ndarray]]:
    from bonsai.bim.module.furniture import foliage

    return [
        (part == "main", (np.array(points) / 1000)[np.array(triangles)])
        for part, points, triangles, _ in foliage.meshes(kind, w, d, h, pot)
    ]


def leaves_and_wood(element) -> list[tuple[bool, np.ndarray]] | None:
    """[(is leaves, triangles (T,3,3) in metres in its own axes), ...] of a plant, None for anything else."""
    from bonsai.bim.module.furniture import builder, foliage

    data = builder.data_of(element)
    if not data or data["kind"] not in foliage.KINDS or data.get("shape") != foliage.shape_of(data["kind"]):
        return None
    return _faces(data["kind"], data["width"], data["depth"], data["height"], bool(data.get("pot", True)))


def is_plant(element) -> bool:
    from bonsai.bim.module.furniture import builder, foliage

    data = builder.data_of(element)
    return bool(data) and data["kind"] in foliage.KINDS


# --- stored in the IFC file ---


def _context(file, kind: str, view: str):
    import ifcopenshell.api.context
    import ifcopenshell.util.representation

    found = ifcopenshell.util.representation.get_context(file, kind, "Body", view)
    if found is None:
        parent = ifcopenshell.util.representation.get_context(file, kind)
        parent = parent or ifcopenshell.api.context.add_context(file, context_type=kind)
        found = ifcopenshell.api.context.add_context(
            file, context_type=kind, context_identifier="Body", target_view=view, parent=parent
        )
    return found


def _has(element_type, kind: str, view: str) -> bool:
    import ifcopenshell.util.representation

    return ifcopenshell.util.representation.get_representation(element_type, kind, "Body", view) is not None


def store(file, element_type) -> bool:
    """Give a type its 2D shapes, where it has none. Those already there are left alone: they may be drawn by hand."""
    import ifcopenshell.api.geometry
    import ifcopenshell.util.shape_builder
    import ifcopenshell.util.unit

    mm = 0.001 / ifcopenshell.util.unit.calculate_unit_scale(file)
    builder = ifcopenshell.util.shape_builder.ShapeBuilder(file)
    added = False
    for front, kind, view in ((False, "Plan", "PLAN_VIEW"), *((True, "Model", v) for v in VIEWS)):
        if _has(element_type, kind, view) or not (found := of_type(element_type, front)):
            continue
        middle = _middle(element_type)
        items = []
        for line in found[0]:
            points = [(x * mm, middle * mm, y * mm) if front else (x * mm, y * mm) for x, y in line.tolist()]
            closed = len(points) > 3 and np.allclose(points[0], points[-1])
            items.append(builder.polyline(points[:-1] if closed else points, closed=closed))
        shape = builder.get_representation(_context(file, kind, view), items, "Curve3D" if front else "Curve2D")
        ifcopenshell.api.geometry.assign_representation(file, product=element_type, representation=shape)
        added = True
    return added


def _middle(element) -> float:
    """How far behind (-) the origin a plant's middle is, in millimetres."""
    from bonsai.bim.module.furniture import builder

    return -(builder.data_of(element) or {"depth": 0.0})["depth"] / 2


# --- in a drawing ---


def _segments(lines: Lines) -> np.ndarray:
    return np.concatenate([np.stack((line[:-1], line[1:]), axis=1) for line in lines])


def _filled(flat: np.ndarray) -> np.ndarray:
    """Triangles (T,3,2) covering what the lines (N,2,2) enclose: it hides what is behind the piece. Worked out once
    per shape: it takes 0.1-0.2 s for a tree, and a wood has hundreds of the same few."""
    flat = np.ascontiguousarray(flat, dtype=np.float64)
    return _filled_shape(flat.shape, flat.tobytes())


@functools.lru_cache(maxsize=512)
def _filled_shape(size: tuple, numbers: bytes) -> np.ndarray:
    import shapely
    from mathutils.geometry import tessellate_polygon

    flat = np.frombuffer(numbers).reshape(size)
    # lines that nearly meet count as closed: a cushion's outline stops 9 mm from the back it goes in under
    thick = shapely.union_all(shapely.linestrings(flat)).buffer(CLOSES, join_style="mitre")
    shapes = shapely.union_all([shapely.Polygon(g.exterior) for g in _polygons(thick)])
    out = []
    for shape in _polygons(shapes.buffer(-CLOSES, join_style="mitre")):
        ring = np.array(shape.exterior.coords)[:-1]
        corners = tessellate_polygon([[(x, y, 0.0) for x, y in ring]])
        if len(corners):
            out.append(ring[np.array(corners)])
    return np.concatenate(out) if out else np.empty((0, 3, 2))


def heights(entity) -> tuple[float, float] | None:
    """Bottom and top of a piece of our tools above its origin, in metres."""
    import ifcopenshell.util.element

    if entity is None or not any(entity.is_a(c) for c in CLASSES if _known(entity, c)):
        return None
    found = of_type(ifcopenshell.util.element.get_type(entity) or entity)
    return (found[1][0] / 1000, found[1][1] / 1000) if found else None


def _known(entity, ifc_class: str) -> bool:
    return not (ifc_class == "IfcGeographicElement" and entity.file.schema == "IFC2X3")


def _level(entity, top: float) -> float:
    """The height a piece is drawn at in a plan, millimetres: a chair at its seat, so that it goes in under a table."""
    import ifcopenshell.util.element

    from bonsai.bim.module.furniture import builder

    data = builder.data_of(ifcopenshell.util.element.get_type(entity) or entity)
    return min(450.0, top * 0.6) if data and data["kind"] == "CHAIR" else top


def in_plan(entity, matrix: np.ndarray, cut_z: float, stored: np.ndarray | None):
    """(world segments (N,2,3), world triangles that hide what is below), at the piece's top but below the cut.
    stored: the segments of its own 2D representation in its own axes, metres; None works them out."""
    import ifcopenshell.util.element

    found = of_type(ifcopenshell.util.element.get_type(entity) or entity)
    if found is None:
        return None
    flat = _segments(found[0]) / 1000 if stored is None else stored[:, :, :2]
    top = min(matrix[2, 3] + _level(entity, found[1][1]) / 1000, cut_z - BELOW_CUT)

    def world(points, z):
        out = np.concatenate((points, np.zeros((*points.shape[:2], 1))), axis=2) @ matrix[:3, :3].T + matrix[:3, 3]
        out[:, :, 2] = z
        return out

    return world(flat, top), world(_filled(flat), top - 0.01).astype(np.float32)


def from_side(entity, matrix: np.ndarray, point, normal, axis_x, depth: float, stored: np.ndarray | None):
    """The same for a plant in an elevation or section. It is as good as round, so its silhouette always faces the
    viewer. Empty arrays: its middle is in front of the cut or beyond the view."""
    import ifcopenshell.util.element

    element = ifcopenshell.util.element.get_type(entity) or entity
    if not is_plant(element) or (found := of_type(element, front=True)) is None:
        return None
    flat = _segments(found[0]) / 1000 if stored is None else stored[:, :, [0, 2]]
    centre = matrix[:3, :3] @ np.array((0.0, _middle(element) / 1000, 0.0)) + matrix[:3, 3]
    if not 0 < (centre - point) @ normal < depth:
        return np.empty((0, 2, 3)), np.empty((0, 3, 3), np.float32)

    def world(points, back):
        up = np.array((0.0, 0.0, 1.0))
        return centre + points[:, :, :1] * axis_x + points[:, :, 1:] * up + normal * back

    return world(flat, 0.0), world(_filled(flat), 0.01).astype(np.float32)
