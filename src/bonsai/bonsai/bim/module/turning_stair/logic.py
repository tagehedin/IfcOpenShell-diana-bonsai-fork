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
"""Turning stair: pure geometry in millimetres, no Blender and no IFC (fork, 2026-12-22).

The stair starts in the origin and climbs along +X: a straight lower flight, a turn with winders round a centre, and a
straight upper flight. `u` counts treads along the stair: 0 is the first riser, `treads` is the last riser (whose top is
the upper floor). Radius is measured from the centre of the turn: `inner` is the side of the well, `outer` the wall side.
Everything is worked out for a turn to the right and mirrored for a turn to the left."""

from __future__ import annotations

import math

EPS = 1e-6
DEFAULTS = {
    "rise": 3000.0,  # floor to floor
    "risers": 17,
    "width": 900.0,
    "inner_radius": 60.0,  # from the centre of the turn to the inside of the treads
    "going": 240.0,  # tread depth in the straight flights
    "lower": 5,  # straight treads before the turn
    "winders": 6,  # treads in the turn; what is left is the upper flight
    "angle": 180.0,
    "turn": "RIGHT",
    "thickness": 12.0,  # tread and riser plate
    "closed_risers": True,
    "outer_guard": 1000.0,  # height above the nosings; 0 = none
    "inner_guard": 1000.0,
    "guard_thickness": 12.0,
    "post": True,  # round post in the centre
    "post_above": 1000.0,  # how far it reaches above the upper floor; 0 when another stair stands on top
    "material": "Stål",
    "guard_material": "",  # empty = as the stair
    # Drawn from start to finish: the treads are spread evenly along the walking line, so `going`, `lower`, `winders`,
    # `angle`, `turn` and `inner_radius` are worked out by solve() instead of given.
    "shape": "CUSTOM",  # STRAIGHT, L or U; CUSTOM = a stair set up by hand
    "span": [0.0, 0.0],  # from the start to the finish, along the first flight and to its left
    "lower_run": 0.0,
    "upper_run": 0.0,
    "wanted_going": 0.0,  # a drawn U stair's tread depth, as start and finish do not give it; 0 = suits the riser
    # Straight flights with a landing, and solid flights: see flights.py
    "turn_by": "WINDERS",  # or LANDING: how an L or U turns
    "rest": False,  # a straight stair with a landing on the way
    "build": "PLATES",  # or SOLID, as a concrete stair
    "lower_risers": 0,  # steps up to the landing; 0 = shared evenly
    "landing_depth": 0.0,  # 0 = as the stair is wide
    "landing_thickness": 200.0,
    "waist": 130.0,  # a solid flight where it is thinnest, square to the slope
    "top_tread": 0.0,  # how far a flight goes on, level with the floor above, behind its last riser
    "lip": 0.0,  # how far a solid flight rests on what it meets
    "marks": False,  # contrast marks on the first and the last tread of every flight
    "mark_material": "Kontrastmarkering",
}

# Warnings, not laws: the usual Swedish rules of thumb. Head height 2.0 m: Martin 2026-12-22.
MAX_RISER = 180.0
MIN_GOING = 250.0
STEP_FORMULA = (600.0, 640.0)  # 2 risers + 1 tread
HEAD_HEIGHT = 2000.0
IDEAL_STEP = 630.0
MAX_POST = 150.0  # radius: a drawn stair with a wider well than this gets no post


class StairError(ValueError):
    """The settings can't make a stair; the message is for the user."""


def stair(settings: dict):
    """The geometry of a solved stair: winders here, straight flights with landings in flights.py."""
    from bonsai.bim.module.turning_stair import flights

    return flights.Flights(settings) if flights.wanted(settings) else Stair(settings)


def step_warnings(riser: float, rise: float, goings: dict[str, float]) -> list[str]:
    """What is wrong with the steps; `goings`: where -> tread depth there."""
    out = []
    if riser > MAX_RISER + 0.05:
        better = math.ceil(rise / MAX_RISER - EPS)
        out.append(f"Steps too high: {riser:.0f} mm, use {better}")
    for where, going in goings.items():
        formula = 2 * riser + going
        if not STEP_FORMULA[0] - 0.5 <= formula <= STEP_FORMULA[1] + 0.5:
            word = "steep" if formula < STEP_FORMULA[0] else "stretched"
            out.append(
                f"Too {word}{where}: {formula:.0f} mm (2 risers + tread, {STEP_FORMULA[0]:.0f}-{STEP_FORMULA[1]:.0f})"
            )
        if going < MIN_GOING - 0.05:
            out.append(f"Shallow treads{where}: {going:.0f} mm, min {MIN_GOING:.0f}")
    return out


