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
"""What a drawing cuts, put together as it is built (fork, 2027-01-02).

A model has one body per wall, and they only stand against each other. A drawing made from the bodies alone shows the
end of one wall against the boards of the next. Here the cut goes layer by layer, by how strong the materials are
(cad2/strength.py), as in Archicad:
- where two walls meet in a plan, each layer goes on into the corner until it has met a layer as strong as itself. So
  the studs of two walls meet, and the boards turn the corner around them;
- where two elements lie in each other, the stronger one is drawn;
- the same material in two elements is one area, without a line.
Linked models take part, a whole element at a time. The model itself is never changed.

Left as they are: curved walls in corners, walls that meet at less than about ten degrees, and a layer that has nothing
as strong as itself to meet (a concrete wall against a stud wall ends where it was modelled)."""

from __future__ import annotations

import sqlite3
from typing import NamedTuple

import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import layer_colours, strength, wall_joints

CLASSES = ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering", "IfcColumn", "IfcBeam", "IfcFooting", "IfcPile")
SLOPED = ("IfcStairFlight", "IfcRampFlight", "IfcRamp")  # only in sections: a plan has its own symbols for them
POSTS = ("IfcColumn", "IfcBeam", "IfcPile")
GRID = 1e-4  # m
NEAR = 0.003  # m: walls this close meet
BESIDE = 0.0015  # m: how far from a line it is looked at what lies there
LEAST = 1e-6  # m2
SIDE = 0.03  # m: how much of a wall is looked for beside a corner
PARALLEL = 0.17  # sine of the angle
AGAIN = 0.01  # of a strength: how much weaker each further layer of the same strength is, out from the middle


class Kind(NamedTuple):
    """What a piece of the cut is made of."""

    material: tuple  # (name, status): the same in two elements = one area
    strength: float
    place: int  # the how many-eth layer of this material it is, out from the middle of the wall
    many: int  # how many of them there are on that side
    colour: str | None


class Part:
    """One element of the cut."""

    def __init__(self, area, key, thin, linked, outlined, status):
        self.area, self.key, self.thin = area, key, thin
        self.linked, self.outlined, self.status = linked, outlined, status
        self.pieces: list[tuple] = []  # [(area, Kind)]
        self.across = self.along = None  # of a straight wall in a plan: directions in the picture
        self.layers: list[tuple] = []  # [(from, to, Kind)] along `across`
        self.is_layered = False


def area_of(segments: np.ndarray):
    """What the lines (S, 2, 2) go round. None: they do not close."""
    import shapely

    lines = shapely.set_precision(shapely.linestrings(segments), GRID)
    lines = lines[~shapely.is_empty(lines)]
    if not len(lines):
        return None
    area = shapely.build_area(shapely.union_all(lines))
    if area.is_empty or area.length < 0.9 * float(shapely.length(shapely.union_all(lines))):
        return None  # a part of the outline would be lost
    return area


def _areas(shape) -> list:
    return [g for g in getattr(shape, "geoms", [shape]) if g.geom_type == "Polygon" and g.area > LEAST / 10]


def _common(a, b):
    """What two areas share, without the lines and points where they only touch."""
    import shapely

    return shapely.union_all(_areas(shapely.intersection(a, b, grid_size=GRID)))


def _only_areas(shapes: np.ndarray) -> np.ndarray:
    import shapely

    odd = np.flatnonzero(~np.isin(shapely.get_type_id(shapes), (3, 6)))
    for i in odd:
        shapes[i] = shapely.union_all(_areas(shapes[i])) if _areas(shapes[i]) else shapely.Polygon()
    return shapes


def _without(a, b):
    import shapely

    return shapely.union_all(_areas(shapely.difference(a, b, grid_size=GRID)))


def kinds(layers: list[tuple]) -> list[Kind]:
    """layers: [(material, strength, colour)] from one side to the other. Of layers that are equally strong, the one
    nearer to the strongest layer comes first, so that two boards keep their order round a corner."""
    if not layers:
        return []
    core = max(range(len(layers)), key=lambda i: (layers[i][1], -abs(i - (len(layers) - 1) / 2)))
    out = []
    for i, (material, strong, colour) in enumerate(layers):
        inner = layers[core + 1 : i] if i > core else layers[i + 1 : core]  # between it and the strongest
        side = layers[core + 1 :] if i > core else layers[:core]
        out.append(
            Kind(
                material,
                strong - AGAIN * sum(s == strong for _m, s, _c in inner),
                sum(m == material for m, _s, _c in inner),
                sum(m == material for m, _s, _c in side),
                colour,
            )
        )
    return out


