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
"""Vaulted roofs (fork, 2026-12-26): lines beside each other, each with heights of its own, and a vault between every two.
Only numbers here, in metres; no Blender and no IFC."""

import numpy as np
import shapely

ACROSS = 12  # pieces of a vault from one line to the next


class RoofError(Exception):
    """Said to the user as it is."""


PALETTE = {  # ceramic tiles: name in the project, colour as it is seen (sRGB)
    "svart": (28, 22, 24), "mörkbrun": (72, 32, 26), "vinröd": (106, 20, 32), "mörkröd": (148, 24, 28),
    "röd": (200, 28, 34), "ljusröd": (222, 78, 66), "rosa": (226, 150, 140), "lila": (150, 66, 126),
    "mörklila": (84, 36, 78), "mörkorange": (206, 92, 28), "orange": (236, 144, 40), "gul": (244, 200, 48),
    "citrongul": (232, 226, 60), "gulgrön": (176, 194, 50), "ljusgrön": (122, 172, 66), "grön": (52, 132, 60),
    "mörkgrön": (22, 84, 48), "olivgrön": (98, 110, 38), "vit": (240, 236, 224), "beige": (214, 186, 146),
}  # fmt: skip
NAMES = list(PALETTE)
_COLOURS = np.array(list(PALETTE.values()), float)
SEAM = "gul"


def nearest_colours(rgb) -> np.ndarray:
    """Which of the palette is most like each colour (0–255), weighted roughly as the eye does."""
    rgb = np.asarray(rgb, float).reshape(-1, 3)
    mean = (rgb[:, None, 0] + _COLOURS[None, :, 0]) / 2
    d = (rgb[:, None] - _COLOURS[None]) ** 2
    return ((2 + mean / 256) * d[..., 0] + 4 * d[..., 1] + (2 + (255 - mean) / 256) * d[..., 2]).argmin(axis=1)


# ---------------------------------------------------------------- lines


def _smooth(points: np.ndarray) -> np.ndarray:
    """A soft curve through every point that was clicked (centripetal Catmull-Rom: it makes no loops)."""
    if len(points) < 3:
        return points
    ends = np.vstack((2 * points[0] - points[1], points, 2 * points[-1] - points[-2]))
    out = []
    for a, b, c, d in zip(ends, ends[1:], ends[2:], ends[3:]):
        t0 = 0.0
        t1 = t0 + max(np.linalg.norm(b - a), 1e-6) ** 0.5
        t2 = t1 + max(np.linalg.norm(c - b), 1e-6) ** 0.5
        t3 = t2 + max(np.linalg.norm(d - c), 1e-6) ** 0.5
        t = np.linspace(t1, t2, 16, endpoint=False)[:, None]
        a1 = (t1 - t) / (t1 - t0) * a + (t - t0) / (t1 - t0) * b
        a2 = (t2 - t) / (t2 - t1) * b + (t - t1) / (t2 - t1) * c
        a3 = (t3 - t) / (t3 - t2) * c + (t - t2) / (t3 - t2) * d
        b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
        b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
        out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    return np.vstack((*out, points[-1:]))


def length(points) -> float:
    return float(np.linalg.norm(np.diff(np.asarray(points, float), axis=0), axis=1).sum())


def sections(lines: list) -> int:
    return int(np.clip(max(length(line["points"]) for line in lines) / 0.9, 16, 110))


def curve(line: dict, count: int) -> np.ndarray:
    """(count + 1, 3): evenly along the line, with the heights at its start, middle and end on one soft curve."""
    points = np.array(line["points"], float)
    if line.get("curve", "SMOOTH") == "SMOOTH":
        points = _smooth(points)
    along = np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))))
    t = np.linspace(0, 1, count + 1)
    x, y = (np.interp(t * along[-1], along, points[:, i]) for i in (0, 1))
    a, b, c = line["start"], line["middle"], line["end"]
    z = a * (1 - t) * (1 - 2 * t) + b * 4 * t * (1 - t) + c * t * (2 * t - 1)
    return np.column_stack((x, y, z))


