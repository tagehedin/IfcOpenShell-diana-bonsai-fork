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
"""Håltagning: provisions for voids where pipes, ducts and cable trays pass through walls and slabs (fork, larger
items, 2026-12-22). No bpy: geometry in Blender world metres, numpy arrays.

An MEP segment's axis and section come from its vertices (principal axis; round when its points lie at one distance
from the axis, else a rectangle). A provision is made where that axis passes through a host (wall, slab, roof): a box
in the segment's frame, the section plus a clearance on each side, as deep as the axis runs inside the host. Boxes in
the same host that touch (a bundle, a pipe and its insulation) merge into one rectangle.
"""

from __future__ import annotations

import numpy as np

ROUND_TOLERANCE = 0.12  # spread of the points' distance from the axis, relative to the radius
MIN_WEB = 0.05  # holes closer than this merge: a thinner web of wall between them cannot be built


class Section:
    """An MEP segment: centre, unit axis, length, cross axes u, v, and shape (ROUND d / RECTANGLE w x h)."""

    def __init__(self, centre, axis, length, u, v, shape, width, height):
        self.centre, self.axis, self.length, self.u, self.v = centre, axis, length, u, v
        self.shape, self.width, self.height = shape, width, height

    @property
    def start(self):
        return self.centre - self.axis * self.length / 2


TOO_SHORT = "too short to measure"  # fit_section's answer for a box whose axis cannot be told from its shape
CLEAR_RATIO = 1.5  # a plain box counts as long only when its longest side is this much longer than the next one


def _prism_axis(rel: np.ndarray, axis: np.ndarray, tol: float) -> bool:
    """True when every vertex lies in one of the two end planes across this axis: a straight extrusion along it."""
    t = rel @ axis
    lo, hi = t.min(), t.max()
    return bool(np.all((np.abs(t - lo) <= tol) | (np.abs(t - hi) <= tol)))


def _choose_axis(verts: np.ndarray, centre: np.ndarray, vt: np.ndarray):
    """The segment's axis among the three principal directions, or None when the shape cannot tell it.

    fork review 12-22: the direction of largest spread is wrong for a short wide segment (an 800 x 400 duct 0.6 m
    long has its largest spread across, not along). An extrusion has all its vertices in the two end planes across
    its true axis; a round pipe (or a hollow duct) has that along one direction only, so that one is the axis. A
    solid box has it along all three: then only a clearly elongated box is trusted, else the segment is skipped."""
    rel = verts - centre
    extent = np.array([float(np.ptp(rel @ a)) for a in vt])
    tol = max(1e-3, 0.005 * float(extent.max()))
    prism = [i for i in range(3) if extent[i] > 1e-6 and _prism_axis(rel, vt[i], tol)]
    if len(prism) == 1:
        return vt[prism[0]]
    pool = prism or [0, 1, 2]
    order = sorted(pool, key=lambda i: -extent[i])
    best = order[0]
    others = sorted((extent[i] for i in range(3) if i != best), reverse=True)
    if prism:  # a plain box: its longest side must stand out
        return vt[best] if extent[best] >= CLEAR_RATIO * others[0] else None
    # Not an extrusion along any principal direction (bevelled ends, a fitting): the longest spread, if it is longer
    # than the section is wide.
    return vt[best] if extent[best] >= others[0] else None


def fit_section(verts: np.ndarray) -> Section | str | None:
    """Axis and section of a straight segment from its vertices. None for too few points; TOO_SHORT when the
    segment is a box too short to tell its axis from its section (the caller counts and reports these)."""
    if len(verts) < 6:
        return None
    centre = verts.mean(0)
    _, _, vt = np.linalg.svd(verts - centre, full_matrices=False)
    vt = vt / np.linalg.norm(vt, axis=1)[:, None]
    axis = _choose_axis(verts, centre, vt)
    if axis is None:
        return TOO_SHORT
    t = (verts - centre) @ axis
    length = float(t.max() - t.min())
    if length < 1e-6:
        return None
    centre = centre + axis * float(t.max() + t.min()) / 2
    up = np.array([0.0, 0.0, 1.0])
    if abs(axis @ up) < 0.95:  # not vertical: v points up, u lies level (a rectangular duct's sides)
        v = up - axis * (axis @ up)
        v /= np.linalg.norm(v)
        u = np.cross(v, axis)
    else:
        other = max(vt, key=lambda a: 1 - abs(a @ axis))  # a principal direction across the axis
        u = other - axis * (axis @ other)
        u /= np.linalg.norm(u)
        v = np.cross(axis, u)
    rel = verts - centre
    pu, pv = rel @ u, rel @ v
    width, height = float(pu.max() - pu.min()), float(pv.max() - pv.min())
    centre = centre + u * float(pu.max() + pu.min()) / 2 + v * float(pv.max() + pv.min()) / 2
    cu, cv = pu - (pu.max() + pu.min()) / 2, pv - (pv.max() + pv.min()) / 2
    r = np.hypot(cu, cv)
    rmax = float(r.max())
    # Round: the outer points (an insulation's inner face left out) lie at one distance from the axis in many
    # directions; a square duct's corners lie at one distance too, but in only four.
    outer = r > (1 - ROUND_TOLERANCE) * rmax
    directions = len(set(np.round(np.degrees(np.arctan2(cv[outer], cu[outer])) / 10).astype(int))) if rmax > 0 else 0
    is_round = rmax > 0 and abs(width - height) < 0.1 * max(width, height) and directions >= 8
    if is_round:
        return Section(centre, axis, length, u, v, "ROUND", 2 * rmax, 2 * rmax)
    return Section(centre, axis, length, u, v, "RECTANGLE", width, height)


