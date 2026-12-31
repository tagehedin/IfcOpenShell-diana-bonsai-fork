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
"""The frame of a floor or a roof (fork, 2026-12-31).

The outline is tried whole and cut in two at its inner corners. In every part the joists lie one way or the other, with
no, one or more main beams under them. Where joists end and no wall stands there is a beam, and where a beam ends and
nothing holds it there is a post, or a beam that goes on to the next wall. The cheapest that holds is kept.
Plan coordinates in m, turned so that the outline's longest side lies along x."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import shapely
from shapely import LineString, Point, Polygon, box
from shapely.affinity import rotate
from shapely.ops import split, unary_union

from bonsai.bim.module.frame import concrete, timber
from bonsai.bim.module.frame.statics import Span
from bonsai.bim.module.frame.wall import CannotStand, Frame, Part, Site, Solid, added, cheapest, total

ON = 0.35  # m: an edge this close to the middle of a wall rests on it
WORTH = 0.97  # one more post has to save so much
SAME = 0.03  # m: lines this close are one
DECK_EI = 3000 * 22**3 / 12 / 1e6  # kNm2/m: a 22 mm floor board across the joists
SELF = {"TIMBER": 0.0, "CONCRETE": 25.0}
UP = (0, 0, 1)


@dataclass
class Deck:
    outline: Polygon
    walls: list  # LineStrings that it can rest on
    loads: dict  # kN/m2
    floor: bool = True  # people walk on it
    edge: float = 0.0  # kN/m along free edges: a railing
    top: float = 0.0  # m: the upper side of the joists
    ground: list = field(default_factory=list)  # [(Polygon, height)] that a post can stand on, the highest first
    room: float = 1000.0  # mm that a beam may be high
    points: list = field(default_factory=list)  # [((x, y), {case: kN})] that stand on it
    below: list = field(default_factory=list)  # places where a post stands already, below
    posts: bool = True  # posts are allowed
    joist: float = 0.0  # mm: the joists are this high, because the type says so

    def foot(self, p) -> float:
        for shape, z in self.ground:
            if shape.distance(Point(p)) < 0.12:
                return z
        raise CannotStand("A post would have nothing to stand on.")


@dataclass
class Beam:
    """A line that has to carry. along: 0 = lies along x, 1 = along y."""

    along: int
    at: float
    low: float
    high: float
    loads: list  # [({case: kN/m}, from, to)]
    points: list = field(default_factory=list)  # [(place along it, {case: kN})]
    main: bool = False

    def place(self, u) -> tuple[float, float]:
        return (u, self.at) if self.along == 0 else (self.at, u)

    @property
    def line(self) -> LineString:
        return LineString([self.place(self.low), self.place(self.high)])


def _key(span: Span, highest: float) -> tuple:
    return (round(span.length, 3), highest, *((c, *(round(float(v), 2) for v in m[::20])) for c, m in sorted(span.moment.items())))  # fmt: skip


class Timber:
    name = "TIMBER"

    def __init__(self, site: Site, prices, room: float, joist: float = 0.0):
        self.site, self.prices, self.room, self.joist, self._seen = site, prices, room, joist, {}

    def field(self, loads: dict, length: float, width: float, floor: bool, height: float | None = None):
        """(price per m of width, (section, spacing), use) for joists of this length."""
        key = ("f", round(length, 2), round(width, 0), floor, tuple(sorted(loads.items())))
        if key not in self._seen:
            best = None
            for cc in (0.3, 0.4, 0.6) if floor else (0.4, 0.6):
                span = Span(length, [(c, "line", v * cc) for c, v in loads.items()])

                def check(s):
                    use = timber.beam(s, span, self.site, bearing=45 if floor else 100, sharing=1.1)
                    if floor:
                        use.update(timber.springiness(s, length, cc, 60, max(width, 1.0), DECK_EI))
                    return use

                got = cheapest(self.prices, [s for s in self.prices.sections(highest=self.room) if (abs(s.h - self.joist) <= 2.5 if self.joist else s.h >= 95)], check, length)  # fmt: skip
                price = (got[0] + 2 * self.prices.other["beslag bjälkände"]) / cc if got else 0
                if got and (best is None or price < best[0]):
                    best = (price, (got[1], cc), got[2])
            self._seen[key] = best
        return self._seen[key]

    def beam(self, span: Span, highest: float):
        key = _key(span, highest)
        if key not in self._seen:
            self._seen[key] = self._beam(span, highest)
        return self._seen[key]

    def _beam(self, span: Span, highest: float):
        got = cheapest(self.prices, self.prices.sections(pieces=(1, 2, 3), highest=highest), lambda s: timber.beam(s, span, self.site, 90), span.length)  # fmt: skip
        return got

    def post(self, load: dict, height: float):
        sizes = [s for s in self.prices.sections(("regel", "pelare", "limträ"), pieces=(2, 3)) if s.h <= 225 and s.width >= 90 - 1]  # fmt: skip
        return cheapest(self.prices, sizes, lambda s: timber.column(s, height, load, None, self.site, height), height)


class Concrete:
    name = "CONCRETE"

    def __init__(self, site: Site, prices, thickness: float):
        self.site, self.prices, self.thickness, self._seen = site, prices, thickness, {}

    def field(self, loads: dict, length: float, width: float, floor: bool, height=None):
        key = (round(length, 2), tuple(sorted(loads.items())))
        if key not in self._seen:
            got = concrete.slab(self.thickness, Span(length, [(c, "line", v) for c, v in loads.items()]), self.site, self.prices)  # fmt: skip
            ok = got and max(got[1].values()) <= 1
            self._seen[key] = (got[0].price * length, got[0], got[1]) if ok else None
        return self._seen[key]

    def beam(self, span: Span, highest: float):
        key = _key(span, highest)
        if key not in self._seen:
            self._seen[key] = self._beam(span, highest)
        return self._seen[key]

    def _beam(self, span: Span, highest: float):
        """The slab itself is the upper part of the beam; what hangs below it is paid."""
        best = None
        for b in (200, 300, 400, 600):
            for h in sorted({self.thickness, *range(300, 801, 50)}):
                if h < self.thickness or h > max(highest, self.thickness):
                    continue
                got = concrete.beam(b, h, span, self.site, self.prices)
                if got is None or max(got[1].values()) > 1:
                    continue
                inside = b * self.thickness / 1e6 * self.prices.other["betong"]
                price = max(got[0].price - inside, 0) * span.length
                if best is None or price < best[0]:
                    best = (price, got[0], got[1])
                break
        return best

    def post(self, load: dict, height: float):
        for side in (200, 250, 300, 400):
            section, use = concrete.post(side, height, load, self.site, self.prices)
            if max(use.values()) <= 1:
                return section.price * height, section, use
        return None


def frames(deck: Deck, site: Site, prices, material: str) -> list[Frame]:
    """The cheapest frame that holds for every number of posts, the cheapest first."""
    angle, shape = _turned(deck)
    layouts, why, best = list(_layouts(shape)), "", {}
    makers = [Timber(site, prices, deck.room, deck.joist)] if material == "TIMBER" else [Concrete(site, prices, t) for t in (160, 180, 200, 220, 250, 280, 300, 350)]  # fmt: skip
    for maker in makers:
        found = False
        for parts in layouts:
            for mode in ("none", "few", "all") if deck.posts and deck.ground else ("none",):
                for ways in _ways(shape, parts, maker):
                    try:
                        frame, kind = _try(shape, parts, ways, mode, maker, site, prices)
                    except CannotStand as error:
                        why = why or str(error)
                        continue
                    found = True
                    if kind not in best or frame.price < best[kind].price:
                        best[kind] = frame
        if found and material == "CONCRETE" and len(best) > 1:
            break  # a thicker one only costs more
    if not best:
        raise CannotStand(why or "No frame holds.")
    out, least = [], math.inf  # one more post only when it saves money
    for n in sorted(best):
        if (price := best[n].price - best[n].boards) < least * WORTH:
            least = price
            out.append(best[n])
    out.sort(key=lambda f: f.price)
    for frame in out:
        _back(frame, angle)
    return out


def _turned(deck: Deck) -> tuple[float, Deck]:
    ring = list(deck.outline.exterior.coords)
    sides = sorted(zip(ring, ring[1:]), key=lambda s: -math.dist(*s))
    (x0, y0), (x1, y1) = (p[:2] for p in sides[0])
    angle = math.degrees(math.atan2(y1 - y0, x1 - x0))
    turn = lambda g: rotate(g, -angle, origin=(0, 0))
    spot = lambda p: turn(Point(p)).coords[0]
    outline = shapely.set_precision(turn(deck.outline), 0.001)
    return angle, Deck(outline, [turn(w) for w in deck.walls], deck.loads, deck.floor, deck.edge, deck.top, [(turn(g), z) for g, z in deck.ground], deck.room, [(spot(p), l) for p, l in deck.points], [spot(p) for p in deck.below], deck.posts, deck.joist)  # fmt: skip


def _back(frame: Frame, angle: float) -> None:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turn = lambda p: (p[0] * c - p[1] * s, p[0] * s + p[1] * c, *p[2:])
    for part in frame.parts:
        part.start, part.end, part.depth = turn(part.start), turn(part.end), turn(part.depth)
    for solid in frame.solids:
        solid.outline = rotate(solid.outline, angle, origin=(0, 0))
    frame.down = [(turn(p), load, kind) for p, load, kind in frame.down]


def _layouts(deck: Deck):
    """The outline whole, and cut in two along the lines through its inner corners."""
    shape = deck.outline
    yield [shape]
    low_x, low_y, high_x, high_y = shape.bounds
    seen = set()
    for ring, inside in ((shape.exterior, False), *((r, True) for r in shape.interiors)):
        points = list(shapely.geometry.polygon.orient(Polygon(ring)).exterior.coords)[:-1]
        for i, p in enumerate(points):
            a, b = points[i - 1], points[(i + 1) % len(points)]
            turn = (p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0])
            if not inside and turn > -1e-6:
                continue
            for along, at in ((0, p[1]), (1, p[0])):
                if (along, round(at, 2)) in seen:
                    continue
                seen.add((along, round(at, 2)))
                cut = LineString([(low_x - 1, at), (high_x + 1, at)] if along == 0 else [(at, low_y - 1), (at, high_y + 1)])  # fmt: skip
                pieces = [g for g in split(shape, cut).geoms if g.area > 0.2]
                if 2 <= len(pieces) <= 3:
                    yield pieces


def _ways(deck: Deck, parts: list, maker):
    """For every part: (0 joists along x or 1 along y, how many main beams)."""
    from itertools import product

    choices = []
    for part in parts:
        x0, y0, x1, y1 = part.bounds
        own = []
        for way, long in ((0, x1 - x0), (1, y1 - y0)):
            for mains in range(4):
                bay = long / (mains + 1)
                if (mains == 0 or 1.8 < bay) and bay < (12 if maker.name == "TIMBER" else 9):
                    own.append((way, mains))
        choices.append(own)
    many = list(product(*choices))
    if len(many) > 60:  # three parts: no more than one main beam in each
        many = [m for m in many if all(n <= 1 for _w, n in m)]
    return many


def _pieces(shape, along: int, at: float) -> list[tuple[float, float]]:
    """Where a line crosses the shape."""
    x0, y0, x1, y1 = shape.bounds
    line = LineString([(x0 - 1, at), (x1 + 1, at)] if along == 0 else [(at, y0 - 1), (at, y1 + 1)])
    cut = shape.intersection(line)
    out = []
    for g in getattr(cut, "geoms", [cut]):
        if g.geom_type == "LineString" and g.length > 0.02:
            c = [p[along] for p in g.coords]
            out.append((min(c), max(c)))
    return sorted(out)


def _on_wall(deck: Deck, p) -> bool:
    return any(w.distance(Point(p)) < ON for w in deck.walls)


def _snapped(deck: Deck, along: int, at: float, bay: float) -> float:
    """A main beam comes above a post that stands there already."""
    near = [p[1 - along] for p in deck.below if abs(p[1 - along] - at) < min(0.8, bay * 0.25)]
    return min(near, key=lambda v: abs(v - at)) if near else at


def _try(deck: Deck, parts, ways, mode, maker, site, prices):
    beams: list[Beam] = []
    fields, price = [], 0.0
    thick = getattr(maker, "thickness", 0) / 1000
    loads = added(deck.loads, {"G": thick * concrete.RHO}) if thick else deck.loads
    for shape, (way, mains) in zip(parts, ways):
        low, high = (shape.bounds[0], shape.bounds[2]) if way == 0 else (shape.bounds[1], shape.bounds[3])
        bay = (high - low) / (mains + 1)
        cuts = [_snapped(deck, 1 - way, low + bay * (k + 1), bay) for k in range(mains)]
        bays = [low, *cuts, high]
        for a, b in zip(bays, bays[1:]):
            x0, y0, x1, y1 = shape.bounds
            part = shape.intersection(box(a, y0, b, y1) if way == 0 else box(x0, a, x1, b))
            for g in getattr(part, "geoms", [part]):
                if g.geom_type == "Polygon" and g.area > 0.05:
                    key = ("bay", g.wkb, way)
                    if key not in maker._seen:
                        own: list[Beam] = []
                        try:
                            maker._seen[key] = _joists(deck, g, way, loads, maker, own), own
                        except CannotStand as error:
                            maker._seen[key] = str(error), own
                    got, own = maker._seen[key]
                    if isinstance(got, str):
                        raise CannotStand(got)
                    fields.append(got)
                    beams += [replace(b, loads=list(b.loads), points=[]) for b in own]
        for at in cuts:
            for beam in beams:
                if beam.along == 1 - way and abs(beam.at - at) < SAME:
                    beam.main = True
    beams = _merged(beams)
    n_mains = sum(b.main for b in beams)
    posts, reactions = _carry(deck, beams, mode, loads)
    made: list[Part] = []
    down = [(p, load, "LINE") for f in fields for p, load in f["ends"]]
    down += [(p, load, "BEAM") for p, load in reactions]
    deepest = max([f["got"][1][0].h for f in fields], default=0) if not thick else maker.thickness
    for beam, spans in beams:
        for a, b, span in spans:
            got = maker.beam(span, deck.room)
            if got is None:
                raise CannotStand(f"No beam holds {b - a:.1f} m with {deck.room:.0f} mm of height.")
            price += got[0] if thick else 0
            z = deck.top - got[1].h / 2000
            name = "Huvudbalk" if beam.main else "Balk"
            made.append(Part(name, "balk", got[1], (*beam.place(a), z), (*beam.place(b), z), UP, got[2]))
    hangs = max((p.section.h for p in made), default=0)
    for p, load in posts:
        beside = [q for q in made if q.kind == "balk" and min(math.dist(p, q.start[:2]), math.dist(p, q.end[:2])) < 0.1]
        under = min((q.start[2] - q.section.h / 2000 for q in beside), default=deck.top - deepest / 1000)
        foot = deck.foot(p)
        got = maker.post(load, under - foot)
        if got is None:
            raise CannotStand(f"No post holds {under - foot:.1f} m with this load.")
        price += got[0] + prices.other["beslag stolpe"] if thick else 0
        made.append(Part("Stolpe", "stolpe", got[1], (*p, foot), (*p, under), (0, 1, 0), got[2]))
        down.append((p, load, "POST"))
    if thick:
        plates = {f["got"][1].bars: f["got"] for f in fields}
        worst = max((f["got"] for f in fields), key=lambda g: g[1].steel)
        price += deck.outline.area * worst[1].price
        solids = [Solid("Betongbjälklag" if deck.floor else "Betongtak", worst[1], deck.outline, {k: max(g[2][k] for g in plates.values()) for k in worst[2]})]  # fmt: skip
        guessed = price
    else:
        solids = []
        for f in fields:
            f.setdefault("laid", _laid(deck, f))
            made += [replace(p) for p in f["laid"]]
        price, guessed = total(prices, made)
        boards = deck.outline.area * prices.board("Plywood 21" if deck.floor else "Plywood 18")
        price += boards
    n = len(posts)
    words = [f"{maker.thickness} mm slab" if thick else "Joists " + " and ".join(dict.fromkeys(f"{f['got'][1][0].h:g}" for f in fields))]  # fmt: skip
    words.append(f"{n_mains} main beam{'s' * (n_mains > 1)}" if n_mains else "no main beam")
    words.append(f"{n} post{'s' * (n > 1)}" if n else "no posts")
    frame = Frame(maker.name, ", ".join(words), made, solids, price, down, max(0.0, hangs - deepest), guessed)
    frame.boards = 0.0 if thick else boards
    return frame, n


def _joists(deck: Deck, shape: Polygon, way: int, loads, maker, beams: list) -> dict:
    """Joists over one bay, and what they put on what is under their ends."""
    across = (shape.bounds[1], shape.bounds[3]) if way == 0 else (shape.bounds[0], shape.bounds[2])
    width = across[1] - across[0]
    ring = [p for r in (shape.exterior, *shape.interiors) for p in r.coords]
    levels = sorted({round(p[1 - way], 3) for p in ring})
    longest, ends = 0.0, []
    for a, b in zip(levels, levels[1:]):
        if b - a < 0.02:
            continue
        for u0, u1 in _pieces(shape, way, (a + b) / 2):
            longest = max(longest, u1 - u0)
            half = {c: v * (u1 - u0) / 2 for c, v in loads.items()}
            for u in (u0, u1):
                free = _free(deck, 1 - way, u, a, b)
                for s, t in free:
                    beams.append(Beam(1 - way, u, s, t, [(added(half, {"G": deck.edge * _is_edge(deck, 1 - way, u, (s + t) / 2)}), s, t)]))  # fmt: skip
                held = _rest(a, b, free)
                for s, t in held:
                    n = max(1, round((t - s) / 0.6))
                    for k in range(n):
                        v = s + (k + 0.5) * (t - s) / n
                        ends.append(((u, v) if way == 0 else (v, u), {c: x * (t - s) / n for c, x in half.items()}))
    for v in across:  # along the joists: a free edge carries the railing and a strip of the floor
        for u0, u1 in _pieces(shape, way, v + (0.002 if v == across[0] else -0.002)):
            for s, t in _free(deck, way, v, u0, u1):
                if _is_edge(deck, way, v, (s + t) / 2):
                    beams.append(Beam(way, v, s, t, [(added(loads, {"G": deck.edge / 0.3}, by=0.3), s, t)]))
    got = maker.field(loads, longest, width, deck.floor)
    if got is None:
        size = f" of {maker.joist:g} mm, as its type says," if getattr(maker, "joist", 0) else ""
        raise CannotStand(f"No joists{size} hold {longest:.1f} m." if maker.name == "TIMBER" else f"The slab does not hold {longest:.1f} m.")  # fmt: skip
    return {"shape": shape, "way": way, "got": got, "ends": ends, "long": longest}


def _is_edge(deck: Deck, along: int, at: float, middle: float) -> bool:
    """The floor ends here, so there is a railing."""
    p = Point((middle, at) if along == 0 else (at, middle))
    return deck.outline.boundary.distance(p) < SAME


def _free(deck: Deck, along: int, at: float, a: float, b: float) -> list[tuple[float, float]]:
    """The parts of a line where no wall is under it."""
    line = LineString([(a, at), (b, at)] if along == 0 else [(at, a), (at, b)])
    held = []
    for w in deck.walls:
        (x0, y0), (x1, y1) = w.coords[0][:2], w.coords[-1][:2]
        way = (x1 - x0, y1 - y0)
        if abs(way[1 - along]) < 0.1 * abs(way[along]):  # it lies along the line, it does not cross it
            held.append(w.buffer(ON, cap_style="flat"))
    left = line.difference(unary_union(held)) if held else line
    out = []
    for g in getattr(left, "geoms", [left]):
        if not g.is_empty and g.length > 0.3:
            c = [p[along] for p in g.coords]
            out.append((min(c), max(c)))
    return out


def _rest(a: float, b: float, parts) -> list[tuple[float, float]]:
    out, u = [], a
    for s, t in sorted(parts):
        if s - u > 0.02:
            out.append((u, s))
        u = max(u, t)
    if b - u > 0.02:
        out.append((u, b))
    return out


def _merged(beams: list[Beam]) -> list[Beam]:
    out: list[Beam] = []
    for beam in sorted(beams, key=lambda b: (b.along, round(b.at, 2), b.low)):
        last = out[-1] if out else None
        if last and last.along == beam.along and abs(last.at - beam.at) < SAME and beam.low < last.high + SAME:
            last.high = max(last.high, beam.high)
            last.loads += beam.loads
            last.main |= beam.main
        else:
            out.append(beam)
    return out


def _carry(deck: Deck, beams: list[Beam], mode: str, loads) -> tuple[list, list]:
    """Finds what holds every beam. `beams` becomes [(beam, [(from, to, Span)])]. Returns (posts, what comes on walls)."""
    posts: dict[tuple, dict] = {}

    def post_at(p):
        for q in posts:
            if math.dist(p, q) < 0.12:
                return q
        q = tuple(round(c, 3) for c in p)
        posts[q] = {}
        return q

    if mode != "none":
        for p, _load in deck.points:
            if not _on_wall(deck, p):
                post_at(p)

    def through(beam, p):
        """Another beam that goes on past this point."""
        for other in beams:
            if other is beam or other.along == beam.along:
                continue
            u, v = p[other.along], p[1 - other.along]
            if abs(other.at - v) < 0.06 and other.low + 0.06 < u < other.high - 0.06:
                return other
        return None

    todo, n = list(beams), 0
    while todo:
        beam = todo.pop(0)
        n += 1
        if n > 40:
            raise CannotStand("The beams have nothing to rest on.")
        for low in (True, False):
            end = beam.place(beam.low if low else beam.high)
            if _on_wall(deck, end) or any(math.dist(end, q) < 0.12 for q in posts):
                continue
            if mode == "all" or (mode == "few" and not through(beam, end)):
                post_at(end)
                continue
            if through(beam, end):
                continue
            # a joist beside the opening is made strong enough, from wall to wall
            for g0, g1 in _pieces(deck.outline.buffer(0.005), 1 - beam.along, end[beam.along]):
                own = end[1 - beam.along]
                if g0 - 0.02 <= own <= g1 + 0.02 and g1 - g0 > 0.3:
                    rail = Beam(1 - beam.along, end[beam.along], g0, g1, [(added(loads, by=0.3), g0, g1)])
                    if all(_on_wall(deck, rail.place(u)) for u in (g0, g1)) and g0 + 0.06 < own < g1 - 0.06:
                        same = next((b for b in beams if b.along == rail.along and abs(b.at - rail.at) < 0.06 and b.low < g1 and b.high > g0), None)  # fmt: skip
                        if same is None:
                            beams.append(rail)
                            todo.append(rail)
                        else:
                            same.loads += [
                                (added(loads, by=0.3), s, t) for s, t in _rest(g0, g1, [(same.low, same.high)])
                            ]
                            same.low, same.high = g0, g1
                        break
            else:
                for g0, g1 in _pieces(deck.outline.buffer(0.005), beam.along, beam.at):
                    if g0 - 0.02 <= (beam.low + beam.high) / 2 <= g1 + 0.02:
                        target = g0 if low else g1
                        if _on_wall(deck, beam.place(target)) and abs(target - (beam.low if low else beam.high)) > 0.05:
                            if low:
                                beam.loads.append((added(loads, by=0.3), target, beam.low))
                                beam.low = target
                            else:
                                beam.loads.append((added(loads, by=0.3), beam.high, target))
                                beam.high = target
                            break
                else:
                    raise CannotStand("A corner of it hangs in the air: it needs a post.")
    if mode == "all":
        for beam in beams:
            if beam.main and beam.high - beam.low > 4.2:
                near = [p[beam.along] for p in deck.below if abs(p[1 - beam.along] - beam.at) < 0.3 and beam.low + 1.5 < p[beam.along] < beam.high - 1.5]  # fmt: skip
                if not any(abs(q[1 - beam.along] - beam.at) < 0.1 and beam.low + 0.5 < q[beam.along] < beam.high - 0.5 for q in posts):  # fmt: skip
                    middle = (beam.low + beam.high) / 2
                    post_at(beam.place(min(near, key=lambda v: abs(v - middle)) if near else middle))
    for p, load in deck.points:
        q = next((q for q in posts if math.dist(p, q) < 0.12), None)
        if q is not None:
            posts[q] = added(posts[q], load)
        elif not _on_wall(deck, p):
            beam = next((b for b in beams if b.line.distance(Point(p)) < 0.3), None)
            if beam is None:
                raise CannotStand("A post stands on it where no beam is.")
            beam.points.append((p[beam.along], load))
    # the order: a beam first when all that rest on it are known
    rests = {}
    for i, beam in enumerate(beams):
        for u in (beam.low, beam.high):
            p = beam.place(u)
            if not _on_wall(deck, p) and not any(math.dist(p, q) < 0.12 for q in posts):
                other = through(beam, p)
                rests.setdefault(i, []).append(next(k for k, b in enumerate(beams) if b is other))
    order, left = [], set(range(len(beams)))
    while left:
        free = [i for i in left if not any(i in rests.get(k, ()) for k in left if k != i)]
        if not free:
            raise CannotStand("Two beams would have to carry each other.")
        order += free
        left -= set(free)
    walls, done = [], []
    for i in order:
        beam = beams[i]
        stops = {round(beam.low, 3), round(beam.high, 3)}
        for q in posts:
            if abs(q[1 - beam.along] - beam.at) < 0.12 and beam.low + 0.1 < q[beam.along] < beam.high - 0.1:
                stops.add(round(q[beam.along], 3))
        for w in deck.walls:
            hit = w.intersection(beam.line)
            if hit.geom_type == "Point" and beam.low + 0.4 < hit.coords[0][beam.along] < beam.high - 0.4:
                stops.add(round(hit.coords[0][beam.along], 3))
        stops, spans = sorted(stops), []
        for a, b in zip(stops, stops[1:]):
            loads_ = []
            for load, s, t in beam.loads:
                s, t = max(s, a), min(t, b)
                if t - s > 0.005:
                    loads_ += [(c, "line", v, s - a, t - a) for c, v in load.items() if v]
            for u, load in beam.points:
                if a <= u < b or (b == stops[-1] and u == b):
                    loads_ += [(c, "point", v, u - a) for c, v in load.items()]
            if not loads_:
                loads_ = [("G", "line", 0.1)]
            span = Span(b - a, loads_)
            spans.append((a, b, span))
            for u, reaction in ((a, span.left), (b, span.right)):
                p = beam.place(u)
                q = next((q for q in posts if math.dist(p, q) < 0.12), None)
                if q is not None:
                    posts[q] = added(posts[q], reaction)
                elif _on_wall(deck, p):
                    walls.append((p, reaction))
                else:
                    other = through(beam, p)
                    other.points.append((p[other.along], reaction))
        done.append((beam, spans))
    beams[:] = done
    return [(p, load) for p, load in posts.items() if load], walls


def _laid(deck: Deck, f: dict) -> list[Part]:
    """The joists of one bay, one by one."""
    (section, cc), way, shape, out = f["got"][1], f["way"], f["shape"], []
    low, high = (shape.bounds[1], shape.bounds[3]) if way == 0 else (shape.bounds[0], shape.bounds[2])
    t, z = section.width / 2000, deck.top - section.h / 2000
    spots = [low + t + k * cc for k in range(int((high - low - 2 * t) / cc + 1e-6) + 1)]
    if high - t - spots[-1] > 0.08:
        spots.append(high - t)
    for v in spots:
        for a, b in _pieces(shape, way, v):
            if b - a > 0.1:
                p, q = ((a, v, z), (b, v, z)) if way == 0 else ((v, a, z), (v, b, z))
                out.append(Part("Golvbjälke" if deck.floor else "Takbjälke", "balk", section, p, q, UP, f["got"][2]))
    return out
