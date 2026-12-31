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
"""A small picture of a railing design, drawn by the processor: for the form and the menu of ready-made looks (fork)."""

from __future__ import annotations

import math

import numpy as np

from . import logic

LIGHT = np.array((-0.35, -0.75, 0.56))
SAMPLE = {"path": [[0.0, 0.0], [2500.0, 0.0], [2500.0, 1300.0]]}


def draw(design: dict, colour_of, width: int, height: int, line: dict | None = None, finer: int = 2) -> np.ndarray:
    """RGBA from 0 to 1, the lowest row first. `colour_of(material)`: ((r, g, b), transparency)."""
    pieces = logic.Railing(design, line or SAMPLE).pieces
    turn, tilt = math.radians(-24), math.radians(14)
    right = np.array((math.cos(turn), -math.sin(turn), 0.0))
    ahead = np.array((math.sin(turn) * math.cos(tilt), math.cos(turn) * math.cos(tilt), -math.sin(tilt)))
    up = np.cross(right, ahead)
    view = np.array((right, up, ahead))
    seen = []
    for piece in pieces:
        points, faces = piece.mesh()
        seen.append((np.array(points, dtype=float) @ view.T, faces, *colour_of(piece.material)))
    every = np.concatenate([s[0] for s in seen])
    low, high = every[:, :2].min(axis=0), every[:, :2].max(axis=0)
    w, h = width * finer, height * finer
    scale = min(w * 0.94 / max(high[0] - low[0], 1), h * 0.92 / max(high[1] - low[1], 1))
    move = np.array((w, h)) / 2 - (low + high) / 2 * scale
    colour, cover = np.zeros((h, w, 3)), np.zeros((h, w))
    depth = np.full((h, w), np.inf)
    light = view @ (LIGHT / np.linalg.norm(LIGHT))
    for clear in (False, True):  # what one looks through is laid on last
        for points, faces, tone, transparency in seen:
            if (transparency > 0.05) != clear:
                continue
            flat = points[:, :2] * scale + move
            for face in faces:
                p, z = flat[list(face)], points[list(face)]
                area = np.dot(p[:, 0], np.roll(p[:, 1], -1)) - np.dot(p[:, 1], np.roll(p[:, 0], -1))
                if area <= 0:  # its back
                    continue
                _fill(p, z, area, tone, transparency, light, colour, cover, depth, clear)
    out = np.dstack((colour, cover))
    out = out.reshape(height, finer, width, finer, 4).mean(axis=(1, 3))
    solid = np.maximum(out[..., 3:], 1e-6)
    out[..., :3] = out[..., :3] / solid
    return out


def _fill(p, z, area, tone, transparency, light, colour, cover, depth, clear) -> None:
    h, w = depth.shape
    x0, y0 = max(int(p[:, 0].min()), 0), max(int(p[:, 1].min()), 0)
    x1, y1 = min(math.ceil(p[:, 0].max()) + 1, w), min(math.ceil(p[:, 1].max()) + 1, h)
    if x1 <= x0 or y1 <= y0:
        return
    px, py = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
    inside = _within(p, px, py)
    if not inside.any():
        return
    normal = np.zeros(3)
    for a, b in zip(z, np.roll(z, -1, axis=0)):
        normal += np.cross(a, b)
    normal /= max(np.linalg.norm(normal), 1e-9)
    shade = 0.62 + 0.38 * max(0.0, float(-normal @ light) if normal[2] > 0 else float(normal @ light))
    # how far away each spot of the face is
    system = np.column_stack((p[:3] if len(p) == 3 else p, np.ones(len(p))))
    plane = np.linalg.lstsq(system, z[:, 2], rcond=None)[0]
    far = plane[0] * px + plane[1] * py + plane[2]
    where = np.s_[y0:y1, x0:x1]
    seen = inside & (far < depth[where] - 1e-3)
    if not seen.any():
        return
    tone = np.clip((np.array(tone, dtype=float) * 0.85 + 0.12) * shade, 0, 1)
    if clear:
        k = max(0.18, 1 - transparency)
        colour[where][seen] = colour[where][seen] * (1 - k) + tone * k
        cover[where][seen] = cover[where][seen] * (1 - k) + k
    else:
        colour[where][seen], cover[where][seen], depth[where][seen] = tone, 1.0, far[seen]


def _within(p, px, py):
    out = np.zeros(px.shape, dtype=bool)
    for (ax, ay), (bx, by) in zip(p, np.roll(p, -1, axis=0)):
        if ay == by:
            continue
        crosses = (ay > py) != (by > py)
        out ^= crosses & (px < (bx - ax) * (py - ay) / (by - ay) + ax)
    return out
