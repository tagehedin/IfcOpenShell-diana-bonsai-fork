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
"""CAD2 linework for Create Drawing (Linework Mode "CAD2", 2026-12-09).

Writes the drawing's linework SVG from the same lines the CAD View shows (drawing_view.py), in the
format Bonsai's own linework has, so everything downstream works unchanged: layer styles from the
layer list, annotations, sheets/PDF and the SVG -> DXF conversion.

Hidden lines (Martin's choice: method 1): the drawing camera's depth is rendered once on the GPU
into an offscreen image (every drawn element's triangles, clipped at the cut), and each projection
line is sampled along its length against that image; only the visible parts are kept. Cut lines lie
on the cut plane, nothing is in front of them, so they are kept whole.

Not included (yet): fills/poche of cut elements, material layer lines, MEP simplification modes.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from lxml import etree
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.cad2 import (
    drawing_view,
    fire_lines,
    layer_keys,
    plot_styles,
    presentation,
    room_lines,
    surface_colours,
)
from bonsai.bim.module.surface_pattern import draw as surface_patterns

if TYPE_CHECKING:
    pass

MAX_IMAGE_SIZE = 4096  # pixels along the longer side of the drawing frame
MIN_PIXEL = 0.005  # m: never finer than 5 mm
# m: a line this close behind the nearest surface still counts as on it. It was 20 mm, and then a column behind
# 15 mm of plaster (or a stud behind a plasterboard) was drawn through the facade.
VISIBILITY_TOLERANCE = 0.003
UNDER_A_TOP = 0.15  # m: what hides a line within this is a worktop, and the line is dashed; a floor over it is not
SPECK = 0.15e-3  # m on paper, as wide as a thin pen: what is left of a line whose rest is hidden is a leak at a corner
SYMBOL_COVER = 1.5  # m: a plan symbol this far under a surface is on a storey below; a worktop is lower than that
MAX_SAMPLES_PER_LINE = 4000

SVG_NS = "http://www.w3.org/2000/svg"
IFC_NS = "http://www.ifcopenshell.org/ns"

_shader = None


def _depth_shader():
    global _shader
    if _shader is None:
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant("MAT4", "worldToClip")
        info.push_constant("VEC4", "depthPlane")  # xyz = view direction, w = -direction . cut point
        info.vertex_in(0, "VEC3", "pos")
        iface = gpu.types.GPUStageInterfaceInfo("cad2_depth_iface")
        iface.smooth("FLOAT", "depthOut")
        info.vertex_out(iface)
        info.fragment_out(0, "VEC4", "fragColor")
        info.vertex_source(
            "void main() {"
            "  depthOut = dot(depthPlane.xyz, pos) + depthPlane.w;"
            "  gl_Position = worldToClip * vec4(pos, 1.0);"
            "}"
        )
        info.fragment_source("void main() { fragColor = vec4(depthOut, 0.0, 0.0, 1.0); }")
        _shader = gpu.shader.create_from_info(info)
    return _shader


class DepthImage:
    """Distance behind the cut of the nearest drawn surface, per pixel of the drawing frame."""

    speck = 0.0  # m: shorter bits than this are left out (also for images that are made in other ways)

    def __init__(self, camera: bpy.types.Object, triangles: np.ndarray, depth: float):
        point, normal = drawing_view.cut_plane(camera)
        m = camera.matrix_world
        self.axis_x = np.array(m.col[0][:3]) / np.linalg.norm(m.col[0][:3])
        self.axis_y = np.array(m.col[1][:3]) / np.linalg.norm(m.col[1][:3])
        self.origin = np.array(m.translation[:])
        self.point, self.normal, self.depth = point, normal, depth
        frame = camera.data.view_frame(scene=bpy.context.scene)
        self.half_x = max(abs(v.x) for v in frame)
        self.half_y = max(abs(v.y) for v in frame)
        self.pixel = max(MIN_PIXEL, 2 * max(self.half_x, self.half_y) / MAX_IMAGE_SIZE)
        scale = tool.Drawing.get_diagram_scale(camera)
        ratio = tool.Drawing.get_scale_ratio(scale["Scale"]) if scale else 0
        self.speck = SPECK / ratio if ratio else 0.0
        self.width = max(1, int(np.ceil(2 * self.half_x / self.pixel)))
        self.height = max(1, int(np.ceil(2 * self.half_y / self.pixel)))
        self.image = self._render(triangles)

    def _render(self, triangles: np.ndarray) -> np.ndarray:
        hx, hy = self.width * self.pixel / 2, self.height * self.pixel / 2
        ax, ay, n = self.axis_x, self.axis_y, self.normal
        # Clip space: x, y over the frame; z maps 0..depth behind the cut to -1..1, so anything in
        # front of the cut (or beyond the view depth) is clipped away by the GPU.
        mat = np.zeros((4, 4))
        mat[0, :3], mat[0, 3] = ax / hx, -(ax @ self.origin) / hx
        mat[1, :3], mat[1, 3] = ay / hy, -(ay @ self.origin) / hy
        mat[2, :3], mat[2, 3] = 2 * n / self.depth, -2 * (n @ self.point) / self.depth - 1
        mat[3, 3] = 1.0
        far = 1e6
        offscreen = gpu.types.GPUOffScreen(self.width, self.height, format="RGBA32F")
        try:
            with offscreen.bind():
                fb = gpu.state.active_framebuffer_get()
                fb.clear(color=(far, 0.0, 0.0, 1.0), depth=1.0)
                if len(triangles):
                    shader = _depth_shader()
                    batch = batch_for_shader(shader, "TRIS", {"pos": triangles.reshape(-1, 3)})
                    gpu.state.depth_test_set("LESS")
                    gpu.state.depth_mask_set(True)
                    gpu.state.face_culling_set("NONE")
                    shader.bind()
                    shader.uniform_float("worldToClip", Matrix(mat.tolist()))
                    shader.uniform_float("depthPlane", (*n, -(n @ self.point)))
                    with gpu.matrix.push_pop():
                        batch.draw(shader)
                    gpu.state.depth_test_set("NONE")
                    gpu.state.depth_mask_set(False)
                buffer = offscreen.texture_color.read()
        finally:
            offscreen.free()
        buffer.dimensions = self.width * self.height * 4
        image = np.array(buffer, dtype=np.float32).reshape(self.height, self.width, 4)[:, :, 0]
        # Lenient against edges: a line exactly on an outline must not be hidden by the surface
        # next to it, so compare with the FARTHEST surface in the 3x3 neighbourhood.
        padded = np.pad(image, 1, mode="edge")
        lenient = image.copy()
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                np.maximum(lenient, padded[dy : dy + self.height, dx : dx + self.width], out=lenient)
        return lenient

    def visible_points(self, p: np.ndarray) -> np.ndarray:
        """Mask of points (N,3) not hidden behind a drawn surface."""
        rel = p - self.origin
        ax, ay = self.axis_x, self.axis_y
        u = np.clip(((rel @ ax) + self.width * self.pixel / 2) / self.pixel, 0, self.width - 1).astype(np.int64)
        v = np.clip(((rel @ ay) + self.height * self.pixel / 2) / self.pixel, 0, self.height - 1).astype(np.int64)
        return (p - self.point) @ self.normal <= self.image[v, u] + VISIBILITY_TOLERANCE

    def visible_parts(self, seg: np.ndarray) -> np.ndarray:
        """Only the visible parts of segments (N,2,3): sampled every pixel along each line."""
        if not len(seg):
            return seg
        a, b = seg[:, 0].astype(np.float64), seg[:, 1].astype(np.float64)
        ax, ay = self.axis_x, self.axis_y
        length = np.hypot((b - a) @ ax, (b - a) @ ay)
        counts = np.clip(np.ceil(length / self.pixel).astype(np.int64) + 1, 2, MAX_SAMPLES_PER_LINE)
        seg_id = np.repeat(np.arange(len(seg)), counts)
        first = np.repeat(np.cumsum(counts) - counts, counts)
        k = np.arange(len(seg_id)) - first
        t = k / (counts[seg_id] - 1)
        p = a[seg_id] + (b - a)[seg_id] * t[:, None]
        rel = p - self.origin
        u = np.clip(((rel @ ax) + self.width * self.pixel / 2) / self.pixel, 0, self.width - 1).astype(np.int64)
        v = np.clip(((rel @ ay) + self.height * self.pixel / 2) / self.pixel, 0, self.height - 1).astype(np.int64)
        d = (p - self.point) @ self.normal
        visible = d <= self.image[v, u] + VISIBILITY_TOLERANCE
        # Runs of visible samples within one line become the kept pieces.
        same_prev = np.r_[False, seg_id[1:] == seg_id[:-1]]
        same_next = np.r_[seg_id[:-1] == seg_id[1:], False]
        prev_vis = np.r_[False, visible[:-1]] & same_prev
        next_vis = np.r_[visible[1:], False] & same_next
        starts = np.nonzero(visible & ~prev_vis)[0]
        ends = np.nonzero(visible & ~next_vis)[0]
        step = 0.5 / (counts[seg_id[starts]] - 1)  # extend half a sample so pieces meet
        t0 = np.clip(t[starts] - step, 0, 1)
        t1 = np.clip(t[ends] + step, 0, 1)
        ids = seg_id[starts]
        # fork 2027-01-01: no specks at the corners of what hides a line
        part = (starts > first[starts]) | (ends < first[ends] + counts[ids] - 1)
        keep = (t1 > t0) & ~(part & ((ends - starts + 1) * self.pixel <= self.speck))
        ids, t0, t1 = ids[keep], t0[keep], t1[keep]
        out_a = a[ids] + (b - a)[ids] * t0[:, None]
        out_b = a[ids] + (b - a)[ids] * t1[:, None]
        return np.stack((out_a, out_b), axis=1)


def _fmt(v: float) -> str:
    # The SVG -> DXF conversion only reads numbers with a decimal part.
    return f"{v:.4f}"


MIN_PAPER_LENGTH = 0.002  # mm on paper: only degenerate pieces. Small pipes are rings of 0.01-0.04 mm
# edges at 1:50, so a larger limit erased their circles (tested 2026-12-09).
CORD = 0.5  # mm on paper
DEDUPE_GRID = 100  # 1/100 mm on paper: segments with the same ends at this precision are one line


def _clean(paper: np.ndarray) -> np.ndarray:
    """Drop dots and repeated lines (paper mm, (S,2,2)). Repeats come from faces shared by two
    elements of one layer and from coplanar faces; dots from tiny visible runs and degenerate edges."""
    if not len(paper):
        return paper
    keep = np.linalg.norm(paper[:, 1] - paper[:, 0], axis=1) >= MIN_PAPER_LENGTH
    paper = paper[keep]
    if not len(paper):
        return paper
    q = np.round(paper * DEDUPE_GRID).astype(np.int64)
    # direction-free key: the smaller endpoint first
    swap = (q[:, 0, 0] > q[:, 1, 0]) | ((q[:, 0, 0] == q[:, 1, 0]) & (q[:, 0, 1] > q[:, 1, 1]))
    q[swap] = q[swap][:, ::-1]
    _, first = np.unique(q.reshape(-1, 4), axis=0, return_index=True)
    return paper[np.sort(first)]


# Cut outlines of round columns and pipes come out of the triangle mesh in pieces of ~2-3 mm
# (measured on PLAN 10, 2026-12-10: 4768 column cut lines, median 3 mm, every point shared by exactly
# two lines). Martin 2026-12-10: "export to circles when possible, not small edges". So the pieces are
# joined into chains, round parts become real circles and arcs (CIRCLE / ARC in the DXF), and only the
# straight parts stay lines, with points closer than SIMPLIFY_TOLERANCE to the line dropped.
SIMPLIFY_TOLERANCE = 0.01  # mm on paper, far below the thinnest pen (0.13 mm)
# How far a chain's points may lie from the fitted circle (the mesh points of a round part lie on it).
ARC_TOLERANCE = 0.01  # mm on paper
# A curve made of triangles turns a little at every point; a corner turns a lot. Points turning more
# than this end an arc, so rectangles (whose 4 corners also lie on a circle) never become circles.
ARC_MAX_TURN = np.radians(40)
ARC_MIN_POINTS = 4  # an arc needs at least 3 pieces
# A round part of a mesh is made of equal pieces. A side and a rounded corner of a square profile are
# not, though a few of their points can lie on one circle by symmetry (tested on PLAN 10's steel
# columns, 2026-12-10: without this check they got large wrong circles).
ARC_MAX_PIECE_RATIO = 3.0  # longest / shortest piece of one arc or circle
# Safety limit: between two of the model's points, an arc or circle may stand at most this far from
# the model's own straight piece; otherwise the pieces stay lines. (A 16-sided DN150 pipe at 1:50: 0.03 mm.)
ARC_MAX_GAP = 0.1  # mm on paper


def _gap(r: float, pieces: np.ndarray) -> float:
    """How far an arc of radius r stands from the longest of its chords (the sagitta)."""
    half = float(pieces.max()) / 2
    return r - float(np.sqrt(max(r * r - half * half, 0.0)))


CIRCLE_MIN_POINTS = 8
ARC_MAX_ANGLE = np.radians(300)  # longer open runs are split into two arcs


def _douglas_peucker(points: np.ndarray, tol: float) -> np.ndarray:
    """Indices of the points kept by Douglas-Peucker on an open polyline (first and last kept)."""
    keep = np.zeros(len(points), bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = points[i], points[j]
        ab = b - a
        n = float(np.hypot(ab[0], ab[1]))
        rel = points[i + 1 : j] - a
        if n < 1e-12:
            dist = np.hypot(rel[:, 0], rel[:, 1])
        else:
            dist = np.abs(ab[0] * rel[:, 1] - ab[1] * rel[:, 0]) / n
        k = int(np.argmax(dist))
        if dist[k] > tol:
            m = i + 1 + k
            keep[m] = True
            stack.append((i, m))
            stack.append((m, j))
    return np.nonzero(keep)[0]


def _fit_circle(points: np.ndarray) -> tuple[float, float, float, float] | None:
    """Least-squares circle (cx, cy, r) through points (Kasa fit, solved directly around the points'
    mean), and the largest distance of a point from it."""
    mx, my = points.mean(axis=0)
    u = points[:, 0] - mx
    v = points[:, 1] - my
    uu, vv, uv = float(u @ u), float(v @ v), float(u @ v)
    det = uu * vv - uv * uv
    if det <= 1e-18:
        return None  # points on one line
    w = u * u + v * v
    bu, bv = 0.5 * float(u @ w), 0.5 * float(v @ w)
    uc = (bu * vv - bv * uv) / det
    vc = (uu * bv - uv * bu) / det
    r = float(np.sqrt(uc * uc + vc * vc + (uu + vv) / len(points)))
    cx, cy = float(mx + uc), float(my + vc)
    return cx, cy, r, float(np.abs(np.hypot(u - uc, v - vc) - r).max())


def _turns(pts: np.ndarray) -> np.ndarray:
    """Signed turning angle at each inner point of a polyline (len(pts) - 2 values)."""
    d = np.diff(pts, axis=0)
    cross = d[:-1, 0] * d[1:, 1] - d[:-1, 1] * d[1:, 0]
    dot = (d[:-1] * d[1:]).sum(axis=1)
    return np.arctan2(cross, dot)


def _arc_record(pts: np.ndarray, cx: float, cy: float, r: float) -> tuple | None:
    """(x0, y0, x1, y1, r, large, sweep) of the arc from the first to the last point, as SVG writes it,
    or None if the points don't go round the centre in one direction."""
    a = pts - (cx, cy)
    step = np.arctan2(a[:-1, 0] * a[1:, 1] - a[:-1, 1] * a[1:, 0], (a[:-1] * a[1:]).sum(axis=1))
    if not (np.all(step > 0) or np.all(step < 0)):
        return None
    total = float(step.sum())
    if abs(total) > ARC_MAX_ANGLE:
        return None
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    return (float(x0), float(y0), float(x1), float(y1), r, int(abs(total) > np.pi), int(total > 0))


