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
STYLE = "SurfacePresentationStyle"  # there too: one of LOOKS, painted when it is missing
PAINTED, COMPETITION, ENGRAVED, WHITE_MODEL = 1, 2, 3, 4
LOOKS = {"PAINTED": PAINTED, "COMPETITION": COMPETITION, "ENGRAVED": ENGRAVED, "WHITE_MODEL": WHITE_MODEL}
NAMES = {v: k for k, v in LOOKS.items()}
PAPER = np.array((1.0, 1.0, 1.0), np.float32)
HAZE = np.array((0.945, 0.948, 0.935), np.float32)
SKY = np.array((0.74, 0.835, 0.89), np.float32), np.array((0.985, 0.968, 0.935), np.float32)  # above, at the horizon
CUT = (0.23, 0.225, 0.22)
BOARD_CUT = (0.07, 0.07, 0.075)  # competition: the cut is black, the earth a pale grey
BOARD_EARTH = (0.60, 0.60, 0.585, 1.0)
BOARD_HAZE = np.array((0.985, 0.988, 0.99), np.float32)
BOARD_SKY = np.array((0.845, 0.875, 0.90), np.float32), np.array((0.995, 0.995, 0.993), np.float32)
GHOST = 0.5  # how much is seen of trees and people in a competition picture: the building shows through
NEAR, FAR = 6.0, 60.0  # m behind the cut: from here it pales, and here it is as pale as it gets
MOST_HAZE = 0.62
THIN = ("IfcCurtainWall", "IfcDoor", "IfcWindow", "IfcPlate", "IfcMember")
PROJECTION_PEN = "0.45"  # opacity of the lines that are seen, not cut
JOINT_PEN = "0.28"  # and of the joints of tiles and boards

STONE = ("sten", "berg", "stone", "rock", "skiffer", "granit", "murverk")
LEAVES = ("blad", "barr", "leaf", "leaves")
GROUND = ("mossa", "gräs", "lövt", "grus", "jord", "grass", "moss", "gravel", "soil")
WATER = ("vatten", "water")
FOAM = ("fors", "foam")
PEOPLE = ("person", "people", "människ")
GLAZE = ("keramik", "ceramic", "mosaik", "mosaic", "varor", "goods", "fruit")
# How stone, ground and falling water are painted: here and in painted_view. kind: see kind_of
MATERIALS = (
    "float dice(vec3 p) { p = fract(p * 0.3183 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }"
    "float grain(vec3 p) {"
    "  vec3 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);"
    "  return mix(mix(mix(dice(i), dice(i + vec3(1,0,0)), f.x), mix(dice(i + vec3(0,1,0)), dice(i + vec3(1,1,0)), f.x), f.y),"
    "    mix(mix(dice(i + vec3(0,0,1)), dice(i + vec3(1,0,1)), f.x), mix(dice(i + vec3(0,1,1)), dice(i + vec3(1,1,1)), f.x), f.y), f.z);"
    "}"
    "vec3 material(vec3 base, float kind, vec3 at, vec3 n) {"
    "  if (kind == 1.0 && abs(n.z) > 0.9) {"  # flagstones, no two alike
    "    vec2 p = at.xy * vec2(1.25, 1.6); vec2 cell = floor(p); float first = 9.0, second = 9.0; vec2 mine = cell;"
    "    for (int i = -1; i <= 1; i++) for (int j = -1; j <= 1; j++) {"
    "      vec2 c = cell + vec2(float(i), float(j));"
    "      vec2 q = c + 0.5 + 0.7 * (vec2(dice(vec3(c, 1.0)), dice(vec3(c, 7.0))) - 0.5);"
    "      vec2 v = abs(p - q); float far_off = max(v.x, v.y) + 0.35 * min(v.x, v.y);"
    "      if (far_off < first) { second = first; first = far_off; mine = c; } else second = min(second, far_off);"
    "    }"
    "    base *= (0.88 + 0.22 * dice(vec3(mine, 3.0))) * mix(0.80, 1.0, smoothstep(0.02, 0.06, second - first)) * (0.96 + 0.08 * grain(at * 7.0));"
    "  } else if (kind == 1.0) {"  # courses of flat stones, each a little different
    "    float course = at.z * 9.0 + 0.7 * grain(at * vec3(0.8, 0.8, 0.0)); float row = floor(course);"
    "    float along = (at.x + at.y) * 1.6 + 7.0 * dice(vec3(row, 3.0, 1.0));"
    "    float stone = dice(vec3(floor(along), row, 5.0));"
    "    float gap = abs(n.z) < 0.7 ? smoothstep(0.0, 0.16, fract(course)) : 1.0;"
    "    base *= (0.80 + 0.30 * stone) * mix(0.72, 1.0, gap) * mix(vec3(1.04, 1.0, 0.94), vec3(0.97, 1.0, 1.04), dice(vec3(row, floor(along), 9.0)));"
    "  } else if (kind == 2.0) {"
    "    base *= 0.93 + 0.14 * grain(at * 2.5);"
    "  } else if (kind == 5.0) {"  # tufts, and broad patches
    "    float broad = grain(at * 0.55) * 0.6 + grain(at * 1.7) * 0.4;"
    "    base *= (0.84 + 0.20 * grain(at * 9.0) + 0.14 * grain(at * 31.0)) * mix(vec3(0.94, 1.0, 0.92), vec3(1.10, 1.03, 0.94), broad);"
    "  } else if (kind == 0.0) {"
    "    base *= 0.975 + 0.05 * grain(at * 3.0);"
    "  }"
    "  return base;"
    "}"
    "vec3 falling(vec3 at, vec3 n, float sunny) {"
    "    float wander = 0.25 * grain(vec3(at.xy * 0.8, at.z * 0.6));"  # by the place, not the face: the strands run on
    "    float strand = 0.55 * grain(vec3(at.xy * 4.5 + wander, at.z * 0.22)) + 0.45 * grain(vec3(at.xy * 17.0 + wander, at.z * 0.55));"
    "    if (abs(n.z) > 0.8) strand = 0.35 + 0.65 * grain(at * 3.5);"
    "    vec3 deep = vec3(0.47, 0.58, 0.60), white = vec3(0.97, 0.985, 0.98);"
    "    return mix(deep, white, smoothstep(0.22, 0.62, strand)) * mix(vec3(0.80, 0.85, 0.92), vec3(1.04, 1.02, 0.98), sunny);"
    "}"
    # Competition: a pale model. Only strong colours are kept, as the accent
    "vec3 board(vec3 base, float kind, vec3 at, vec3 n, float sunny) {"
    "  float high = max(base.r, max(base.g, base.b)), low = min(base.r, min(base.g, base.b));"
    "  float grey = dot(base, vec3(0.30, 0.59, 0.11));"
    "  float accent = kind == 0.0 ? smoothstep(0.42, 0.50, (high - low) / max(high, 0.01)) * smoothstep(0.12, 0.25, high) : 0.0;"
    "  vec3 c = vec3(mix(0.80, 0.985, smoothstep(0.15, 0.75, grey)));"
    "  if (kind == 7.0) accent = 1.0;"
    "  if (kind == 1.0) { float m = dot(material(vec3(1.0), 1.0, at, n), vec3(0.333)); c = vec3(0.90, 0.895, 0.88) * mix(1.0, m, 0.28); }"
    "  if (kind == 2.0) c = vec3(0.70, 0.76, 0.70) * (0.90 + 0.2 * grain(at * 2.5));"
    "  if (kind == 3.0) c = vec3(0.70, 0.81, 0.86);"
    "  if (kind == 4.0) c = mix(vec3(0.76, 0.86, 0.90), vec3(1.0), 0.25 + 0.75 * smoothstep(0.45, 0.98, falling(at, n, 1.0).r));"
    "  if (kind == 5.0) c = vec3(0.925, 0.925, 0.905);"
    "  if (kind == 6.0) return vec3(0.20, 0.22, 0.25);"
    "  c = mix(c, mix(vec3(grey), base, 1.35) * 1.1, accent);"
    "  return c * mix(vec3(0.735, 0.765, 0.81) * (0.96 + 0.08 * n.z), vec3(1.03, 1.025, 1.01), sunny);"
    "}"
)


