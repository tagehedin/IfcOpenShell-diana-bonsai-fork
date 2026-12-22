# IfcOpenShell - IFC toolkit and geometry engine
# Copyright (C) 2021 Dion Moult <dion@thinkmoult.com>
#
# This file is part of IfcOpenShell.
#
# IfcOpenShell is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# IfcOpenShell is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public License
# along with IfcOpenShell.  If not, see <http://www.gnu.org/licenses/>.

"""Walls whose reference line (Axis representation) is one circular arc.

The layers of such a wall are concentric: an offset of y from the reference line is a circle around the same centre.
``ArcAxis`` maps between the wall's own XY plane and "flat" coordinates, where x runs along the reference line and y
is the offset to its left: exactly the coordinates of a straight wall. Anything that works on a straight wall's
layers (cut at y = constant) therefore works on a curved wall once its points are flattened. Beyond the ends of the
arc the flat coordinates go on straight, along the end tangents.
"""

import math
from typing import Optional

import numpy as np

import ifcopenshell
import ifcopenshell.util.representation
import ifcopenshell.util.unit


class ArcAxis:
    def __init__(self, center, radius: float, start_angle: float, sweep: float):
        """sweep is signed: positive runs counter-clockwise, with the centre to the left of the wall."""
        self.center = np.array(center, dtype=float)[:2]
        self.radius = float(radius)
        self.start_angle = float(start_angle)
        self.sweep = float(sweep)
        self.sense = 1.0 if sweep >= 0 else -1.0

    @classmethod
    def from_points(cls, start, mid, end) -> Optional["ArcAxis"]:
        """The arc from start to end through mid, or None when the three points are on a line."""
        a, b, c = (np.array(p, dtype=float)[:2] for p in (start, mid, end))
        ab, ac = b - a, c - a
        d = 2.0 * (ab[0] * ac[1] - ab[1] * ac[0])
        if abs(d) <= 1e-9 * max(float(ac @ ac), float(ab @ ab), 1e-30):
            return None
        rel = np.array([ac[1] * (ab @ ab) - ab[1] * (ac @ ac), ab[0] * (ac @ ac) - ac[0] * (ab @ ab)]) / d
        center = a + rel
        angle = lambda p: math.atan2(p[1] - center[1], p[0] - center[0])
        turn = 1.0 if d > 0 else -1.0  # a, b, c counter-clockwise
        sweep = turn * ((turn * (angle(c) - angle(a))) % (2 * math.pi))
        return cls(center, float(np.linalg.norm(rel)), angle(a), sweep)

    @classmethod
    def from_radius(cls, start, end, radius: float) -> Optional["ArcAxis"]:
        """The short arc from start to end; a positive radius bulges to the right of the line from start to end."""
        a, b = (np.array(p, dtype=float)[:2] for p in (start, end))
        chord = float(np.linalg.norm(b - a))
        if chord < 1e-9 or abs(radius) < chord / 2 - 1e-9:
            return None
        rise = abs(radius) - math.sqrt(max(radius * radius - chord * chord / 4, 0.0))
        right = np.array([(b - a)[1], -(b - a)[0]]) / chord
        return cls.from_points(a, (a + b) / 2 + right * rise * (1 if radius > 0 else -1), b)

    @property
    def length(self) -> float:
        return self.radius * abs(self.sweep)

    def scaled(self, factor: float) -> "ArcAxis":
        return ArcAxis(self.center * factor, self.radius * factor, self.start_angle, self.sweep)

    def direction(self, x: float) -> np.ndarray:
        """Unit vector along the wall at flat x (the end tangents beyond the ends)."""
        a = self._angle(min(max(x, 0.0), self.length))
        return np.array([-math.sin(a), math.cos(a)]) * self.sense

    def _angle(self, x):
        return self.start_angle + self.sense * x / self.radius

    def from_flat(self, points) -> np.ndarray:
        p = np.array(points, dtype=float).reshape(-1, 2)
        x = np.clip(p[:, 0], 0.0, self.length)
        a = self._angle(x)
        radial = np.column_stack((np.cos(a), np.sin(a)))
        along = np.column_stack((-radial[:, 1], radial[:, 0])) * self.sense
        r = self.radius - self.sense * p[:, 1]
        return self.center + radial * r[:, None] + along * (p[:, 0] - x)[:, None]

    def to_flat(self, points) -> np.ndarray:
        p = np.array(points, dtype=float).reshape(-1, 2)
        d = p - self.center
        r = np.hypot(d[:, 0], d[:, 1])
        middle = self.start_angle + self.sweep / 2
        turn = (np.arctan2(d[:, 1], d[:, 0]) - middle + math.pi) % (2 * math.pi) - math.pi
        x = self.length / 2 + self.sense * turn * self.radius
        out = np.column_stack((x, self.sense * (self.radius - r)))
        for end, beyond in ((0.0, x < 0.0), (self.length, x > self.length)):
            if beyond.any():
                rel = p[beyond] - self.from_flat([(end, 0.0)])[0]
                along = self.direction(end)
                out[beyond, 0] = end + rel @ along
                out[beyond, 1] = rel @ np.array([-along[1], along[0]])
        return out

    def stations(self, x0: float, x1: float, max_angle: float = math.radians(3.75)) -> np.ndarray:
        """Flat x positions from x0 to x1, dense enough to draw the curve with straight lines."""
        steps = max(1, math.ceil(abs(x1 - x0) / self.radius / max_angle - 1e-9))
        return np.linspace(x0, x1, steps + 1)


