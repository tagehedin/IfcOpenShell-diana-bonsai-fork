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
"""What a frame is made of, and the frame of one wall (fork, 2026-12-31).

Lengths in m, section sizes in mm, loads in kN. A wall lies along u, from 0 to its length, and rises along z from its
foot. The names of the parts are Swedish, because they go into the IFC file."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from bonsai.bim.module.frame import concrete, loads, timber
from bonsai.bim.module.frame.statics import Span

STUD_WALL, CONCRETE_WALL = 0.6, 0.3  # kN/m2: the whole timber wall; insulation and cladding of the concrete one
LEAST_STUD_ROOM = 0.06  # m: shorter studs are left out
EDGE = 30  # mm that a stud's pressure spreads in the sill


class CannotStand(Exception):
    """No frame can be made. The text is shown as it is."""


@dataclass(frozen=True)
class Site:
    safety: int = 2
    snow_zone: float = 2.0  # kN/m2 on the ground
    vb: float = 24.0  # m/s
    terrain: str = "II"
    height: float = 6.0  # m, the top of the house

    @property
    def wind(self) -> float:
        """kN/m2 on a piece of an outer wall: 1,2 suction near a corner and 0,2 from the inside."""
        return 1.4 * loads.wind_pressure(self.height, self.vb, self.terrain)


@dataclass
class Part:
    name: str
    kind: str  # balk, regel, stolpe, syll
    section: object
    start: tuple
    end: tuple
    depth: tuple  # the direction of the section's height
    use: dict = field(default_factory=dict)
    joined: bool = False  # bought by the metre

    @property
    def length(self) -> float:
        return math.dist(self.start, self.end)

    @property
    def most(self) -> tuple[str, float]:
        return max(self.use.items(), key=lambda u: u[1]) if self.use else ("", 0.0)


@dataclass
class Solid:
    """A cast wall or floor."""

    name: str
    plate: concrete.Plate
    outline: object  # a shapely polygon: in a wall (u, z), in a floor (x, y)
    use: dict

    @property
    def most(self) -> tuple[str, float]:
        return max(self.use.items(), key=lambda u: u[1])


@dataclass
class Frame:
    material: str  # TIMBER, CONCRETE
    system: str  # in few words, for the list one chooses from
    parts: list
    solids: list
    price: float
    down: list = field(
        default_factory=list
    )  # [((x, y), {case: kN}, LINE, BEAM or POST)]: what it puts on what is below
    deep: float = 0.0  # mm: what hangs below the other beams
    guessed: float = 0.0  # kr that rest on prices that are worked out
    boards: float = 0.0  # kr of the price: boards, which are not drawn

    @property
    def most(self):
        """(name of the part, what decides, how much of it is used)"""
        part = max((*self.parts, *self.solids), key=lambda p: p.most[1])
        return (part.name, *part.most)


@dataclass(frozen=True)
class Opening:
    a: float
    b: float
    low: float
    high: float


@dataclass
class Wall:
    length: float
    height: float
    openings: list = field(default_factory=list)
    outer: bool = True
    line: dict = field(default_factory=dict)  # kN/m on its top
    points: list = field(
        default_factory=list
    )  # [(u, {case: kN}, how deep the beam goes into it, how wide)]: what beams put on it
    room: float = 1000.0  # mm between its faces: the frame has to fit
    studs: float = 0.0  # mm: the layer of the wall's type that holds the studs. They are as deep as it


def added(*many: dict, by=1.0) -> dict:
    out: dict = {}
    for m in many:
        for case, value in m.items():
            out[case] = out.get(case, 0.0) + value * by
    return out


def cheapest(prices, candidates, check, length, count=1, joined=False):
    """(price of `count`, section, use) of the cheapest that holds, or None."""
    best = None
    for s in candidates:
        if prices.longest(s) + 1e-6 < length and not joined:
            continue
        price = prices.piece(s, length) * count
        if best and price >= best[0]:
            continue
        use = check(s)
        if max(use.values()) <= 1.0:
            best = (price, s, use)
    return best


def total(prices, parts) -> tuple[float, float]:
    """(price, how much of it is guessed)"""
    rows = [(p.section, p.length, p.joined) for p in parts]
    fixings = sum(fixing(prices, p) for p in parts)
    return prices.total(rows) + fixings, prices.total([r for r in rows if r[0].guess]) + fixings


def fixing(prices, part: Part) -> float:
    """kr for what holds its ends."""
    if part.kind == "balk":
        return 2 * prices.other["beslag bjälkände" if "bjälke" in part.name else "beslag balkände" if part.section.h > 0 and part.depth[2] else "beslag regel"]  # fmt: skip
    if part.kind == "stolpe":
        return prices.other["beslag stolpe" if part.name == "Stolpe" else "beslag regel"]
    return prices.other["beslag regel"] if part.kind == "regel" else 0.0


def _groups(openings) -> list[list[Opening]]:
    """Openings above each other are framed as one."""
    out: list = []
    for o in sorted(openings, key=lambda o: o.a):
        if out and o.a < max(q.b for q in out[-1]) + 0.3:
            out[-1].append(o)
        else:
            out.append([o])
    return out


def _clean(wall: Wall) -> list[Opening]:
    out = []
    for o in wall.openings:
        a, b, low, high = max(o.a, 0), min(o.b, wall.length), max(o.low, 0), min(o.high, wall.height)
        if b - a > 0.05 and high - low > 0.05:
            out.append(Opening(a, b, low, high))
    return out


def timber_wall(wall: Wall, site: Site, prices, spacings=(0.6, 0.45, 0.3)) -> Frame:
    best, why = None, "No stud in the price list fits in this wall."
    if wall.studs:
        why = f"The wall's type has a layer of studs, {wall.studs:g} mm, and the price list has no such stud that may be used here."
    for stud in sorted(prices.sections(("regel",)), key=lambda s: s.h):
        bears = wall.outer or sum(wall.line.values()) > 0.01 or wall.points
        if wall.studs and abs(stud.h - wall.studs) > 2.5:
            continue
        if stud.h > wall.room + 0.5 or bears and (stud.h < 95 or stud.grade == "C14"):
            continue
        for cc in spacings:
            try:
                parts = _studs(wall, site, prices, stud, cc)
            except CannotStand as error:
                why = str(error)
                continue
            price, guessed = total(prices, parts)
            if best is None or price < best.price:
                best = Frame(
                    "TIMBER", f"Studs {stud.b:g}x{stud.h:g} at {cc * 1000:.0f}", parts, [], price, guessed=guessed
                )
    if best is None:
        raise CannotStand(why)
    if wall.outer:  # on both sides: they hold the house against the wind
        area = wall.length * wall.height - sum((o.b - o.a) * (o.high - o.low) for o in _clean(wall))
        best.boards = 2 * area * prices.board("OSB 11")
        best.price += best.boards
    return best


def _as_deep(wall: Wall, stud, sections) -> list:
    """What can stand between studs of 220: also glulam of 225, planed to 220 when the studs have a layer of their own."""
    out = [s for s in sections if s.h == stud.h]
    if stud.h == 220 and wall.room >= 220:
        wide = [s for s in sections if s.h == 225]
        if wall.studs:
            out += [replace(s, h=220.0, planed=5.0) for s in wide]
        elif wall.room >= 225:
            out += wide
    return out


def _studs(wall: Wall, site: Site, prices, stud, cc: float) -> list[Part]:
    parts, t, depth = [], stud.b / 1000, (0, 1, 0)
    lo, hi = t, wall.height - t
    if hi - lo < 0.2:
        raise CannotStand("The wall is too low for a frame.")
    wind = site.wind if wall.outer else 0.0
    own = lambda h: {"G": STUD_WALL * h}
    line = added(wall.line, own(wall.height))

    def put(name, kind, section, p, q, way=depth, use=None, joined=False):
        parts.append(Part(name, kind, section, (p[0], 0, p[1]), (q[0], 0, q[1]), way, use or {}, joined))

    def pushed(height, strip):
        return Span(height, [("W", "line", wind * strip)]) if wind else None

    def upright(axial, height, strip, sizes, widest=1e9):
        """The cheapest number of studs side by side, or one of glulam."""
        side = pushed(height, strip)
        many = [s for s in _as_deep(wall, stud, prices.sections(("regel", "limträ"), pieces=sizes))]  # fmt: skip
        many = [s for s in many if s.width <= widest]
        return cheapest(prices, many, lambda s: timber.column(s, height, axial, side, site, 0.0, EDGE), height)

    use = timber.column(stud, hi - lo, added(line, by=cc), pushed(hi - lo, cc), site, 0.0, EDGE)
    if max(use.values()) > 1:
        raise CannotStand(f"No stud in the price list holds {hi - lo:.1f} m with this load.")
    if prices.longest(stud) < hi - lo:
        raise CannotStand(f"No stud in the price list is {hi - lo:.1f} m long.")
    plate = 0.0
    for u, _load, sinks, wide in sorted(wall.points, key=lambda p: p[0]):
        if sinks > 0.01:  # the beam goes down through the top plate
            if u - wide / 2 - plate > 0.02:
                put("Hammarband", "syll", stud, (plate, hi + t / 2), (u - wide / 2, hi + t / 2), joined=True)
            plate = max(plate, u + wide / 2)
    if wall.length - plate > 0.02:
        put("Hammarband", "syll", stud, (plate, hi + t / 2), (wall.length, hi + t / 2), joined=True)
    taken, on_foot, points = [], [], list(wall.points)
    for group in _groups(_clean(wall)):
        a, b, top = min(o.a for o in group), max(o.b for o in group), max(o.high for o in group)
        length, room = b - a + 0.09, (hi - top) * 1000
        above = added(wall.line, own(wall.height - top))  # the wall below the opening does not hang on it
        weights = [(c, "line", v) for c, v in above.items()]
        for u, load, sinks, _wide in [p for p in points if a - 0.05 < p[0] < b + 0.05]:
            if sinks > t + 0.01:
                raise CannotStand("A beam that is deeper than the joists comes down over an opening.")
            weights += [(c, "point", v, min(max(u - a + 0.045, 0.01), length - 0.01)) for c, v in load.items()]
        points = [p for p in points if not a - 0.05 < p[0] < b + 0.05]
        span = Span(length, weights)
        fits = [s for s in prices.sections(pieces=(1, 2, 3), highest=room + 0.5) if s.width <= stud.h + 5]
        head = cheapest(prices, fits, lambda s: timber.beam(s, span, site, 90, limits=(400, 300)), length + 0.09)
        if head is None:
            raise CannotStand(f"No beam in the price list holds over the opening of {b - a:.1f} m: there are {room:.0f} mm above it.")  # fmt: skip
        _price, beam, head_use = head
        under = hi - beam.h / 1000  # the beam lies close under the top plate
        reaction = {c: max(span.left[c], span.right[c]) for c in span.left}
        short = upright(reaction, under - lo, 0.0, (1, 2, 3, 4, 5))
        jamb = upright(added(line, by=cc / 2), hi - lo, (b - a) / 2 + cc / 2, (1, 2, 3, 4, 5))
        if short is None or jamb is None:
            raise CannotStand(f"No studs in the price list hold beside the opening of {b - a:.1f} m.")
        ends, outer = [], []
        for edge, sign, space in ((a, -1, a), (b, 1, wall.length - b)):
            if short[1].width + jamb[1].width <= space * 1000 + 0.5:
                w = short[1].width / 1000
                stands = [(short, 0.0, "Regel under överliggare", under), (jamb, w, "Regel vid öppning", hi)]
            else:  # near a corner one stands there for both, and the beam is hung on it
                both = upright(added(reaction, added(line, by=cc / 2)), hi - lo, (b - a) / 2 + cc / 2, (1, 2, 3, 4, 5), space * 1000 + 0.5)  # fmt: skip
                if both is None:
                    raise CannotStand(f"The opening of {b - a:.1f} m has only {space * 1000:.0f} mm of wall beside it, which is too little for the stud there.")  # fmt: skip
                stands, w = [(both, 0.0, "Regel vid öppning", hi)], 0.0
            for got, way, name, to in stands:
                u = edge + sign * (way + got[1].width / 2000)
                put(name, "regel", got[1], (u, lo), (u, to), use=got[2])
            ends.append(edge + sign * w)
            outer.append(edge + sign * (stands[-1][1] + stands[-1][0][1].width / 1000))
        put("Överliggare", "balk", beam, (ends[0], under + beam.h / 2000), (ends[1], under + beam.h / 2000), (0, 0, 1), head_use)  # fmt: skip
        taken.append(tuple(outer))
        on_foot += [(o.a, o.b) for o in group if o.low <= lo + 0.02]
        blocks = []
        for o in group:
            tall = (o.high - o.low) / 2
            for level, sign, rest in ((o.low, -1, o.low - lo), (o.high, 1, under - o.high)):
                if rest < 0.045 or (sign < 0 and o.low <= lo + 0.02):
                    continue
                rail = stud, {}
                if wind and rest > 0.3:
                    side = Span(o.b - o.a, [("W", "line", wind * (tall + rest / 2))])
                    flat = [s for s in _as_deep(wall, stud, prices.sections(("regel", "limträ"), pieces=(1, 2, 3)))]  # fmt: skip
                    got = cheapest(
                        prices,
                        [s for s in flat if s.width <= rest * 1000],
                        lambda s: timber.beam(s, side, site),
                        o.b - o.a,
                    )
                    if got is None:
                        raise CannotStand(
                            f"Nothing in the price list holds the wind on the opening of {o.b - o.a:.1f} m."
                        )
                    rail = got[1], got[2]
                z = level + sign * rail[0].width / 2000
                name = "Karmregel under öppning" if sign < 0 else "Karmregel över öppning"
                put(name, "balk", rail[0], (o.a, z), (o.b, z), use=rail[1])
                blocks.append((o.a, o.b, *sorted((level, level + sign * rail[0].width / 1000))))
            blocks.append((o.a, o.b, o.low, o.high))
        n = math.ceil((b - a) / cc - 1e-6) - 1
        for u in {round(a + (k + 1) * (b - a) / (n + 1), 4) for k in range(n)} | {o.a - t / 2 for o in group if o.a > a + t} | {o.b + t / 2 for o in group if o.b < b - t}:  # fmt: skip
            z = lo
            for low, high in sorted(
                (b0, b1) for a0, a1, b0, b1 in blocks if a0 - t / 2 + 0.001 < u < a1 + t / 2 - 0.001
            ):
                if low - z > LEAST_STUD_ROOM:
                    put("Kort regel vid öppning", "regel", stud, (u, z), (u, low))
                z = max(z, high)
            if under - z > LEAST_STUD_ROOM:
                put("Kort regel vid öppning", "regel", stud, (u, z), (u, under))
    for u, load, sinks, _wide in points:
        top = min(hi, wall.height - sinks)
        got = upright(added(load, added(line, by=cc / 2)), top - lo, cc, (1, 2, 3, 4, 5))
        if got is None:
            raise CannotStand("A beam rests on this wall, and no stud in the price list holds it.")
        w = got[1].width / 2000
        u = min(max(u, w), wall.length - w)
        for a, b in taken:  # beside what stands at an opening
            if a - w < u < b + w:
                u = a - w if u - a < b - u else b + w
        put("Stolpe i vägg", "stolpe", got[1], (u, lo), (u, top), use=got[2])
        taken.append((u - w, u + w))
    if taken and (min(a for a, _b in taken) < -0.001 or max(b for _a, b in taken) > wall.length + 0.001):
        raise CannotStand("An opening is so near the end of the wall that no stud has room beside it.")
    foot, u = [], 0.0
    for a, b in sorted(on_foot):
        foot.append((u, a))
        u = max(u, b)
    for a, b in (*foot, (u, wall.length)):
        if b - a > 0.02:
            put("Syll", "syll", stud, (a, t / 2), (b, t / 2), joined=True)
    spots = [t / 2 + k * cc for k in range(int((wall.length - t * 1.6) / cc) + 1)]
    for u in (*spots, wall.length - t / 2):
        if not any(a - t / 2 + 0.002 < u < b + t / 2 - 0.002 for a, b in taken):
            put("Väggregel", "regel", stud, (u, lo), (u, hi), use=use)
    return parts


def concrete_wall(wall: Wall, site: Site, prices) -> Frame:
    from shapely import box
    from shapely.ops import unary_union

    holes = _clean(wall)
    outline = box(0, 0, wall.length, wall.height)
    if holes:
        outline = outline.difference(unary_union([box(o.a, o.low, o.b, o.high) for o in holes]))
    groups, why = _groups(holes), "No thickness holds."
    solid = wall.length - sum(max(o.b for o in g) - min(o.a for o in g) for g in groups)
    if solid < 0.3:
        raise CannotStand("Too little of the wall is left between its openings.")
    load = added(wall.line, {"G": CONCRETE_WALL * wall.height})
    for _u, point, *_ in wall.points:
        load = added(load, {c: v / wall.length for c, v in point.items()})
    crowded = wall.length / solid  # what the openings do not carry stands on the rest
    for thickness in (120, 150, 160, 180, 200, 250, 300):
        if thickness > wall.room + 0.5 or (wall.outer and thickness < 150):
            continue
        heavy = added(load, {"G": thickness / 1000 * concrete.RHO * wall.height})
        wind = Span(wall.height, [("W", "line", site.wind * crowded)]) if wall.outer else None
        plate, use = concrete.wall(thickness, wall.height, added(heavy, by=crowded), wind, site, prices)
        if max(use.values()) > 1:
            continue
        steel = 0.0
        try:
            for g in groups:
                a, b, top = min(o.a for o in g), max(o.b for o in g), max(o.high for o in g)
                if (room := wall.height - top) < 0.15:
                    raise CannotStand(
                        f"There are only {room * 1000:.0f} mm of concrete above the opening of {b - a:.1f} m."
                    )
                got = concrete.beam(thickness, min(room, 1.2) * 1000, Span(b - a + 0.2, [(c, "line", v) for c, v in heavy.items()]), site, prices)  # fmt: skip
                if got is None or max(got[1].values()) > 1:
                    raise CannotStand(f"The concrete above the opening of {b - a:.1f} m does not hold.")
                steel += got[0].steel * (b - a + 1)
                use = {**use, **{f"balk över öppning, {k}": max(v, use.get(f"balk över öppning, {k}", 0)) for k, v in got[1].items()}}  # fmt: skip
        except CannotStand as error:
            why = str(error)
            continue
        price = outline.area * plate.price + steel * prices.other["armering"]
        return Frame(
            "CONCRETE",
            f"Cast wall {thickness} mm",
            [],
            [Solid("Betongvägg", plate, outline, use)],
            price,
            guessed=price,
        )
    raise CannotStand(why)