def put_in(lines: list, new: dict) -> tuple[list, int]:
    """(lines from side to side, the new one's place). Drawn the other way, it is turned: a vault must not be twisted."""
    if not lines:
        return [new], 0
    ends = lambda line: np.array((line["points"][0], line["points"][-1]), float)
    a, b = ends(lines[0]), ends(new)
    if np.linalg.norm(a - b, axis=1).sum() > np.linalg.norm(a - b[::-1], axis=1).sum():
        new = {**new, "points": new["points"][::-1], "start": new["end"], "end": new["start"]}
    directions = np.array([ends(line)[1] - ends(line)[0] for line in lines]).sum(axis=0)
    side = np.array((directions[1], -directions[0])) / max(np.linalg.norm(directions), 1e-9)
    place = lambda line: float(np.mean(curve(line, 40)[:, :2] @ side))
    at = sum(place(line) < place(new) for line in lines)
    # the first line that was drawn keeps deciding where left is, also when a new one comes before it
    return [*lines[:at], new, *lines[at:]], at


# ---------------------------------------------------------------- vaults


def vault(a: np.ndarray, b: np.ndarray, rise: float) -> np.ndarray:
    """(sections, across, 3). Where the lines come together the vault is lower as well, down to nothing."""
    u = np.linspace(0, 1, ACROSS + 1)[None, :, None]
    grid = a[:, None] * (1 - u) + b[:, None] * u
    wide = np.linalg.norm((b - a)[:, :2], axis=1)
    if wide.max() < 0.05:
        raise RoofError("Two lines lie on each other")
    grid[..., 2] += (rise * wide / wide.max())[:, None] * (4 * u * (1 - u))[0, :, 0][None]
    return grid


def _cells(rows: int, columns: int) -> np.ndarray:
    i, j = np.meshgrid(np.arange(rows - 1), np.arange(columns - 1), indexing="ij")
    a = (i * columns + j).ravel()
    return np.column_stack((a, a + columns, a + columns + 1, a + 1))


def _triangles(quads: np.ndarray) -> np.ndarray:
    return np.vstack((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]))