def _fit_chain(
    pts: np.ndarray, closed: bool, lines: list, arcs: list, circles: list, order: list | None = None
) -> None:
    """Split one chain of points into a circle, or arcs and straight polylines. order, if given, also gets
    every piece in chain order: ("C", circle), ("A", arc) and ("L", points of a straight run)."""

    def line_run(p: np.ndarray) -> None:
        lines.append(np.stack((p[:-1], p[1:]), axis=1))
        if order is not None:
            order.append(("L", p))

    if closed:
        ring = pts[:-1]
        t = _turns(np.vstack((ring[-1], ring, ring[0])))
        smooth = (np.abs(t) <= ARC_MAX_TURN) & (np.abs(t) > 1e-4)
        pieces = np.hypot(*np.diff(pts, axis=0).T)
        even = pieces.max() <= ARC_MAX_PIECE_RATIO * max(pieces.min(), 1e-9)
        if len(ring) >= CIRCLE_MIN_POINTS and even and smooth.all() and (np.all(t > 0) or np.all(t < 0)):
            fit = _fit_circle(ring)
            if fit and fit[3] <= ARC_TOLERANCE and _gap(fit[2], pieces) <= ARC_MAX_GAP:
                circles.append(fit[:3])
                if order is not None:
                    order.append(("C", fit[:3]))
                return
        # Start the loop where no arc can be: at its sharpest corner, or, if it has none (a rounded
        # rectangle), at the start of its longest piece, which is a straight side.
        if np.abs(t).max() > ARC_MAX_TURN:
            k = int(np.argmax(np.abs(t)))
        else:
            k = int(np.argmax(np.hypot(*np.diff(np.vstack((ring, ring[:1])), axis=0).T)))
        pts = np.vstack((ring[k:], ring[:k], ring[k : k + 1]))
    n = len(pts)
    t = np.concatenate(([0.0], _turns(pts), [0.0]))  # turn at each point, 0 at the ends
    smooth = (np.abs(t) <= ARC_MAX_TURN) & (np.abs(t) > 1e-4)
    smooth_at = np.flatnonzero(smooth)
    if len(smooth_at) < ARC_MIN_POINTS - 2:  # no bend that could be part of an arc: straight lines only
        line_run(pts[_douglas_peucker(pts, SIMPLIFY_TOLERANCE)])
        return
    pieces = np.hypot(*np.diff(pts, axis=0).T)
    # run_end[j]: the last point of the run of smooth points turning the same way that contains j
    same = smooth[:-1] & smooth[1:] & (t[:-1] * t[1:] > 0)  # point j and j + 1 are in one run
    breaks = np.flatnonzero(~same)  # runs end at these points (and at the last point)
    run_end = np.append(breaks, n - 1)[np.searchsorted(breaks, np.arange(n))]

    def arc(i: int, k: int) -> tuple | str | None:
        """The arc through points i..k if it fits them and is clearly curved; "flat" if it fits but is
        not curved enough yet (more points may make it so); None if it doesn't fit (nor will longer)."""
        run = pieces[i:k]
        if run.max() > ARC_MAX_PIECE_RATIO * max(run.min(), 1e-9):
            return None
        fit = _fit_circle(pts[i : k + 1])
        if not fit or fit[3] > ARC_TOLERANCE or _gap(fit[2], run) > ARC_MAX_GAP:
            return None
        rec = _arc_record(pts[i : k + 1], *fit[:3])
        if rec is None:
            return None
        # clearly curved: the arc stands further from its chord than the straight-line tolerance
        chord = float(np.hypot(*(pts[k] - pts[i])))
        if fit[2] - np.sqrt(max(fit[2] ** 2 - (chord / 2) ** 2, 0.0)) > SIMPLIFY_TOLERANCE or rec[5]:
            return rec
        return "flat"

    start = i = 0
    while i < n - 1:
        # an arc from i needs point i + 1 to be smooth: jump to the next such i (straight runs are skipped)
        nxt = np.searchsorted(smooth_at, i + 1)
        if nxt == len(smooth_at):
            break
        i = int(smooth_at[nxt]) - 1
        k_max = min(int(run_end[i + 1]) + 1, n - 1)
        best = None
        if k_max - i >= ARC_MIN_POINTS - 1:
            rec = arc(i, k_max)  # usually the whole curved run is one arc: one fit
            if isinstance(rec, tuple):
                best = (k_max, rec)
            else:
                # the longest arc from i: growing stops at the first misfit (more points won't fit better)
                for k in range(i + ARC_MIN_POINTS - 1, k_max):
                    rec = arc(i, k)
                    if rec is None:
                        break
                    if isinstance(rec, tuple):
                        best = (k, rec)
        if best:
            if i > start:
                line_run(pts[start : i + 1][_douglas_peucker(pts[start : i + 1], SIMPLIFY_TOLERANCE)])
            arcs.append(best[1])
            if order is not None:
                order.append(("A", best[1]))
            start = i = best[0]
        else:
            i += 1
    if start < n - 1:
        line_run(pts[start:][_douglas_peucker(pts[start:], SIMPLIFY_TOLERANCE)])