class Cut:
    def __init__(self, fills: layer_colours.Fills):
        self.fills = fills
        self.plane = fills.plane
        self.is_plan = abs(self.plane[1][2]) > 0.999
        self.parts: list[Part] = []
        self._waiting: list[tuple] = []  # linked elements whose material is not known yet: (part, database, guid)
        self._materials: dict[int, tuple] = {}
        self._solid = None
        self.is_plain = False  # one white body: what it is made of is left out
        self.plain_colour: str | None = None  # or in this colour
        file = tool.Ifc.get()
        self.unit = ifcopenshell.util.unit.calculate_unit_scale(file) if file else 1.0

    # ---------------------------------------------------------------- what is cut

    def takes(self, ifc_class: str) -> bool:
        return ifc_class.startswith(CLASSES + (() if self.is_plan else SLOPED))

    def _flat(self, segments: np.ndarray) -> np.ndarray:
        point, _normal, ax, ay = self.plane
        return ((segments.reshape(-1, 3) - point) @ np.stack((ax, ay), axis=1)).reshape(-1, 2, 2)

    def _material(self, id_: int) -> tuple:
        """(name, strength, colour)"""
        if id_ not in self._materials:
            material = tool.Ifc.get().by_id(id_)
            name = (material.Name or "").strip().casefold() or f"#{id_}"
            self._materials[id_] = (name, strength.of(material), self.fills.colours.get(id_))
        return self._materials[id_]

    def _as_one(self, part: Part, ifc_class: str) -> list[tuple]:
        """A flight of stairs lies on the floor: there is a line between them."""
        body = "flight" if ifc_class.startswith(SLOPED) else "plain"
        kind = kinds([((body, part.status), strength.UNKNOWN, self.plain_colour)])[0]
        return [(p, kind) for p in _areas(part.area)]

    def add(self, entity, key: str, thin: str, status: str, segments: np.ndarray, matrix: np.ndarray) -> bool:
        """One of the project's own elements. False: it is to be drawn as it was cut."""
        if not self.takes(entity.is_a()) or (area := area_of(self._flat(segments))) is None:
            return False
        part = Part(area, key, thin, False, False, status)
        if self.is_plain:
            part.pieces = self._as_one(part, entity.is_a())
            self.parts.append(part)
            return True
        axis, layers = layer_colours.layers_of(entity, self.unit)
        layers = [l for l in layers if l[1] - l[0] > 1e-6]
        if layers:
            found = [(self._material(m) if m else (f"?{entity.id()}", strength.UNKNOWN, None)) for *_, m in layers]
        else:
            kind = wall_joints.signature(entity) if entity.is_a("IfcWall") else None
            found = [(f"type {kind}" if kind else f"?{entity.id()}", strength.UNKNOWN, None)]
            layers = [(-np.inf, np.inf, 0)]
        if entity.is_a().startswith(POSTS):
            found = [(name, max(s, strength.POSTS), colour) for name, s, colour in found]
        named = kinds([((name, status), s, colour) for name, s, colour in found])
        part.is_layered = len(named) > 1
        if len(layers) == 1:
            part.pieces = [(p, named[0]) for p in _areas(area)]
        else:
            inv = np.linalg.inv(matrix)
            left = area
            for (low, high, _m), kind in zip(layers, named):
                piece = _common(area, self.fills._band(entity, area, inv, matrix, axis, low, high))
                part.pieces += [(p, kind) for p in _areas(piece)]
                left = _without(left, piece)
            # a body that is thicker than its layers say: what is over belongs to the strongest
            left = _common(left.buffer(-BESIDE).buffer(BESIDE, join_style="mitre"), left)
            if _areas(left):
                strongest = max(named, key=lambda k: k.strength)
                part.pieces += [(p, strongest._replace(colour=None)) for p in _areas(left)]
        if self.is_plan and axis == 1 and entity.is_a("IfcWall"):
            self._direct(part, entity, layers, named, matrix)
        self.parts.append(part)
        return True

    def _direct(self, part: Part, entity, layers, named, matrix) -> None:
        """How the layers of a straight wall lie in the picture."""
        from bonsai.bim.module.model.curved_wall import arc_of

        point, normal, ax, ay = self.plane
        inv = np.linalg.inv(matrix)
        if abs(float(inv[2, :3] @ normal)) < 0.999 or arc_of(entity):
            return
        across = np.array((inv[1, :3] @ ax, inv[1, :3] @ ay))
        start = float(inv[1, :3] @ point + inv[1, 3])
        size = float(np.hypot(*across))
        if size < 0.5:
            return
        across, start = across / size, start / size
        import shapely

        reach = shapely.get_coordinates(part.area) @ across
        low, high = float(reach.min()), float(reach.max())
        for (a, b, _m), kind in zip(layers, named):
            a, b = max(a / size - start, low), min(b / size - start, high)
            if b - a > 1e-5:
                part.layers.append((a, b, kind))
        part.layers.sort(key=lambda l: l[0])
        if part.layers:
            part.across, part.along = across, np.array((-across[1], across[0]))

    def add_linked(self, ifc_class: str, key: str, outlined: bool, status: str, segments, guid: str, database) -> bool:
        """An element of a linked model. Its materials are asked for once, when all of them are known."""
        if not self.takes(ifc_class) or (area := area_of(self._flat(segments))) is None:
            return False
        part = Part(area, key, key, True, outlined, status)
        if self.is_plain:
            part.pieces = self._as_one(part, ifc_class)
        else:
            self._waiting.append((part, database, guid, ifc_class))
        self.parts.append(part)
        return True

    def _ask(self, connections: dict) -> None:
        wanted: dict[str, list[str]] = {}
        for _part, database, guid, _class in self._waiting:
            wanted.setdefault(database, []).append(guid)
        found: dict[tuple, list[str]] = {}
        for database, guids in wanted.items():
            con = connections.get(database)
            for i in range(0, len(guids) if con else 0, 500):
                some = guids[i : i + 500]
                try:
                    rows = con.execute(
                        "SELECT e.global_id, p.value FROM elements e JOIN properties p ON p.element_id = e.id "
                        f"WHERE e.global_id IN ({','.join('?' * len(some))}) AND p.set_name = 'IFC Material' "
                        "AND (p.name LIKE 'Layer % Material' OR p.name LIKE 'Material%Name') ORDER BY p.rowid",
                        some,
                    ).fetchall()
                except sqlite3.Error:
                    continue
                for guid, name in rows:
                    found.setdefault((database, guid), []).append(name or "")
        for part, database, guid, ifc_class in self._waiting:
            names = found.get((database, guid)) or []
            strong = [strength.usual(n) for n in names]
            best = max(strong, default=strength.UNKNOWN)
            name = names[strong.index(best)].strip().casefold() if names else f"?{guid}"
            if ifc_class.startswith(POSTS):
                best = max(best, strength.POSTS)
            kind = Kind((name, part.status), float(best), 0, 1, None)
            part.pieces = [(p, kind) for p in _areas(part.area)]
        self._waiting = []

    # ---------------------------------------------------------------- how it is put together

    def solve(self, connections: dict) -> None:
        self._ask(connections)
        if self.is_plan:
            self._corners()
        self._overlaps()
        for part in self.parts:
            for piece, kind in part.pieces:
                if kind.colour:
                    self.fills._keep(kind.colour, piece)

    def _corners(self) -> None:
        import shapely

        walls = [p for p in self.parts if p.layers]
        if len(walls) < 2:
            return
        shapes = [p.area for p in walls]
        tree = shapely.STRtree(shapes)
        first, second = tree.query(shapes, predicate="dwithin", distance=NEAR)
        meetings = []
        for i, j in zip(first, second):
            if i < j and walls[i].status == walls[j].status:
                if (corner := _corner(walls[i], walls[j])) is not None:
                    meetings.append(corner)
        if meetings:  # the ground must be built on, by these two or by others that meet there
            squares = np.array([m[2] for m in meetings], dtype=object)
            of, by = tree.query(squares, predicate="intersects")
            covered = _only_areas(shapely.intersection(squares[of], np.array(shapes, dtype=object)[by]))
            full = [shapely.union_all(covered[of == n]).area > 0.7 * squares[n].area for n in range(len(squares))]
            meetings = [m for m, is_full in zip(meetings, full) if is_full]
        if not meetings:
            return
        # corners that share ground are worked out together: three walls that meet, or two from either side
        squares = [m[2] for m in meetings]
        group = list(range(len(meetings)))

        def root(i):
            while group[i] != i:
                i = group[i]
            return i

        for i, j in zip(*shapely.STRtree(squares).query(squares, predicate="intersects")):
            if i < j and root(i) != root(j) and shapely.area(squares[i].intersection(squares[j])) > LEAST:
                group[root(j)] = root(i)
        together: dict[int, list] = {}
        for i, meeting in enumerate(meetings):
            together.setdefault(root(i), []).append(meeting)
        done = [d for some in together.values() for d in _join(some)]
        if not done:
            return
        rows = [(wall, i) for wall in walls for i in range(len(wall.pieces))]
        pieces = np.array([wall.pieces[i][0] for wall, i in rows], dtype=object)
        taken = np.array([d[0] for d in done], dtype=object)
        under: dict[int, list[int]] = {}
        for n, t in zip(*shapely.STRtree(taken).query(pieces, predicate="intersects")):
            under.setdefault(int(n), []).append(int(t))
        left: dict[int, list] = {id(wall): [] for wall in walls}
        for n, (wall, i) in enumerate(rows):
            piece, kind = wall.pieces[i]
            rest = _areas(_without(piece, shapely.union_all(taken[under[n]]))) if n in under else [piece]
            left[id(wall)] += [(p, kind) for p in rest]
        for wall in walls:
            wall.pieces = left[id(wall)] + [(area, kind) for area, kind, of in done if of is wall]

    def _overlaps(self) -> None:
        """Where elements lie in each other, the stronger one is drawn."""
        import shapely

        rows = [(part, i) for part in self.parts for i in range(len(part.pieces))]
        if not rows:
            return
        shapes = [part.pieces[i][0] for part, i in rows]
        a, b = shapely.STRtree(shapes).query(shapes, predicate="intersects")
        keep = a < b
        a, b = a[keep], b[keep]
        keep = np.array([rows[i][0] is not rows[j][0] for i, j in zip(a, b)], bool)
        a, b = a[keep], b[keep]
        if not len(a):
            return
        shapes = np.array(shapes, dtype=object)
        keep = shapely.area(shapely.intersection(shapes[a], shapes[b])) > LEAST
        taken: dict[int, list] = {}
        for i, j in zip(a[keep], b[keep]):
            (pi, ni), (pj, nj) = rows[i], rows[j]
            ki, kj = pi.pieces[ni][1], pj.pieces[nj][1]
            if ki.material == kj.material or pi.status != pj.status:
                continue
            # equally strong: what was drawn here goes before what was linked
            i_wins = (ki.strength, not pi.linked) >= (kj.strength, not pj.linked)
            winner, loser = (i, j) if i_wins else (j, i)
            taken.setdefault(loser, []).append(shapely.Polygon(shapes[winner].exterior))  # not inside a hollow post
        gone: dict[int, set] = {}
        for n, others in taken.items():
            part, i = rows[n]
            shape, kind = part.pieces[i]
            left = _without(shape, shapely.union_all(others))
            part.pieces += [(p, kind) for p in _areas(left)]
            gone.setdefault(id(part), set()).add(i)
        for part in self.parts:
            if out := gone.get(id(part)):
                part.pieces = [p for i, p in enumerate(part.pieces) if i not in out]

    def lines(self) -> list[tuple[str, np.ndarray, bool, bool]]:
        """[(layer, its lines (N, 2, 3), whether it is a thin line between layers, whether it is an outline of a link
        drawn as outlines)]. Call solve() first."""
        import shapely

        rows = [(n, part, kind) for n, part in enumerate(self.parts) for _shape, kind in part.pieces]
        shapes = np.array([shape for part in self.parts for shape, _kind in part.pieces], dtype=object)
        if not len(shapes):
            return []
        net = shapely.union_all(shapely.boundary(shapes), grid_size=GRID)
        net = shapely.get_parts(shapely.line_merge(net)) if net.geom_type != "LineString" else np.array([net])
        ends = [shapely.get_coordinates(g) for g in net]
        ends = np.concatenate([np.stack((c[:-1], c[1:]), axis=1) for c in ends if len(c) > 1])
        way = ends[:, 1] - ends[:, 0]
        size = np.hypot(way[:, 0], way[:, 1])
        ends, way, size = ends[size > GRID / 2], way[size > GRID / 2], size[size > GRID / 2]
        side = np.column_stack((-way[:, 1], way[:, 0])) / size[:, None] * BESIDE
        middle = ends.mean(axis=1)
        tree = shapely.STRtree(shapes)
        power = np.array([kind.strength for _n, _part, kind in rows])
        beside = []
        for sign in (1, -1):
            of, there = tree.query(shapely.points(middle + sign * side), predicate="intersects")
            best = np.full(len(ends), -1)
            order = np.argsort(power[there], kind="stable")  # of several, the strongest is written last
            best[of[order]] = there[order]
            beside.append(best)
        drawn: dict[tuple, list[int]] = {}
        for i, (a, b) in enumerate(zip(*beside)):
            if a < 0 and b < 0:  # thinner than what is looked at: a foil in the air
                continue
            if a < 0 or b < 0:
                part, thin = rows[max(a, b)][1], False
            else:
                (na, pa, ka), (nb, pb, kb) = rows[a], rows[b]
                if na == nb:
                    if ka == kb:
                        continue
                    part, thin = pa, True
                else:
                    if ka.material == kb.material and (ka.place == kb.place or min(ka.many, kb.many) < 2):
                        continue
                    # inside two walls of layers that were put together it is a line like those between the layers
                    part, thin = (pa if ka.strength >= kb.strength else pb), pa.is_layered and pb.is_layered
            drawn.setdefault((part.thin if thin else part.key, thin, part.outlined and not thin), []).append(i)
        point, _normal, ax, ay = self.plane
        out = []
        for (key, thin, outlined), some in drawn.items():
            whole = shapely.line_merge(
                shapely.union_all(shapely.linestrings(ends[some]))
            )  # one line, not one per piece it passed
            runs = [shapely.get_coordinates(g) for g in shapely.get_parts(shapely.simplify(whole, GRID / 2))]
            flat = np.concatenate([np.stack((c[:-1], c[1:]), axis=1) for c in runs])
            out.append((key, point + flat[:, :, :1] * ax + flat[:, :, 1:] * ay, thin, outlined))
        return out

    def covered(self, stem: str):
        """All that the elements of one kind cover."""
        import shapely

        return shapely.union_all([part.area for part in self.parts if part.key.startswith(stem)])

    def outside(self, segments: np.ndarray) -> np.ndarray:
        """What is left (M, 2, 3) of the lines (N, 2, 3) behind the cut: what lies behind something that is cut can not
        be seen, such as the ends of two walls that are one in the drawing."""
        import shapely

        if self._solid is None:
            shapes = [shape for part in self.parts for shape, _kind in part.pieces]
            # without the cracks between elements, and not the outline itself
            self._solid = shapely.union_all(shapes).buffer(BESIDE, join_style="mitre").buffer(-2 * BESIDE)
            shapely.prepare(self._solid)
        if self._solid.is_empty or not len(segments):
            return segments
        flat = self._flat(segments)
        lines = shapely.linestrings(flat)
        hit = np.flatnonzero(shapely.intersects(self._solid, lines))
        if not len(hit):
            return segments
        whole = np.delete(segments, hit, axis=0)
        hit = hit[~shapely.covers(self._solid, lines[hit])]
        # the walls of a storey are one large area: each line is cut by the little of it that it runs through
        x0, y0, x1, y1 = shapely.bounds(lines[hit]).T if len(hit) else np.zeros((4, 0))
        near = [shapely.clip_by_rect(self._solid, *box) for box in zip(x0 - SIDE, y0 - SIDE, x1 + SIDE, y1 + SIDE)]
        parts, of = shapely.get_parts(shapely.difference(lines[hit], np.array(near, dtype=object)), return_index=True)
        keep = shapely.length(parts) > BESIDE
        parts, of = parts[keep], hit[of[keep]]
        if not len(parts):
            return whole
        ends = np.array([shapely.get_coordinates(g)[[0, -1]] for g in parts])
        start, way = flat[of, 0], flat[of, 1] - flat[of, 0]
        along = ((ends - start[:, None]) * way[:, None]).sum(axis=2) / (way**2).sum(axis=1)[:, None]
        a, b = segments[of, 0][:, None], segments[of, 1][:, None]
        return np.concatenate((whole, a + (b - a) * along[:, :, None]))


