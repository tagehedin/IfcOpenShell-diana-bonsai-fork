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
"""The presentation look of coloured drawings (fork, 2026-12-24). Martin: "Gör mer stilfulla ritningar som är mer
'vackra'". surface_colours.py paints the surfaces; here the picture gets what a drawing by hand would have: corners a
little darker, what is far away paler, a washed sky, and edges that melt into the paper. The lines on top get lighter,
those of the cut stay, so that the cut and the depth can be read at a glance."""

from __future__ import annotations

import ifcopenshell.util.element
import numpy as np

SHOWN = "SurfacePresentation"  # in EPset_Drawing, and in the view templates' "content" group
PAPER = np.array((1.0, 1.0, 1.0), np.float32)
HAZE = np.array((0.945, 0.948, 0.935), np.float32)
SKY = np.array((0.74, 0.835, 0.89), np.float32), np.array((0.985, 0.968, 0.935), np.float32)  # above, at the horizon
CUT = (0.23, 0.225, 0.22)
NEAR, FAR = 6.0, 60.0  # m behind the cut: from here it pales, and here it is as pale as it gets
MOST_HAZE = 0.62
PROJECTION_PEN = "0.45"  # opacity of the lines that are seen, not cut
JOINT_PEN = "0.28"  # and of the joints of tiles and boards


def is_shown(drawing) -> bool:
    from bonsai.bim.module.cad2 import surface_colours

    return bool(drawing and ifcopenshell.util.element.get_pset(drawing, surface_colours.PSET, SHOWN))


def set_shown(ifc_file, drawing, shown: bool) -> None:
    import ifcopenshell.api.pset

    from bonsai.bim.module.cad2 import surface_colours

    name = surface_colours.PSET
    pset = ifcopenshell.util.element.get_pset(drawing, name)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=name)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={SHOWN: bool(shown)})


def _blur(a: np.ndarray, radius: int) -> np.ndarray:
    """Three box blurs, as good as a soft round one."""
    for _ in range(3):
        for axis in (0, 1):
            n = a.shape[axis]
            r = min(radius, n - 1)
            if r < 1:
                continue
            pad = [(0, 0), (0, 0)]
            pad[axis] = (r + 1, r)
            total = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float64)
            low = [slice(None)] * 2
            high = [slice(None)] * 2
            low[axis], high[axis] = slice(0, n), slice(2 * r + 1, 2 * r + 1 + n)
            a = ((total[tuple(high)] - total[tuple(low)]) / (2 * r + 1)).astype(np.float32)
    return a


def _smooth(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3 - 2 * t)


def finish(
    picture: np.ndarray, depth: np.ndarray, per_pixel: float, from_above: bool, cut=None, near=NEAR, far=FAR, faded=True
) -> np.ndarray:
    """picture: (H,W,3) 0-1. depth: (H,W) metres behind the cut, inf where there is nothing. per_pixel: metres.
    cut: (H,W) true where the cut goes through something."""
    out = picture.astype(np.float32).copy()
    h, w = depth.shape
    solid = np.isfinite(depth)
    depth = depth if cut is None else np.where(cut, 0.0, depth)
    if not solid.any():
        return out
    # Corners: a place is darker when what is around it lies nearer the viewer
    level = np.where(solid, depth, float(depth[solid].max())).astype(np.float32)
    dark = np.zeros_like(level)
    for metres, reach, strength in ((0.22, 0.5, 0.20), (1.1, 2.2, 0.24)):
        radius = max(1, round(metres / per_pixel / 2))
        behind = np.clip(level - _blur(level, radius), 0.0, reach) / reach
        dark += behind * strength
    out *= np.where(solid & (depth > 0.01), 1.0 - np.minimum(dark, 0.36), 1.0)[:, :, None]
    # The air in between
    if from_above:
        near, far = 0.5, 14.0
    haze = _smooth((np.where(solid, depth, 0.0) - near) / (far - near)) * (0.35 if from_above else MOST_HAZE)
    out += (HAZE - out) * haze[:, :, None]
    if not from_above:
        rows = np.linspace(0.0, 1.0, h, dtype=np.float32)
        ground = np.nonzero(solid.any(axis=1))[0]
        horizon = max(0.15, min(1.0, float(np.quantile(np.nonzero(solid)[0], 0.55)) / h)) if len(ground) else 1.0
        t = _smooth(rows / horizon)[:, None, None]
        # uneven like a wash: broad, faint clouds
        dice = np.random.default_rng(7)
        clouds = np.zeros((h, w), np.float32)
        for cells, amount in ((5, 0.6), (11, 0.4)):
            coarse = dice.random((cells + 1, round(cells * w / h) + 2)).astype(np.float32)
            y, x = np.linspace(0, cells - 1e-3, h), np.linspace(0, coarse.shape[1] - 1 - 1e-3, w)
            yi, xi = y.astype(int), x.astype(int)
            fy, fx = _smooth(y - yi)[:, None], _smooth(x - xi)[None, :]
            clouds += amount * (
                (coarse[yi][:, xi] * (1 - fx) + coarse[yi][:, xi + 1] * fx) * (1 - fy)
                + (coarse[yi + 1][:, xi] * (1 - fx) + coarse[yi + 1][:, xi + 1] * fx) * fy
            )
        sky = SKY[0] + (SKY[1] - SKY[0]) * t
        sky = sky + (SKY[1] - sky) * (0.75 * _smooth((clouds - 0.42) / 0.35))[:, :, None]
        out = np.where(solid[:, :, None], out, sky)
    if not faded:
        return np.clip(out, 0.0, 1.0)
    # Out into the paper at the edges
    edge = max(2, round(min(h, w) * 0.07))
    across = np.minimum(np.arange(w), np.arange(w)[::-1]) / edge
    down = np.minimum(np.arange(h), np.arange(h)[::-1]) / edge
    shown = (_smooth(across)[None, :] * _smooth(down)[:, None]).astype(np.float32)[:, :, None]
    return np.clip(PAPER + (out - PAPER) * shown, 0.0, 1.0)


def lighten_lines(root) -> None:
    """The drawing's groups of lines: what is seen gets a lighter pen than what is cut."""
    from bonsai.bim.module.surface_pattern import draw as surface_patterns

    for group in root.iter("{http://www.w3.org/2000/svg}g"):
        words = (group.get("class") or "").split()
        if "projection" in words:
            group.set("opacity", JOINT_PEN if words[0] == surface_patterns.STEM else PROJECTION_PEN)
        elif "cut" in words and words[0].startswith("IfcGeographicElement"):
            group.set("opacity", "0.6")
