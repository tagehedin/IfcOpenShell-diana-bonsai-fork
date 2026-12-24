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
"""Sheet SVG -> PDF without a browser or any other program (diana-bonsai-fork).

Uses the reader of the Sheet View, so the PDF shows what the Sheet View shows, but writes everything in document order
as real PDF content: lines with their pen widths and dashes, filled areas, hatches, text as text (searchable, the
fonts embedded, only the letters used) and pictures in their full resolution. Exact scale: 1 mm on the sheet is 1 mm.
"""

from __future__ import annotations

import base64
import io
import logging
import math
import re
import zlib
from pathlib import Path
from urllib.parse import unquote

import numpy as np

from bonsai.bim.module.sheet_view import svg_scene
from bonsai.bim.module.sheet_view.svg_scene import SVG, XLINK, number, parse_transform

PT = 72 / 25.4


def _n(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _text_string(text: str) -> bytes:
    return b"<" + (b"\xfe\xff" + text.encode("utf-16-be")).hex().encode() + b">"


class Document:
    """Collects the pages and what they share: fonts, pictures, transparency."""

    def __init__(self, title: str = ""):
        self.title = title
        self.objects: list[bytes | None] = []
        self.pages: list[tuple[float, float, bytes]] = []
        self.fonts: dict[str, tuple[str, set[str], svg_scene.Font]] = {}  # path -> name, letters used
        self.images: dict[str, tuple[str, int, int, int]] = {}  # key -> name, object, width, height
        self.states: dict[float, str] = {}

    # objects

    def _add(self, body: bytes) -> int:
        self.objects.append(body)
        return len(self.objects)

    def _stream(self, dictionary: str, data: bytes, pack: bool = True) -> int:
        if pack:
            data, dictionary = zlib.compress(data, 6), dictionary + " /Filter /FlateDecode"
        return self._add(f"<< {dictionary} /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream")

    # shared resources

    def font(self, font: svg_scene.Font, text: str) -> str:
        name, letters, _font = self.fonts.setdefault(font.path, (f"F{len(self.fonts) + 1}", set(), font))
        letters.update(text)
        return name

    def state(self, opacity: float) -> str:
        return self.states.setdefault(round(opacity, 3), f"G{len(self.states) + 1}")

    def image(self, key: str, data: bytes) -> tuple[str, int, int] | None:
        if key not in self.images:
            found = self._image(data)
            if found is None:
                return None
            self.images[key] = (f"I{len(self.images) + 1}", *found)
        name, _object, width, height = self.images[key]
        return name, width, height

    def _image(self, data: bytes) -> tuple[int, int, int] | None:
        from PIL import Image

        try:
            with Image.open(io.BytesIO(data)) as picture:
                width, height = picture.size
                head = f"/Type /XObject /Subtype /Image /Width {width} /Height {height} /BitsPerComponent 8"
                turned = picture.getexif().get(0x0112, 1) != 1
                if picture.format == "JPEG" and picture.mode in ("RGB", "L") and not turned:
                    space = "/DeviceRGB" if picture.mode == "RGB" else "/DeviceGray"
                    # The file as it is: no loss, no waiting.
                    return (
                        self._stream(f"{head} /ColorSpace {space} /Filter /DCTDecode", data, pack=False),
                        width,
                        height,
                    )
                if turned:
                    from PIL import ImageOps

                    picture = ImageOps.exif_transpose(picture)
                    width, height = picture.size
                    head = f"/Type /XObject /Subtype /Image /Width {width} /Height {height} /BitsPerComponent 8"
                if picture.mode.startswith("I;16"):  # 16 bits per channel: PIL would cut instead of scale
                    pixels = (np.asarray(picture).astype(np.uint32) >> 8).astype(np.uint8)
                    pixels = np.repeat(pixels[..., None], 4, 2)
                    pixels[..., 3] = 255
                else:
                    if width * height > 1_000_000 and picture.mode == "RGB" and picture.getcolors(65536) is None:
                        # A painting or a rendering: a tenth of the size, and no difference to see. Line work,
                        # logos and scans have few colours and stay exact.
                        packed = io.BytesIO()
                        picture.save(packed, "JPEG", quality=93, subsampling=0)
                        head += " /ColorSpace /DeviceRGB /Filter /DCTDecode"
                        return self._stream(head, packed.getvalue(), pack=False), width, height
                    pixels = np.asarray(picture.convert("RGBA"))
        except Exception:  # not a picture PIL knows, or a broken one
            return None
        alpha, rgb = pixels[..., 3], pixels[..., :3]
        mask = ""
        if (alpha < 255).any():
            mask = f" /SMask {self._pixels(head + ' /ColorSpace /DeviceGray', alpha[..., None])} 0 R"
        return self._pixels(head + " /ColorSpace /DeviceRGB" + mask, rgb), width, height

    def _pixels(self, head: str, pixels: np.ndarray) -> int:
        """Each row as the difference from the one above, as PNG does: a rendering becomes a third of the size."""
        height, width, colours = pixels.shape
        rows = pixels.reshape(height, -1)
        change = rows.copy()
        change[1:] -= rows[:-1]
        data = np.concatenate([np.full((height, 1), 2, np.uint8), change], 1).tobytes()
        parms = f"/DecodeParms << /Predictor 15 /Colors {colours} /BitsPerComponent 8 /Columns {width} >>"
        return self._stream(f"{head} {parms}", data)

    def _font_object(self, font: svg_scene.Font, letters: set[str]) -> int:
        from fontTools import subset
        from fontTools.ttLib import TTFont

        options = subset.Options(retain_gids=True, notdef_outline=True, layout_features=[], hinting=False)
        options.drop_tables += ["GSUB", "GPOS", "GDEF", "DSIG", "meta", "name", "post"]
        logging.getLogger("fontTools.subset").setLevel(logging.ERROR)  # else it lists every table it leaves out
        full = TTFont(font.path, fontNumber=0)
        ids = {font.cmap[ord(c)]: c for c in letters}
        gid = {full.getGlyphID(name): (c, font.glyphs[name].width / font.em * 1000) for name, c in ids.items()}
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=[ord(c) for c in letters])
        subsetter.subset(full)
        out = io.BytesIO()
        full.flavor = None
        full.save(out)
        data = out.getvalue()
        file = self._stream(f"/Length1 {len(data)}", data)
        name = "BONSAI+" + (re.sub(r"[^A-Za-z0-9]", "", Path(font.path).stem) or "Font")
        em = 1000 / font.em
        box = " ".join(str(round(v * em)) for v in (full["head"].xMin, full["head"].yMin, full["head"].xMax, full["head"].yMax))  # fmt: skip
        descriptor = self._add(
            f"<< /Type /FontDescriptor /FontName /{name} /Flags 4 /FontBBox [{box}] /ItalicAngle 0 "
            f"/Ascent {round(font.ascent * em)} /Descent {round(font.descent * em)} "
            f"/CapHeight {round(font.ascent * em * 0.8)} /StemV 80 /FontFile2 {file} 0 R >>".encode()
        )
        widths = " ".join(f"{g} [{_n(w)}]" for g, (_c, w) in sorted(gid.items()))
        child = self._add(
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{name} /CIDSystemInfo << /Registry (Adobe) "
            f"/Ordering (Identity) /Supplement 0 >> /FontDescriptor {descriptor} 0 R /CIDToGIDMap /Identity "
            f"/DW 1000 /W [{widths}] >>".encode()
        )
        pairs = [f"<{g:04X}> <{c.encode('utf-16-be').hex().upper()}>" for g, (c, _w) in sorted(gid.items())]
        blocks = [pairs[i : i + 100] for i in range(0, len(pairs), 100)]
        cmap = (
            "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CIDSystemInfo << /Registry (Adobe) "
            "/Ordering (UCS) /Supplement 0 >> def\n/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
            + "".join(f"{len(b)} beginbfchar\n" + "\n".join(b) + "\nendbfchar\n" for b in blocks)
            + "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
        )
        unicode = self._stream("", cmap.encode())
        return self._add(
            f"<< /Type /Font /Subtype /Type0 /BaseFont /{name} /Encoding /Identity-H "
            f"/DescendantFonts [{child} 0 R] /ToUnicode {unicode} 0 R >>".encode()
        )

    # output

    def add_page(self, width_mm: float, height_mm: float, content: bytes) -> None:
        self.pages.append((width_mm * PT, height_mm * PT, content))

    def write(self) -> bytes:
        fonts = " ".join(
            f"/{name} {self._font_object(font, letters)} 0 R" for name, letters, font in self.fonts.values()
        )
        images = " ".join(f"/{name} {obj} 0 R" for name, obj, _w, _h in self.images.values())
        states = " ".join(f"/{name} << /ca {_n(o)} /CA {_n(o)} >>" for o, name in self.states.items())
        resources = self._add(f"<< /Font << {fonts} >> /XObject << {images} >> /ExtGState << {states} >> >>".encode())
        tree = self._add(b"")
        kids = []
        for width, height, content in self.pages:
            stream = self._stream("", content)
            kids.append(
                self._add(
                    f"<< /Type /Page /Parent {tree} 0 R /MediaBox [0 0 {_n(width)} {_n(height)}] "
                    f"/Resources {resources} 0 R /Contents {stream} 0 R >>".encode()
                )
            )
        listed = " ".join(f"{k} 0 R" for k in kids)
        self.objects[tree - 1] = f"<< /Type /Pages /Kids [{listed}] /Count {len(kids)} >>".encode()
        catalog = self._add(f"<< /Type /Catalog /Pages {tree} 0 R >>".encode())
        info = self._add(b"<< /Title " + _text_string(self.title) + b" /Producer (Bonsai) >>")
        out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, body in enumerate(self.objects, 1):
            offsets.append(len(out))
            out += f"{i} 0 obj\n".encode() + (body or b"") + b"\nendobj\n"
        start = len(out)
        count = len(self.objects) + 1
        out += f"xref\n0 {count}\n0000000000 65535 f \n".encode()
        out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
        out += (
            f"trailer\n<< /Size {count} /Root {catalog} 0 R /Info {info} 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
        )
        return bytes(out)