class Stair:
    def __init__(self, settings: dict):
        s = dict(DEFAULTS, **settings)
        self.s = s
        self.n = int(s["risers"])
        self.treads = self.n - 1
        self.ri, self.ro = float(s["inner_radius"]), float(s["inner_radius"]) + float(s["width"])
        self.angle = math.radians(s["angle"])
        self.going = float(s["going"])
        self.drawn = s["shape"] != "CUSTOM"
        if self.n < 3:
            raise StairError("A stair needs at least 3 risers and a height.")
        if self.drawn:  # evenly along the walking line: the turn may begin and end in the middle of a tread
            arc = self.angle * self.walk_radius
            self.going = (s["lower_run"] + arc + s["upper_run"]) / self.treads
            self.lower, self.winders = s["lower_run"] / max(self.going, EPS), arc / max(self.going, EPS)
            self.upper = max(self.treads - self.lower - self.winders, 0.0)
        else:
            self.lower, self.winders = int(s["lower"]), int(s["winders"])
            self.upper = self.treads - self.lower - self.winders
        self.sign = -1.0 if s["turn"] == "RIGHT" else 1.0
        if self.n < 3 or s["rise"] <= 0:
            raise StairError("A stair needs at least 3 risers and a height.")
        self.riser = s["rise"] / self.n
        if not self.drawn and (self.winders < 1 or self.lower < 0):
            raise StairError("A turning stair needs at least one tread in the turn.")
        if self.upper < 0:
            raise StairError(
                f"{self.n} risers give {self.treads} treads, fewer than the {self.lower} + {self.winders} asked for."
            )
        if s["width"] < 400 or self.going < 100:
            raise StairError("The stair has to be at least 400 mm wide with treads of at least 100 mm.")
        if self.ri < 10:
            raise StairError("The inner radius has to be at least 10 mm.")
        if not 0 < s["thickness"] < self.riser / 2 or s["guard_thickness"] <= 0:
            raise StairError(
                f"With steps of {self.riser:.0f} mm the plates can be at most {math.ceil(self.riser / 2) - 1} mm thick."
            )
        if not (0 if self.drawn else EPS) <= s["angle"] <= 360:
            raise StairError("The turn has to be between 0 and 360 degrees.")
        self.centre = (self.lower * self.going, 0.0)

    @property
    def walk_radius(self) -> float:
        """The walking line of a drawn stair: the middle of the flight."""
        return (self.ri + self.ro) / 2

    # ---- plan -------------------------------------------------------------------------------------------------

    def at(self, u: float, radius: float) -> tuple[float, float]:
        cx = self.centre[0]
        if u <= self.lower:
            x, y = u * self.going, radius
        elif u <= self.lower + self.winders:
            a = (u - self.lower) / self.winders * self.angle
            x, y = cx + radius * math.sin(a), radius * math.cos(a)
        else:
            along, a = (u - self.lower - self.winders) * self.going, self.angle
            x = cx + radius * math.sin(a) + along * math.cos(a)
            y = radius * math.cos(a) - along * math.sin(a)
        # right turn: the centre is on the right of someone walking up, which is -Y; the flight is at +radius
        return (x, -self.sign * y)

    def steps(self, u0: float, u1: float) -> list[float]:
        """u values from u0 to u1, close enough in the turn to look round (about 7.5 degrees)."""
        out = [u0]
        a0, a1 = self.lower, self.lower + self.winders
        for lo, hi, arc in ((u0, min(u1, a0), False), (max(u0, a0), min(u1, a1), True), (max(u0, a1), u1, False)):
            if hi - lo <= EPS:
                continue
            count = max(1, math.ceil((hi - lo) / self.winders * math.degrees(self.angle) / 7.5 - EPS)) if arc else 1
            out += [lo + (hi - lo) * i / count for i in range(1, count + 1)]
        return out

    def outline(self, u0: float, u1: float) -> list[tuple[float, float]]:
        """Counter-clockwise plan of the strip between two u values."""
        us = self.steps(u0, u1)
        pts = [self.at(u, self.ri) for u in us] + [self.at(u, self.ro) for u in reversed(us)]
        clean = [p for i, p in enumerate(pts) if math.dist(p, pts[i - 1]) > 0.01]
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(clean, clean[1:] + clean[:1]))
        return clean if area > 0 else clean[::-1]

    # ---- parts ------------------------------------------------------------------------------------------------

    def tread_plates(self):
        """(outline, bottom, top) of every tread."""
        t = self.s["thickness"]
        return [(self.outline(i, i + 1), (i + 1) * self.riser - t, (i + 1) * self.riser) for i in range(self.treads)]

    def riser_plates(self):
        """(outline, bottom, top) of every riser: a plate just behind the nosing, from the tread below to the tread
        above. The last one carries the stair against the upper floor."""
        if not self.s["closed_risers"]:
            return []
        t, out = self.s["thickness"], []
        for i in range(self.n):
            a, b = self.at(i, self.ri), self.at(i, self.ro)
            # the direction of climb, square to the riser
            length = math.dist(a, b)
            nx, ny = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
            fx, fy = self.heading(i)
            if nx * fx + ny * fy < 0:
                nx, ny = -nx, -ny
            if i == self.treads:  # inside the stair's own length, not into the floor slab
                nx, ny = -nx, -ny
            quad = [a, b, (b[0] + nx * t, b[1] + ny * t), (a[0] + nx * t, a[1] + ny * t)]
            area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(quad, quad[1:] + quad[:1]))
            bottom, top = i * self.riser, (i + 1) * self.riser - t
            out.append((quad if area > 0 else quad[::-1], bottom, top))
        return out

    def heading(self, u: float) -> tuple[float, float]:
        a = min(max(u - self.lower, 0.0) / self.winders, 1.0) * self.angle if self.winders > EPS else 0.0
        return (math.cos(a), self.sign * math.sin(a))

    def guard(self, side: str):
        """A closed sheet following the stair, as (points, faces), or None. Its lower edge covers the plates."""
        height, t = self.s[f"{side}_guard"], self.s["guard_thickness"]
        if height <= 0:
            return None
        if side == "outer":
            r0, r1 = self.ro, self.ro + t
        else:
            r0, r1 = self.ri - t, self.ri
            if r0 < 5:
                raise StairError("There is no room for the inner guard: make the inner radius larger.")
        us = []
        for i in range(self.treads):
            us += self.steps(i, i + 1)[0 if i == 0 else 1 :]
        points, faces = [], []
        for u in us:
            nosing = min(u + 1, self.n) * self.riser
            low = max(nosing - self.riser - self.s["thickness"] - 40.0, 0.0)
            for r, z in ((r0, low), (r1, low), (r1, nosing + height), (r0, nosing + height)):
                points.append((*self.at(u, r), z))
        for k in range(len(us) - 1):
            a, b = 4 * k, 4 * k + 4
            for j in range(4):
                q = [a + j, a + (j + 1) % 4, b + (j + 1) % 4, b + j]
                faces += [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]
        e = 4 * (len(us) - 1)
        faces += [[3, 2, 1, 0], [e, e + 1, e + 2, e + 3]]
        if _volume(points, faces) < 0:
            faces = [f[::-1] for f in faces]
        return points, faces

    def post(self):
        """(centre, radius, height) of the round post, or None."""
        if not self.s["post"] or self.angle < EPS:
            return None
        inner = self.s["guard_thickness"] if self.s["inner_guard"] > 0 else 0.0
        radius = self.ri - inner
        if radius < 5 or (self.drawn and radius > MAX_POST):  # a wide well stays open
            return None
        height = self.s["rise"] + self.s["post_above"]
        return self.centre, radius, height

    def walking_going(self) -> float:
        """Tread depth in the turn, on the walking line (the middle of the stair, at most 450 mm from the inside)."""
        if self.drawn:
            return self.going
        radius = self.ri + min(self.s["width"] / 2, 450.0)
        return radius * self.angle / self.winders

    def warnings(self) -> list[str]:
        """What is wrong with the steps, for the user. Head height needs the model: see headroom.py."""
        goings = {"": self.going} if self.drawn else {"": self.going, " in the turn": self.walking_going()}
        return step_warnings(self.riser, self.s["rise"], goings)

    def outlines(self):
        """(outline, height) of every tread, seen from above: for the picture while the stair is drawn."""
        return [(outline, top) for outline, _bottom, top in self.tread_plates()]

    def walking_line(self) -> list[tuple[float, float]]:
        points = [self.at(u, self.walk_radius) for u in self.steps(0, self.treads)]
        return [p for i, p in enumerate(points) if i == 0 or math.dist(p, points[i - 1]) > 0.01]

    def start(self) -> tuple[float, float]:
        """Where the first step begins, in the middle of the flight: the point the user clicked."""
        return self.at(0, self.walk_radius)

    def samples(self):
        """(tread number, x, y, z) of points to measure head height from: near the front and the back of each tread,
        across the part of the stair people walk on."""
        inside = min(150.0, self.s["width"] / 4)
        for i in range(self.treads):
            for u in (i + 0.05, i + 0.6):
                for radius in (self.ri + inside, (self.ri + self.ro) / 2, self.ro - inside):
                    yield (i + 1, *self.at(u, radius), (i + 1) * self.riser)


