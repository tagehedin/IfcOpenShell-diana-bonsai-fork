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
"""Read a drawing, title block or sheet SVG into flat, ordered primitives for the Sheet View (no Blender in here).

Everything comes out in paper millimetres with y DOWN, as in the SVG:
  lines   one stroke colour and pen width each, dashes already cut into pieces
  fills   triangles of one colour (areas, text outlines, the white box behind a text)
  images  a picture file and its rectangle

SVG paints in document order: a white fill hides what was drawn before it. To keep that with few GPU batches each
primitive gets a `level`: a fill goes one level above whatever lies under it, a line on the level of the highest
fill under it. Levels are drawn in order, fills before lines.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import numpy as np

SVG = "{http://www.w3.org/2000/svg}"
XLINK = "{http://www.w3.org/1999/xlink}href"
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_NUMBER = re.compile(NUMBER)
_PATH_TOKEN = re.compile(rf"[MmLlHhVvZzCcSsQqTtAa]|{NUMBER}")
_SIZES = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7}
_UNITS = {"mm": 1.0, "cm": 10.0, "in": 25.4, "pt": 25.4 / 72, "pc": 25.4 / 6, "px": 25.4 / 96, "Q": 0.25}
INHERITED = {
    "fill", "fill-rule", "fill-opacity", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity",
    "font-family", "font-size", "font-weight", "text-anchor", "dominant-baseline", "visibility", "color",
    "marker-start", "marker-mid", "marker-end",
}  # fmt: skip
OWN = {"display", "opacity", "filter"}
PRESENTATION = INHERITED | OWN
SKIPPED = {"defs", "style", "marker", "pattern", "clipPath", "mask", "symbol", "title", "desc", "metadata", "filter"}
NAMED = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255),
    "yellow": (255, 255, 0), "cyan": (0, 255, 255), "magenta": (255, 0, 255), "grey": (128, 128, 128),
    "gray": (128, 128, 128), "orange": (255, 165, 0), "lightgrey": (211, 211, 211), "lightgray": (211, 211, 211),
    "darkgrey": (169, 169, 169), "darkgray": (169, 169, 169), "silver": (192, 192, 192), "brown": (165, 42, 42),
    "purple": (128, 0, 128), "pink": (255, 192, 203),
}  # fmt: skip
CELL = 4.0  # mm, the grid that keeps track of what lies on top
Color = tuple[float, float, float, float]


def to_mm(value: str | None, default: float = 0.0) -> float:
    """A length as the sheet composer reads it: plain numbers are millimetres on the paper."""
    m = re.match(rf"\s*({NUMBER})\s*([a-zA-Z]*)", value or "")
    return float(m.group(1)) * _UNITS.get(m.group(2), 1.0) if m else default


def number(value: str | None, default: float = 0.0) -> float:
    m = _NUMBER.search(value or "")
    return float(m.group(0)) if m else default


def color(text: str | None, opacity: float = 1.0) -> Color | None:
    """None for no paint (also for a hatch reference, which the caller handles)."""
    text = (text or "").strip().lower()
    if not text or text in ("none", "transparent") or text.startswith("url("):
        return None
    rgb = NAMED.get(text)
    if rgb is None and text.startswith("#"):
        digits = text[1:]
        if len(digits) in (3, 4):
            digits = "".join(c * 2 for c in digits[:3])
        try:
            rgb = tuple(int(digits[i : i + 2], 16) for i in (0, 2, 4))
        except ValueError:
            rgb = None
    elif rgb is None and text.startswith("rgb"):
        parts = re.findall(rf"({NUMBER})(%?)", text)[:3]
        if len(parts) == 3:
            rgb = tuple(float(v) * (2.55 if pct else 1) for v, pct in parts)
    if rgb is None:
        rgb = (0, 0, 0)
    return (rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, max(0.0, min(1.0, opacity)))


def parse_transform(text: str | None) -> np.ndarray:
    m = np.eye(3)
    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        v = [float(a) for a in _NUMBER.findall(args)]
        t = np.eye(3)
        if name == "translate" and v:
            t[0, 2], t[1, 2] = v[0], v[1] if len(v) > 1 else 0.0
        elif name == "scale" and v:
            t[0, 0], t[1, 1] = v[0], v[1] if len(v) > 1 else v[0]
        elif name == "rotate" and v:
            c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = (v[1], v[2]) if len(v) >= 3 else (0.0, 0.0)
            t = np.array([[c, -s, x - c * x + s * y], [s, c, y - s * x - c * y], [0, 0, 1]])
        elif name == "matrix" and len(v) == 6:
            t = np.array([[v[0], v[2], v[4]], [v[1], v[3], v[5]], [0, 0, 1]])
        elif name in ("skewX", "skewY") and v:
            t[(0, 1) if name == "skewX" else (1, 0)] = math.tan(math.radians(v[0]))
        m = m @ t
    return m


def _arc(p0, rx, ry, turn, large, sweep, p1) -> list[tuple[float, float]]:
    """SVG elliptical arc -> points after p0 (SVG spec appendix B.2.4)."""
    if not rx or not ry or p0 == p1:
        return [p1]
    rx, ry = abs(rx), abs(ry)
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    dx, dy = (p0[0] - p1[0]) / 2, (p0[1] - p1[1]) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    over = (x / rx) ** 2 + (y / ry) ** 2
    if over > 1:
        rx, ry = rx * math.sqrt(over), ry * math.sqrt(over)
    below = (rx * y) ** 2 + (ry * x) ** 2
    k = math.sqrt(max(0.0, ((rx * ry) ** 2 - below) / below)) if below else 0.0
    if large == sweep:
        k = -k
    cx, cy = k * rx * y / ry, -k * ry * x / rx
    a0 = math.atan2((y - cy) / ry, (x - cx) / rx)
    a1 = math.atan2((-y - cy) / ry, (-x - cx) / rx)
    da = a1 - a0
    if sweep and da < 0:
        da += 2 * math.pi
    elif not sweep and da > 0:
        da -= 2 * math.pi
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    n = max(2, math.ceil(abs(da) / math.radians(7.5)))
    out = []
    for i in range(1, n):
        a = a0 + da * i / n
        px, py = cx + rx * math.cos(a), cy + ry * math.sin(a)
        out.append((c * px - s * py + mx, s * px + c * py + my))
    return [*out, p1]


def _bezier(points, n: int = 10) -> list[tuple[float, float]]:
    t = np.linspace(0, 1, n + 1)[1:, None]
    p = np.asarray(points, float)
    while len(p) > 1 and p.ndim == 2:
        p = p[None].repeat(n, 0)
    while p.shape[1] > 1:
        p = p[:, :-1] * (1 - t[:, None]) + p[:, 1:] * t[:, None]
    return [tuple(q) for q in p[:, 0]]


def parse_path(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    """Path data -> [(points, closed)], curves as short chords."""
    # The linework of a big drawing is a couple of hundred thousand "Mx,y Lx,y": skip the full parser for those.
    tokens = _PATH_TOKEN.findall(d)
    if len(tokens) == 6 and tokens[0] == "M" and tokens[3] == "L":
        return [([(float(tokens[1]), float(tokens[2])), (float(tokens[4]), float(tokens[5]))], False)]
    out: list[tuple[list[tuple[float, float]], bool]] = []
    cur: list[tuple[float, float]] = []
    p = start = (0.0, 0.0)
    control = None
    cmd = before = ""
    i = 0
    while i < len(tokens):
        if tokens[i].isalpha():
            cmd = tokens[i]
            i += 1
            if cmd in "Zz":
                if len(cur) > 1:
                    out.append((cur, True))
                cur, p, before = [], start, "Z"
                continue
        up = cmd.upper()
        n = _SIZES.get(up)
        if not n or i + n > len(tokens):
            break
        try:
            v = [float(t) for t in tokens[i : i + n]]
        except ValueError:
            break
        i += n
        if cmd.islower():
            if up == "H":
                v[0] += p[0]
            elif up == "V":
                v[0] += p[1]
            elif up == "A":
                v[5], v[6] = v[5] + p[0], v[6] + p[1]
            else:
                v = [a + p[k % 2] for k, a in enumerate(v)]
        if up == "M":
            if len(cur) > 1:
                out.append((cur, False))
            p = start = (v[0], v[1])
            cur, before, cmd = [p], "M", "l" if cmd == "m" else "L"
            continue
        if not cur:
            cur = [p]
        end = (v[0], p[1]) if up == "H" else (p[0], v[0]) if up == "V" else (v[-2], v[-1])
        if up in "LHV":
            cur.append(end)
        elif up == "A":
            cur += _arc(p, v[0], v[1], v[2], bool(v[3]), bool(v[4]), end)
        else:
            mirrored = (2 * p[0] - control[0], 2 * p[1] - control[1]) if control else p
            if up == "C":
                c1, control = (v[0], v[1]), (v[2], v[3])
            elif up == "S":
                c1, control = mirrored if before in "CS" else p, (v[0], v[1])
            elif up == "Q":
                c1, control = None, (v[0], v[1])
            else:
                c1, control = None, mirrored if before in "QT" else p
            cur += _bezier([p, c1, control, end] if c1 else [p, control, end])
        p, before = end, up
    if len(cur) > 1:
        out.append((cur, False))
    return out


# --- styles -------------------------------------------------------------------------------------------------


def declarations(text: str | None) -> dict[str, tuple[str, bool]]:
    out = {}
    for part in (text or "").split(";"):
        name, colon, value = part.partition(":")
        name = name.strip().lower()
        if not colon:
            continue
        value = value.strip()
        important = value.endswith("!important")
        value = value.removesuffix("!important").strip().strip("'\"") if name != "font-family" else value
        if name == "marker":
            out.update({k: (value, important) for k in ("marker-start", "marker-mid", "marker-end")})
        elif name in PRESENTATION:
            out[name] = (value, important)
    return out


class Stylesheet:
    """The part of CSS drawings use: tag, .class and #id selectors, combined, inside each other (a b, a > b)."""

    def __init__(self, css: str):
        self.rules: list[tuple[tuple, list, dict]] = []
        self.has_ancestors = False
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for order, (selectors, body) in enumerate(re.findall(r"([^{}]+)\{([^{}]*)\}", css)):
            found = declarations(body)
            if not found or selectors.strip().startswith("@"):
                continue
            for selector in selectors.split(","):
                if ":" in selector or "[" in selector:
                    continue
                parts = []
                for word in re.sub(r"\s*>\s*", " >", selector.strip()).split():
                    direct = word.startswith(">")
                    word = word.lstrip(">")
                    tag = re.match(r"[\w-]+", word)
                    parts.append(
                        (
                            direct,
                            tag.group(0) if tag else "",
                            frozenset(re.findall(r"\.([\w-]+)", word)),
                            (re.findall(r"#([\w-]+)", word) or [""])[0],
                        )
                    )
                if parts:
                    self.has_ancestors |= len(parts) > 1
                    weight = (
                        sum(bool(p[3]) for p in parts),
                        sum(len(p[2]) for p in parts),
                        sum(bool(p[1]) for p in parts),
                    )
                    self.rules.append(((*weight, order), parts, found))
        self.rules.sort(key=lambda r: r[0])
        self._cache: dict = {}

    @staticmethod
    def _fits(part, who) -> bool:
        return (not part[1] or part[1] == who[0]) and part[2] <= who[1] and (not part[3] or part[3] == who[2])

    def _matches(self, parts, chain) -> bool:
        if not self._fits(parts[-1], chain[-1]):
            return False
        at = len(chain) - 2
        for k in range(len(parts) - 2, -1, -1):
            if parts[k + 1][0]:  # a > b: only the parent will do
                if at < 0 or not self._fits(parts[k], chain[at]):
                    return False
            else:
                while at >= 0 and not self._fits(parts[k], chain[at]):
                    at -= 1
                if at < 0:
                    return False
            at -= 1
        return True

    def match(self, chain: tuple) -> dict[str, tuple[str, bool]]:
        key = chain if self.has_ancestors else chain[-1]
        found = self._cache.get(key)
        if found is None:
            found = {}
            for _weight, parts, decl in self.rules:
                if self._matches(parts, chain):
                    for name, (value, important) in decl.items():
                        if important or not found.get(name, ("", False))[1]:
                            found[name] = (value, important)
            self._cache[key] = found
        return found


