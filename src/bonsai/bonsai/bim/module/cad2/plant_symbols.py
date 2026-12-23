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
# This file was generated with the assistance of an AI coding tool.

"""Plants and trees in plans (fork, 2026-12-23): the whole plant from above, however high the plan is cut.

A leaf that crosses the cut plane used to get the thick pen of a cut wall, and a tree lost its crown. The symbol is
worked out from the settings on the type (Furniture tool): each leaf's outline and middle vein, without what the
leaves above it hide. Nothing is added to the IFC file or the 3D model."""

from __future__ import annotations

import functools
import math

import numpy as np

SHARP = math.radians(50)  # a leaf's tip stays a point, softer corners are rounded
SMALLEST = 0.012  # of the plant's width: shorter bits of a hidden leaf are left out


def _rounded(ring: np.ndarray) -> np.ndarray:
    """A closed outline (N,2, first point not repeated) with its soft corners cut off twice."""
    for _ in range(2):
        if len(ring) < 4:
            break
        before, after = np.roll(ring, 1, axis=0), np.roll(ring, -1, axis=0)
        a, b = ring - before, after - ring
        turn = np.abs(np.arctan2(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0], (a * b).sum(axis=1)))
        out = []
        for p, q, r, angle in zip(before, ring, after, turn):
            out += [q] if angle > SHARP else [q + (p - q) / 4, q + (r - q) / 4]
        ring = np.array(out)
    return ring


def _parts(points: np.ndarray, triangles: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """(point numbers, triangles) of every loose part: a leaf or a stalk."""
    parent = list(range(len(points)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in triangles.tolist():
        parent[root(b)] = root(a)
        parent[root(c)] = root(a)
    roots = np.array([root(i) for i in range(len(points))])
    of_triangle = roots[triangles[:, 0]]
    return [(np.flatnonzero(roots == r), triangles[of_triangle == r]) for r in np.unique(of_triangle)]


def _footprint(points: np.ndarray, triangles: np.ndarray):
    import shapely

    shapes = shapely.polygons(points[triangles][:, :, :2])
    return shapely.union_all(shapes[shapely.area(shapes) > 1e-6], grid_size=0.01)


@functools.lru_cache(maxsize=256)
def symbol(kind: str, width: float, depth: float, height: float, pot: bool) -> np.ndarray:
    """Lines (N,2,2) in the type's own plan, millimetres."""
    import shapely

    from bonsai.bim.module.furniture import foliage

    leaves, vessel = [], None
    for part, points, triangles, uvs in foliage.meshes(kind, width, depth, height, pot):
        points, triangles, uvs = np.array(points, float), np.array(triangles), np.array(uvs)
        if part == "pot":
            vessel = _footprint(points, triangles)
        if part != "main":
            continue
        for ids, faces in _parts(points, triangles):
            uv = uvs[ids]
            if np.allclose(uv, foliage.MIDDLE):  # a stalk
                continue
            shape = _footprint(points, faces)
            vein = None
            if len(ids) > 3 and tuple(uv[0]) == (0.5, 0.0) and tuple(uv[-1]) == (0.5, 1.0):
                vein = shapely.LineString(points[ids[np.isclose(uv[:, 0], 0.5)], :2])
                rings = [np.array(g.exterior.coords)[:-1] for g in getattr(shape, "geoms", [shape]) if not g.is_empty]
                shape = shapely.union_all(
                    [shapely.make_valid(shapely.Polygon(_rounded(r))) for r in rings if len(r) > 2]
                )
            leaves.append((points[ids, 2].mean(), shape, vein))
    leaves.sort(key=lambda leaf: -leaf[0])
    if vessel is not None:
        leaves.append((0.0, vessel, None))

    cover, lines, shortest = shapely.Polygon(), [], width * SMALLEST
    for _, shape, vein in leaves:
        if shape.is_empty:
            continue
        drawn = shapely.union_all([shape.boundary] + ([vein] if vein is not None else []))
        for piece in shapely.get_parts(shapely.line_merge(drawn.difference(cover))):
            if piece.geom_type == "LineString" and piece.length >= shortest:
                xy = np.array(piece.coords)
                lines.append(np.stack((xy[:-1], xy[1:]), axis=1))
        cover = cover.union(shape)
    return np.concatenate(lines) if lines else np.empty((0, 2, 2))


def settings_of(entity) -> tuple | None:
    """What symbol() needs, for a plant made with the Furniture tool in its present shape."""
    import ifcopenshell.util.element

    from bonsai.bim.module.furniture import builder, foliage

    if entity is None or not (entity.is_a("IfcFurnishingElement") or entity.is_a("IfcGeographicElement")):
        return None
    data = builder.data_of(ifcopenshell.util.element.get_type(entity) or entity)
    if not data or data["kind"] not in foliage.KINDS or data.get("shape") != foliage.SHAPE:
        return None
    return data["kind"], data["width"], data["depth"], data["height"], bool(data.get("pot", True))


def lines(entity, matrix: np.ndarray, cut_z: float, top_z: float) -> np.ndarray | None:
    """World segments (N,2,3) of a plant's symbol, at its top but below the cut. None: not such a plant."""
    settings = settings_of(entity)
    if settings is None:
        return None
    flat = symbol(*settings).reshape(-1, 2) / 1000
    world = np.column_stack((flat, np.zeros(len(flat)))) @ matrix[:3, :3].T + matrix[:3, 3]
    world[:, 2] = min(top_z, cut_z - 0.002)
    return world.reshape(-1, 2, 3)