def tidy(points: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Points in the same place become one, and triangles with nothing left of them go."""
    points, index = np.unique(np.round(points, 4), axis=0, return_inverse=True)
    faces = index.reshape(-1)[faces]
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    return points, faces[keep]


def outward(points: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    corners = points[faces] - points.mean(axis=0)
    volume = np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])).sum()
    return points, faces[:, ::-1] if volume < 0 else faces


def body(grid: np.ndarray, thickness: float) -> tuple[np.ndarray, np.ndarray]:
    """The vault as a closed shell. Steep parts are as thick as flat ones, measured across."""
    rows, columns = grid.shape[:2]
    along, over = np.gradient(grid, axis=0), np.gradient(grid, axis=1)
    normal = np.cross(along, over)
    size = np.linalg.norm(normal, axis=2)
    up = np.where(size > 1e-9, np.abs(normal[..., 2]) / np.maximum(size, 1e-9), 1.0)
    under = grid.copy()
    under[..., 2] -= thickness / np.clip(up, 0.4, 1.0)
    count, top = rows * columns, _cells(rows, columns)
    ring = np.concatenate((
        np.arange(columns), np.arange(1, rows) * columns + columns - 1,
        (rows - 1) * columns + np.arange(columns - 2, -1, -1), np.arange(rows - 2, 0, -1) * columns,
    ))  # fmt: skip
    after = np.roll(ring, -1)
    sides = np.column_stack((ring, after, after + count, ring + count))
    faces = np.vstack((_triangles(top), _triangles(top[:, ::-1] + count), _triangles(sides)))
    return outward(*tidy(np.vstack((grid.reshape(-1, 3), under.reshape(-1, 3))), faces))


def ribs(grid: np.ndarray, every: float, thickness: float, wide: float, deep: float) -> list:
    """Timber arches under the vault, from one line to the other. They reach a little up into the shell."""
    middle = grid[:, grid.shape[1] // 2]
    far = np.concatenate(((0.0,), np.cumsum(np.linalg.norm(np.diff(middle, axis=0), axis=1))))
    count = int((far[-1] - wide) // every)
    out = []
    for at in far[-1] / 2 + (np.arange(count + 1) - count / 2) * every:
        k = int(np.clip(np.searchsorted(far, at) - 1, 0, len(far) - 2))
        t = (at - far[k]) / max(far[k + 1] - far[k], 1e-9)
        row = grid[k] * (1 - t) + grid[k + 1] * t
        if np.linalg.norm(row[-1] - row[0]) < 4 * wide:
            continue  # where the lines come together
        row = row - (0, 0, thickness)
        half = wide / 2
        out.append(sweep(row, [(-half, -deep), (half, -deep), (half, 0.04), (-half, 0.04)]))
    return out


def sweep(line: np.ndarray, ring, closed_ends: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """A profile [(to the side, up)] along a line in space."""
    line, ring = np.asarray(line, float), np.asarray(ring, float)
    along = np.gradient(line, axis=0) if len(line) > 1 else np.array([(1.0, 0, 0)])
    along /= np.maximum(np.linalg.norm(along, axis=1), 1e-9)[:, None]
    side = np.cross(along, (0, 0, 1.0))
    steep = np.linalg.norm(side, axis=1) < 1e-3
    side[steep] = (1.0, 0, 0)
    side /= np.linalg.norm(side, axis=1)[:, None]
    up = np.cross(side, along)
    points = line[:, None] + ring[None, :, :1] * side[:, None] + ring[None, :, 1:] * up[:, None]
    n, m = len(line), len(ring)
    i, j = np.meshgrid(np.arange(n - 1), np.arange(m), indexing="ij")
    a, b = (i * m + j).ravel(), (i * m + (j + 1) % m).ravel()
    faces = _triangles(np.column_stack((a, b, b + m, a + m)))
    if closed_ends:
        fan = np.array([(0, k + 1, k) for k in range(1, m - 1)])
        faces = np.vstack((faces, fan, fan[:, ::-1] + (n - 1) * m))
    return outward(points.reshape(-1, 3), faces)


def tube(line, radius: float, sides: int = 8):
    turn = np.arange(sides) * 2 * np.pi / sides
    return sweep(line, np.column_stack((np.cos(turn), np.sin(turn))) * radius)


def join(meshes: list) -> tuple[np.ndarray, np.ndarray]:
    points, faces, at = [], [], 0
    for p, f in meshes:
        points.append(p)
        faces.append(np.asarray(f) + at)
        at += len(p)
    return np.vstack(points), np.vstack(faces)


# ---------------------------------------------------------------- tiles


def outline(grid: np.ndarray):
    """The vault from above."""
    flat = grid[..., :2].reshape(-1, 2)
    quads = shapely.polygons(flat[_cells(*grid.shape[:2])])
    return shapely.union_all(shapely.buffer(quads, 0), grid_size=0.001)


def _middle(cells: np.ndarray, size: float) -> np.ndarray:
    """Of the hexagons (column, row); size is from flat side to flat side."""
    column, row = cells[:, 0], cells[:, 1]
    return np.column_stack(((column + (row % 2) * 0.5) * size, row * size * np.sqrt(3) / 2))


def cells_in(shape, size: float) -> np.ndarray:
    x0, y0, x1, y1 = shape.bounds
    high = size * np.sqrt(3) / 2
    gx, gy = np.meshgrid(
        np.arange(np.floor(x0 / size) - 1, np.ceil(x1 / size) + 2),
        np.arange(np.floor(y0 / high) - 1, np.ceil(y1 / high) + 2),
    )
    return np.column_stack((gx.ravel(), gy.ravel())).astype(int)


def tiles(grid: np.ndarray, size: float, lift: float = 0.06):
    """[(cell, points, triangles)]: hexagons that follow the vault and are cut at its edges."""
    shape = outline(grid)
    cells = cells_in(shape, size)
    turn = (np.arange(6) + 0.5) * np.pi / 3
    one = np.column_stack((np.cos(turn), np.sin(turn))) * size / np.sqrt(3)
    hexagons = shapely.polygons(_middle(cells, size)[:, None] + one[None])
    shapely.prepare(shape)
    near = shapely.intersects(shape, hexagons)
    cells, hexagons = cells[near], hexagons[near]
    whole = shapely.contains(shape, hexagons)
    pieces, owners = [], []
    for k, (hexagon, inside) in enumerate(zip(hexagons, whole)):
        if inside:
            corners = shapely.get_coordinates(hexagon)[:6]
            middle = corners.mean(axis=0)
            pieces.append((np.vstack((corners, middle)), np.array([(i, (i + 1) % 6, 6) for i in range(6)])))
            owners.append(k)
            continue
        for part in shapely.get_parts(shapely.intersection(hexagon, shape)):
            if part.geom_type != "Polygon" or part.area < size * size * 0.004:
                continue
            for triangle in shapely.get_parts(shapely.constrained_delaunay_triangles(part)):
                ring = shapely.get_coordinates(shapely.geometry.polygon.orient(triangle))[:3]
                pieces.append((ring, np.array([(0, 1, 2)])))
                owners.append(k)
    if not pieces:
        return []
    z = heights(grid, np.vstack([p for p, _f in pieces]))
    # a flat tile cuts through a vault that bulges under it: every tile is lifted by as much as it does
    corners, whose, at = [], [], 0
    for k, (points, faces) in zip(owners, pieces):
        corners.append(np.column_stack((points, z[at : at + len(points)]))[faces])
        whose.append(np.full(len(faces), k))
        at += len(points)
    corners, whose = np.vstack(corners), np.concatenate(whose)
    raised = np.zeros(len(cells))
    for weights in (
        (0.5, 0.5, 0),
        (0, 0.5, 0.5),
        (0.5, 0, 0.5),
        (0.25, 0.25, 0.5),
        (0.5, 0.25, 0.25),
        (0.25, 0.5, 0.25),
    ):
        inside = np.einsum("ijk,j->ik", corners, np.array(weights))
        np.maximum.at(raised, whose, heights(grid, inside[:, :2]) - inside[:, 2])
    raised += lift
    out, at = [], 0
    for k, (points, faces) in zip(owners, pieces):
        out.append(
            (tuple(int(c) for c in cells[k]), np.column_stack((points, z[at : at + len(points)] + raised[k])), faces)
        )
        at += len(points)
    return out


def heights(grid: np.ndarray, places: np.ndarray) -> np.ndarray:
    """Of the vault at places in plan."""
    points = grid.reshape(-1, 3)
    faces = _triangles(_cells(*grid.shape[:2]))
    a, b, c = (points[faces[:, i]] for i in range(3))
    area = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    keep = np.abs(area) > 1e-8
    a, b, c, area = a[keep], b[keep], c[keep], area[keep]
    tree = shapely.STRtree(shapely.polygons(np.stack((a[:, :2], b[:, :2], c[:, :2]), axis=1)))
    found = tree.nearest(shapely.points(places))
    a, b, c, area = a[found], b[found], c[found], area[found]
    v = ((places[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (places[:, 1] - a[:, 1])) / area
    w = ((b[:, 0] - a[:, 0]) * (places[:, 1] - a[:, 1]) - (places[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])) / area
    v, w = np.clip(v, 0, 1), np.clip(w, 0, 1)
    return a[:, 2] + v * (b[:, 2] - a[:, 2]) + w * (c[:, 2] - a[:, 2])


def fruit(cells: np.ndarray, size: float) -> np.ndarray:
    """Fruit among leaves, as numbers of the palette: large round patches with a shaded side, every tile a little off."""
    middle = _middle(cells, size)
    # by the cell itself, so that a tile keeps its colour when the roof grows
    noise = lambda a, b, k: np.modf(np.abs(np.sin(a * 12.9898 + b * 78.233 + k * 37.719) * 43758.5453))[0]
    dice = noise(cells[:, 0], cells[:, 1], 0)
    greens = [NAMES.index(n) for n in ("mörkgrön", "grön", "grön", "ljusgrön", "olivgrön", "gulgrön", "citrongul")]
    wave = np.sin(middle[:, 0] / 5.1) * np.cos(middle[:, 1] / 6.7) / 2 + 0.5
    out = np.array(greens)[np.clip(((wave * 0.7 + dice * 0.3) * len(greens)).astype(int), 0, len(greens) - 1)]
    kinds = [
        [NAMES.index(n) for n in names]
        for names in (
            ("rosa", "ljusröd", "röd", "röd", "mörkröd", "vinröd"),
            ("citrongul", "gul", "orange", "orange", "mörkorange", "ljusröd"),
            ("rosa", "lila", "lila", "mörklila", "mörklila", "svart"),
            ("ljusröd", "vinröd", "mörkbrun", "mörkbrun", "svart", "svart"),
        )
    ]
    apart = 11.0
    square = np.floor(middle / apart)
    closest = np.full(len(cells), np.inf)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            home = square + (dx, dy)
            at = (home + 0.5 + 0.6 * np.column_stack([noise(home[:, 0], home[:, 1], k) - 0.5 for k in (1, 2)])) * apart
            radius = 3.2 + 2.6 * noise(home[:, 0], home[:, 1], 3)
            far = np.linalg.norm(middle - at, axis=1) / radius
            mine = (far < 1) & (far < closest)
            light = np.linalg.norm(middle - at + radius[:, None] * 0.35, axis=1) / radius / 1.4
            shade = np.clip(((light + (dice - 0.5) * 0.35) * 6).astype(int), 0, 5)
            kind = (noise(home[:, 0], home[:, 1], 4) * len(kinds)).astype(int)
            out[mine] = np.array(kinds)[kind[mine], shade[mine]]
            closest[mine] = far[mine]
    return out


# ---------------------------------------------------------------- arch and column


def arch(a, b, base: float, rise: float, depth: float, pipe: float = 0.2):
    """Two curved pipes with a zigzag between them, and a rod that ties the feet together."""
    a, b = np.array(a, float), np.array(b, float)
    span = float(np.linalg.norm(b - a))
    if span < 1:
        raise RoofError("The two feet are too close to each other")
    count = max(8, int(round(span / max(depth, 0.5) / 1.1)))
    fine = np.linspace(0, 1, count * 2 + 1)

    def at(t, lower: float):
        t = np.asarray(t, float)
        flat = a + (b - a) * t[:, None]
        # the lower pipe meets the upper one at the feet
        return np.column_stack((flat, base + 4 * rise * t * (1 - t) - lower * np.sin(np.pi * t) ** 0.5))

    top, low = at(fine, 0.0), at(fine, depth)
    parts = [tube(top, pipe / 2), tube(low, pipe / 2)]
    for i in range(1, count * 2):
        ends = (top[i], low[i + 1]) if i % 2 else (low[i], top[i + 1])
        if i + 1 < count * 2:
            parts.append(tube(ends, pipe / 4, 6))
    parts.append(tube((top[0], top[-1]), pipe / 6, 6))
    return join(parts)


def tree(heads: list, fork: float, trunk: float, branch: float):
    """((trunk mesh), (branches mesh)) with the foot at zero. heads: where the branches end."""
    turn = np.arange(12) * np.pi / 6
    ring = np.column_stack((np.cos(turn), np.sin(turn)))
    rows = [(0.0, trunk * 0.42), (fork * 0.7, trunk * 0.42), (fork, trunk * 0.62)]
    points = np.vstack([np.column_stack((ring * r, np.full(12, z))) for z, r in rows])
    i, j = np.meshgrid(np.arange(len(rows) - 1), np.arange(12), indexing="ij")
    p, q = (i * 12 + j).ravel(), (i * 12 + (j + 1) % 12).ravel()
    faces = _triangles(np.column_stack((p, q, q + 12, p + 12)))
    fan = np.array([(0, k + 1, k) for k in range(1, 11)])
    faces = np.vstack((faces, fan, fan[:, ::-1] + 24))
    arms = [tube(((*(np.array(h[:2]) * 0.08), fork), h), branch / 2) for h in heads]
    return outward(points, faces), join(arms)
