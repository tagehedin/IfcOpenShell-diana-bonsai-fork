# This file was generated with the assistance of an AI coding tool.

"""2D shapes of furniture and plants (fork, Martin 2026-12-23): a light silhouette in plans, and for plants in
elevations and sections too.

A piece is one calm outline from above. Sofas, armchairs and chairs keep their cushions, seat and back; wash basins,
baths and WCs keep their bowl. The shapes are stored on the types as ordinary IFC representations (Plan/Body/PLAN_VIEW
and Model/Body/ELEVATION_VIEW + SECTION_VIEW), so other programs find them and a shape edited by hand is respected.
A piece of our tools that has none yet is drawn the same way, worked out from its settings.

Fixed fittings and kitchens have a symbol of their own (fittings.py, cabinets/plan.py), and two things more that are
worked out for the drawing and never stored as lines (2027-01-01): what is dashed or only hinted at (more_of), and the
letters of the piece - K, DM, TM - which are text (letters_of)."""

from __future__ import annotations

import functools

import numpy as np

SOFT = ("SOFA", "L_SOFA", "ARMCHAIR", "CHAIR", "LOUNGE_CHAIR", "OTTOMAN")
FITTINGS = ("WC", "BASIN", "BATH")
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
    "IfcFlowController",
    "IfcBuildingElementProxy",
    "IfcTransportElement",
)
Lines = list  # of (N, 2) arrays in millimetres, the first point repeated when closed
# how a line of more_of is drawn. HIDDEN: dashed where something low lies over it (a worktop), else not at all: there its
# own outline is seen. SHOWER: plain, but not in a corner where a mixer hangs, which has the same sign
PLAIN, DASHED, HIDDEN, SHOWER = "PLAIN", "DASHED", "HIDDEN", "SHOWER"
LETTER = 2.5  # mm on paper
WORDS, WORDS_MM = 5, 1.8  # so many characters or more are words: smaller, and along the piece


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
def _of_furniture(kind: str, w: float, d: float, h: float, cord: float, pot: bool, front: bool, shape: str = ""):
    from bonsai.bim.module.cabinets import plan as cabinet_plan
    from bonsai.bim.module.furniture import fittings, foliage, logic, porcelain, side_shapes

    if kind in foliage.KINDS:
        return plant(kind, foliage.meshes(kind, w, d, h, pot), w, front), (0.0, h)
    solids = [side_shapes.flat(s) for s in logic.solids(kind, w, d, h, cord, pot)]
    heights = min(s[2] for s in solids), max(s[3] for s in solids)
    if front:
        return None, heights
    if kind in fittings.KINDS:
        return [np.array(line, float) for line in fittings.plan(kind, w, d, h)], heights
    if kind == "HOB":
        return [np.array(line, float) for line in cabinet_plan.flash(-w / 2, -d, w / 2, 0.0)], heights
    if kind in porcelain.KINDS and shape == porcelain.SHAPE:
        return [np.array(line, float) for line in porcelain.plan(kind, w, d)], heights
    lines = furniture_plan(kind, solids)
    if kind == "BASIN":  # the tap and the drain
        lines += [
            np.array([*ring, ring[0]]) for ring in (logic.circle(0, -55, 16, 12), logic.circle(0, -d * 0.5, 22, 12))
        ]
    return lines, heights


@functools.lru_cache(maxsize=512)
def _of_cabinet(kind: str, w: float, d: float, h: float, plinth: float):
    """(its own outline, what is seen in the worktop over it, (bottom, top)). One box: the 2 mm between two fronts and
    the handle of a fridge are nothing to draw in a plan."""
    from bonsai.bim.module.cabinets import logic, plan

    boxes = [box for _, box in logic.boxes(kind, w, d, h, plinth)]
    outline = np.array([(0.0, -d), (w, -d), (w, 0.0), (0.0, 0.0), (0.0, -d)])
    seen = [np.array(line, float) for line in plan.in_worktop(kind, w, d)]
    top = max(b[5] for b in boxes) + (logic.WORKTOP + logic.HOB_HEIGHT if seen else 0.0)
    return [outline], seen, (min(b[2] for b in boxes), top)


def _cabinet(data: dict):
    from bonsai.bim.module.cabinets import logic

    size = data["width"], data["depth"], data["height"], data.get("plinth", logic.PLINTH)
    return _of_cabinet(data["kind"], *size)