# Silhouette layers (Martin 2026-12-10: "like AutoCAD OVERKILL or SketchUp's DXF export: one line per
# profile"). Only layers with lines of a link drawn as Silhouette; walls and the rest keep their own system.
OVERKILL_GRID = 0.001  # mm on paper: lines are merged on this grid (small pipes have 0.01 mm pieces)
CUT_COVER = 0.02  # mm on paper: a projection line this close to a cut line of the same layer is dropped


def _overkill(paper: np.ndarray, cut: np.ndarray | None = None) -> list[np.ndarray]:
    """One line per profile, as AutoCAD's OVERKILL: lines (paper mm, (S,2,2)) lying on each other or
    overlapping become one, and the result is joined into chains ((N,2) points each, closed chains end on
    their first point) through points where exactly two lines meet. cut: the cut lines of the same layer;
    projection lines lying on them are dropped (Martin: cut wins over projection on the same object)."""
    import shapely

    if not len(paper):
        return []
    merged = shapely.union_all(shapely.linestrings(paper), grid_size=OVERKILL_GRID)
    if cut is not None and len(cut):
        cover = shapely.union_all(shapely.linestrings(cut), grid_size=OVERKILL_GRID).buffer(CUT_COVER)
        merged = merged.difference(cover, grid_size=OVERKILL_GRID)
    merged = shapely.line_merge(merged)
    chains = []
    for g in getattr(merged, "geoms", [merged]):
        if g.geom_type == "LineString" and not g.is_empty and g.length >= MIN_PAPER_LENGTH:
            chains.append(np.array(g.coords))
    return chains