def get_arc_axis(wall: ifcopenshell.entity_instance) -> Optional[ArcAxis]:
    """The wall's reference line in its own coordinates (project units) if it is one arc, else None."""
    axis = ifcopenshell.util.representation.get_representation(wall, "Plan", "Axis", "GRAPH_VIEW")
    if not axis:
        return None
    items = ifcopenshell.util.representation.resolve_representation(axis).Items or ()
    if len(items) != 1:
        return None
    item = items[0]
    if item.is_a("IfcIndexedPolyCurve"):
        segments = item.Segments or ()
        if len(segments) != 1 or not segments[0].is_a("IfcArcIndex"):
            return None
        points = item.Points.CoordList
        return ArcAxis.from_points(*(points[i - 1] for i in segments[0][0]))
    if item.is_a("IfcTrimmedCurve") and item.BasisCurve.is_a("IfcCircle"):
        return _from_trimmed_circle(wall.file, item)
    return None


def _from_trimmed_circle(ifc_file, item) -> Optional[ArcAxis]:
    circle = item.BasisCurve
    position = circle.Position
    center = np.array(position.Location.Coordinates, dtype=float)[:2]
    ref = getattr(position, "RefDirection", None)
    ref_angle = math.atan2(ref.DirectionRatios[1], ref.DirectionRatios[0]) if ref else 0.0

    def angle(trims) -> Optional[float]:
        for trim in trims:
            if trim.is_a("IfcCartesianPoint"):
                return math.atan2(trim.Coordinates[1] - center[1], trim.Coordinates[0] - center[0])
        for trim in trims:
            if trim.is_a("IfcParameterValue"):
                return ref_angle + trim.wrappedValue * ifcopenshell.util.unit.calculate_unit_scale(
                    ifc_file, "PLANEANGLEUNIT"
                )
        return None

    a, b = angle(item.Trim1), angle(item.Trim2)
    if a is None or b is None:
        return None
    turn = 1.0 if item.SenseAgreement else -1.0
    sweep = turn * ((turn * (b - a)) % (2 * math.pi))
    return ArcAxis(center, circle.Radius, a, sweep) if abs(sweep) > 1e-6 else None


def create_arc_item(ifc_file: ifcopenshell.file, arc: ArcAxis) -> ifcopenshell.entity_instance:
    """The curve for the Axis representation. The end points come first in the list of points, so that software which
    only reads the first two points gets the chord."""
    start, mid, end = (
        tuple(float(v) for v in p) for p in arc.from_flat([(0, 0), (arc.length / 2, 0), (arc.length, 0)])
    )
    if ifc_file.schema != "IFC2X3":
        points = ifc_file.createIfcCartesianPointList2D((start, end, mid))
        return ifc_file.createIfcIndexedPolyCurve(points, (ifc_file.createIfcArcIndex((1, 3, 2)),), False)
    center = ifc_file.createIfcCartesianPoint(tuple(float(v) for v in arc.center))
    circle = ifc_file.createIfcCircle(ifc_file.createIfcAxis2Placement2D(center), arc.radius)
    return ifc_file.createIfcTrimmedCurve(
        circle,
        (ifc_file.createIfcCartesianPoint(start),),
        (ifc_file.createIfcCartesianPoint(end),),
        arc.sense > 0,
        "CARTESIAN",
    )


def tangent_wall(arc: ArcAxis, matrix: np.ndarray, connection: str, toward: np.ndarray, length: float):
    """A straight stand-in for a curved wall where another wall meets it: ``(reference line, placement)`` along the
    tangent. toward: the other wall's end in the curved wall's coordinates (used for ATPATH)."""
    x = 0.0 if connection == "ATSTART" else arc.length
    if connection == "ATPATH":
        x = min(max(float(arc.to_flat([toward[:2]])[0][0]), 0.0), arc.length)
    along, origin = arc.direction(x), arc.from_flat([(x, 0.0)])[0]
    frame = np.eye(4)
    frame[:2, 0], frame[:2, 1], frame[:2, 3] = along, (-along[1], along[0]), origin
    before, after = {"ATSTART": (0.0, length), "ATEND": (-length, 0.0)}.get(connection, (-length, length))
    return [np.array((before, 0.0)), np.array((after, 0.0))], matrix @ frame
