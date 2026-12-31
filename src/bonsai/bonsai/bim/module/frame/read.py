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
"""Reads the walls, floors and roofs of the model: what rests on what, and where in a wall its frame has room
(fork, 2026-12-31). Everything in metres in the model's own coordinates."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np
from mathutils import Vector
from shapely import LineString, Point, Polygon
from shapely.ops import unary_union

import bonsai.tool as tool
from bonsai.bim.module.frame import deck as decks
from bonsai.bim.module.frame import wall as walls
from bonsai.bim.module.frame.wall import CannotStand, Opening, Site, added

INSIDE = 0.07  # m between the inner face of an outer wall and its timber frame: board and services
FLOOR_ABOVE = 0.036  # m of boards and floor above the joists
CEILING = 0.041  # m below the roof's joists
FLOOR_LOADS = {"G": 1.1, "Q": 2.0}  # own weight 0,6 and inner walls 0,5; people and furniture
ROOF_WEIGHT = 0.8
RAILING = 0.6  # kN/m
STUDS = re.compile(r"regel|\bregl|\bstud|bjälk|\bjoist|\btimber frame|trästomme", re.I)
STEEL = re.compile(r"stål|steel|plåt|metal", re.I)
SIZE = re.compile(r"\b\d{2,3}\s*[x×*]\s*(\d{2,3})\b")
SOFT = ("isol", "puts", "gips", "plåt", "skiva", "tätskikt", "gjutgolv", "parkett", "klinker", "luft")


@dataclass
class WallHost:
    element: object
    obj: object
    start: np.ndarray  # in plan, on the wall's own line
    way: np.ndarray
    left: np.ndarray
    length: float
    y0: float  # its faces, to the left of the line
    y1: float
    low: float
    high: float
    openings: list
    outer: bool = True
    inner: float = 1.0  # the side its rooms lie on: 1 = y1, -1 = y0
    trim: list = field(default_factory=lambda: [0.0, 0.0])
    foot: float = 0.0
    studs: tuple | None = None  # (from, to) to the left of the line: the layer of its type that holds the studs

    @property
    def thick(self) -> float:
        return self.y1 - self.y0

    def at(self, u: float, y: float) -> np.ndarray:
        return self.start + self.way * u + self.left * y

    def band(self, material: str, depth: float) -> float:
        """The middle of its frame, to the left of the line."""
        if self.studs and material == "TIMBER":
            return sum(self.studs) / 2
        if not self.outer:
            return (self.y0 + self.y1) / 2
        gap = INSIDE if material == "TIMBER" else 0.01
        gap = min(gap, max(self.thick - depth, 0) / 2 if self.thick < depth + gap + 0.05 else gap)
        return self.y1 - gap - depth / 2 if self.inner > 0 else self.y0 + gap + depth / 2

    @property
    def room(self) -> float:
        """mm for the frame."""
        return (self.thick - (0.09 if self.outer and self.thick > 0.2 else 0.024)) * 1000

    @property
    def deep(self) -> float:
        """How deep its timber frame is, before it is worked out."""
        return self.studs[1] - self.studs[0] if self.studs else min(0.22, self.room / 1000)

    @property
    def middle(self) -> float:
        return self.band("TIMBER", self.deep)

    @property
    def line(self) -> LineString:
        """Where floors come to rest."""
        return LineString([self.at(0, self.middle), self.at(self.length, self.middle)])

    @property
    def shape(self) -> Polygon:
        return Polygon([self.at(0, self.y0), self.at(self.length, self.y0), self.at(self.length, self.y1), self.at(0, self.y1)])  # fmt: skip


@dataclass
class DeckHost:
    element: object
    obj: object
    outline: Polygon
    low: float
    high: float
    floor: bool
    joists: tuple | None = None  # (from, to) in height: the layer of its type that holds the joists
    joist: float = 0.0  # mm: how high the type says that they are


@dataclass
class Piece:
    """A part of a wall that is framed as one, along the wall and in height."""

    a: float
    b: float
    low: float
    high: float
    above: object = None  # the wall that it goes on through


def _mesh(obj) -> bool:
    return isinstance(obj, bpy.types.Object) and obj.type == "MESH" and bool(obj.data.polygons)


def _layer(element, obj, low: float, high: float) -> tuple | None:
    """(from, to, its name) of the layer that holds the studs or the joists, across the element in the object's own
    coordinates. None when the type has no such layer, or when it is not as thick as it is drawn."""
    usage = ifcopenshell.util.element.get_material(element)
    if usage is None or not usage.is_a("IfcMaterialLayerSetUsage"):
        return None
    scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    sign = -1.0 if usage.DirectionSense == "NEGATIVE" else 1.0
    at, found, edges = (usage.OffsetFromReferenceLine or 0.0) * scale, [], []
    for layer in usage.ForLayerSet.MaterialLayers:
        to = at + sign * layer.LayerThickness * scale
        name = f"{layer.Material.Name if layer.Material else ''} {getattr(layer, 'Name', None) or ''}"
        edges += [at, to]
        if STUDS.search(name) and not STEEL.search(name) and abs(to - at) > 0.06:
            found.append((min(at, to), max(at, to), name))
        at = to
    if not found or abs(min(edges) - low) > 0.003 or abs(max(edges) - high) > 0.003:
        return None
    return max(found, key=lambda f: f[1] - f[0])


def wall_host(element) -> WallHost | None:
    from bonsai.bim.module.model import curved_wall

    obj = tool.Ifc.get_object(element)
    if not _mesh(obj) or tool.Model.get_usage_type(element) != "LAYER2" or curved_wall.is_curved(element):
        return None
    matrix = np.array(obj.matrix_world)
    if abs(matrix[2, 2] - 1) > 1e-4:
        return None
    box = np.array(obj.bound_box)
    (x0, y0, z0), (x1, y1, z1) = box.min(0), box.max(0)
    way, left = matrix[:2, 0], matrix[:2, 1]
    start = matrix[:2, 3] + way * x0
    host = WallHost(element, obj, start, way, left, float(x1 - x0), float(y0), float(y1), float(matrix[2, 3] + z0), float(matrix[2, 3] + z1), [])  # fmt: skip
    if layer := _layer(element, obj, float(y0), float(y1)):
        host.studs = layer[:2]
    back = np.linalg.inv(matrix)
    for rel in getattr(element, "HasOpenings", None) or ():
        if (hole := _hole(rel.RelatedOpeningElement, back)) is not None:
            low, high = hole
            if high[1] > y0 + 0.02 and low[1] < y1 - 0.02:
                host.openings.append(Opening(float(low[0] - x0), float(high[0] - x0), float(low[2] + matrix[2, 3]), float(high[2] + matrix[2, 3])))  # fmt: skip
    return host


def _hole(opening, back):
    """(lowest, highest) corner of an opening in the frame of its wall."""
    import ifcopenshell.geom
    import ifcopenshell.util.shape

    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    try:
        points = ifcopenshell.util.shape.get_vertices(ifcopenshell.geom.create_shape(settings, opening).geometry)
    except RuntimeError:
        return None
    offset = np.array(tool.Loader.get_offset_point() if hasattr(tool.Loader, "get_offset_point") else (0, 0, 0))
    points = np.array(points) - offset
    own = (back @ np.c_[points, np.ones(len(points))].T).T[:, :3]
    return own.min(0), own.max(0)


def deck_host(element) -> DeckHost | None:
    obj = tool.Ifc.get_object(element)
    if not _mesh(obj):
        return None
    mesh, matrix = obj.data, obj.matrix_world
    points = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", points)
    points = points.reshape(-1, 3) @ np.array(matrix)[:3, :3].T + np.array(matrix)[:3, 3]
    low, high = float(points[:, 2].min()), float(points[:, 2].max())
    faces = []
    for face in mesh.polygons:
        ring = points[list(face.vertices)]
        if (ring[:, 2] > high - 0.002).all():
            shape = Polygon(ring[:, :2]).buffer(0)
            if shape.area > 1e-5:
                faces.append(shape.buffer(0.0005, join_style="mitre"))
    if not faces or high - low > 1.2:
        return None
    outline = unary_union(faces).buffer(-0.0005, join_style="mitre").simplify(0.001)
    if outline.geom_type != "Polygon" or outline.area < 0.5:
        return None
    holes = [h for h in outline.interiors if Polygon(h).area > 0.15]  # pipes go between the joists
    kind = ifcopenshell.util.element.get_predefined_type(element)
    deck = DeckHost(element, obj, Polygon(outline.exterior, holes), low, high, kind != "ROOF" and not element.is_a("IfcRoof"))  # fmt: skip
    base = float(matrix[2][3])
    if matrix[2][2] > 0.9999 and (layer := _layer(element, obj, low - base, high - base)):
        deck.joists = layer[0] + base, layer[1] + base
        size = SIZE.search(layer[2])
        deck.joist = min(float(size[1]) if size else 1e9, round((layer[1] - layer[0]) * 1000, 1))
    return deck


def is_host(element) -> str:
    """WALL, DECK or nothing: whether a frame can be asked for. Quick."""
    if element.is_a("IfcWall"):
        return "WALL" if tool.Model.get_usage_type(element) == "LAYER2" else ""
    return "DECK" if element.is_a("IfcSlab") or element.is_a("IfcRoof") else ""


class House:
    """All walls and floors of the open file, and how they carry each other."""

    def __init__(self, site: Site):
        ifc_file = tool.Ifc.get()
        bpy.context.view_layer.update()
        self.site = site
        self.walls = [w for e in ifc_file.by_type("IfcWall") if (w := wall_host(e)) is not None]
        every = [d for c in ("IfcSlab", "IfcRoof") for e in ifc_file.by_type(c) if (d := deck_host(e)) is not None]
        self.loose: list = []
        self.decks = [d for d in every if self.held_by(d)]
        self.loose = [w for w in self.walls if self._stands_on_floor(w)]
        self.decks = [d for d in self.decks if self.held_by(d)]
        self.grounds = [d for d in every if d not in self.decks]
        for deck in self.decks:
            if deck.floor and not any(o.low > deck.high + 0.5 and o.outline.intersects(deck.outline) for o in every) and not any(w.low > deck.high - 0.1 and w.high > deck.high + 1.8 and w.shape.intersects(deck.outline.buffer(0.3)) for w in self.walls):  # fmt: skip
                deck.floor = False  # nothing above it: a roof, whatever it is called
        area = unary_union([d.outline.buffer(0.3, join_style="mitre") for d in every if d.high - d.low > 0]) if every else Polygon()  # fmt: skip
        for w in self.walls:
            self._sides(w, area)
        self._corners()
        self._found: dict = {}

    # ---------------------------------------------------------------- what is where

    def wall(self, element) -> WallHost | None:
        return next((w for w in self.walls if w.element == element), None)

    def deck(self, element) -> DeckHost | None:
        return next((d for d in self.decks if d.element == element), None)

    def held_by(self, deck: DeckHost) -> list[WallHost]:
        """The walls it rests on."""
        return [w for w in self.touches(deck) if w not in self.loose]

    def _stands_on_floor(self, w: WallHost) -> bool:
        """A wall in the middle of a floor, with no wall under it. It may stand there, but not carry what is above:
        the floor is not worked out for that."""
        for d in self.decks:
            if abs(d.high - w.low) < 0.35 and w.shape.intersection(d.outline).area > 0.5 * w.shape.area:
                line = w.line.buffer(0.15)
                under = [o for o in self.walls if o is not w and w.low - 0.8 < o.high < w.low + 0.1]
                return sum(o.line.intersection(line).length for o in under) < 0.7 * w.length
        return False

    def touches(self, deck: DeckHost) -> list[WallHost]:
        """The walls that reach it from below, whether they carry it or not."""
        near = deck.outline.buffer(0.05)
        return [w for w in self.walls if w.low < deck.low - 1.0 and w.high > deck.low - 0.08 and w.shape.intersection(near).area > 0.01]  # fmt: skip

    def _sides(self, w: WallHost, area) -> None:
        """Which side is indoors, and does the wind reach it."""
        inside = []
        for y in (w.y0 - 0.6, w.y1 + 0.6):
            spots = [Point(w.at(w.length * t, y)) for t in (0.1, 0.3, 0.5, 0.7, 0.9)]
            over = [d for d in (*self.decks, *self.grounds) if d.low < w.high + 0.5 and d.high > w.low - 0.5 and (d.floor or d in self.decks)]  # fmt: skip
            roofs = [d for d in self.decks if d.high > w.low + 1.0]
            inside.append(sum(any(d.outline.contains(p) for d in roofs or over) for p in spots))
        external = ifcopenshell.util.element.get_pset(w.element, "Pset_WallCommon", "IsExternal")
        w.outer = min(inside) < 3 if external is None or max(inside) >= 3 else bool(external)
        w.inner = 1.0 if inside[1] >= inside[0] else -1.0
        floors = [d.high - (0.014 if d in self.decks else 0.0) for d in (*self.decks, *self.grounds) if w.low - 0.05 < d.high < w.low + 0.8 and w.shape.intersects(d.outline.buffer(0.05))]  # fmt: skip
        w.foot = max(floors, default=w.low)

    def _corners(self) -> None:
        """At a corner the longer wall goes through, to the outside of the other's frame. Elsewhere walls end against."""
        for w in self.walls:
            for end, u in ((0, 0.0), (1, w.length)):
                for o in self.walls:
                    if o is w or o.low > w.high - 0.3 or o.high < w.low + 0.3 or abs(float(o.way @ w.way)) > 0.3:
                        continue
                    rel = w.at(u, w.middle) - o.start
                    along, beside = float(rel @ o.way), float(rel @ o.left)
                    if -0.05 < along < o.length + 0.05 and o.y0 - 0.05 < beside < o.y1 + 0.05:
                        depth = o.deep
                        at_corner = min(along, o.length - along) < w.thick + 0.05
                        through = at_corner and (o.length, o.element.id()) < (w.length, w.element.id())
                        # from this end to the near face of the other's frame, or to its far face
                        near = math.copysign(depth / 2, float((w.at(w.length / 2, 0) - o.start) @ o.left) - o.middle)
                        face = o.middle - near if through else o.middle + near
                        cross = float(w.way @ o.left)
                        gap = (face - beside) / cross
                        w.trim[end] = max(w.trim[end], gap if end == 0 else -gap, 0.0)

    # ---------------------------------------------------------------- floors and roofs

    def deck_shape(self, d: DeckHost, posts=True) -> decks.Deck:
        held = self.held_by(d)
        outline = self._grown(d, held)
        loads = FLOOR_LOADS if d.floor else {"G": ROOF_WEIGHT, "S": 0.8 * self.site.snow_zone}
        top = self.deck_top(d)
        under = [o for o in (*self.decks, *self.grounds) if o.high < d.low - 1.5 and o.outline.intersects(d.outline)]
        below = max(under, key=lambda o: o.high, default=None)
        room = 405.0 if d.floor else max((d.high - d.low - CEILING - 0.05) * 1000, 220.0)
        if d.joists and (space := (d.joists[1] - d.joists[0]) * 1000) > d.joist + 5:
            room = space  # the type keeps more height than the joists need: its beams have to fit there
        points = [(p, load) for other in self.decks if self._stands_on(other, d) for p, load, kind in self.frame(other).down if kind == "POST" and d.outline.distance(Point(p)) < 0.12]  # fmt: skip
        spots = self._wanted(below) if below is not None and below in self.decks else []
        return decks.Deck(outline, [w.line for w in held], loads, d.floor, RAILING if d.floor else 0.0, top, [(o.outline.buffer(0.3), o.high) for o in sorted(under, key=lambda o: -o.high)], room, points, spots, posts, d.joist)  # fmt: skip

    def _stands_on(self, upper: DeckHost, lower: DeckHost) -> bool:
        return upper is not lower and upper.low > lower.high + 1.5 and upper.outline.intersects(lower.outline) and not any(lower.high + 1.5 < o.low and o.high < upper.low - 1.5 and o.outline.intersects(upper.outline) for o in self.decks)  # fmt: skip

    def _wanted(self, d: DeckHost) -> list:
        """Corners of a floor that hang free: there are likely posts under them."""
        lines = [w.line for w in self.held_by(d)]
        shape = self._grown(d, self.held_by(d))
        out = []
        for p in list(shape.exterior.coords)[:-1]:
            if not any(l.distance(Point(p)) < decks.ON for l in lines):
                out.append(p[:2])
        for i, p in enumerate(points := list(shape.exterior.coords)[:-1]):
            q = points[(i + 1) % len(points)]
            free = not any(l.distance(Point((np.array(p) + q) / 2)) < decks.ON for l in lines)
            if free and math.dist(p, q) > 1:
                out += [v[:2] for v in (p, q) if v[:2] not in out and not any(l.distance(Point(v)) < decks.ON for l in lines)]  # fmt: skip
        return out

    @staticmethod
    def _grown(d: DeckHost, held: list) -> Polygon:
        """The outline with its edges moved in over the walls they meet."""

        def ring(points, turn):
            points = [np.array(p[:2]) for p in points[:-1]]
            n, moved = len(points), []
            for i in range(n):
                a, b = points[i], points[(i + 1) % n]
                way = (b - a) / max(np.linalg.norm(b - a), 1e-9)
                out = np.array((way[1], -way[0])) * turn
                far = 0.0
                for w in held:
                    if abs(float(way @ w.way)) < 0.999:
                        continue
                    u = sorted(float((p - w.start) @ w.way) for p in (a, b))
                    if min(u[1], w.length) - max(u[0], 0) < 0.3:
                        continue
                    y = float((a - w.start) @ w.left)
                    if w.y0 - 0.06 < y < w.y1 + 0.06:
                        far = float((w.middle - y) * (w.left @ out))
                moved.append((a + out * far, way))
            new = []
            for i in range(n):
                (p, u), (q, v) = moved[i - 1], moved[i]
                cross = u[0] * v[1] - u[1] * v[0]
                if abs(cross) < 1e-3:
                    old = points[i]
                    new += [p + u * float((old - p) @ u), q + v * float((old - q) @ v)]
                else:
                    r = q - p
                    new.append(p + u * (r[0] * v[1] - r[1] * v[0]) / cross)
            return [tuple(p) for p in new]

        from shapely.geometry.polygon import orient

        shape = orient(d.outline)  # outside to the right
        grown = Polygon(ring(list(shape.exterior.coords), 1), [ring(list(h.coords), 1) for h in shape.interiors])
        return grown if grown.is_valid and grown.geom_type == "Polygon" else d.outline

    def frames(self, d: DeckHost, material: str, posts=True) -> list:
        key = (d.element.id(), material, posts)
        if key not in self._found:
            try:
                self._found[key] = _remembered(self.deck_shape(d, posts), self.site, self.prices, material)
            except CannotStand as error:
                self._found[key] = str(error)
        got = self._found[key]
        if isinstance(got, str):
            raise CannotStand(got)
        return got

    prices = None
    walls_chosen = None  # {element id: the material its frame was made of}
    chosen = None  # {element id: (material, number of posts or None)}: what the user has chosen

    def frame(self, d: DeckHost):
        """The frame that is chosen for a floor, or else the cheapest one."""
        material, posts = (self.chosen or {}).get(d.element.id(), ("", None))
        made = []
        for m in (material,) if material else ("TIMBER", "CONCRETE"):
            try:
                made += self.frames(d, m)
            except CannotStand as error:
                why = error
        if not made:
            raise why
        made.sort(key=lambda f: f.price)
        if posts is not None:
            return next((f for f in made if count_posts(f) == posts), made[0])
        return made[0]

    def bears_at(self, d: DeckHost, frame=None) -> float:
        """The height where walls take over: the underside of its joists, or of its slab."""
        frame = frame or self.frame(d)
        if frame.material == "CONCRETE":
            return self.lift(d, frame) + self.deck_top(d) - frame.solids[0].plate.thickness / 1000
        if not d.floor:  # joists that lie higher than the main beams are packed up
            return self.deck_top(d)
        joists = [p for p in frame.parts if "bjälke" in p.name]
        return self.lift(d, frame) + min(p.start[2] - p.section.h / 2000 for p in joists)

    def deck_top(self, d: DeckHost) -> float:
        """The upper side of a floor's joists; of a roof the underside, from which it is built up."""
        if d.joists:
            return d.joists[1 if d.floor else 0]
        return d.high - FLOOR_ABOVE if d.floor else d.low + CEILING

    def lift(self, d: DeckHost, frame) -> float:
        """A roof is built up from its ceiling: so much higher than it was worked out."""
        if d.floor:
            return 0.0
        if frame.solids:
            return frame.solids[0].plate.thickness / 1000
        if d.joists:
            return d.joists[1] - d.joists[0]
        return max(p.section.h for p in frame.parts if p.kind == "balk") / 1000

    # ---------------------------------------------------------------- walls

    def _above(self, w: WallHost) -> WallHost | None:
        """The wall that stands on this one, in the same line."""
        for o in self.walls:
            if o is not w and abs(o.low - w.high) < 0.15 and abs(float(o.way @ w.way)) > 0.999:
                if o.line.distance(w.line) < 0.06 and o.line.buffer(0.1).intersection(w.line).length > 0.5:
                    return o
        return None

    def _below(self, w: WallHost) -> WallHost | None:
        return next((o for o in self.walls if self._above(o) is w), None)

    def _holding(self, w: WallHost) -> list[tuple]:
        """[(from, to, the floor or roof)] where something holds its top."""
        out = []
        for d in self.decks:
            if w in self.held_by(d) and d.low > w.low + 1.0:
                line = LineString([w.at(0, w.middle), w.at(w.length, w.middle)])
                cut = line.intersection(self._grown(d, self.held_by(d)).buffer(0.12))
                for g in getattr(cut, "geoms", [cut]):
                    if g.length > 0.3:
                        u = sorted(float((np.array(p) - w.start) @ w.way) - 0.0 for p in g.coords)
                        out.append((max(u[0], 0.0), min(u[-1], w.length), d))
        return sorted(out, key=lambda h: h[0])

    def pieces(self, w: WallHost) -> list[Piece]:
        """How its frame is divided. Where no floor holds the top of a wall, it goes on through the wall above."""
        below = self._below(w)
        taken = [(self._shared(w, below, p.a), self._shared(w, below, p.b)) for p in self.pieces(below) if p.above is w] if below else []  # fmt: skip
        taken = [tuple(sorted(t)) for t in taken]
        a, b = w.trim[0], w.length - w.trim[1]
        holds, above, out = self._holding(w), self._above(w), []
        cuts = sorted({a, b, *(c for h in holds for c in h[:2] if a + 0.4 < c < b - 0.4), *(c for t in taken for c in t if a + 0.4 < c < b - 0.4)})  # fmt: skip
        cuts = [self._off_openings(w, above, c) if c not in (a, b) else c for c in cuts]
        for p, q in zip(cuts, cuts[1:]):
            middle = (p + q) / 2
            if q - p < 0.05 or any(s - 0.01 < middle < t + 0.01 for s, t in taken):
                continue
            hold = next((d for s, t, d in holds if s - 0.02 < middle < t + 0.02), None)
            if hold is not None:
                out.append(Piece(p, q, w.foot, self.bears_at(hold)))
            elif above is not None and holds:
                top = self._holding(above)
                high = self.bears_at(top[0][2]) if top else above.high
                out.append(Piece(p, q, w.foot, high, above))
            elif above is not None and self._holding(above):
                out.append(Piece(p, q, w.foot, self.bears_at(self._holding(above)[0][2]), above))
            else:
                out.append(Piece(p, q, w.foot, w.high))
        return out

    @staticmethod
    def _shared(w: WallHost, other: WallHost, u: float) -> float:
        """A place along another wall, along this one."""
        return float((other.at(u, other.middle) - w.start) @ w.way)

    def _off_openings(self, w, above, u: float) -> float:
        spots = [(o.a, o.b) for o in w.openings]
        if above is not None:
            spots += [tuple(sorted((self._shared(w, above, o.a), self._shared(w, above, o.b)))) for o in above.openings]
        for a, b in spots:
            if a - 0.25 < u < b + 0.25:
                return a - 0.3 if u - a < b - u else b + 0.3
        return u

    def wall_shape(self, w: WallHost, piece: Piece) -> walls.Wall:
        own = [Opening(o.a - piece.a, o.b - piece.a, o.low - piece.low, o.high - piece.low) for o in w.openings if o.b > piece.a and o.a < piece.b]  # fmt: skip
        if piece.above is not None:
            for o in piece.above.openings:
                a, b = sorted((self._shared(w, piece.above, o.a), self._shared(w, piece.above, o.b)))
                if b > piece.a and a < piece.b:
                    own.append(Opening(a - piece.a, b - piece.a, o.low - piece.low, o.high - piece.low))
        line, points = self._comes_down(w, piece)
        return walls.Wall(piece.b - piece.a, piece.high - piece.low, own, w.outer, line, points, min(w.room, 300.0 if w.outer else w.room), round(w.deep * 1000, 1) if w.studs else 0.0)  # fmt: skip

    def _sinks(self, d: DeckHost, p, high: float) -> tuple[float, float]:
        """(how far the beam that ends here goes down below the top of the wall, how wide it is), in m."""
        frame = self.frame(d)
        ends = [b for b in frame.parts if b.kind == "balk" and "bjälke" not in b.name and min(math.dist(p, b.start[:2]), math.dist(p, b.end[:2])) < 0.05]  # fmt: skip
        if not ends:
            return 0.0, 0.1
        low = min(b.start[2] - b.section.h / 2000 for b in ends) + self.lift(d, frame)
        return max(high - low, 0.0), max(b.section.width for b in ends) / 1000

    def _comes_down(self, w: WallHost, piece: Piece) -> tuple[dict, list]:
        """What the floors and roofs above put on a piece of a wall: (kN/m, [(place, kN)])."""
        if w in self.loose:
            return {}, []
        points, strip, top = [], {}, piece.high
        axis = LineString([w.at(piece.a, w.middle), w.at(piece.b, w.middle)])
        for d in self.decks:
            if d.high < piece.high - 0.05 or not self._grown(d, self.held_by(d)).buffer(0.15).intersects(axis):
                continue
            loads = FLOOR_LOADS if d.floor else {"G": ROOF_WEIGHT, "S": 0.8 * self.site.snow_zone}
            bins: dict[int, dict] = {}
            top = max(top, d.high)
            for p, load, kind in self.frame(d).down:
                if kind == "POST" or axis.distance(Point(p)) > decks.ON:
                    continue
                u = float((np.array(p) - w.start) @ w.way) - piece.a
                if kind == "BEAM":
                    points.append((min(max(u, 0.0), piece.b - piece.a), load, *self._sinks(d, p, piece.high)))
                else:
                    k = min(max(int(u), 0), int(piece.b - piece.a))
                    bins[k] = added(bins.get(k, {}), load)
            if bins:  # its joists end here: evenly, or more in one place than in another
                even = added(*bins.values(), by=1 / min(len(bins), piece.b - piece.a))
                most = max(bins.values(), key=lambda b: sum(b.values()))
                strip = added(strip, most if sum(most.values()) > 1.4 * sum(even.values()) else even)
            else:
                strip = added(strip, added(loads, by=0.3))
        line = added(strip, {"G": walls.STUD_WALL * max(top - piece.high, 0.0)})
        together: list = []
        for u, load, sinks, wide in sorted(points, key=lambda p: p[0]):
            if together and u - together[-1][0] < 0.25:
                last = together[-1]
                together[-1] = (last[0], added(last[1], load), max(last[2], sinks), max(last[3], wide) + u - last[0])
            else:
                together.append((u, load, sinks, wide))
        return line, together


_worked_out: dict = {}


def _remembered(shape: decks.Deck, site: Site, prices, material: str) -> list:
    """A floor that is as before is not worked out again."""
    text = repr([shape.outline.wkt, [w.wkt for w in shape.walls], {k: v if k != "ground" else [(g.wkt, z) for g, z in v] for k, v in vars(shape).items() if k not in ("outline", "walls")}])  # fmt: skip
    key = (text, site, prices.stamp, material)
    if key not in _worked_out:
        if len(_worked_out) > 200:
            _worked_out.clear()
        try:
            _worked_out[key] = decks.frames(shape, site, prices, material)
        except CannotStand as error:
            _worked_out[key] = str(error)
    if isinstance(_worked_out[key], str):
        raise CannotStand(_worked_out[key])
    return _worked_out[key]


def count_posts(frame) -> int:
    return sum(p.name == "Stolpe" for p in frame.parts)


def corner(host: WallHost, piece: Piece, y: float) -> Vector:
    return Vector((*host.at(piece.a, y), piece.low))