# --- fonts ----------------------------------------------------------------------------------------------------


class Font:
    """Outlines of one TrueType font, triangulated once per character. tessellate(rings) -> triangles."""

    def __init__(self, path: str, tessellate):
        from fontTools.ttLib import TTFont

        self.path = path
        font = TTFont(path, fontNumber=0, lazy=True)
        self.glyphs = font.getGlyphSet()
        self.cmap = font.getBestCmap() or {}
        self.em = font["head"].unitsPerEm
        os2 = font["OS/2"] if "OS/2" in font else None
        self.x_height = getattr(os2, "sxHeight", 0) or self.em * 0.5
        self.ascent = font["hhea"].ascent
        self.descent = font["hhea"].descent
        self.tessellate = tessellate
        self.fallbacks = lambda: ()  # fonts to ask for a character this one lacks, as a browser does
        self._cache: dict[str, tuple[np.ndarray, float]] = {}

    def glyph(self, char: str) -> tuple[np.ndarray, float]:
        """(triangle corners (n, 2) in em with y UP, advance in em)"""
        if char in self._cache:
            return self._cache[char]
        if ord(char) not in self.cmap:
            for other in self.fallbacks():
                if other is not self and ord(char) in other.cmap:
                    self._cache[char] = other.glyph(char)
                    return self._cache[char]
        from fontTools.pens.recordingPen import DecomposingRecordingPen

        glyph = self.glyphs[self.cmap.get(ord(char), ".notdef")]
        pen = DecomposingRecordingPen(self.glyphs)
        glyph.draw(pen)
        rings, cur = [], []
        for op, pts in pen.value:
            if op == "moveTo":
                cur = [pts[0]]
            elif op == "lineTo":
                cur.append(pts[0])
            elif op == "curveTo":
                cur += _bezier([cur[-1], *pts], 5)
            elif op == "qCurveTo":
                off, end = list(pts[:-1]), pts[-1]
                if end is None:  # a closed curve without a point on it
                    end = ((off[0][0] + off[-1][0]) / 2, (off[0][1] + off[-1][1]) / 2)
                    cur = [end]
                for k, c in enumerate(off):
                    to = end if k == len(off) - 1 else ((c[0] + off[k + 1][0]) / 2, (c[1] + off[k + 1][1]) / 2)
                    cur += _bezier([cur[-1], c, to], 4)
            elif op in ("closePath", "endPath") and len(cur) > 2:
                rings.append(np.asarray(cur, float) / self.em)
                cur = []
        found = (self.tessellate(rings) if rings else np.zeros((0, 2)), glyph.width / self.em)
        self._cache[char] = found
        return found

    def layout(self, text: str) -> tuple[np.ndarray, float]:
        parts, x = [], 0.0
        for char in text:
            tri, advance = self.glyph(char)
            if len(tri):
                parts.append(tri + (x, 0.0))
            x += advance
        return (np.concatenate(parts) if parts else np.zeros((0, 2))), x