def kind_of(name: str) -> float:
    """0 plain, 1 stone, 2 leaves, 3 water, 4 foam, 5 ground, 6 people, 7 glazed tiles, by the name of a material."""
    name = name.lower()
    for value, words in (
        (7.0, GLAZE),
        (6.0, PEOPLE),
        (5.0, GROUND),
        (4.0, FOAM),
        (3.0, WATER),
        (2.0, LEAVES),
        (1.0, STONE),
    ):
        if any(word in name for word in words):
            return value
    return 0.0


def is_shown(drawing) -> bool:
    from bonsai.bim.module.cad2 import surface_colours

    return bool(drawing and ifcopenshell.util.element.get_pset(drawing, surface_colours.PSET, SHOWN))


def look_of(drawing) -> int:
    """0: not for presentation, else PAINTED or COMPETITION."""
    from bonsai.bim.module.cad2 import surface_colours

    if not is_shown(drawing):
        return 0
    return LOOKS.get(ifcopenshell.util.element.get_pset(drawing, surface_colours.PSET, STYLE), PAINTED)


def set_shown(ifc_file, drawing, shown: bool, style: str = "PAINTED") -> None:
    import ifcopenshell.api.pset

    from bonsai.bim.module.cad2 import surface_colours

    name = surface_colours.PSET
    pset = ifcopenshell.util.element.get_pset(drawing, name)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=name)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={SHOWN: bool(shown), STYLE: style})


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
    picture: np.ndarray,
    depth: np.ndarray,
    per_pixel: float,
    from_above: bool,
    cut=None,
    near=NEAR,
    far=FAR,
    faded=True,
    look: int = PAINTED,
    open_air: bool = False,
    kinds=None,
    corners=None,
) -> np.ndarray:
    """picture: (H,W,3) 0-1. depth: (H,W) metres behind the cut, inf where there is nothing. per_pixel: metres.
    cut: (H,W) true where the cut goes through something. open_air: a competition picture with a sky, not on paper.
    kinds: for ENGRAVED, see engraving.engrave. corners: the depth without plants and people, whose leaves would
    cast a dark smudge on what is behind them."""
    if look == ENGRAVED:
        from bonsai.bim.module.cad2 import engraving

        return engraving.engrave(picture, depth, per_pixel, from_above, faded, kinds)
    out = picture.astype(np.float32).copy()
    h, w = depth.shape
    solid = np.isfinite(depth)
    depth = depth if cut is None else np.where(cut, 0.0, depth)
    if not solid.any():
        return out
    # Corners: a place is darker when what is around it lies nearer the viewer
    before = np.zeros_like(solid)  # plants and people
    level = np.where(solid, depth, float(depth[solid].max())).astype(np.float32)
    if corners is not None:
        there = np.isfinite(corners)
        before = solid & (depth < np.where(there, corners, np.inf) - 0.02)
        farthest = float(corners[there].max()) if there.any() else 0.0
        level = np.where(there, corners, farthest).astype(np.float32)
    dark = np.zeros_like(level)
    for metres, reach, strength in ((0.22, 0.5, 0.20), (1.1, 2.2, 0.24)):
        radius = max(1, round(metres / per_pixel / 2))
        behind = np.clip(level - _blur(level, radius), 0.0, reach) / reach
        dark += behind * strength
    dark *= 1.0 if look == PAINTED else 0.6
    out *= np.where(solid & ~before & (depth > 0.01), 1.0 - np.minimum(dark, 0.36), 1.0)[:, :, None]
    # The air in between
    if from_above:
        near = float(np.quantile(depth[solid], 0.02)) + 0.5  # from the highest roof or tree
        far = near + 24.0
    haze = _smooth((np.where(solid, depth, 0.0) - near) / (far - near)) * (0.35 if from_above else MOST_HAZE)
    out += ((HAZE if look == PAINTED else BOARD_HAZE) - out) * haze[:, :, None]
    if look == COMPETITION:
        down = _smooth(np.linspace(0.0, 1.45, h, dtype=np.float32))[:, None, None]
        sky = BOARD_SKY[0] + (BOARD_SKY[1] - BOARD_SKY[0]) * down if open_air else PAPER
        out = np.where(solid[:, :, None], out, sky)
    elif not from_above:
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
    return np.clip(PAPER + (out - PAPER) * _edges(h, w), 0.0, 1.0)


