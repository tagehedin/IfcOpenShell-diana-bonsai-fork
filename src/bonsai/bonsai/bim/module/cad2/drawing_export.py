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

from bonsai.bim.module.cad2 import drawing_view

if TYPE_CHECKING:
    pass

MAX_IMAGE_SIZE = 4096  # pixels along the longer side of the drawing frame
MIN_PIXEL = 0.005  # m: never finer than 5 mm
VISIBILITY_TOLERANCE = 0.02  # m: a line this close behind the nearest surface still counts as on it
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
        keep = t1 > t0
        ids, t0, t1 = ids[keep], t0[keep], t1[keep]
        out_a = a[ids] + (b - a)[ids] * t0[:, None]
        out_b = a[ids] + (b - a)[ids] * t1[:, None]
        return np.stack((out_a, out_b), axis=1)


def _fmt(v: float) -> str:
    # The SVG -> DXF conversion only reads numbers with a decimal part.
    return f"{v:.4f}"


MIN_PAPER_LENGTH = 0.002  # mm on paper: only degenerate pieces. Small pipes are rings of 0.01-0.04 mm
# edges at 1:50, so a larger limit erased their circles (tested 2026-12-09).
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


def write_linework_svg(operator, context: bpy.types.Context, svg_path: str) -> str:
    """Called by CreateDrawing for Linework Mode "CAD2": write the linework SVG and return its path."""
    t0 = time.perf_counter()
    camera = operator.camera
    triangles: list[np.ndarray] = []
    layers, _stats = drawing_view.compute_drawing_lines(camera, triangles_out=triangles)
    depth = max(1e-3, camera.data.clip_end - camera.data.clip_start * drawing_view.CUT_OFFSET_FACTOR)
    tris = np.concatenate(triangles) if triangles else np.empty((0, 3, 3), np.float32)
    t1 = time.perf_counter()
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

    n_kept = n_in = n_out = 0
    for key in sorted(layers):
        pts = layers[key]
        name, link_color = drawing_view.split_layer_key(key)
        if name.endswith("-cut"):
            kind, stem = "cut", name[: -len("-cut")]
            seg = pts.reshape(-1, 2, 3)
        elif name.endswith("-projection"):
            kind, stem = "projection", name[: -len("-projection")]
            n_in += len(pts) // 2
            seg = image.visible_parts(pts.reshape(-1, 2, 3))
            n_kept += len(seg)
        else:
            continue
        if not len(seg):
            continue
        paper = _clean(to_paper(seg.reshape(-1, 3)).reshape(-1, 2, 2))
        n_out += len(paper)
        if not len(paper):
            continue
        g = etree.SubElement(group, f"{{{SVG_NS}}}g")
        g.set("class", f"{stem} material-null {kind}")
        if link_color:
            g.set("data-aci", str(link_color))  # a link's print colour (read by the styling and the DXF)
        sb11 = drawing_view.sb11_layer(key)
        if sb11:
            # Martin 2026-12-10: SB11 DXF layer name, plus the office colour/linetype of that layer.
            g.set("data-layer", sb11[0])
            if sb11[1]:
                g.set("data-layer-aci", str(sb11[1][0]))
                if sb11[1][1]:
                    g.set("data-layer-linetype", sb11[1][1])
        # Many segments per path element (each "M a L b" is one line, also for the DXF conversion).
        for i in range(0, len(paper), 500):
            chunk = paper[i : i + 500]
            d = " ".join(f"M{_fmt(a[0])},{_fmt(a[1])} L{_fmt(b[0])},{_fmt(b[1])}" for a, b in chunk)
            etree.SubElement(g, f"{{{SVG_NS}}}path").set("d", d)

    operator.apply_layer_styles_to_svg(root)
    with open(svg_path, "wb") as f:
        # combine_svgs() splices files line by line (skips the first line = <svg ...> and any line
        # with </svg>), so the root tags must sit on lines of their own: pretty print.
        f.write(etree.tostring(root, pretty_print=True))
    t3 = time.perf_counter()
    print(
        f"[CAD2] linework: lines {t1 - t0:.2f} s, depth image {image.width}x{image.height} "
        f"({len(tris)} triangles) {t2 - t1:.2f} s, visibility + SVG {t3 - t2:.2f} s; "
        f"projection lines kept {n_kept} pieces of {n_in}; {n_out} lines written after removing dots and repeats",
        flush=True,
    )
    return svg_path


def _canonical(name: str) -> str:
    import bonsai.tool as tool

    return tool.Drawing.canonicalise_class_name(name)
