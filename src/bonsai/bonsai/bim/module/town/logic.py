"""Town plans: the shapes, in metres, without Blender or IFC (fork, 2026-12-26).

A block is an outline (streets round it) with buildings along some of its sides and a garden for the rest. The usual
measures are those of Cerdà's plan for Barcelona, 1859: 113.3 m, streets of 20 m, corners cut 20 m wide, 16 m high."""

from __future__ import annotations

import math

import numpy as np
import shapely
import shapely.ops
from shapely.affinity import rotate, translate

BLOCK, STREET, CORNER, HEIGHT, DEPTH = 113.3, 20.0, 20.0, 16.0, 20.0
GARDEN = 0.6  # how high the garden lies over the streets
LEAST = 400.0  # m2: what is smaller than this is left over, not a block
SIDES = {  # the sides with buildings, in the block's own frame
    "TWO": ((0, 1), (0, -1)),
    "TWO_ACROSS": ((1, 0), (-1, 0)),
    "L": ((0, 1), (1, 0)),
    "U": ((0, 1), (1, 0), (-1, 0)),
}
PATTERNS = {  # name, name in the project
    "MIXED": ("Mixed", ""),
    "TWO": ("Two Sides", "två sidor"),
    "TWO_ACROSS": ("Two Sides, Across", "två sidor, tvärs"),
    "L": ("L Shape", "vinkel"),
    "U": ("U Shape", "tre sidor"),
    "CLOSED": ("All Round", "slutet"),
    "SOLID": ("Solid", "helt bebyggt"),
    "GARDEN": ("Garden", "trädgård"),
}


class TownError(ValueError):
    pass


def parts(shape) -> list:
    """The polygons in it, without slivers."""
    return [p for p in shapely.get_parts(shape) if p.geom_type == "Polygon" and p.area > 1.0]


def polygon(points) -> shapely.Polygon:
    if len(points) < 3:
        raise TownError("The outline has no area")
    shape = shapely.Polygon(points)
    if shape.convex_hull.area < 1:
        raise TownError("The outline has no area")
    if not shape.is_valid:  # it crosses itself: a loop by a corner is left out
        shape = max(parts(shapely.make_valid(shape)), key=lambda p: p.area, default=None)
        if shape is None:
            raise TownError("The outline crosses itself")
    return shapely.geometry.polygon.orient(shape)


def cut_corners(shape: shapely.Polygon, width: float) -> shapely.Polygon:
    """Every sharp corner is cut off, so that the cut is this wide; less where the sides are short."""
    if width <= 0:
        return shape
    if shape.interiors:
        return shape
    ring = np.array(shapely.geometry.polygon.orient(shape.simplify(0.05)).exterior.coords)[:-1]
    out = []
    for i, at in enumerate(ring):
        back, on = ring[i - 1] - at, ring[(i + 1) % len(ring)] - at
        a, b = np.hypot(*back), np.hypot(*on)
        turn = back[1] * on[0] - back[0] * on[1]  # > 0: it points outwards
        angle = math.degrees(math.acos(np.clip(np.dot(back, on) / (a * b), -1, 1)))
        if turn <= 0 or angle > 125:
            out.append(at)
            continue
        leg = min(width / 2 / math.sin(math.radians(angle) / 2), a * 0.45, b * 0.45)
        out += [at + back / a * leg, at + on / b * leg]
    cut = shapely.Polygon(out)
    return cut if cut.is_valid and cut.area > 1 else shape


def buildings(outline, pattern: str, depth: float, corner: float) -> list[shapely.Polygon]:
    """What is built on a block: everything nearer than depth to one of the sides that the pattern names. The strips
    are measured before the corners are cut, so that their inner side is straight."""
    block = cut_corners(outline, corner)
    strips = shapely.union_all(_strips(outline, pattern, depth))
    return [p for p in parts(strips.intersection(block)) if p.area > (1 if pattern == "SOLID" else 60)]


def _strips(shape, pattern: str, depth: float) -> list:
    if pattern == "GARDEN":
        return []
    if pattern == "SOLID" or depth * 2.2 >= min(_sizes(shape)):
        return [shape]
    if pattern == "CLOSED":
        inner = shape.buffer(-depth, join_style="mitre")
    else:
        inner = shape
        for x, y in SIDES[pattern]:
            inner = inner.intersection(translate(shape, -x * depth, -y * depth))
    return parts(shape.difference(inner))


def _sizes(shape) -> tuple[float, float]:
    box = np.array(shape.minimum_rotated_rectangle.exterior.coords)
    return float(np.hypot(*(box[1] - box[0]))), float(np.hypot(*(box[2] - box[1])))