# -------------------------------------------------------------------- where walls meet


def _between(a: Part, low_a: float, high_a: float, b: Part, low_b: float, high_b: float):
    """What lies between two lines along one wall and two along the other."""
    import shapely

    inv = np.linalg.inv(np.stack((a.across, b.across)))
    spots = np.array(((low_a, low_b), (high_a, low_b), (high_a, high_b), (low_a, high_b)))
    return shapely.make_valid(shapely.Polygon(spots @ inv.T))


def _reach(wall: Part) -> tuple[float, float]:
    return wall.layers[0][0], max(b for _a, b, _k in wall.layers)


def _corner(a: Part, b: Part):
    """(wall, wall, the ground that both would cover if they went on, from where each comes). None: they do not meet."""
    if abs(a.across[0] * b.across[1] - a.across[1] * b.across[0]) < PARALLEL:
        return None
    square = _between(a, *_reach(a), b, *_reach(b))
    if square.distance(a.area) > NEAR or square.distance(b.area) > NEAR:
        return None
    ways = _arms(a, b), _arms(b, a)
    return (a, b, square, ways) if all(ways) else None


def _arms(wall: Part, other: Part) -> list[int]:
    """From which sides the wall comes to the corner: 1 = where the other wall's layers begin, -1 = where they end."""
    low, high = _reach(other)
    out = []
    for way, (a, b) in ((1, (low - SIDE, low - NEAR)), (-1, (high + NEAR, high + SIDE))):
        beside = _between(wall, *_reach(wall), other, a, b)
        if beside.intersection(wall.area).area > 0.3 * beside.area:
            out.append(way)
    return out