def _polyline_paths(chains: list[np.ndarray]) -> tuple[list[str], list[tuple], int, int]:
    """SVG path data, one path per chain: "M x,y L x,y A r,r 0 large,sweep x,y ... [Z]", read back as one
    LWPOLYLINE with arcs (bulges) by the DXF conversion; whole rings become circles instead. Returns
    (paths, circles, number of arcs, number of straight pieces)."""
    paths: list[str] = []
    circles: list[tuple] = []
    n_arcs = n_lines = 0
    for pts in chains:
        closed = len(pts) > 3 and np.allclose(pts[0], pts[-1])
        order: list = []
        if len(pts) < ARC_MIN_POINTS:
            p = pts[_douglas_peucker(pts, SIMPLIFY_TOLERANCE)] if len(pts) == 3 else pts
            order.append(("L", p))
        else:
            _fit_chain(pts, closed, [], [], [], order)
        if len(order) == 1 and order[0][0] == "C":
            circles.append(order[0][1])
            continue
        d: list[str] = []
        for kind, item in order:
            if kind == "L":
                if not d:
                    d.append(f"M{_fmt(item[0][0])},{_fmt(item[0][1])}")
                d.extend(f"L{_fmt(x)},{_fmt(y)}" for x, y in item[1:])
                n_lines += len(item) - 1
            elif kind == "A":
                x0, y0, x1, y1, r, large, sweep = item
                if not d:
                    d.append(f"M{_fmt(x0)},{_fmt(y0)}")
                d.append(f"A{_fmt(r)},{_fmt(r)} 0 {large},{sweep} {_fmt(x1)},{_fmt(y1)}")
                n_arcs += 1
        if d:
            if closed:
                d.append("Z")
            paths.append(" ".join(d))
    return paths, circles, n_arcs, n_lines


def _drop_cords(paper: np.ndarray) -> np.ndarray:
    """Cut lamp outlines (paper mm, (S,2,2)) without those smaller than CORD: the cord of a pendant that hangs through
    the storey, which only gave a stray dot. Lamps only: the dot of a cut baluster is wanted."""
    import shapely

    if not len(paper):
        return paper
    # 0.02 mm: ends that meet, meet
    groups = shapely.get_parts(shapely.union_all(shapely.buffer(shapely.linestrings(paper), 0.02)))
    b = shapely.bounds(groups)
    small = groups[np.maximum(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]) < CORD]
    if not len(small):
        return paper
    return paper[~shapely.intersects(shapely.points(paper.mean(axis=1)), shapely.union_all(small))]