def _edges(h: int, w: int) -> np.ndarray:
    """How much is left of a picture that melts into the paper: 1 inside, 0 at its edges."""
    edge = max(2, round(min(h, w) * 0.07))
    across = np.minimum(np.arange(w), np.arange(w)[::-1]) / edge
    down = np.minimum(np.arange(h), np.arange(h)[::-1]) / edge
    return (_smooth(across)[None, :] * _smooth(down)[:, None]).astype(np.float32)[:, :, None]


def ghosts(finished: np.ndarray, without: np.ndarray, everything: np.ndarray, faded: bool) -> np.ndarray:
    """Trees and people (and their shadows) laid thinly over the finished picture without them, so that the building
    shows through. without, everything: the two pictures as the card drew them."""
    laid = GHOST * (everything - without)
    return np.clip(finished + (laid * _edges(*finished.shape[:2]) if faded else laid), 0.0, 1.0)


def lighten_lines(root, look: int = PAINTED) -> None:
    """The drawing's groups of lines: what is seen gets a lighter pen than what is cut."""
    from bonsai.bim.module.cad2 import engraving
    from bonsai.bim.module.cad2.layer_keys import GROUND_STEM
    from bonsai.bim.module.surface_pattern import draw as surface_patterns

    for group in root.iter("{http://www.w3.org/2000/svg}g"):
        words = (group.get("class") or "").split()
        if look == WHITE_MODEL:  # the light draws it: the lines only make the edges crisp
            town = words[0].startswith(("IfcBuildingElementProxy", "IfcGeographicElement", "IfcSite"))
            if "projection" in words:
                group.set("opacity", "0" if town or words[0] == surface_patterns.STEM else "0.22")
            elif "cut" in words and town:
                group.set("opacity", "0.12")
            elif "cut" in words and words[0].startswith((*THIN, "IfcFurn")):
                group.set("opacity", "0.4")
            continue
        if look == ENGRAVED:
            if "projection" in words or "cut" in words:
                pen = f"{group.get('style')};" if group.get("style") else ""
                group.set("style", f"{pen}stroke: {engraving.SEPIA}")
                group.set("opacity", "0.8" if "projection" in words else "1")
            continue
        if "projection" in words:
            joints = words[0] == surface_patterns.STEM
            if look == COMPETITION:  # the stone is painted: its joints as lines too would be too much
                group.set("opacity", "0" if joints else "0.3")
            else:
                group.set("opacity", JOINT_PEN if joints else PROJECTION_PEN)
        elif "cut" in words and words[0].startswith("IfcGeographicElement") and GROUND_STEM not in words[0]:
            group.set("opacity", "0.6")
        elif "cut" in words and look == COMPETITION and words[0].startswith(THIN):  # its colour is to be seen
            group.set("opacity", "0.3")
