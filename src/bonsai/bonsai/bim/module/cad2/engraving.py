# Bonsai - OpenBIM Blender Add-on
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""A drawing or a view as an engraved map of the 19th century (fork, 2026-12-26), begun with Cerdà's plan of Barcelona.
Tones become hatching whose lines grow thicker with the shade, water gets lines that follow its shore, plants are
stippled, and thin washes of colour lie on an old paper. All of it is made from the coloured picture and its depths."""

from __future__ import annotations

import numpy as np

PAPER = np.array((0.945, 0.912, 0.838), np.float32)
INK = np.array((0.165, 0.128, 0.105), np.float32)
SEPIA = "#2a211b"
ROWS = 512  # at a time: a large picture has room in memory this way
COARSE = 4  # the distances to the shore are measured in a picture this much smaller


def _shift(a: np.ndarray, dy: int, dx: int, fill) -> np.ndarray:
    out = np.full_like(a, fill)
    h, w = a.shape
    if abs(dy) < h and abs(dx) < w:
        out[max(0, dy) : h + min(0, dy), max(0, dx) : w + min(0, dx)] = a[
            max(0, -dy) : h + min(0, -dy), max(0, -dx) : w + min(0, -dx)
        ]
    return out


def distance_to(there: np.ndarray) -> np.ndarray:
    """Pixels from each place to the nearest one that is there (jump flooding: every step half as long)."""
    h, w = there.shape
    y, x = np.mgrid[0:h, 0:w].astype(np.int32)
    far = 4 * (h + w)
    sy, sx = np.where(there, y, -far).astype(np.int32), np.where(there, x, -far).astype(np.int32)
    best = np.where(there, 0, np.iinfo(np.int64).max // 4).astype(np.int64)
    step = 1 << max(0, int(np.ceil(np.log2(max(h, w)))) - 1)
    while step:
        for dy in (-step, 0, step):
            for dx in (-step, 0, step):
                if dy or dx:
                    ty, tx = _shift(sy, dy, dx, -far), _shift(sx, dy, dx, -far)
                    away = (ty - y).astype(np.int64) ** 2 + (tx - x).astype(np.int64) ** 2
                    nearer = (away < best) & (ty > -far)
                    sy, sx, best = np.where(nearer, ty, sy), np.where(nearer, tx, sx), np.where(nearer, away, best)
        step //= 2
    return np.sqrt(np.minimum(best, far * far)).astype(np.float32)


def _shore(water: np.ndarray) -> np.ndarray | None:
    """Pixels to the shore, for the whole picture; None without water."""
    from PIL import Image

    if water.mean() < 1e-4 or water.all():
        return None
    h, w = water.shape
    small = Image.fromarray(water * np.uint8(255)).resize((max(2, w // COARSE), max(2, h // COARSE)), Image.BOX)
    from bonsai.bim.module.cad2.presentation import _blur

    away = _blur(distance_to(np.asarray(small) < 128), 1) * (w / small.width)
    return np.asarray(Image.fromarray(away).resize((w, h), Image.BICUBIC), np.float32)


def _line(across: np.ndarray, gap: np.ndarray | float, cover: np.ndarray) -> np.ndarray:
    """Ink (0-1) of parallel lines: across in pixels, one line in every gap, cover: how much of it is ink."""
    from_middle = np.abs(np.mod(across / gap, 1.0) - 0.5) * gap
    half = cover * gap / 2
    return np.clip(half - from_middle + 0.5, 0.0, 1.0) * np.clip(half * 2.5, 0.0, 1.0)


def is_water(c: np.ndarray) -> np.ndarray:
    """c: colours, (..., 3)"""
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    return (b > r + 0.05) & (b > g - 0.01) & (np.maximum(b, g) > 0.30)


def is_green(c: np.ndarray) -> np.ndarray:
    r, g, b = c[..., 0], c[..., 1], c[..., 2]
    return ~is_water(c) & (g > r + 0.012) & (g > b + 0.03)


def contours(depth: np.ndarray, footprint: np.ndarray | float) -> np.ndarray:
    """Ink (0-1) where one thing ends before another. footprint: metres that a pixel covers there. Seen in
    perspective, one over the distance runs evenly over a flat surface, so that only edges bend it."""
    near = np.where(np.isfinite(depth), 1.0 / np.maximum(depth, 1e-3), 0.0).astype(np.float64)
    bend = np.zeros_like(near)
    bend[1:-1] = np.abs(near[2:] + near[:-2] - 2 * near[1:-1])
    bend[:, 1:-1] = np.maximum(bend[:, 1:-1], np.abs(near[:, 2:] + near[:, :-2] - 2 * near[:, 1:-1]))
    metres = bend * np.where(np.isfinite(depth), depth, 0.0) ** 2
    return np.clip((metres / footprint - 1.6) / 4.0, 0.0, 1.0).astype(np.float32)


def engrave(
    picture: np.ndarray, depth: np.ndarray, per_pixel: float, from_above: bool, frame: bool, kinds=None
) -> np.ndarray:
    """picture: (H,W,3) 0-1 with shadows. depth: metres to what is seen, inf where there is nothing. per_pixel: metres,
    at the middle distance. kinds: (water, green), where the light of the picture has changed its colours."""
    h, w = depth.shape
    unit = max(1.0, max(h, w) / 4096)  # the lines keep their size on paper
    solid = np.isfinite(depth)
    water, green = (solid & k for k in kinds or (is_water(picture), is_green(picture)))
    edges = None
    if not from_above and solid.any():
        edges = contours(depth, per_pixel * depth / float(np.median(depth[solid])))
    ground = float(np.median(depth[solid & ~green & ~water])) if from_above and (solid & ~green & ~water).any() else 0.0
    if from_above and (streets := solid & ~green & ~water & (picture.min(axis=2) > 0.6)).any():
        ground = float(np.quantile(depth[streets], 0.9))  # the lowest of what is light: streets, not roofs
    shore = _shore(water)
    dice = np.random.default_rng(1859)
    grain = dice.random((256, 256), np.float32)
    out = np.empty_like(picture, dtype=np.float32)
    x = np.arange(w, dtype=np.float32)[None, :]
    for top in range(0, h, ROWS):
        rows = slice(top, min(h, top + ROWS))
        y = np.arange(rows.start, rows.stop, dtype=np.float32)[:, None]
        p, s, wet, grown = picture[rows], solid[rows], water[rows], green[rows]
        tone = 1.0 - (0.30 * p[:, :, 0] + 0.59 * p[:, :, 1] + 0.11 * p[:, :, 2])
        noise = grain[(y.astype(int) % 256), (x.astype(int) % 256)]
        # by hand: the lines waver a little
        waver = 0.9 * unit * (np.sin(x / (37 * unit) + y / (61 * unit)) + np.sin(x / (83 * unit) - y / (29 * unit)))
        built = s & ~wet & ~grown
        if from_above:
            built = built & (ground - depth[rows] > 2.5)
            tone = np.where(built, 0.30 + 0.85 * tone, tone)
            # a roof in strong colours (or black among them) keeps them: mosaic, glazed tiles
            high, low = p.max(axis=2), p.min(axis=2)
            glazed = s & ~wet & (ground - depth[rows] > 2.5) & ((high - low > 0.62 * high) | (high < 0.2))
            grown = grown & ~glazed
            tone = np.where(glazed, 0.30, tone)
        else:
            tone = np.where(built, 0.04 + 1.1 * tone, tone)
        gap = 4.8 * unit
        cover = np.clip((tone - 0.07) * 1.05, 0.0, 0.62)
        cover = np.where(wet, 0.0, np.where(grown, np.clip((tone - 0.42) * 1.6, 0.0, 0.8), cover))
        ink = _line((x + y) * 0.7071 + waver, gap, cover)
        crossed = np.where(wet, 0.0, np.clip((tone - 0.46) * 1.3, 0.0, 0.6))
        ink = np.maximum(ink, _line((x - y) * 0.7071 + waver, gap, crossed))
        # plants: dots, closer in the shade
        dots = grain[((y / (2.0 * unit)).astype(int) % 256), ((x / (2.0 * unit)).astype(int) % 256)]
        ink = np.where(grown, np.maximum(ink, 0.75 * (dots < 0.03 + 0.42 * np.clip(tone - 0.12, 0, 1))), ink)
        if shore is not None:  # water lines: close at the shore, wider and thinner the farther out
            away, first, wider = shore[rows], 5.5 * unit, 1.085
            lines = np.log1p(np.maximum(away, 0.0) * (wider - 1) / first) / np.log(wider)
            local = first * wider**lines
            thick = np.clip(1.9 * unit * np.exp(-away / (330 * unit)) + 0.55 * unit, 0.0, None)
            waves = _line((lines + 0.02 * waver) * local, local, thick / local)
            ink = np.where(wet, waves * (0.45 + 0.45 * np.exp(-away / (420 * unit))), ink)
        if edges is not None:
            ink = np.maximum(ink, np.where(wet, 0.0, edges[rows]))
        wash = np.ones_like(p)
        wash = np.where(wet[:, :, None], np.array((0.80, 0.895, 0.90), np.float32), wash)
        wash = np.where(grown[:, :, None], np.array((0.885, 0.915, 0.775), np.float32), wash)
        if from_above:  # what stood there already is darker than what is planned
            planned, old = np.array((0.965, 0.815, 0.69), np.float32), np.array((0.80, 0.60, 0.50), np.float32)
            wash = np.where(built[:, :, None], np.where((p.max(axis=2) > 0.85)[:, :, None], planned, old), wash)
            wash = np.where(glazed[:, :, None], 0.12 + 0.88 * p, wash)
        else:
            wash = np.where(built[:, :, None], 0.55 + 0.45 * np.clip(p * 1.08, 0.0, 1.0), wash)
        paper = PAPER * (0.982 + 0.036 * noise)[:, :, None]
        ink = np.clip(ink, 0.0, 1.0)[:, :, None] * np.where(s[:, :, None], 0.86, 0.0)
        out[rows] = paper * wash * (1.0 - ink) + INK * ink
    # Old paper is darker towards its edges
    across = np.minimum(np.arange(w), np.arange(w)[::-1]) / (0.10 * w)
    down = np.minimum(np.arange(h), np.arange(h)[::-1]) / (0.10 * w)
    out *= (0.90 + 0.10 * np.clip(np.minimum(across[None, :], down[:, None]), 0.0, 1.0) ** 0.6)[:, :, None]
    if frame:
        for start, thick in ((10, 2), (17, 7), (29, 2)):
            a, z = round(start * unit), max(1, round(thick * unit))
            for part in (out[a : a + z, a : w - a], out[h - a - z : h - a, a : w - a]):
                part[...] = INK
            for part in (out[a : h - a, a : a + z], out[a : h - a, w - a - z : w - a]):
                part[...] = INK
        outside = round(10 * unit)
        for part in (out[:outside], out[-outside:], out[:, :outside], out[:, -outside:]):
            part[...] = PAPER * 0.93
    return np.clip(out, 0.0, 1.0)