def _simplify_outlines(paper: np.ndarray) -> tuple[np.ndarray, list[tuple], list[tuple]]:
    """Join lines (paper mm, (S,2,2)) into chains through points shared by exactly two lines, and turn
    each chain into circles, arcs and fewer straight lines. Points shared by 1 or 3+ lines stay chain
    ends, so corners and T-junctions are never moved. Returns (lines, arcs, circles); an arc is
    (x0, y0, x1, y1, r, large_arc_flag, sweep_flag) as in SVG's "A" command, a circle (cx, cy, r)."""
    if len(paper) < 3:
        return paper, [], []
    q = np.round(paper * DEDUPE_GRID).astype(np.int64).reshape(-1, 2)
    nodes, node_of = np.unique(q, axis=0, return_inverse=True)
    node_of = node_of.reshape(-1, 2)
    degree = np.bincount(node_of.ravel(), minlength=len(nodes))
    # The grid only decides which ends meet; the shape is fitted on the real (mean) positions, because
    # 1/100 mm steps are as large as the bends between the ~0.06 mm pieces of a round column.
    xy = np.zeros((len(nodes), 2))
    np.add.at(xy, node_of.ravel(), paper.reshape(-1, 2))
    xy /= np.maximum(degree, 1)[:, None]
    at_node: list[list[int]] = [[] for _ in range(len(nodes))]
    for s, (u, v) in enumerate(node_of.tolist()):
        at_node[u].append(s)
        at_node[v].append(s)
    used = np.zeros(len(paper), bool)
    lines: list[np.ndarray] = []
    arcs: list[tuple] = []
    circles: list[tuple] = []

    def walk(s: int, start: int) -> list[int]:
        """Node sequence from node start along line s until a chain end or back at start."""
        seq = [start]
        node = start
        while True:
            used[s] = True
            u, v = node_of[s]
            node = v if u == node else u
            seq.append(node)
            if node == start or degree[node] != 2:
                return seq
            a, b = at_node[node]
            s = b if a == s else a
            if used[s]:
                return seq

    # open chains first (they start at a node that is not degree 2), then the closed loops that remain
    starts = [n for n in range(len(nodes)) if degree[n] != 2] + [n for n in range(len(nodes)) if degree[n] == 2]
    for n in starts:
        for s in at_node[n]:
            if used[s]:
                continue
            seq = walk(s, n)
            pts = xy[seq]
            if len(pts) < ARC_MIN_POINTS:  # too short for an arc
                p = pts[_douglas_peucker(pts, SIMPLIFY_TOLERANCE)] if len(pts) == 3 else pts
                lines.append(np.stack((p[:-1], p[1:]), axis=1))
                continue
            _fit_chain(pts, len(seq) > 3 and seq[0] == seq[-1], lines, arcs, circles)
    return (np.concatenate(lines) if lines else paper[:0]), arcs, circles


SMALL_SCALE = 1000  # 1:1000 and smaller: towns and sites
SMALL_THING = 0.75  # mm on paper; what is smaller as a whole is left to the colours of a coloured drawing
SMALL_PEN = 0.1  # mm


def _without_small(points: np.ndarray, least: float) -> np.ndarray:
    """Lines (two points each) without the things that are smaller than this. A thing is what hangs together."""
    if not len(points):
        return points
    _corners, index = np.unique(np.round(points, 3), axis=0, return_inverse=True)
    thing = drawing_view._components(index.reshape(-1, 2), len(_corners))[index.reshape(-1)]
    order = np.argsort(thing, kind="stable")
    starts = np.flatnonzero(np.r_[True, np.diff(thing[order]) != 0])
    sorted_points = points[order]
    size = np.maximum.reduceat(sorted_points, starts) - np.minimum.reduceat(sorted_points, starts)
    is_large = np.empty(len(points), bool)
    is_large[order] = np.repeat(size.max(axis=1) >= least, np.diff(np.r_[starts, len(points)]))
    return points[is_large]


