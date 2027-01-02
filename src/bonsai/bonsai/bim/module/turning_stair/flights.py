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
"""Stairs of straight flights with landings: pure geometry in millimetres, no Blender and no IFC (fork, 2027-01-02).

The other way to turn a stair: logic.py turns with winders, this turns on a landing, as most stairs in apartment houses
do. The flights are steel plates like the other stairs, or solid: one toothed plate each, as a concrete stair.

The stair starts in the origin, in the middle of its first riser, and climbs along +X. A flight has its own frame: x from
its first riser along the climb, z from the level it starts on."""

from __future__ import annotations

import math

from bonsai.bim.module.turning_stair import logic
from bonsai.bim.module.turning_stair.logic import EPS, StairError

LIP_HEIGHT = 70.0  # of the lip that rests on the landing; the recess for it is as much deeper as the bearing is high
BEARING = 10.0
MARK = 2.0  # a contrast mark lies on the tread
STEP_UP = 1.0  # a guard goes straight up where the next flight starts: over this length


def wanted(settings: dict) -> bool:
    """Whether a stair with these settings is made here."""
    shape = settings.get("shape")
    if shape == "STRAIGHT":
        return bool(settings.get("rest")) or settings.get("build") == "SOLID"
    return shape in ("L", "U") and settings.get("turn_by") == "LANDING"


def ideal_going(rise: float, risers: int) -> float:
    return max(logic.IDEAL_STEP - 2 * rise / risers, logic.MIN_GOING)


class Flight:
    def __init__(self, origin, angle: float, risers: int, level: float, before: float = 0.0, after: float = 0.0):
        self.origin, self.angle, self.risers, self.level = origin, angle, risers, level
        self.before = before  # flat, on the level below, in front of the first riser
        self.after = after  # flat, on the level above, behind the last riser

    def at(self, x: float, y: float) -> tuple[float, float]:
        """y to the left of someone walking up"""
        c, s = math.cos(self.angle), math.sin(self.angle)
        return self.origin[0] + x * c - y * s, self.origin[1] + x * s + y * c

    def strip(self, x0: float, x1: float, width: float) -> list[tuple[float, float]]:
        return [self.at(x, y) for x, y in ((x0, -width / 2), (x1, -width / 2), (x1, width / 2), (x0, width / 2))]