# --- the scene ------------------------------------------------------------------------------------------------


@dataclass
class Scene:
    width: float = 0.0
    height: float = 0.0
    # level -> {(colour, pen width mm): [segments (n, 2, 2)]} and level -> [(colour, triangle corners (n, 2))]
    lines: dict[int, dict[tuple[Color, float], list]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(list))
    )
    fills: dict[int, list] = field(default_factory=lambda: defaultdict(list))
    # level -> [(colour, letter height mm, triangle corners, the box the text fills)]
    texts: dict[int, list] = field(default_factory=lambda: defaultdict(list))
    images: list[tuple[str, tuple[float, float, float, float]]] = field(default_factory=list)
    notes: dict[str, int] = field(default_factory=lambda: defaultdict(int))  # what could not be shown faithfully

    @property
    def n_segments(self) -> int:
        return sum(len(s) for level in self.lines.values() for parts in level.values() for s in parts)


def clip_segments(seg: np.ndarray, width: float, height: float) -> np.ndarray:
    """Segments (n, 2, 2) cut at the paper rectangle, as the composer's clip path does."""
    if not len(seg):
        return seg
    inside = (seg >= 0).all((1, 2)) & (seg[..., 0] <= width).all(1) & (seg[..., 1] <= height).all(1)
    if inside.all():
        return seg
    a, d = seg[:, 0], seg[:, 1] - seg[:, 0]
    t0, t1 = np.zeros(len(seg)), np.ones(len(seg))
    ok = np.ones(len(seg), bool)
    for axis, limit in ((0, width), (1, height)):
        for p, q in ((-d[:, axis], a[:, axis]), (d[:, axis], limit - a[:, axis])):
            flat = p == 0
            ok &= ~(flat & (q < 0))
            r = np.divide(q, p, out=np.zeros(len(seg)), where=~flat)
            t0 = np.where(~flat & (p < 0), np.maximum(t0, r), t0)
            t1 = np.where(~flat & (p > 0), np.minimum(t1, r), t1)
    ok &= t1 > t0
    return np.stack([a + d * t0[:, None], a + d * t1[:, None]], 1)[ok]