def solve(settings: dict) -> dict:
    """Settings that can be built. Set up by hand: as they are. Otherwise work out a drawn stair from its shape, span, height, number of risers and width."""
    s = dict(DEFAULTS, **settings)
    if s["shape"] == "CUSTOM":
        return s
    from bonsai.bim.module.turning_stair import flights

    if flights.wanted(s):
        made = flights.Flights(s)
        s.update(
            turn="LEFT" if s["span"][1] > 0 else "RIGHT",
            angle=made.turn,
            going=made.going,
            lower_run=(made.lower - 1) * made.going,
            upper_run=max(made.upper - 1, 0) * made.going,
        )
        return s
    dx, dy = (float(v) for v in s["span"])
    treads, width = int(s["risers"]) - 1, float(s["width"])
    if treads < 2 or s["rise"] <= 0:
        raise StairError("A stair needs at least 3 risers and a height.")
    s["turn"] = "LEFT" if dy > 0 else "RIGHT"
    radius = float(s["inner_radius"]) + width / 2
    if s["shape"] == "STRAIGHT":
        # the inner radius means nothing here, and its field is hidden: never let it stop the stair
        s.update(angle=0.0, lower_run=dx, upper_run=0.0, inner_radius=s["guard_thickness"] + 60.0)
    elif s["shape"] == "L":
        s.update(angle=90.0, lower_run=dx - radius, upper_run=abs(dy) - radius)
        if min(s["lower_run"], s["upper_run"]) < 0:
            raise StairError(
                f"Start and finish are too close for an L stair {width:.0f} mm wide: "
                f"at least {radius:.0f} mm each way, now {dx:.0f} and {abs(dy):.0f}."
            )
    elif s["shape"] == "U":
        inner = (abs(dy) - width) / 2
        smallest = s["guard_thickness"] + 10 if s["inner_guard"] > 0 else 10
        if inner < smallest:
            raise StairError(
                f"The flights don't fit beside each other: {width:.0f} mm wide needs start and finish at least "
                f"{width + 2 * smallest:.0f} mm apart, now {abs(dy):.0f}."
            )
        arc = math.pi * abs(dy) / 2
        # start and finish don't say how long the flights are: take the tread that suits the riser
        wanted = float(s["wanted_going"]) or max(IDEAL_STEP - 2 * s["rise"] / (treads + 1), MIN_GOING)
        total = max(treads * wanted, arc + abs(dx))
        straight = total - arc
        s.update(angle=180.0, inner_radius=inner, lower_run=(straight + dx) / 2, upper_run=(straight - dx) / 2)
    else:
        raise StairError("Choose Straight, L or U.")
    s["going"] = (s["lower_run"] + s["upper_run"] + math.radians(s["angle"]) * (s["inner_radius"] + width / 2)) / treads
    return s