class Flights:
    """The same questions as logic.Stair answers."""

    drawn = True
    winders = 0.0

    def __init__(self, settings: dict):
        s = self.s = dict(logic.DEFAULTS, **settings)
        self.n, self.width = int(s["risers"]), float(s["width"])
        self.treads = self.n - 1
        self.solid = s["build"] == "SOLID"
        if self.n < 3 or s["rise"] <= 0:
            raise StairError("A stair needs at least 3 risers and a height.")
        self.riser = s["rise"] / self.n
        if self.width < 400:
            raise StairError("The stair has to be at least 400 mm wide with treads of at least 100 mm.")
        dx, dy = (float(v) for v in s["span"])
        self.sign = 1.0 if dy > 0 else -1.0
        self.turn = {"L": 90.0, "U": 180.0}.get(s["shape"], 0.0)
        self.angle = math.radians(self.turn)
        self.landing = None  # (x0, y0, x1, y1)
        self.depth = float(s["landing_depth"]) or self.width
        getattr(self, f"_{s['shape'].lower()}")(dx, abs(dy))
        if self.going < 100:
            raise StairError("The stair has to be at least 400 mm wide with treads of at least 100 mm.")
        if self.landing and self.depth < 300:
            raise StairError("The landing has to be at least 300 mm deep.")
        self._check_plates()
        self.end = dx, dy

    # ---- where the flights are ---------------------------------------------------------------------------------

    def _split(self, suggestion: float) -> tuple[int, int]:
        if self.n < 4:
            raise StairError("A stair with a landing needs at least 4 risers.")
        first = int(self.s["lower_risers"]) or round(suggestion)
        if int(self.s["lower_risers"]) > self.n - 2:
            raise StairError(f"Of {self.n} steps, at most {self.n - 2} can come before the landing.")
        first = min(max(first, 2), self.n - 2)
        return first, self.n - first

    def _flights(self, first: int, edge: float, origin, upper_before: float) -> None:
        top = float(self.s["top_tread"])
        self.lower, self.upper = first, self.n - first
        self.flights = [
            Flight((0.0, 0.0), 0.0, first, 0.0, 0.0, edge - (first - 1) * self.going),
            Flight(origin, self.sign * self.angle, self.n - first, first * self.riser, upper_before, top),
        ]

    def _straight(self, dx: float, _dy: float) -> None:
        if not self.s["rest"]:
            self.going = dx / self.treads
            self.lower, self.upper = self.n, 0
            self.flights = [Flight((0.0, 0.0), 0.0, self.n, 0.0, 0.0, float(self.s["top_tread"]))]
            return
        first, _ = self._split(self.n / 2)
        self.going = (dx - self.depth) / (self.n - 2)
        if self.going < 100:
            raise StairError(f"There is no room for a landing of {self.depth:.0f} mm between start and finish.")
        edge = (first - 1) * self.going
        self.landing = (edge, -self.width / 2, edge + self.depth, self.width / 2)
        self._flights(first, edge, (edge + self.depth, 0.0), 0.0)

    def _l(self, dx: float, dy: float) -> None:
        """The landing is the corner, as wide as the stair both ways."""
        half, self.depth = self.width / 2, self.width
        runs = dx - half, dy - half
        if min(runs) < 100:
            raise StairError(
                f"Start and finish are too close for an L stair {self.width:.0f} mm wide: "
                f"at least {half + 100:.0f} mm each way, now {dx:.0f} and {dy:.0f}."
            )
        if self.n < 4:
            self._split(2)  # says what is wrong

        def going(first):
            return min(runs[0] / (first - 1), runs[1] / (self.n - first - 1))

        first, second = self._split(max(range(2, self.n - 1), key=going))
        self.going = going(first)
        self.landing = self._box(runs[0], -self.sign * half, dx + half, self.sign * half)
        before = runs[1] - (second - 1) * self.going
        self._flights(first, runs[0], (dx, self.sign * (half + before)), before)

    def _u(self, dx: float, dy: float) -> None:
        self.gap = dy - self.width
        if self.gap < -EPS:
            raise StairError(
                f"The flights don't fit beside each other: {self.width:.0f} mm wide needs start and finish at least "
                f"{self.width:.0f} mm apart, now {dy:.0f}."
            )
        self.going = float(self.s["wanted_going"]) or ideal_going(self.s["rise"], self.n)
        # one tread between the last riser up to the landing and the first one from it: then the handrail goes round
        # the well without a jump
        first, second = self._split((dx / self.going + self.n - 1) / 2)
        last, start = (first - 1) * self.going, dx + (second - 1) * self.going
        edge = max(last, start)
        self.landing = self._box(
            edge, -self.sign * self.width / 2, edge + self.depth, self.sign * (dy + self.width / 2)
        )
        self._flights(first, edge, (start, self.sign * dy), edge - start)

    @staticmethod
    def _box(x0, y0, x1, y1):
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)

    def _check_plates(self) -> None:
        s = self.s
        if self.solid:
            if not 50 <= s["waist"] <= 1000:
                raise StairError("The flights have to be between 50 and 1000 mm thick.")
        elif not 0 < s["thickness"] < self.riser / 2:
            raise StairError(
                f"With steps of {self.riser:.0f} mm the plates can be at most {math.ceil(self.riser / 2) - 1} mm thick."
            )
        if s["guard_thickness"] <= 0:
            raise StairError("The guards need a thickness.")
        if (self.landing or self.solid) and s["landing_thickness"] < (LIP_HEIGHT + 30 if self.lip else 10):
            raise StairError(f"The landing has to be at least {LIP_HEIGHT + 30 if self.lip else 10:.0f} mm thick.")
        if self.solid and max(s["landing_thickness"], LIP_HEIGHT) > self.flights[0].risers * self.riser:
            raise StairError("The landing is thicker than the height up to it.")

    @property
    def lip(self) -> float:
        return float(self.s["lip"]) if self.solid else 0.0

    def start(self) -> tuple[float, float]:
        return 0.0, 0.0

    # ---- the parts ---------------------------------------------------------------------------------------------

    def parts(self) -> list[str]:
        out = ["flight"]
        out += ["landing", "flight2"] if self.landing else []
        return out + (["marks"] if self.s["marks"] else [])

    def profile(self, index: int) -> list[tuple[float, float]]:
        """The side of a solid flight, in its own frame, anticlockwise when x goes to the right and z goes up."""
        flight, g, r = self.flights[index], self.going, self.riser
        n, plate = flight.risers, float(self.s["landing_thickness"])
        slope = r / g
        down = self.s["waist"] * math.hypot(g, r) / g  # the waist, measured straight down
        end, top = (n - 1) * g + flight.after, n * r
        if index == 0:  # stands on the floor
            out, bottom = [(0.0, 0.0)], 0.0
        elif flight.before > EPS and (down - plate) / slope > -flight.before + EPS:
            out, bottom = [(-flight.before, -plate)], -plate
        else:  # against the landing
            out, bottom = [(-flight.before, -flight.before * slope - down)], -math.inf
        if (turn := (bottom + down) / slope) < end and bottom > -math.inf:
            out.append((turn, bottom))
        under = max(end * slope - down, bottom)  # the underside where the flight ends
        if flight.after > EPS:
            turn = (top - plate + down) / slope
            if turn < end - EPS:
                out += [(turn, top - plate), (end, top - plate)]
            else:
                out.append((end, under))
            if self._lip_of(index):
                low = top - LIP_HEIGHT
                if out[-1][1] > low - EPS:
                    raise StairError("There is no room for the lip under the last tread: make the landing thicker.")
                out += [(end, low), (end + self.lip, low), (end + self.lip, top)]
            else:
                out.append((end, top))
        else:
            out.append((end, under))  # the last riser is the edge of the floor
        for i in range(n - 1, 0, -1):
            out += [(i * g, (i + 1) * r)] if i < n - 1 or flight.after > EPS else []
            out.append((i * g, i * r))
        out.append((0.0, r))
        if flight.before > EPS:
            out += [(0.0, 0.0), (-flight.before, 0.0)]
        elif index:
            out.append((0.0, 0.0))
        return [p for i, p in enumerate(out) if math.dist(p, out[i - 1]) > 0.01]

    def _lip_of(self, index: int) -> bool:
        """A flight rests on what comes after its last tread, when it has one."""
        return self.lip > 0 and self.flights[index].after > EPS

    def solids(self, key: str) -> list[tuple]:
        """("side", flight, profile) | ("slab", outline, z0, z1) | ("mesh", points, faces)"""
        if key == "marks":
            return self._marks()
        if key == "landing":
            return [self._landing_solid()]
        index = 1 if key == "flight2" else 0
        if self.solid:
            return [("side", self.flights[index], self.profile(index))]
        return self._plates(index)

    def _plates(self, index: int) -> list[tuple]:
        flight, g, r, t = self.flights[index], self.going, self.riser, self.s["thickness"]
        out = []

        def slab(x0, x1, z0, z1):
            out.append(("slab", flight.strip(x0, x1, self.width), flight.level + z0, flight.level + z1))

        if flight.before > EPS:
            slab(-flight.before, 0.0, -t, 0.0)
        for i in range(1, flight.risers):
            slab((i - 1) * g, i * g, i * r - t, i * r)
        end = (flight.risers - 1) * g
        if flight.after > EPS:
            slab(end, end + flight.after, flight.risers * r - t, flight.risers * r)
        if self.s["closed_risers"]:
            for i in range(flight.risers):
                last = i == flight.risers - 1 and flight.after <= EPS  # inside the flight's own length
                slab(i * g - (t if last else 0), i * g + (0 if last else t), i * r, (i + 1) * r - t)
        return out

    def _landing_solid(self) -> tuple:
        x0, y0, x1, y1 = self.landing
        level, thick = self.lower * self.riser, float(self.s["landing_thickness"])
        outline = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        if not self._lip_of(0):
            return "slab", outline, level - thick, level
        # a recess in the edge, under the lip of the flight below
        a, b = -self.width / 2, self.width / 2
        low, floor, inner = level - thick, level - LIP_HEIGHT - BEARING, x0 + self.lip + BEARING
        if inner > x1 - 10:
            raise StairError("The lip is longer than the landing is deep.")
        top = [(x1, y0), (x1, y1)]
        top += [(x0, y1), (x0, b)] if abs(b - y1) > 0.01 else []  # else the recess is open to that side
        top += [(inner, b), (inner, a)]
        top += [(x0, a), (x0, y0)] if abs(a - y0) > 0.01 else []
        points = [(*p, level) for p in top]
        faces = [list(range(len(top)))]

        def face(*corners):
            index = []
            for corner in corners:
                if corner not in points:
                    points.append(corner)
                index.append(points.index(corner))
            index = [i for k, i in enumerate(index) if i != index[k - 1]]
            if len(index) > 2:
                faces.append(index)

        # the front is one face with the recess cut out of its upper edge; its corners are those of the top
        face((x0, y0, low), (x0, y1, low), (x1, y1, low), (x1, y0, low))
        face((x1, y0, low), (x1, y1, low), (x1, y1, level), (x1, y0, level))
        front = [(x0, y1, low), (x0, y0, low)]
        front += [(x0, y0, floor)] if abs(a - y0) < 0.01 else [(x0, y0, level), (x0, a, level), (x0, a, floor)]
        front += [(x0, y1, floor)] if abs(b - y1) < 0.01 else [(x0, b, floor), (x0, b, level), (x0, y1, level)]
        face(*front)
        face((x0, a, floor), (inner, a, floor), (inner, b, floor), (x0, b, floor))
        face((inner, a, floor), (inner, a, level), (inner, b, level), (inner, b, floor))
        cheek = {
            a: [(x0, a, floor), (x0, a, level), (inner, a, level), (inner, a, floor)],
            b: [(x0, b, floor), (inner, b, floor), (inner, b, level), (x0, b, level)],
        }
        for y, edge, turn in ((a, y0, False), (b, y1, True)):
            if abs(y - edge) > 0.01:
                face(*cheek[y])
                side = [(x0, edge, low), (x1, edge, low), (x1, edge, level), (x0, edge, level)]
            else:  # the recess is open to this side
                side = [
                    (x0, y, low),
                    (x1, y, low),
                    (x1, y, level),
                    (inner, y, level),
                    (inner, y, floor),
                    (x0, y, floor),
                ]
            face(*(side[::-1] if turn else side))
        if logic._volume(points, faces) < 0:
            faces = [f[::-1] for f in faces]
        return "mesh", points, faces

    def _marks(self) -> list[tuple]:
        out, g = [], self.going
        for flight in self.flights:
            for step in {0, flight.risers - 1}:
                z = flight.level + (step + 1) * self.riser
                out.append(("slab", flight.strip(step * g, (step + 1) * g, self.width), z, z + MARK))
        return out

    # ---- guards ------------------------------------------------------------------------------------------------

    def _edge(self, side: str) -> tuple[list[tuple], float]:
        """([(x, y, height of the nosings, how far the sheet covers below)], which side of the path is free)"""
        y = self.width / 2 * self.sign * (1 if side == "inner" else -1)
        out, plate = [], float(self.s["landing_thickness"])
        below = self.riser + (self.s["waist"] if self.solid else self.s["thickness"] + 40.0)
        for index, flight in enumerate(self.flights):
            top, end = flight.level + flight.risers * self.riser, (flight.risers - 1) * self.going
            if index:
                if flight.before > STEP_UP:
                    out.append((*flight.at(-STEP_UP, y), flight.level, plate))
                    out.append((*flight.at(0.0, y), flight.level + self.riser, below))
                else:
                    out.append((*flight.at(STEP_UP, y), flight.level + self.riser, below))
            else:
                out.append((*flight.at(0.0, y), flight.level + self.riser, below))
            out.append((*flight.at(end, y), top, below))
            if index == 0 and self.landing:
                x0, y0, x1, y1 = self.landing
                if self.turn == 0:
                    out.append((x1, y, top, plate))
                elif side == "inner":
                    if flight.after > EPS:
                        out.append((x0, y, top, plate))
                    if self.turn == 180 and self.gap > EPS:
                        out.append((x0, y + self.sign * self.gap, top, plate))
                else:
                    far = y1 if self.sign > 0 else y0
                    out.append((x1, y, top, plate))
                    if self.turn == 180:
                        out.append((x1, far, top, plate))
        clean = [p for i, p in enumerate(out) if i == 0 or math.dist(p[:2], out[i - 1][:2]) > 0.01]
        return clean, self.sign * (1 if side == "inner" else -1)

    def guard(self, side: str):
        """A closed sheet along one side of the stair, as (points, faces), or None."""
        height, t = float(self.s[f"{side}_guard"]), float(self.s["guard_thickness"])
        if height <= 0:
            return None
        if side == "inner" and self.turn == 180 and self.gap < 2 * t + 10:
            raise StairError("There is no room for the inner guard: draw the flights further apart.")
        path, free = self._edge(side)
        points, faces = [], []
        for i, (x, y, z, below) in enumerate(path):
            ways = [
                (b[0] - a[0], b[1] - a[1]) for a, b in zip(path[max(i - 1, 0) : i + 1], path[max(i, 1) : i + 2])
            ] or [(1.0, 0.0)]
            ways = [(dx / math.hypot(dx, dy), dy / math.hypot(dx, dy)) for dx, dy in ways]
            normals = [(-dy * free, dx * free) for dx, dy in ways]
            nx, ny = (sum(c) / len(normals) for c in zip(*normals))
            much = nx * nx + ny * ny  # a corner: out to where the two sheets meet
            ox, oy = x + nx / much * t, y + ny / much * t
            low = max(z - below, 0.0)
            points += [(x, y, low), (ox, oy, low), (ox, oy, z + height), (x, y, z + height)]
        for k in range(len(path) - 1):
            a, b = 4 * k, 4 * k + 4
            for j in range(4):
                q = [a + j, a + (j + 1) % 4, b + (j + 1) % 4, b + j]
                faces += [[q[0], q[1], q[2]], [q[0], q[2], q[3]]]
        e = 4 * (len(path) - 1)
        faces += [[3, 2, 1, 0], [e, e + 1, e + 2, e + 3]]
        if logic._volume(points, faces) < 0:
            faces = [f[::-1] for f in faces]
        return points, faces

    def post(self):
        return None

    def outlines(self):
        """(outline, height) of every tread and of the landing, seen from above."""
        out = []
        for flight in self.flights:
            for i in range(1, flight.risers):
                strip = flight.strip((i - 1) * self.going, i * self.going, self.width)
                out.append((strip, flight.level + i * self.riser))
            if flight.after > EPS:
                end = (flight.risers - 1) * self.going
                strip = flight.strip(end, end + flight.after, self.width)
                out.append((strip, flight.level + flight.risers * self.riser))
        if self.landing:
            x0, y0, x1, y1 = self.landing
            out.append(([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], self.lower * self.riser))
        return out

    def walking_line(self) -> list[tuple[float, float]]:
        out = [(0.0, 0.0)]
        if self.landing and self.turn:
            x0, _y0, x1, _y1 = self.landing
            middle = (x0 + x1) / 2
            out += [(middle, 0.0)] + ([(middle, self.end[1])] if self.turn == 180 else [])
        return [*out, self.end]

    # ---- facts -------------------------------------------------------------------------------------------------

    def walking_going(self) -> float:
        return self.going

    def warnings(self) -> list[str]:
        out = logic.step_warnings(self.riser, self.s["rise"], {"": self.going})
        if self.landing and self.depth < self.width - 0.5:
            out.append(f"Landing shallower than the stair is wide: {self.depth:.0f} mm")
        return out

    def samples(self):
        """As in logic.Stair: on the treads, and on the landing."""
        beside, number = self.width / 2 - min(150.0, self.width / 4), 0
        for flight in self.flights:
            for i in range(flight.risers - 1):
                number += 1
                for x in (i + 0.05, i + 0.6):
                    for y in (-beside, 0.0, beside):
                        yield number, *flight.at(x * self.going, y), flight.level + (i + 1) * self.riser
            if self.landing and flight is self.flights[0]:
                number += 1
                x0, y0, x1, y1 = self.landing
                for fx in (0.15, 0.5, 0.85):
                    for fy in (0.15, 0.5, 0.85):
                        yield number, x0 + (x1 - x0) * fx, y0 + (y1 - y0) * fy, self.lower * self.riser