def write_linework_svg(operator, context: bpy.types.Context, svg_path: str) -> str:
    """Called by CreateDrawing for Linework Mode "CAD2": write the linework SVG and return its path."""
    t0 = time.perf_counter()
    camera = operator.camera
    triangles: list[np.ndarray] = []
    silhouette_keys: set[str] = set()
    blocks: list = []
    letters: list = []
    silhouette_image: list = []
    fills: list = []
    surfaces = None
    if surface_colours.is_shown(operator.drawing):
        surfaces = surface_colours.Surfaces(presentation.look_of(operator.drawing))
    layers, _stats = drawing_view.compute_drawing_lines(
        camera,
        triangles_out=triangles,
        silhouette_keys_out=silhouette_keys,
        blocks_out=blocks,
        depth_image_out=silhouette_image,
        surfaces_out=surfaces,
        letters_out=letters,
        fills_out=fills,
    )
    depth = max(1e-3, camera.data.clip_end - camera.data.clip_start * drawing_view.CUT_OFFSET_FACTOR)
    tris = np.concatenate(triangles) if triangles else np.empty((0, 3, 3), np.float32)
    t1 = time.perf_counter()
    # fork (perf 2026-12-16): with silhouette links compute_drawing_lines already rendered this image from the
    # same triangles; reuse it when its depth is the same (it is unless the view depth is under 1 mm).
    if silhouette_image and silhouette_image[0][1] == depth:
        image = silhouette_image[0][0]
    else:
        image = DepthImage(camera, tris, depth)
    t2 = time.perf_counter()

    raw_width, raw_height = operator.get_camera_dimensions()
    svg_scale = operator.scale * 1000  # metres -> paper mm
    cam_inv = np.array(camera.matrix_world.inverted())

    def to_paper(points: np.ndarray) -> np.ndarray:
        local = points @ cam_inv[:3, :3].T + cam_inv[:3, 3]
        x = (raw_width / 2 + local[:, 0]) * svg_scale
        y = (raw_height / 2 - local[:, 1]) * svg_scale
        return np.column_stack((x, y))

    nsmap = {None: SVG_NS, "ifc": IFC_NS, "xlink": "http://www.w3.org/1999/xlink"}
    root = etree.Element(f"{{{SVG_NS}}}svg", nsmap=nsmap)
    width_mm, height_mm = raw_width * svg_scale, raw_height * svg_scale
    root.set("width", f"{width_mm}mm")
    root.set("height", f"{height_mm}mm")
    root.set("viewBox", f"0 0 {width_mm} {height_mm}")
    group = etree.SubElement(root, f"{{{SVG_NS}}}g")
    group.set(f"{{{IFC_NS}}}name", f"CAD2 {operator.drawing_name}")
    group_classes = ["section"]
    target_view = getattr(operator.cprops, "target_view", None)
    if target_view:
        group_classes.append("target-view-" + _canonical(str(target_view)))
    if operator.scale:
        group_classes.append(f"scale-{round(1 / operator.scale):g}")
    group.set("class", " ".join(group_classes))

    if small := 1 / operator.scale >= SMALL_SCALE if operator.scale else False:
        if surfaces is not None:  # fork: trees and chimneys of a town would be black dots; their colour is enough
            for key, pts in layers.items():
                if drawing_view.split_layer_key(key)[0].endswith("-projection"):
                    layers[key] = _without_small(pts, SMALL_THING / svg_scale)
    n_kept = n_in = n_out = n_round_in = n_round_out = n_arcs = n_circles = n_polylines = 0
    _point, normal = drawing_view.cut_plane(camera)
    crowded = None
    if surfaces is not None:
        seen = [
            _clean(to_paper(image.visible_parts(pts.reshape(-1, 2, 3)).reshape(-1, 3)).reshape(-1, 2, 2))
            for key, pts in layers.items()
            if drawing_view.split_layer_key(key)[0].endswith("-projection")
        ]
        crowded = surface_colours.Crowded(seen, width_mm, height_mm)
    for key in sorted(layers):
        pts = layers[key]
        name, link_color = drawing_view.split_layer_key(key)
        if name.endswith("-cut"):
            kind, stem = "cut", name[: -len("-cut")]
            seg = pts.reshape(-1, 2, 3)
        elif name.endswith("-above"):
            # diana-bonsai-fork 2026-12-11: above the cut plane (above_cut.py) - drawn over everything, no hiding
            kind, stem = "above", name[: -len("-above")]
            seg = pts.reshape(-1, 2, 3)
        elif name.endswith(f"-{fire_lines.KIND}"):
            # diana-bonsai-fork 2026-12-11: fire compartment boundaries (fire_lines.py), over everything
            kind, stem = fire_lines.KIND, name[: -len(fire_lines.KIND) - 1]
            seg = pts.reshape(-1, 2, 3)
        elif name == room_lines.KEY:
            kind, stem = room_lines.KIND, name[: -len(room_lines.KIND) - 1]
            seg = image.visible_parts(pts.reshape(-1, 2, 3))
        elif name.endswith("-projection"):
            kind, stem = "projection", name[: -len("-projection")]
            n_in += len(pts) // 2
            seg = image.visible_parts(pts.reshape(-1, 2, 3))
            n_kept += len(seg)
        elif name.endswith((layer_keys.DASHED, layer_keys.HIDDEN)):
            # fork 2027-01-01: the swing of a shower door, and what a worktop hides of a cabinet
            kind, stem = "dashed", name.rpartition("-")[0]
            up = normal * (UNDER_A_TOP if name.endswith(layer_keys.HIDDEN) else 0.0)
            seg = image.visible_parts(pts.reshape(-1, 2, 3) - up) + up
            if name.endswith(layer_keys.HIDDEN) and len(seg):
                seg = seg[~image.visible_points(seg.mean(axis=1))]
        else:
            continue
        if not len(seg):
            continue
        paper = _clean(to_paper(seg.reshape(-1, 3)).reshape(-1, 2, 2))
        if crowded is not None and kind == "projection":
            paper = crowded.keep(paper)
        if kind == "cut" and stem.startswith("IfcLightFixture"):
            paper = _drop_cords(paper)
        n_round_in += len(paper)
        polylines: list[str] = []
        if key in silhouette_keys:
            # A Silhouette link's layer: one polyline per profile (overkill), cut over projection.
            cut_paper = None
            if kind == "projection":
                cut_key = "-cut".join(key.rsplit("-projection", 1))
                if cut_key in layers:
                    cut_paper = to_paper(layers[cut_key].reshape(-1, 3)).reshape(-1, 2, 2)
            polylines, circles, n_arc, n_line = _polyline_paths(_overkill(paper, cut_paper))
            paper, arcs = paper[:0], []
            n_polylines += len(polylines)
            n_round_out += len(polylines) + len(circles)
            n_arcs += n_arc
            n_circles += len(circles)
            n_out += n_line
        else:
            paper, arcs, circles = _simplify_outlines(paper)
            n_round_out += len(paper) + len(arcs) + len(circles)
            n_arcs += len(arcs)
            n_circles += len(circles)
            n_out += len(paper)
        if not (len(paper) or arcs or circles or polylines):
            continue
        g = _layer_group(group, key, stem, "projection" if kind == "dashed" else kind, link_color)
        if kind == "dashed":
            _dash(g, stem)
        if small and kind == "projection":
            g.set("style", f"stroke-width: {SMALL_PEN}")
        _write_geometry(g, paper, arcs, circles=[])
        # Silhouette profiles: one path each, read back as one LWPOLYLINE (arcs as bulges) by the DXF.
        for d in polylines:
            poly = etree.SubElement(g, f"{{{SVG_NS}}}path")
            poly.set("d", d)
            poly.set("style", "fill: none")
            poly.set("data-polyline", "1")
        _write_geometry(g, paper[:0], [], circles)

    blocks = [b for b in blocks if not _is_covered(image, normal, b[1], b[2])]
    n_blocks, n_inserts = _write_blocks(group, blocks, to_paper, svg_scale, operator.drawing_name)

    # fork: Underlägg - DXF underlays of this plan's storey as grey lines under the linework (underlag/draw.py)
    try:
        from bonsai.bim.module.underlag import draw as underlay_draw

        n_under = underlay_draw.write(operator, group, to_paper, width_mm, height_mm)
        if n_under:
            print(f"[CAD2] underlays: {n_under} lines", flush=True)
    except Exception:  # an underlay must never stop a drawing
        import traceback

        traceback.print_exc()

    # fork: stair break line + walking line on flights the plan cuts (cad2/stair_symbols.py)
    try:
        from bonsai.bim.module.cad2 import stair_symbols

        n_stairs = stair_symbols.write(operator, root, group, to_paper, svg_scale, image)
        if n_stairs:
            print(f"[CAD2] stair symbols: {n_stairs} flights", flush=True)
    except Exception:  # a symbol must never stop a drawing
        import traceback

        traceback.print_exc()

    # fork 2027-01-01: the letters of fittings, K, DM, TM (cad2/fitting_letters.py)
    try:
        from bonsai.bim.module.cad2 import fitting_letters

        n_letters = fitting_letters.write(
            root,
            letters,
            lambda places: image.visible_points(places - normal * UNDER_A_TOP),
            to_paper,
            operator.scale,
        )
        if n_letters:
            print(f"[CAD2] letters of fittings: {n_letters}", flush=True)
    except Exception:  # a letter must never stop a drawing
        import traceback

        traceback.print_exc()

    # fork: crosses where the floor, or the one above, is open (cad2/void_symbols.py)
    try:
        from bonsai.bim.module.cad2 import void_symbols

        n_voids = void_symbols.write(operator, root, group, to_paper, svg_scale)
        if n_voids:
            print(f"[CAD2] void crosses: {n_voids}", flush=True)
    except Exception:  # a symbol must never stop a drawing
        import traceback

        traceback.print_exc()

    # fork 2027-01-02: the layers of cut walls and floors in their materials' colours (cad2/layer_colours.py)
    try:
        if fills and (n_colours := fills[0].write(group, to_paper)):
            print(f"[CAD2] layer colours: {n_colours} areas", flush=True)
    except Exception:  # a colour must never stop a drawing
        import traceback

        traceback.print_exc()

    # fork: Areor - area plan fills, labels and sums under the lines (areor/fills.py)
    try:
        from bonsai.bim.module.areor import fills as area_fills

        n_area = area_fills.write(operator, root, group, to_paper, svg_scale, width_mm, height_mm)
        if n_area:
            print(f"[CAD2] area plan: {n_area} area fills", flush=True)
    except Exception:  # an area plan must never stop a drawing
        import traceback

        traceback.print_exc()

    # fork 7b-19: Färgschema - rooms filled by a property under the lines, plus a legend (colour_scheme/fills.py)
    try:
        from bonsai.bim.module.colour_scheme import fills

        n_fills = fills.write(operator, root, group, to_paper, svg_scale, width_mm, height_mm)
        if n_fills:
            print(f"[CAD2] colour scheme: {n_fills} room fills", flush=True)
    except Exception as e:  # a colour scheme must never stop a drawing
        import traceback

        traceback.print_exc()
        print(f"[CAD2] colour scheme skipped: {e!r}", flush=True)

    operator.apply_layer_styles_to_svg(root)
    # fork: the surfaces in their materials' colours, under everything (cad2/surface_colours.py)
    if surfaces is not None:
        try:
            t = time.perf_counter()
            size = surface_colours.write(operator, root, surfaces, depth, svg_scale, width_mm, height_mm)
            print(f"[CAD2] coloured surfaces: {size} pixels, {time.perf_counter() - t:.2f} s", flush=True)
        except Exception:  # a picture must never stop a drawing
            import traceback

            traceback.print_exc()
            operator.report({"WARNING"}, "The surfaces could not be coloured, see the console")
    with open(svg_path, "wb") as f:
        # combine_svgs() splices files line by line (skips the first line = <svg ...> and any line
        # with </svg>), so the root tags must sit on lines of their own: pretty print.
        f.write(etree.tostring(root, pretty_print=True))
    t3 = time.perf_counter()
    print(
        f"[CAD2] linework: lines {t1 - t0:.2f} s, depth image {image.width}x{image.height} "
        f"({len(tris)} triangles) {t2 - t1:.2f} s, visibility + SVG {t3 - t2:.2f} s; "
        f"projection lines kept {n_kept} pieces of {n_in}; {n_out} lines written after removing dots and repeats; joined outlines: {n_round_in} lines -> {n_round_out} ({n_circles} circles, {n_arcs} arcs, "
        f"{n_polylines} silhouette polylines); plan symbols: {n_blocks} blocks, {n_inserts} placed",
        flush=True,
    )
    return svg_path