def _runs(layers: list[Kind], strong: float) -> list[tuple[int, int]]:
    """[(first, last)] of the layers that are as strong as that, where they lie together."""
    out: list[tuple[int, int]] = []
    for i, kind in enumerate(layers):
        if kind.strength >= strong:
            out = [*out[:-1], (out[-1][0], i)] if out and out[-1][1] == i - 1 else [*out, (i, i)]
    return out


def _last(own: list[Kind], i: int, across: list[Kind], is_end: bool) -> int:
    """How far layer i goes into the layers it meets, in the order that it meets them (-1: nothing there is as strong).

    It goes through what is weaker until it has met what is as strong as itself. In a corner of two walls with as many
    such layers each (two rows of studs, or studs and bricks), the outer one meets the outer one. own: from the inside
    of the corner and out. is_end: the other wall ends here too."""
    strong = own[i].strength
    there = _runs(across, strong)
    if not there:
        return -1
    mine = _runs(own, strong)
    if is_end and len(mine) == len(there):
        return there[next(n for n, (a, b) in enumerate(mine) if a <= i <= b)][1]
    return there[0][1]


def _goes_on(a: Part, b: Part) -> bool:
    """Whether two walls are one wall in two pieces, and not two that a third one stands between."""
    if a.area.distance(b.area) > NEAR:
        return False
    if len(a.layers) != len(b.layers) or a.across @ b.across < 0.9999:
        return False
    return all(
        ka.material == kb.material and abs(la - lb) < NEAR for (la, _, ka), (lb, _, kb) in zip(a.layers, b.layers)
    )