def _turned(element, lines: Lines, middle: float) -> Lines:
    """The type of a mirrored copy keeps the settings of the one it is the mirror image of: its lines are turned."""
    import ifcopenshell.util.element

    from bonsai.bim.module.block import mirrored_types

    if not ifcopenshell.util.element.get_pset(element, mirrored_types.PSET, "Of"):
        return lines
    return [np.column_stack((2 * middle - line[:, 0], line[:, 1])) for line in lines]


def of_type(element, front: bool = False) -> tuple[Lines, tuple[float, float]] | None:
    """(lines, (bottom, top)) in millimetres in the type's own axes, for a piece of the furniture or cabinet tool."""
    from bonsai.bim.module.cabinets import builder as cabinets
    from bonsai.bim.module.furniture import builder, foliage

    if data := builder.data_of(element):
        if data["kind"] in foliage.KINDS and data.get("shape") != foliage.shape_of(data["kind"]):
            return None  # made by an older version: its 3D shape is another plant
        size = (data["width"], data["depth"], data["height"], data.get("cord", 0.0), bool(data.get("pot", True)))
        lines, heights = _of_furniture(data["kind"], *size, front, str(data.get("shape", "")))
        return (lines if front else _turned(element, lines, 0.0), heights) if lines else None
    if not front and (data := cabinets.data_of(element)):
        outline, seen, heights = _cabinet(data)
        return _turned(element, outline + seen, data["width"] / 2), heights
    if not front and element.is_a("IfcFurnishingElement") and (box := _box(element)) is not None:
        (x0, y0, z0), (x1, y1, z1) = box
        return [np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])], (z0, z1)
    return None


def more_of(element) -> list[tuple[str, np.ndarray]]:
    """[(PLAIN, DASHED, HIDDEN or SHOWER, line)] in millimetres in the type's own axes: what a plan shows besides the
    lines of of_type. Doors stand open outside the piece, as they are drawn."""
    from bonsai.bim.module.cabinets import builder as cabinets
    from bonsai.bim.module.cabinets import plan
    from bonsai.bim.module.furniture import builder, fittings

    if data := builder.data_of(element):
        found = fittings.more(data["kind"], data["width"], data["depth"], data["height"])
        middle = 0.0
    elif data := cabinets.data_of(element):
        found, middle = plan.more(data["kind"], data["width"], data["depth"]), data["width"] / 2
    else:
        return []
    if not found:
        return []
    lines = _turned(element, [np.array(line, float) for _, line in found], middle)
    return [(style, line) for (style, _), line in zip(found, lines)]


def letters_of(element) -> list[tuple[str, tuple[float, float], float]]:
    """[(text, its middle (x, y) in millimetres in the type's own axes, height in millimetres on paper)]. They are
    written upright whatever way the piece is turned or mirrored."""
    from bonsai.bim.module.cabinets import builder as cabinets
    from bonsai.bim.module.cabinets import logic as cabinet_logic
    from bonsai.bim.module.furniture import builder, fittings, logic

    if data := builder.data_of(element):
        letter, place = logic.letter_of(data), fittings.letter_place(data["kind"], data["width"], data["depth"])
    elif data := cabinets.data_of(element):
        letter, place = cabinet_logic.letter_of(data), (data["width"] / 2, -data["depth"] / 2)
        if cabinet_logic.KINDS[data["kind"]][0] == "BASE":  # clear of the front of the cabinets that hang over it
            place = place[0], -0.74 * data["depth"]
    else:
        return []
    return [(letter, place, LETTER)] if letter else []


def _board(element):
    """The one extruded solid an element is made of, None for any other shape."""
    import ifcopenshell.util.representation

    body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    if body is None or len(body.Items) != 1 or not body.Items[0].is_a("IfcExtrudedAreaSolid"):
        return None
    return body.Items[0] if body.Items[0].SweptArea.is_a("IfcArbitraryClosedProfileDef") else None


def _corners(curve) -> list | None:
    if curve.is_a("IfcPolyline"):
        return [p.Coordinates for p in curve.Points]
    if curve.is_a("IfcIndexedPolyCurve") and not any(s.is_a("IfcArcIndex") for s in curve.Segments or ()):
        return list(curve.Points.CoordList)
    return None