# "N" is left out: it is also the letter of elements without a status
STATUS_CLASSES = {"E": "status-existing", "R": "status-demolish", "T": "status-temporary"}


def _layer_aci(layer_name: str) -> int:
    """The DXF colour of a layer in the Layer Properties list, else its default colour there."""
    from bonsai.bim.module.drawing.operator import layer_style

    aci = layer_style(layer_name, {ls.name: ls for ls in tool.Drawing.get_document_props().layer_styles}).dxf_color
    return aci if aci not in (0, 256) else 7


def _layer_group(group, key: str, stem: str, kind: str, link_color) -> etree._Element:
    g = etree.SubElement(group, f"{{{SVG_NS}}}g")
    g.set("class", f"{stem} material-null {kind}")
    if link_color:
        g.set("data-aci", str(link_color))  # a link's print colour (read by the styling and the DXF)
    fixed = drawing_view.fixed_layer(key)
    if fixed:
        # a layer of its own (fire compartment boundaries), with its colour and linetype
        g.set("data-layer", fixed[0])
        g.set("data-layer-aci", str(fixed[1][0]))
        if fixed[1][1]:
            g.set("data-layer-linetype", fixed[1][1])
    # diana-bonsai-fork 2026-12-15: renovation status (bim/module/status): a class for the stylesheet, and demolished
    # lines dashed on a layer of their own.
    status_letter = drawing_view.layer_status(key) if layer_keys.TAG in key else ""
    status_class = STATUS_CLASSES.get(status_letter)
    if status_class:
        g.set("class", f"{g.get('class')} {status_class}")
    if status_letter == layer_keys.STATUS_CODES["DEMOLISH"] and not fixed and kind in ("cut", "projection"):
        g.set("data-layer", f"{stem}-{kind}-DEMOLISH")
        g.set("data-layer-aci", str(_layer_aci(f"{stem}-{kind}")))
        g.set("data-layer-linetype", "DASHED")
    if kind == fire_lines.KIND and fixed:
        # printed in its own colour (not the office pen of that ACI) and pen, the Revit pattern
        weight = fire_lines.looks()[0]
        g.set("data-layer-weight", f"{weight:.2f}")
        g.set(
            "style",
            f"stroke:{plot_styles.aci_hex(fixed[1][0])};stroke-width:{weight:.2f};"
            f"stroke-dasharray:{fire_lines.SVG_DASHES.get(fixed[1][1], '')};fill:none",
        )
    if kind == room_lines.KIND:
        g.set("data-layer-weight", f"{room_lines.WEIGHT:.2f}")
        g.set(
            "style",
            f"stroke:{room_lines.COLOUR};stroke-width:{room_lines.WEIGHT:.2f};"
            f"stroke-dasharray:{room_lines.DASHES};fill:none",
        )
    if stem == surface_patterns.STEM:
        # fork: joints of tiles and boards, thin and grey whatever the stylesheet has for lines without a class
        colour, weight = plot_styles.resolve(surface_patterns.LAYER[1], 0.13)
        g.set("data-layer-weight", f"{weight:.2f}")
        g.set("style", f"stroke:{colour};stroke-width:{weight:.2f};fill:none")
    return g