class _Cells:
    """The corners of some walls in squares, one per layer of the one wall and layer of the other."""

    def __init__(self, walls: list[Part], meetings: list[tuple]):
        import shapely

        shapes, self.at, first = [], {}, 0
        for m, (a, b, *_rest) in enumerate(meetings):
            inv = np.linalg.inv(np.stack((a.across, b.across))).T
            for i, (la, ha, _k) in enumerate(a.layers):
                for j, (lb, hb, _k) in enumerate(b.layers):
                    self.at[(m, i, j)] = first + len(shapes)
                    shapes.append(np.array(((la, lb), (ha, lb), (ha, hb), (la, hb))) @ inv)
        whole = shapely.polygons(np.array(shapes))
        bodies = np.array([w.area for w in walls], dtype=object)
        shapely.prepare(bodies)
        covered = [_only_areas(shapely.intersection(whole, body, grid_size=GRID)) for body in bodies]
        self.modelled = shapely.area(covered)
        cut = covered[0]
        for more in covered[1:]:
            cut = _only_areas(shapely.union(cut, more, grid_size=GRID))
        self.shape, self.area = cut, shapely.area(cut)
        # how much of each square the others cover: only corners that share ground have any
        self.beside: list[list[tuple[int, float]]] = [[(n, a)] for n, a in enumerate(self.area)]
        if len(meetings) > 1:
            of = np.repeat(np.arange(len(meetings)), [len(a.layers) * len(b.layers) for a, b, *_r in meetings])
            one, two = shapely.STRtree(cut).query(cut, predicate="intersects")
            keep = of[one] != of[two]
            one, two = one[keep], two[keep]
            share = shapely.area(shapely.intersection(cut[one], cut[two]))
            for n, d, size in zip(one[share > LEAST / 10], two[share > LEAST / 10], share[share > LEAST / 10]):
                self.beside[n].append((int(d), float(size)))
        self.taken: dict[int, tuple] = {}  # {square: (Kind, wall, the squares under it that were taken before)}

    def grow(self, wall: int, kind: Kind, row: list[int], last: int, through: int | None) -> None:
        """Let one layer go on into the corner, through the layers of the other wall one after the other. last: how
        many of them it may reach, -1 = it stays where it was modelled. through: the wall runs on past the other one,
        itself or as this wall."""
        for i, n in enumerate(row):
            if self.area[n] < LEAST / 10:
                continue
            if through is not None or last < 0:
                own = self.modelled[wall][n] + (self.modelled[through][n] if through not in (None, wall) else 0.0)
                if own < 0.5 * self.area[n]:
                    return
            elif i > last:
                return  # what lies outside the layer it came to meet turns the corner around it
            here = [(d, size) for d, size in self.beside[n] if d in self.taken]
            same = sum(size for d, size in here if self.taken[d][0].material == kind.material)
            if sum(size for _d, size in here) - same > 0.5 * self.area[n]:
                return
            if same <= 0.5 * self.area[n]:
                self.taken[n] = (kind, wall, [d for d, _size in here])

    def pieces(self) -> list[tuple]:
        """[(area, Kind, wall)]"""
        import shapely

        out = []
        for n, (kind, wall, under) in self.taken.items():
            shape = _without(self.shape[n], shapely.union_all(self.shape[under])) if under else self.shape[n]
            out += [(p, kind, wall) for p in _areas(shape)]
        return out