class PageReader(svg_scene.Reader):
    """Writes PDF operators instead of collecting primitives for the graphics card."""

    def __init__(self, document: Document, root, folder: str, font_for, tessellate):
        super().__init__(root, folder, font_for, tessellate)
        self.document = document
        self.ops: list[str] = []
        self._now: dict[str, str] = {}

    def page(self) -> None:
        width, height = self.scene.width, self.scene.height
        self.ops.append(f"{PT:.6f} 0 0 {-PT:.6f} 0 {_n(height * PT)} cm")
        self.ops.append(f"0 0 {_n(width)} {_n(height)} re W n")
        self.read()
        self.document.add_page(width, height, "\n".join(self.ops).encode("ascii"))

    # graphics state, written only when it changes

    def _set(self, what: str, value: str) -> None:
        if self._now.get(what) != value:
            self._now[what] = value
            self.ops.append(value)

    def _colour(self, paint, stroke: bool) -> None:
        self._set("CA", f"/{self.document.state(paint[3])} gs")
        self._set("S" if stroke else "F", " ".join(_n(c) for c in paint[:3]) + (" RG" if stroke else " rg"))

    def _saved(self, draw) -> None:
        self.ops.append("q")
        before = dict(self._now)
        draw()
        self._now = before
        self.ops.append("Q")

    @staticmethod
    def _path(points, closed: bool) -> str:
        pairs = [f"{_n(x)} {_n(y)}" for x, y in points]
        return f"{pairs[0]} m " + " ".join(f"{p} l" for p in pairs[1:]) + (" h" if closed else "")

    # what the reader finds

    def _walk(self, el, m, parent, chain, in_marker=False) -> None:
        found = re.search(r"#([\w-]+)", el.get("clip-path") or "")
        clip = self.ids.get(found.group(1)) if found else None
        if clip is None or clip.tag != f"{SVG}clipPath":
            super()._walk(el, m, parent, chain, in_marker)
            return
        outer = m @ parse_transform(el.get("transform")) @ parse_transform(clip.get("transform"))
        paths = []
        for shape in clip:
            if not isinstance(shape.tag, str):
                continue
            at = outer @ parse_transform(shape.get("transform"))
            for points, _closed in self._shape(shape, shape.tag.replace(SVG, "")):
                paths.append(self._path(np.asarray(points, float) @ at[:2, :2].T + at[:2, 2], True))

        def inside():
            if paths:
                self.ops.append(" ".join(paths) + " W n")
            super(PageReader, self)._walk(el, m, parent, chain, in_marker)

        self._saved(inside)

    def _draw(self, polys, m, style, in_marker) -> None:
        moved = [(np.asarray(p, float) @ m[:2, :2].T + m[:2, 2], closed) for p, closed in polys]
        scale = math.sqrt(abs(m[0, 0] * m[1, 1] - m[0, 1] * m[1, 0]))
        areas = [p for p, _closed in moved if len(p) > 2]
        if areas:
            fill = self._paint(style, "fill")
            hatch = re.search(r"url\(['\"]?#([\w-]+)", style.get("fill") or "")
            if hatch:
                self._hatch(areas, hatch.group(1))
            elif fill and fill[3] > 0:
                self._colour(fill, stroke=False)
                rule = "f*" if style.get("fill-rule") == "evenodd" else "f"
                self.ops.append(" ".join(self._path(p, True) for p in areas) + " " + rule)
        stroke = self._paint(style, "stroke")
        width = number(style.get("stroke-width"), 1.0) * scale
        if stroke and stroke[3] > 0 and width > 0:
            text = style.get("stroke-dasharray") or "none"
            pattern = [] if text == "none" else [abs(float(v)) * scale for v in svg_scene._NUMBER.findall(text)]
            if sum(pattern) <= 1e-6:
                pattern = []
            self._colour(stroke, stroke=True)
            self._set("w", f"{_n(width)} w")
            self._set("d", f"[{' '.join(_n(v) for v in pattern)}] 0 d")
            self.ops.append(" ".join(self._path(p, closed) for p, closed in moved if len(p) > 1) + " S")
        if not in_marker:
            for (_p, closed), (raw, _c) in zip(moved, polys):
                self._markers(raw, closed, m, style, number(style.get("stroke-width"), 1.0))

    def _stroke(self, seg, paint, width) -> None:  # the lines of a hatch, already cut at the area's edge
        if not len(seg):
            return
        self._colour(paint, stroke=True)
        self._set("w", f"{_n(width)} w")
        self._set("d", "[] 0 d")
        self.ops.append(" ".join(self._path(s, False) for s in seg) + " S")

    def _triangles(self, corners, paint, text=None) -> None:  # the ground of a hatch, the box behind a text
        if not len(corners):
            return
        self._colour(paint, stroke=False)
        self.ops.append(" ".join(self._path(t, True) for t in corners.reshape(-1, 3, 2)) + " f")

    def _write(self, text, font, x, baseline, size, paint, m) -> bool:
        runs: list[tuple[svg_scene.Font, str]] = []
        for char in text:
            use = font
            if ord(char) not in font.cmap:
                use = next((f for f in font.fallbacks() if ord(char) in f.cmap), None)
                if use is None:
                    return False
            if runs and runs[-1][0] is use:
                runs[-1] = (use, runs[-1][1] + char)
            else:
                runs.append((use, char))
        if any("glyf" not in _tables(f.path) for f, _t in runs):
            return False
        self._colour(paint, stroke=False)
        a, b, c, d = (v * size for v in (m[0, 0], m[1, 0], -m[0, 1], -m[1, 1]))
        for use, part in runs:
            e, f = m[:2, :2] @ (x, baseline) + m[:2, 2]
            codes = "".join(f"{_glyph_id(use, c_):04X}" for c_ in part)
            name = self.document.font(use, part)
            self.ops.append(
                f"BT /{name} 1 Tf {' '.join(f'{v:.5f}' for v in (a, b, c, d))} {_n(e)} {_n(f)} Tm <{codes}> Tj ET"
            )
            x += sum(use.glyphs[use.cmap[ord(c_)]].width for c_ in part) / use.em * size
        return True

    def _image(self, el, m) -> None:
        href = unquote(el.get(XLINK) or el.get("href") or "")
        try:
            if href.startswith("data:"):
                head, _comma, body = href.partition(",")
                data = base64.b64decode(body) if head.endswith("base64") else body.encode()
                key = str(hash(body))
            else:
                key = str((Path(self.folder) / href.replace("\\", "/")).resolve())
                data = Path(key).read_bytes()
        except (OSError, ValueError):
            self.scene.notes["missing picture"] += 1
            return
        found = self.document.image(key, data)
        if found is None:
            self.scene.notes["picture that cannot be read"] += 1
            return
        name, pw, ph = found
        x, y, w, h = (number(el.get(k)) for k in ("x", "y", "width", "height"))
        w, h = w or pw * 25.4 / 96, h or ph * 25.4 / 96
        if "none" not in (el.get("preserveAspectRatio") or ""):
            fit = min(w / pw, h / ph)
            x, y, w, h = x + (w - pw * fit) / 2, y + (h - ph * fit) / 2, pw * fit, ph * fit
        # A picture fills the unit square with y up; ours is y down.
        at = m @ np.array([[w, 0, x], [0, -h, y + h], [0, 0, 1]])
        opacity = number(el.get("opacity"), 1.0)
        self._set("CA", f"/{self.document.state(opacity)} gs")
        numbers = " ".join(f"{v:.5f}" for v in (at[0, 0], at[1, 0], at[0, 1], at[1, 1], at[0, 2], at[1, 2]))
        self.ops.append(f"q {numbers} cm /{name} Do Q")


_font_tables: dict[str, set[str]] = {}
_ids: dict[str, dict[str, int]] = {}


def _tables(path: str) -> set[str]:
    if path not in _font_tables:
        from fontTools.ttLib import TTFont

        font = TTFont(path, fontNumber=0, lazy=True)
        _font_tables[path] = set(font.keys())
        _ids[path] = font.getReverseGlyphMap()
    return _font_tables[path]


def _glyph_id(font: svg_scene.Font, char: str) -> int:
    return _ids[font.path][font.cmap[ord(char)]]


def write_pdf(svgs: list[Path], target: Path, title: str) -> dict[str, int]:
    """One page per sheet. Returns what could not be shown faithfully ({"missing picture": 2}); raises on failure."""
    from bonsai.bim.module.sheet_view import display

    document = Document(title)
    notes: dict[str, int] = {}
    for svg in svgs:
        root = svg_scene.ET.fromstring(svg.read_text(encoding="utf-8"))
        reader = PageReader(document, root, str(svg.parent), display.font_for, display._tessellate)
        reader.page()
        for note, count in reader.scene.notes.items():
            notes[note] = notes.get(note, 0) + count
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(document.write())
    return notes