def dash(points: np.ndarray, pattern: list[float]) -> np.ndarray:
    """A polyline cut into the dashes of `pattern` (mm), running on round corners -> segments."""
    pattern = pattern * 2 if len(pattern) % 2 else pattern
    total = sum(pattern)
    lengths = np.hypot(*(points[1:] - points[:-1]).T)
    run = np.concatenate([[0.0], np.cumsum(lengths)])
    if total <= 1e-6 or run[-1] / total > 20000:
        return np.stack([points[:-1], points[1:]], 1)
    starts, at = [], 0.0
    for k, length in enumerate(pattern):
        if k % 2 == 0:
            starts.append((at, at + length))
        at += length
    rounds = np.arange(math.ceil(run[-1] / total))[:, None] * total
    spans = np.concatenate([rounds + s for s in starts])
    out = []
    for i in range(len(points) - 1):
        if lengths[i] <= 0:
            continue
        lo, hi = np.maximum(spans[:, 0], run[i]), np.minimum(spans[:, 1], run[i + 1])
        keep = hi >= lo
        t = (np.stack([lo[keep], hi[keep]], 1) - run[i]) / lengths[i]
        out.append(points[i] + t[..., None] * (points[i + 1] - points[i]))
    return np.concatenate(out) if out else np.zeros((0, 2, 2))