def _join(meetings: list[tuple]) -> list[tuple]:
    """Share out the ground where some walls meet: [(area, Kind, wall)]. meetings: what _corner gives."""
    walls: list[Part] = []
    for a, b, *_rest in meetings:
        walls += [w for w in (a, b) if not any(w is known for known in walls)]
    cells = _Cells(walls, meetings)
    there = cells.modelled.sum(axis=1)
    order = sorted(range(len(walls)), key=lambda i: -there[i])  # who stands there goes first among equals
    sides = []  # [(meeting, wall, other wall, is the first of the meeting, from where it comes, from where the other)]
    for m, (a, b, _square, (way_a, way_b)) in enumerate(meetings):
        ia, ib = (next(i for i, w in enumerate(walls) if w is one) for one in (a, b))
        sides += [(m, ia, ib, True, way_a, way_b), (m, ib, ia, False, way_b, way_a)]

    def runs_on(n: int, other: int, ways: list[int]) -> int | None:
        """Which wall it goes on as, past the other one."""
        if len(ways) == 2:
            return n
        for _m, k, o, _first, its, _others in sides:
            if o == other and k != n and its == [-ways[0]] and _goes_on(walls[n], walls[k]):
                return k
        return None

    past = {(n, o): runs_on(n, o, ways) for _m, n, o, _first, ways, _others in sides}
    strips = []
    for m, n, o, first, ways, others in sides:
        kinds_n, kinds_o = [k for *_, k in walls[n].layers], [k for *_, k in walls[o].layers]
        for way in ways:
            across = kinds_o[::way]
            for i, kind in enumerate(kinds_n):
                row = [cells.at[(m, i, j) if first else (m, j, i)] for j in range(len(kinds_o))]
                # the inside of the corner is where the other wall comes from
                own, at = (kinds_n, i) if others[0] == 1 else (kinds_n[::-1], len(kinds_n) - 1 - i)
                last = _last(own, at, across, past[(o, n)] is None)
                strips.append((-kind.strength, order.index(n), i, m, way, kind, n, row[::way], last, past[(n, o)]))
    for *_order, kind, n, row, last, through in sorted(strips, key=lambda s: s[:5]):
        cells.grow(n, kind, row, last, through)
    return [(area, kind, walls[n]) for area, kind, n in cells.pieces()]