def _is_worktop(element) -> bool:
    import ifcopenshell.util.element

    from bonsai.bim.module.cabinets import builder as cabinets

    return ifcopenshell.util.element.get_pset(element, cabinets.PSET, cabinets.PART) == "WORKTOP"


def holes_of(element) -> list[tuple[float, float, float, float]]:
    """(x0, y0, x1, y1) in millimetres of what is cut out of a worktop, in its own axes."""
    import ifcopenshell.util.unit

    solid = _board(element)
    if solid is None or not solid.SweptArea.is_a("IfcArbitraryProfileDefWithVoids"):
        return []
    mm = ifcopenshell.util.unit.calculate_unit_scale(element.file) * 1000
    rings = [np.array(points, float)[:, :2] * mm for c in solid.SweptArea.InnerCurves if (points := _corners(c))]
    return [(*ring.min(0).tolist(), *ring.max(0).tolist()) for ring in rings]


def _box(element) -> np.ndarray | None:
    """(lowest, highest) corner in millimetres of a piece without a type that is one plain box: the filler and the
    worktop of a run of cabinets. Read from its shape, as it can have been stretched since it was made."""
    import ifcopenshell.util.placement
    import ifcopenshell.util.unit

    solid = _board(element)
    if solid is None or (solid.SweptArea.is_a("IfcArbitraryProfileDefWithVoids") and not _is_worktop(element)):
        return None
    if (points := _corners(solid.SweptArea.OuterCurve)) is None:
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


def _levels(element) -> list[tuple[Lines, float]] | None:
    """[(lines, height they lie at)] of a cabinet with a sink or a hob: the worktop lies between the two."""
    from bonsai.bim.module.cabinets import builder as cabinets

    if not (data := cabinets.data_of(element)):
        return None
    outline, seen, (_, top) = _cabinet(data)
    if not seen:
        return None
    middle = data["width"] / 2
    return [(_turned(element, outline, middle), data["height"]), (_turned(element, seen, middle), top)]


def _length(flat: np.ndarray) -> float:
    return float(np.linalg.norm(flat[:, 1] - flat[:, 0], axis=1).sum())


def _cover(element, flat: np.ndarray) -> np.ndarray:
    """What a piece hides: what its lines enclose, and for a fitting all between them."""
    from bonsai.bim.module.furniture import builder, fittings

    data = builder.data_of(element)
    if not data or data["kind"] not in fittings.KINDS:
        return _filled(flat)
    import shapely

    hull = np.array(shapely.MultiPoint(flat.reshape(-1, 2)).convex_hull.exterior.coords)
    return _filled(np.stack((hull[:-1], hull[1:]), axis=1))


def in_plan(entity, matrix: np.ndarray, cut_z: float, stored: np.ndarray | None):
    """(world segments (N,2,3), world triangles that hide what is below), at the piece's top but below the cut.
    stored: the segments of its own 2D representation in its own axes, metres; None works them out."""
    import ifcopenshell.util.element

    element = ifcopenshell.util.element.get_type(entity) or entity
    found = of_type(element)
    if found is None:
        return None
    flat = _segments(found[0]) / 1000 if stored is None else stored[:, :, :2]
    parts = [(flat, _level(entity, found[1][1]))]
    levels = _levels(element)
    if levels and (stored is None or abs(_length(flat) - _length(_segments(found[0]) / 1000)) < 0.01):
        parts = [(_segments(lines) / 1000, height) for lines, height in levels]  # not drawn by hand
    lines, faces = [], []
    for flat, height in parts:
        top = min(matrix[2, 3] + height / 1000, cut_z - BELOW_CUT)
        lines.append(_world(flat, matrix, top))
        faces.append(_world(_cover(element, flat), matrix, top - 0.01).astype(np.float32))
    return np.concatenate(lines), np.concatenate(faces)


def _world(points: np.ndarray, matrix: np.ndarray, z: float) -> np.ndarray:
    """Points (N, K, 2) of a piece's own plan, metres, in the model at a height."""
    out = np.concatenate((points, np.zeros((*points.shape[:2], 1))), axis=2) @ matrix[:3, :3].T + matrix[:3, 3]
    out[:, :, 2] = z
    return out