class Reader:
    def __init__(self, root: ET.Element, folder: str, font_for, tessellate):
        """font_for(css font-family) -> Font or None; tessellate(rings) -> (n, 2) triangle corners."""
        self.root, self.folder, self.font_for, self.tessellate = root, folder, font_for, tessellate
        self.ids = {e.get("id"): e for e in root.iter() if e.get("id")}
        self.css = Stylesheet("\n".join(s.text or "" for s in root.iter(f"{SVG}style")))
        self.scene = Scene(to_mm(root.get("width")), to_mm(root.get("height")))
        shape = (int(self.scene.height / CELL) + 2, int(self.scene.width / CELL) + 2)
        self.top_fill = np.zeros(shape, np.int32)  # highest fill per cell
        self.top_any = np.full(shape, -1, np.int32)  # highest anything per cell
        self.any_fill = False
        self._pending: dict[tuple[Color, float], list] = defaultdict(list)

    def read(self) -> Scene:
        base = {"fill": "black", "stroke": "none", "stroke-width": "1", "font-size": "16"}
        # The composer drops the drawing's own viewBox, so its numbers are millimetres on the sheet.
        self._children(self.root, np.eye(3), base, (("svg", frozenset(), ""),))
        self._flush()
        return self.scene

    # styles ..........................................................................

    def _style(self, el, tag, parent: dict, chain: tuple) -> tuple[dict, tuple]:
        who = (tag, frozenset((el.get("class") or "").split()), el.get("id") or "")
        chain = (*chain, who)
        own: dict[str, tuple[str, bool]] = {}
        for name in PRESENTATION:
            value = el.get(name)
            if value is not None:
                own[name] = (value, False)
        own.update(self.css.match(chain))
        for name, (value, important) in declarations(el.get("style")).items():
            if important or not own.get(name, ("", False))[1]:
                own[name] = (value, important)
        style = {k: v for k, v in parent.items() if k in INHERITED}
        style["_opacity"] = parent.get("_opacity", 1.0)
        for name, (value, _important) in own.items():
            if value != "inherit":
                style[name] = value
        if "opacity" in style:
            style["_opacity"] *= number(style["opacity"], 1.0)
        return style, chain

    @staticmethod
    def _paint(style: dict, kind: str) -> Color | None:
        value = style.get(kind)
        if value == "currentColor":
            value = style.get("color", "black")
        return color(value, style["_opacity"] * number(style.get(f"{kind}-opacity"), 1.0))

    # the walk ........................................................................

    def _children(self, el, m, style, chain, in_marker=False) -> None:
        for child in el:
            if isinstance(child.tag, str):
                self._walk(child, m, style, chain, in_marker)

    def _walk(self, el, m, parent, chain, in_marker=False) -> None:
        tag = el.tag.replace(SVG, "")
        if tag in SKIPPED or "}" in tag:
            return
        style, chain = self._style(el, tag, parent, chain)
        if style.get("display") == "none":
            return
        if transform := el.get("transform"):
            m = m @ parse_transform(transform)
        if tag in ("g", "a", "svg"):
            self._children(el, m, style, chain, in_marker)
        elif tag == "use":
            ref = self.ids.get((el.get(XLINK) or el.get("href") or "").lstrip("#"))
            if ref is None or len(chain) > 40:
                return
            t = np.eye(3)
            t[0, 2], t[1, 2] = number(el.get("x")), number(el.get("y"))
            if ref.tag == f"{SVG}symbol":
                style, chain = self._style(ref, "symbol", style, chain)
                self._children(ref, m @ t, style, chain, in_marker)
            else:
                self._walk(ref, m @ t, style, chain, in_marker)
        elif style.get("visibility") == "hidden":
            return
        elif tag == "text":
            self._text(el, m, style, chain)
        elif tag == "image":
            self._image(el, m)
        else:
            polys = self._shape(el, tag)
            if polys:
                self._draw(polys, m, style, in_marker)

    @staticmethod
    def _shape(el, tag) -> list[tuple[list, bool]]:
        get = lambda name, default=0.0: number(el.get(name), default)
        if tag == "path":
            return parse_path(el.get("d", ""))
        if tag == "line":
            return [([(get("x1"), get("y1")), (get("x2"), get("y2"))], False)]
        if tag in ("polyline", "polygon"):
            v = [float(n) for n in _NUMBER.findall(el.get("points", ""))]
            return [(list(zip(v[0::2], v[1::2])), tag == "polygon")] if len(v) >= 4 else []
        if tag == "rect":
            x, y, w, h = get("x"), get("y"), get("width"), get("height")
            if w <= 0 or h <= 0:
                return []
            rx, ry = get("rx", get("ry")), get("ry", get("rx"))
            rx, ry = min(rx, w / 2), min(ry, h / 2)
            if not rx or not ry:
                return [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
            d = (
                f"M{x + rx} {y} H{x + w - rx} A{rx} {ry} 0 0 1 {x + w} {y + ry} V{y + h - ry} "
                f"A{rx} {ry} 0 0 1 {x + w - rx} {y + h} H{x + rx} A{rx} {ry} 0 0 1 {x} {y + h - ry} V{y + ry} "
                f"A{rx} {ry} 0 0 1 {x + rx} {y} Z"
            )
            return parse_path(d)
        if tag in ("circle", "ellipse"):
            rx, ry = (get("r"), get("r")) if tag == "circle" else (get("rx"), get("ry"))
            if rx <= 0 or ry <= 0:
                return []
            a = np.linspace(0, 2 * math.pi, 49)[:-1]
            return [(list(zip(get("cx") + rx * np.cos(a), get("cy") + ry * np.sin(a))), True)]
        return []

    def _draw(self, polys, m, style, in_marker) -> None:
        moved = [(np.asarray(p, float) @ m[:2, :2].T + m[:2, 2], closed) for p, closed in polys]
        scale = math.sqrt(abs(m[0, 0] * m[1, 1] - m[0, 1] * m[1, 0]))
        areas = [p for p, _closed in moved if len(p) > 2]
        if areas:
            fill = self._paint(style, "fill")
            hatch = re.search(r"url\(['\"]?#([\w-]+)", style.get("fill") or "")
            if fill or hatch:
                self._fill(areas, fill, hatch.group(1) if hatch else None, m, style.get("fill-rule") == "evenodd")
        stroke = self._paint(style, "stroke")
        width = number(style.get("stroke-width"), 1.0)
        if stroke and stroke[3] > 0 and width > 0:
            text = style.get("stroke-dasharray") or "none"
            pattern = [] if text == "none" else [abs(float(v)) * scale for v in _NUMBER.findall(text)]
            for p, closed in moved:
                if closed:
                    p = np.concatenate([p, p[:1]])
                self._stroke(dash(p, pattern) if pattern else np.stack([p[:-1], p[1:]], 1), stroke, width * scale)
        if not in_marker:
            for (p, closed), (raw, _c) in zip(moved, polys):
                self._markers(raw, closed, m, style, width)

    def _markers(self, raw, closed, m, style, width) -> None:
        names = {k: style.get(f"marker-{k}") for k in ("start", "mid", "end")}
        if not any(v and v != "none" for v in names.values()) or len(raw) < 2:
            return
        points = [*raw, raw[0]] if closed else raw
        for where, value in names.items():
            found = re.search(r"#([\w-]+)", value or "")
            marker = self.ids.get(found.group(1)) if found else None
            if marker is None:
                continue
            last = len(points) - 1
            for i in {"start": [0], "end": [last], "mid": range(1, last)}[where]:
                a, b = points[max(0, i - 1)], points[min(last, i + 1)]
                orient = marker.get("orient", "0")
                angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) if "auto" in orient else number(orient)
                if orient == "auto-start-reverse" and where == "start":
                    angle += 180
                size = 1.0 if marker.get("markerUnits") == "userSpaceOnUse" else width
                box = [float(v) for v in _NUMBER.findall(marker.get("viewBox", ""))]
                if len(box) == 4 and box[2] and box[3]:
                    size *= min(
                        number(marker.get("markerWidth"), 3) / box[2], number(marker.get("markerHeight"), 3) / box[3]
                    )
                local = parse_transform(
                    f"translate({points[i][0]} {points[i][1]}) rotate({angle}) scale({size}) "
                    f"translate({-number(marker.get('refX'))} {-number(marker.get('refY'))})"
                )
                # a marker takes its style from where it is defined, not from the line it sits on
                base = {"fill": "black", "stroke": "none", "stroke-width": "1", "font-size": "16"}
                style2, chain = self._style(marker, "marker", base, (("svg", frozenset(), ""),))
                self._children(marker, m @ local, style2, chain, in_marker=True)

    # text and pictures ...............................................................

    def _text(self, el, m, style, chain) -> None:
        """Runs of text. A tspan with x, y or dy moves the pen; one without carries on where the last ended."""
        runs: list[list] = []  # [x, y, starts a new chunk, text, style]
        pen = [number(el.get("x")), number(el.get("y")) + self._em(el.get("dy"), style)]
        pen[0] += self._em(el.get("dx"), style)

        def collect(node, node_style, node_chain, fresh, keep):
            if node.text and (text := self._clean(node.text, keep)):
                runs.append([*pen, fresh, text, node_style])
                fresh = False
            for child in node:
                if not isinstance(child.tag, str):
                    continue
                tag = child.tag.replace(SVG, "")
                if tag in ("tspan", "a"):
                    child_style, child_chain = self._style(child, tag, node_style, node_chain)
                    moves = [child.get(k) for k in ("x", "y", "dx", "dy")]
                    if moves[0] is not None:
                        pen[0] = number(moves[0])
                    if moves[1] is not None:
                        pen[1] = number(moves[1])
                    pen[0] += self._em(moves[2], child_style)
                    pen[1] += self._em(moves[3], child_style)
                    if child_style.get("display") != "none":
                        collect(
                            child, child_style, child_chain, fresh or moves[0] is not None or moves[1] is not None, keep
                        )
                        fresh = False
                if child.tail and child.tail.strip():
                    runs.append([*pen, False, self._clean(child.tail, keep), node_style])

        keep = el.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
        collect(el, style, chain, True, keep)
        chunks: list[list] = []
        for run in runs:
            if run[2] or not chunks:
                chunks.append([])
            chunks[-1].append(run)
        for chunk in chunks:
            laid, x = [], 0.0
            for _x, y, _fresh, text, run_style in chunk:
                font = self.font_for(self._family(run_style))
                size = number(run_style.get("font-size"), 16.0)
                if font is None or size <= 0:
                    self.scene.notes["text without a font"] += 1
                    continue
                tri, advance = font.layout(text)
                shift = {"middle": font.x_height / 2, "central": (font.ascent + font.descent) / 2,
                         "hanging": font.ascent * 0.8, "text-before-edge": font.ascent,
                         "text-after-edge": font.descent}.get(run_style.get("dominant-baseline") or "", 0) / font.em  # fmt: skip
                laid.append((tri, x, y, size, shift, run_style, font, text))
                x += advance * size
            anchor = chunk[0][4].get("text-anchor")
            start = chunk[0][0] - (x / 2 if anchor == "middle" else x if anchor == "end" else 0.0)
            if style.get("filter", "none") != "none" and laid:  # Bonsai's white box behind a text
                _tri, _x, y, size, shift, _style, font, _text = laid[0]
                top, low = y - (font.ascent / font.em - shift) * size, y - (font.descent / font.em - shift) * size
                box = np.array(
                    [(start, top), (start + x, top), (start + x, low), (start, top), (start + x, low), (start, low)]
                )
                self._triangles(box @ m[:2, :2].T + m[:2, 2], (1.0, 1.0, 1.0, 1.0))
            for tri, at, y, size, shift, run_style, font, text in laid:
                paint = self._paint(run_style, "fill")
                if paint and len(tri) and not self._write(text, font, start + at, y + shift * size, size, paint, m):
                    flat = np.stack([tri[:, 0] * size + start + at, y - (tri[:, 1] - shift) * size], 1)
                    lo, hi = flat.min(0), flat.max(0)
                    bar = np.array([lo, (hi[0], lo[1]), hi, lo, hi, (lo[0], hi[1])])
                    scale = math.sqrt(abs(np.linalg.det(m[:2, :2])))
                    self._triangles(flat @ m[:2, :2].T + m[:2, 2], paint, (size * scale, bar @ m[:2, :2].T + m[:2, 2]))

    @staticmethod
    def _family(style: dict) -> str:
        """Bold letters are a font of their own."""
        css = style.get("font-family") or ""
        first = css.split(",")[0].strip().strip("'\"")
        weight = style.get("font-weight") or ""
        if not (weight in ("bold", "bolder") or number(weight) >= 600) or not first or first.endswith("Bold"):
            return css
        return f"'{first} Bold', {css}"

    def _write(self, text, font, x, baseline, size, paint, m) -> bool:
        """For a reader that can write text as text (the PDF). False: draw the letters' outlines."""
        return False

    @staticmethod
    def _clean(text: str, keep: bool) -> str:
        if keep:
            return re.sub(r"[\n\r\t]", " ", text)
        text = re.sub(r"\s+", " ", text)
        return text if text.strip() else ""

    @staticmethod
    def _em(value: str | None, style: dict) -> float:
        v = number(value)
        return v * number(style.get("font-size"), 16.0) if value and value.strip().endswith("em") else v

    def _image(self, el, m) -> None:
        href = unquote(el.get(XLINK) or el.get("href") or "")
        if not href or href.startswith("data:"):
            self.scene.notes["embedded picture"] += 1
            return
        path = Path(self.folder) / href.replace("\\", "/")
        x, y, w, h = (number(el.get(k)) for k in ("x", "y", "width", "height"))
        (x0, y0), (x1, y1) = np.array([(x, y), (x + w, y + h)]) @ m[:2, :2].T + m[:2, 2]
        if path.is_file():
            self.scene.images.append((str(path), (x0, y0, x1, y1)))
        else:
            self.scene.notes["missing picture"] += 1

    # collecting ......................................................................

    def _stroke(self, seg: np.ndarray, paint: Color, width: float) -> None:
        seg = clip_segments(seg, self.scene.width, self.scene.height)
        if not len(seg):
            return
        key = (paint, round(width, 3))
        if not self.any_fill:  # nothing can be under it yet
            self._pending[key].append(seg)
            return
        window = self._window(seg.reshape(-1, 2))
        level = int(self.top_fill[window].max())
        self.scene.lines[level][key].append(seg)
        np.maximum(self.top_any[window], level, out=self.top_any[window])

    def _flush(self) -> None:
        """Lines drawn before the first fill: all on level 0, marked in the grid in one go."""
        for key, parts in self._pending.items():
            seg = np.concatenate(parts)
            self.scene.lines[0][key].append(seg)
            if not self.any_fill:
                steps = np.linspace(0, 1, 2 + int(np.abs(seg[:, 1] - seg[:, 0]).max(initial=0) / CELL))
                if len(seg) * len(steps) > 4_000_000:
                    self.top_any[:] = 0
                    continue
                p = seg[:, 0, None] + (seg[:, 1] - seg[:, 0])[:, None] * steps[None, :, None]
                ij = (p.reshape(-1, 2) / CELL).astype(int)
                self.top_any[
                    ij[:, 1].clip(0, self.top_any.shape[0] - 1), ij[:, 0].clip(0, self.top_any.shape[1] - 1)
                ] = 0
        self._pending.clear()

    def _window(self, p: np.ndarray):
        lo, hi = p.min(0) / CELL, p.max(0) / CELL
        rows, cols = self.top_any.shape
        r0, c0 = min(max(int(lo[1]), 0), rows - 1), min(max(int(lo[0]), 0), cols - 1)
        return slice(r0, max(r0, min(int(hi[1]), rows - 1)) + 1), slice(c0, max(c0, min(int(hi[0]), cols - 1)) + 1)

    def _triangles(self, corners: np.ndarray, paint: Color, text: tuple | None = None) -> None:
        lo, hi = corners.min(0), corners.max(0)
        if hi[0] < 0 or hi[1] < 0 or lo[0] > self.scene.width or lo[1] > self.scene.height:
            return
        if not self.any_fill:
            self._flush()
            self.any_fill = True
        window = self._window(corners)
        level = int(self.top_any[window].max()) + 1
        if text:
            self.scene.texts[level].append((paint, text[0], corners, text[1]))
        else:
            self.scene.fills[level].append((paint, corners))
        self.top_any[window] = level
        self.top_fill[window] = level

    def _fill(self, rings, paint, hatch, m, evenodd) -> None:
        if hatch:
            self._hatch(rings, hatch)
            return
        if paint[3] <= 0:
            return
        tri = self.tessellate(rings)
        if len(tri):
            self._triangles(tri, paint)

    def _hatch(self, rings, name: str) -> None:
        """A <pattern>: its background, then its lines repeated and cut at the area's edge."""
        pattern = self.ids.get(name)
        tri = self.tessellate(rings)
        if pattern is None or not len(tri):
            self.scene.notes["missing hatch"] += 1
            return
        w, h = number(pattern.get("width")), number(pattern.get("height"))
        tile = Reader.__new__(Reader)
        tile.__dict__.update(self.__dict__)
        tile.scene = Scene(1e9, 1e9)
        tile.top_fill, tile.top_any = np.zeros((1, 1), np.int32), np.full((1, 1), -1, np.int32)
        tile.any_fill, tile._pending = False, defaultdict(list)
        tile._stroke = lambda seg, paint, width: tile._pending[(paint, round(width, 3))].append(seg)  # no clipping
        base = {"fill": "black", "stroke": "none", "stroke-width": "1", "font-size": "16"}
        style, chain = self._style(pattern, "pattern", base, (("svg", frozenset(), ""),))
        tile._children(pattern, np.eye(3), style, chain)
        solid = next((paint for level in sorted(tile.scene.fills) for paint, _t in tile.scene.fills[level]), None)
        self._triangles(tri, solid if solid and solid[:3] == (1.0, 1.0, 1.0) else (1.0, 1.0, 1.0, 1.0))
        lines = {k: np.concatenate(v) for k, v in tile._pending.items()}
        for level in tile.scene.lines.values():
            for k, v in level.items():
                lines[k] = np.concatenate([lines[k], *v]) if k in lines else np.concatenate(v)
        if w <= 0 or h <= 0 or not lines:
            return
        import shapely

        area = shapely.Polygon()
        for ring in rings:  # holes: what lies inside an outline is cut out again
            area = area.symmetric_difference(shapely.make_valid(shapely.Polygon(ring)))
        turn = parse_transform(pattern.get("patternTransform"))
        back = np.linalg.inv(turn)
        local = np.concatenate(rings) @ back[:2, :2].T + back[:2, 2]
        i0, j0 = np.floor(local.min(0) / (w, h)).astype(int) - 1
        i1, j1 = np.ceil(local.max(0) / (w, h)).astype(int) + 1
        if (i1 - i0) * (j1 - j0) > 60_000:
            self.scene.notes["hatch too dense to show"] += 1
            return
        steps = np.stack(np.meshgrid(np.arange(i0, i1) * w, np.arange(j0, j1) * h), -1).reshape(-1, 1, 1, 2)
        shapely.prepare(area)
        for (paint, width), seg in lines.items():
            seg = (seg[None] + steps).reshape(-1, 2, 2) @ turn[:2, :2].T + turn[:2, 2]
            cut = shapely.intersection(shapely.linestrings(seg), area)
            parts = shapely.get_parts(cut)
            parts = parts[(shapely.get_type_id(parts) == 1) & (shapely.get_num_points(parts) == 2)]
            if len(parts):
                self._stroke(shapely.get_coordinates(parts).reshape(-1, 2, 2), paint, width)


def read_svg(text: str, folder: str, font_for, tessellate) -> Scene:
    return Reader(ET.fromstring(text), folder, font_for, tessellate).read()