def span_between(shape: str, start, finish, flip: bool) -> tuple[float, tuple[float, float]]:
    """(direction of the first flight in radians, span) for a stair from start to finish (mm, seen from above)."""
    dx, dy = finish[0] - start[0], finish[1] - start[1]
    if math.hypot(dx, dy) < 1:
        raise StairError("Start and finish are the same point.")
    if shape == "STRAIGHT":
        return math.atan2(dy, dx), (math.hypot(dx, dy), 0.0)
    along_x = abs(dx) >= abs(dy)
    if shape == "L":  # the longer way first, or the other way round
        if along_x != flip:
            direction = 0.0 if dx >= 0 else math.pi
        else:
            direction = math.pi / 2 if dy >= 0 else -math.pi / 2
    else:  # U: straight out from the line between start and finish, to one side or the other
        if along_x:
            direction = math.pi / 2 if not flip else -math.pi / 2
        else:
            direction = 0.0 if not flip else math.pi
    c, sn = math.cos(direction), math.sin(direction)
    return direction, (dx * c + dy * sn, -dx * sn + dy * c)


def _volume(points, faces) -> float:
    total = 0.0
    for f in faces:
        a = points[f[0]]
        for i in range(1, len(f) - 1):
            b, c = points[f[i]], points[f[i + 1]]
            total += (
                a[0] * (b[1] * c[2] - b[2] * c[1])
                - a[1] * (b[0] * c[2] - b[2] * c[0])
                + a[2] * (b[0] * c[1] - b[1] * c[0])
            )
    return total / 6