def more_in_plan(entity, matrix: np.ndarray, cut_z: float):
    """({PLAIN, DASHED or HIDDEN: world segments (N,2,3)}, [(text, world place, height on paper, way)]) of a piece of our
    tools, at its own top or just below the cut. way: of its long side in the world, for words; None: upright."""
    import ifcopenshell.util.element

    if entity is None or not any(entity.is_a(c) for c in CLASSES if _known(entity, c)):
        return {}, []
    element = ifcopenshell.util.element.get_type(entity) or entity
    more, letters = more_of(element), letters_of(element)
    if not more and not letters:
        return {}, []
    from bonsai.bim.module.cabinets import builder as cabinets

    data = cabinets.data_of(element)  # of a cabinet under a worktop it is its own top that is hidden
    height = data["height"] if data else of_type(element)[1][1]
    z = min(matrix[2, 3] + height / 1000, cut_z - BELOW_CUT)
    lines: dict[str, list] = {}
    for style, line in more:
        if style == SHOWER and _has_mixer(entity, element, matrix):
            continue
        lines.setdefault(PLAIN if style == SHOWER else style, []).append(line)
    places = []
    for text, place, mm in letters:
        is_words = len(text) >= WORDS
        way = matrix[:3, _long_side(element)] / np.linalg.norm(matrix[:3, _long_side(element)]) if is_words else None
        at = _world(np.array([[place]]) / 1000, matrix, z)[0, 0]
        places.append((text, at, min(mm, WORDS_MM) if is_words else mm, way))
    return {style: _world(_segments(found) / 1000, matrix, z) for style, found in lines.items()}, places


def _long_side(element) -> int:
    """0: it is longest along its back, 1: it is deeper than that."""
    from bonsai.bim.module.cabinets import builder as cabinets
    from bonsai.bim.module.furniture import builder

    data = builder.data_of(element) or cabinets.data_of(element)
    return int(data["depth"] > data["width"])


def _has_mixer(entity, element, matrix: np.ndarray) -> bool:
    """Whether a shower mixer hangs in this shower corner: then that one has the sign of the shower."""
    import ifcopenshell.util.element
    import ifcopenshell.util.placement
    import ifcopenshell.util.unit

    from bonsai.bim.module.furniture import builder

    corner, file = builder.data_of(element), entity.file
    metre = ifcopenshell.util.unit.calculate_unit_scale(file)
    inverse = np.linalg.inv(matrix)
    for kind in file.by_type("IfcValveType"):
        if (builder.data_of(kind) or {}).get("kind") != "SHOWER_MIXER":
            continue
        for mixer in ifcopenshell.util.element.get_types(kind):
            place = ifcopenshell.util.placement.get_local_placement(mixer.ObjectPlacement)[:3, 3] * metre
            x, y, z = inverse[:3, :3] @ place + inverse[:3, 3]
            if abs(x) < corner["width"] / 2000 + 0.05 and -corner["depth"] / 1000 - 0.05 < y < 0.05 and abs(z) < 2.0:
                return True
    return False


def is_fitting(entity) -> bool:
    """A cabinet, or one of the fixed fittings: what has a symbol of its own in a plan."""
    import ifcopenshell.util.element

    from bonsai.bim.module.cabinets import builder as cabinets
    from bonsai.bim.module.furniture import builder, fittings

    element = ifcopenshell.util.element.get_type(entity) or entity
    return bool(cabinets.data_of(element)) or (builder.data_of(element) or {}).get("kind") in fittings.KINDS


def is_see_through(entity) -> bool:
    """Glass and bars: the tiles on the floor are seen between them."""
    import ifcopenshell.util.element

    from bonsai.bim.module.furniture import builder, fittings

    data = builder.data_of(ifcopenshell.util.element.get_type(entity) or entity)
    return bool(data) and data["kind"] in fittings.SEE_THROUGH


def hangs_above(entity) -> bool:
    """A TV, an electrical cabinet: drawn dash-dotted when it hangs above the cut, as the cupboards on a wall are."""
    import ifcopenshell.util.element

    from bonsai.bim.module.furniture import builder, fittings

    if entity is None or not any(
        entity.is_a(c) for c in ("IfcFlowTerminal", "IfcFlowController", "IfcBuildingElementProxy")
    ):
        return False
    data = builder.data_of(ifcopenshell.util.element.get_type(entity) or entity)
    return bool(data) and data["kind"] in fittings.ABOVE_FLOOR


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