def segment_hits(start: np.ndarray, direction: np.ndarray, length: float, tris: np.ndarray) -> np.ndarray:
    """Distances along the segment (0..length) where it crosses the triangles (n, 3, 3). Möller–Trumbore."""
    if not len(tris):
        return np.zeros(0)
    v0, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    p = np.cross(direction, e2)
    det = (e1 * p).sum(1)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = start - v0
    a = (s * p).sum(1) * inv
    q = np.cross(s, e1)
    b = (q * direction).sum(1) * inv
    t = (q * e2).sum(1) * inv
    hit = ok & (a >= -1e-9) & (b >= -1e-9) & (a + b <= 1 + 1e-9) & (t >= -1e-9) & (t <= length + 1e-9)
    return np.sort(t[hit])


def crossing(section: Section, tris: np.ndarray, inside) -> tuple[float, float] | None:
    """Where the segment's axis runs inside a host: (t_in, t_out) along the axis from its start, or None.
    inside(point) says whether a point is in the host (to tell a segment that starts or ends in it)."""
    hits = segment_hits(section.start, section.axis, section.length, tris)
    if len(hits):
        hits = hits[np.concatenate([[True], np.diff(hits) > 1e-6])]  # one hit on a shared triangle edge
    if len(hits) >= 2:
        return float(hits[0]), float(hits[-1])
    if len(hits) == 1:
        t = float(hits[0])
        mid_before = section.start + section.axis * t / 2
        return (0.0, t) if inside(mid_before) else (t, section.length)
    return None


class Provision:
    def __init__(self, section: Section, t_in: float, t_out: float, clearance: float, keys: list, host_key, storey):
        self.centre = section.start + section.axis * (t_in + t_out) / 2
        self.axis, self.u, self.v = section.axis, section.u, section.v
        self.depth = t_out - t_in
        self.shape = section.shape
        self.width = section.width + 2 * clearance
        self.height = section.height + 2 * clearance
        self.keys = list(keys)  # MEP GlobalIds
        self.host_key = host_key
        self.storey = storey
        self.clearance = clearance

    def corners(self) -> np.ndarray:
        out = []
        for a in (-1, 1):
            for b in (-1, 1):
                for c in (-1, 1):
                    out.append(
                        self.centre
                        + self.axis * a * self.depth / 2
                        + self.u * b * self.width / 2
                        + self.v * c * self.height / 2
                    )
        return np.array(out)

    def key(self) -> str:
        return "|".join(sorted(self.keys)) + "@" + str(self.host_key)


def _extent(p: Provision, frame: Provision) -> np.ndarray:
    c = p.corners() - frame.centre
    pts = np.stack([c @ frame.axis, c @ frame.u, c @ frame.v], 1)
    return np.stack([pts.min(0), pts.max(0)])


def merge(provisions: list[Provision]) -> list[Provision]:
    """Provisions in one host whose boxes touch and whose axes are parallel become one rectangular provision
    (a bundle of pipes, a pipe and its insulation); so do boxes less than MIN_WEB apart."""
    out: list[Provision] = []
    for p in provisions:
        for q in out:
            if q.host_key != p.host_key or abs(q.axis @ p.axis) < 0.98:
                continue
            a, b = _extent(q, q), _extent(p, q)
            gap = np.array([1e-6, MIN_WEB, MIN_WEB])  # along the axis they must overlap; across, a thin web merges
            if np.all(a[0] <= b[1] + gap) and np.all(b[0] <= a[1] + gap):
                lo, hi = np.minimum(a[0], b[0]), np.maximum(a[1], b[1])
                q_holds = np.allclose(lo[1:], a[0][1:]) and np.allclose(hi[1:], a[1][1:])
                p_holds = np.allclose(lo[1:], b[0][1:]) and np.allclose(hi[1:], b[1][1:])
                if p.shape == "ROUND" and q.shape == "ROUND" and (q_holds or p_holds):
                    pass  # one inside the other (a pipe in its insulation): the larger round hole
                else:
                    q.shape = "RECTANGLE"
                q.centre = (
                    q.centre + q.axis * (lo[0] + hi[0]) / 2 + q.u * (lo[1] + hi[1]) / 2 + q.v * (lo[2] + hi[2]) / 2
                )
                q.depth, q.width, q.height = hi - lo
                q.keys += p.keys
                break
        else:
            out.append(p)
    if len(out) < len(provisions):
        return merge(out)  # a merged box may now touch another one
    return out


def number(provisions: list[Provision], existing: dict, storey_codes: dict) -> list[tuple[Provision, str]]:
    """Numbers HT-<storey code>-NNN. existing: key -> number from the previous run; a provision whose key (or one
    of its MEP ids with the same host) was numbered before keeps its number, new ones count on per storey."""
    by_member = {}
    for key, num in existing.items():
        mep, _, host = key.rpartition("@")
        for g in mep.split("|"):
            by_member.setdefault((g, host), num)
    used = set()
    out = []
    pending = []
    for p in provisions:
        num = existing.get(p.key())
        if num is None:
            num = next(
                (by_member[(g, str(p.host_key))] for g in sorted(p.keys) if (g, str(p.host_key)) in by_member), None
            )
        if num is not None and num not in used:
            used.add(num)
            out.append((p, num))
        else:
            pending.append(p)
    top: dict = {}
    for num in used | set(existing.values()):
        parts = num.split("-")
        if len(parts) == 3 and parts[2].isdigit():
            top[parts[1]] = max(top.get(parts[1], 0), int(parts[2]))
    for p in sorted(
        pending, key=lambda p: (storey_codes.get(p.storey, "00"), round(p.centre[0], 2), round(p.centre[1], 2))
    ):
        code = storey_codes.get(p.storey, "00")
        top[code] = top.get(code, 0) + 1
        out.append((p, f"HT-{code}-{top[code]:03d}"))
    return out