def _dash(g, stem: str) -> None:
    """Make a group of projection lines dashed, on a layer of its own in the DXF, with the pen it has."""
    demolished = (g.get("data-layer") or "").endswith("-DEMOLISH")
    g.set("data-layer", f"{stem}{layer_keys.HIDDEN}{'-DEMOLISH' if demolished else ''}")
    g.set("data-layer-aci", str(_layer_aci(f"{stem}-projection")))
    g.set("data-layer-linetype", "DASHED")


def _write_geometry(g, paper: np.ndarray, arcs: list, circles: list) -> None:
    # Many segments per path element (each "M a L b" is one line, also for the DXF conversion).
    for i in range(0, len(paper), 500):
        chunk = paper[i : i + 500]
        d = " ".join(f"M{_fmt(a[0])},{_fmt(a[1])} L{_fmt(b[0])},{_fmt(b[1])}" for a, b in chunk)
        etree.SubElement(g, f"{{{SVG_NS}}}path").set("d", d)
    # Arcs and circles (read back as ARC / CIRCLE by the DXF conversion). fill:none inline, because
    # an arc or circle has an inside that the layer's CSS would otherwise fill.
    for i in range(0, len(arcs), 500):
        d = " ".join(
            f"M{_fmt(x0)},{_fmt(y0)} A{_fmt(r)},{_fmt(r)} 0 {large},{sweep} {_fmt(x1)},{_fmt(y1)}"
            for x0, y0, x1, y1, r, large, sweep in arcs[i : i + 500]
        )
        arc_path = etree.SubElement(g, f"{{{SVG_NS}}}path")
        arc_path.set("d", d)
        arc_path.set("style", "fill: none")
    for cx, cy, r in circles:
        circle = etree.SubElement(g, f"{{{SVG_NS}}}circle")
        circle.set("cx", _fmt(cx))
        circle.set("cy", _fmt(cy))
        circle.set("r", _fmt(r))
        circle.set("style", "fill: none")


def _is_covered(image: DepthImage, normal: np.ndarray, local: np.ndarray, matrix: np.ndarray) -> bool:
    """True for a plan symbol that lies wholly under a floor or roof: a deep roof plan (down to a terrace) must not
    show the door swings of the storey below through the roof. Symbols are otherwise drawn whole."""
    world = local.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3] - normal * SYMBOL_COVER
    return bool(len(world)) and not len(image.visible_parts(world.reshape(-1, 2, 3)))


def _write_blocks(group, blocks: list, to_paper, svg_scale: float, drawing_name: str) -> tuple[int, int]:
    """diana-bonsai-fork 2026-12-11 (Martin: the DXF as Revit's, with blocks): each distinct plan symbol once as a
    <symbol> (in its element's own axes, paper mm) and one <use> per element with its placement. The DXF conversion
    turns them into BLOCK + INSERT; the SVG looks the same. Symbols are drawn whole (no hidden-line cutting),
    as a block in CAD is. A symbol that is not flat in the drawing plane is written as plain lines."""
    if not blocks:
        return 0, 0
    import hashlib

    prefix = "cad2-" + hashlib.md5(drawing_name.encode()).hexdigest()[:6]
    # <symbol>, not <defs>: Bonsai's combine_svgs drops the linework's <defs> lines (it has its own boilerplate).
    # A symbol is never drawn by itself; overflow visible, as its content lies around the element's origin.
    defs = etree.SubElement(group, f"{{{SVG_NS}}}g")
    defs.set("class", "cad2-symbols")
    symbols: dict[tuple, str] = {}
    by_layer: dict[str, etree._Element] = {}
    n_inserts = 0
    flip = np.diag([1.0, -1.0])
    for key, local, matrix, block_name in blocks:
        local = local.reshape(-1, 3)
        if not len(local):
            continue
        name, link_color = drawing_view.split_layer_key(key)
        kind = name.rsplit("-", 1)[1]
        stem = name[: -len(kind) - 1]
        g = by_layer.get(key)
        if g is None:
            g = by_layer[key] = _layer_group(group, key, stem, kind, link_color)
        unit = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], np.float64)
        world = unit @ matrix[:3, :3].T + matrix[:3, 3]
        p = to_paper(world)
        o, ex, ey, ez = p[0], p[1] - p[0], p[2] - p[0], p[3] - p[0]
        t = np.column_stack((ex, ey)) @ flip / svg_scale  # content (paper mm, element axes) -> paper
        flat = np.abs(ez).max() < 1e-6 * svg_scale or np.abs(local[:, 2]).max() < 1e-9
        if not flat or not np.allclose(t.T @ t, np.eye(2), atol=1e-4):
            world_pts = local @ matrix[:3, :3].T + matrix[:3, 3]
            paper = _clean(to_paper(world_pts).reshape(-1, 2, 2))
            _write_geometry(g, paper, [], [])
            continue
        content = _clean((local[:, :2] * svg_scale @ flip).reshape(-1, 2, 2))
        signature = (key, block_name, np.round(content, 3).tobytes())
        ref = symbols.get(signature)
        if ref is None:
            ref = f"{prefix}-blk-{len(symbols)}"
            symbols[signature] = ref
            sym = etree.SubElement(defs, f"{{{SVG_NS}}}symbol")
            sym.set("id", ref)
            sym.set("overflow", "visible")
            sym.set("style", "overflow: visible")
            sym.set("data-block-name", block_name)
            lines, arcs, circles = _simplify_outlines(content)
            _write_geometry(sym, lines, arcs, circles)
        use = etree.SubElement(g, f"{{{SVG_NS}}}use")
        use.set("{http://www.w3.org/1999/xlink}href", "#" + ref)
        use.set(
            "transform", "matrix(" + " ".join(_fmt(v) for v in (t[0, 0], t[1, 0], t[0, 1], t[1, 1], o[0], o[1])) + ")"
        )
        n_inserts += 1
    return len(symbols), n_inserts


def _canonical(name: str) -> str:
    import bonsai.tool as tool

    return tool.Drawing.canonicalise_class_name(name)