def mixed(column: int, row: int) -> str:
    """As in Cerdà's plan: strips on two sides, turned now and then so that gardens and views join up, some angles."""
    dice = np.random.default_rng((column + 500) * 1000 + row + 500).random()
    group = (column // 3 + row // 2) % 2
    if dice < 0.14:
        return "L"
    if dice < 0.18:
        return "U"
    return "TWO" if group == (dice > 0.30) else "TWO_ACROSS"


def grid(area: shapely.Polygon, start, along, block: float, street: float, least: float = 0.6) -> list[tuple]:
    """(middle, column, row) of the blocks of a grid that lie in the area. The first block has a corner at start and a
    side in the direction along; the ones at the edge are kept when at least this part of them is inside."""
    pitch, turn = block + street, math.atan2(along[1], along[0])
    flat = translate(rotate(area, -turn, origin=tuple(start), use_radians=True), -start[0], -start[1])
    x0, y0, x1, y1 = flat.bounds
    columns = range(math.floor(x0 / pitch) - 1, math.ceil(x1 / pitch) + 1)
    rows = range(math.floor(y0 / pitch) - 1, math.ceil(y1 / pitch) + 1)
    if len(columns) * len(rows) > 20000:
        raise TownError("More than 20 000 blocks. Draw a smaller area, or larger blocks")
    keys = [(i, j) for i in columns for j in rows]
    low = np.array(keys, float) * pitch
    boxes = shapely.box(low[:, 0], low[:, 1], low[:, 0] + block, low[:, 1] + block)
    shapely.prepare(flat)
    inside = shapely.area(shapely.intersection(boxes, flat)) >= least * block * block
    c, s, out = math.cos(turn), math.sin(turn), []
    for (i, j), (x, y), good in zip(keys, low + block / 2, inside):
        if good:
            out.append(((start[0] + x * c - y * s, start[1] + x * s + y * c), i, j))
    return out


def square(block: float) -> shapely.Polygon:
    h = block / 2
    return shapely.box(-h, -h, h, h)


def road(points, width: float) -> shapely.Polygon:
    """The ground a road takes."""
    line = shapely.LineString(points)
    if line.length < 1:
        raise TownError("The road has no length")
    return line.buffer(width / 2, cap_style="flat", join_style="mitre", mitre_limit=3)


def rows_of_trees(points, width: float, spacing: float = 11.0) -> list[tuple[float, float]]:
    """In two rows on either side of a wide road, one in a narrower one; none where it is too narrow."""
    if width < 28:
        return []
    line, out = shapely.LineString(points), []
    offsets = (width / 2 - 5, width / 2 - 13) if width >= 45 else (width / 2 - 5,)
    for offset in offsets:
        for side in (1, -1):
            row = line.offset_curve(offset * side, join_style="mitre")
            for part in shapely.get_parts(row):
                n = int(part.length // spacing)
                out += [tuple(part.interpolate(spacing * (i + 0.5)).coords[0]) for i in range(n)]
    return out


def old_town(area: shapely.Polygon, size: float, lane: float, seed: int) -> list[tuple[shapely.Polygon, float]]:
    """(outline, height) of irregular quarters: the area is split again and again, a little askew."""
    dice, out, waiting = np.random.default_rng(seed), [], [area]
    if area.area / (size * size) > 3000:
        raise TownError("More than 3000 quarters. Draw a smaller area, or larger quarters")
    while waiting:
        shape = waiting.pop()
        a, b = _sizes(shape)
        if shape.area < size * size * (0.7 + 0.8 * dice.random()) and max(a, b) < size * 2.2:
            out.append(shape)
            continue
        box = np.array(shape.minimum_rotated_rectangle.exterior.coords)
        long = box[1] - box[0] if a > b else box[2] - box[1]
        middle = np.array(shape.centroid.coords[0]) + long * (dice.random() - 0.5) * 0.35
        turn = math.atan2(long[1], long[0]) + math.pi / 2 + (dice.random() - 0.5) * 0.35
        far = np.array((math.cos(turn), math.sin(turn))) * (a + b)
        knee = middle + long / np.hypot(*long) * (dice.random() - 0.5) * size * 0.3  # lanes are never quite straight
        cut = shapely.LineString([middle - far, knee, middle + far])
        split = [p for p in shapely.get_parts(shapely.ops.split(shape, cut)) if p.area > 30]
        if len(split) < 2:
            out.append(shape)
        else:
            waiting += split
    found = []
    for shape in out:
        width = lane * (0.6 + 0.8 * dice.random())
        for p in parts(shape.buffer(-width / 2, join_style="mitre")):
            if p.area < 60:
                continue
            if p.area > 1600 and dice.random() < 0.6:  # a yard
                yard = p.buffer(-13 - 5 * dice.random(), join_style="mitre")
                yard = max(parts(yard), key=lambda y: y.area, default=None)
                if yard is not None and yard.area > 60:
                    p = p.difference(yard)
            found += [(q, round(11 + 8 * dice.random(), 1)) for q in parts(p)]
    return found


def bands(sea: shapely.Polygon, shore, widths=(25, 60, 110, 180, 280, 420, 620)) -> list[shapely.Geometry]:
    """The sea in bands that follow the shore, the outermost last, as on engraved maps."""
    line, out, before = shapely.LineString(shore), [], None
    for width in widths:
        near = line.buffer(width, quad_segs=6)
        band = sea.intersection(near if before is None else near.difference(before))
        if not band.is_empty:
            out.append(band)
        before = near
    rest = sea.difference(before)
    return [*out, rest] if not rest.is_empty else out
