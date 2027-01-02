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

"""DXF of a whole sheet, laid out the way an architect's CAD file is.

Model space: every drawing on the sheet in real millimetres, side by side (plans of different storeys lie on top of each
other in the model, so they can't keep their own coordinates here; the DXF per drawing does).
Layout (paper space, mm): frame, title block, view titles and pictures, and one locked viewport per drawing in its scale.
"""

import math
import re
import shutil
from pathlib import Path
from urllib.parse import unquote

import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import plot_styles
from bonsai.bim.module.sheet_view import placement, svg_scene
from bonsai.bim.module.sheet_view.svg_scene import SVG, XLINK, number

FRAME, TEXT, PICTURES, VIEWPORTS = "ARK-RAM", "ARK-TEXT", "ARK-BILDER", "ARK-VYPORTAR"
WINDOWS_FONTS = {
    "liberation sans": "arial.ttf",  # as wide, and every computer has it
    "liberation sans bold": "arialbd.ttf",
    "arial": "arial.ttf",
    "arial bold": "arialbd.ttf",
    "helvetica": "arial.ttf",
    "sans-serif": "arial.ttf",
    "verdana": "verdana.ttf",
}
ARIAL_CAP = 0.716  # of the size. Linux shows a stand-in with lower capitals, the DXF names the real Arial
PICTURE_FOLDER = "Bilder"


class SheetReader(svg_scene.Reader):
    """Writes the paper's own content as CAD objects in the layout."""

    def __init__(self, root, folder: str, font_for, tessellate, doc, layout, pictures: Path):
        super().__init__(root, folder, self._remember_font, tessellate)
        self._find_font, self._families = font_for, {}
        self.doc, self.layout, self.pictures = doc, layout, pictures
        self._circle, self._image_defs, self._caps = None, {}, {}

    def _remember_font(self, css: str):
        font = self._find_font(css)
        if font is not None:
            self._families[id(font)] = css.split(",")[0].strip().strip("'\"")
        return font

    def _at(self, points) -> list[tuple[float, float]]:
        return [(float(x), self.scene.height - float(y)) for x, y in points]

    @staticmethod
    def _attribs(layer: str, paint, width: float | None = None) -> dict:
        from ezdxf.colors import rgb2int
        from ezdxf.lldxf.const import VALID_DXF_LINEWEIGHTS

        out = {"layer": layer}
        rgb = tuple(round(c * 255) for c in paint[:3])
        if max(rgb) > 3:
            out["true_color"] = rgb2int(rgb)
        elif width is not None:  # black: the office pen of that weight, so it prints right with the CTB too
            out["color"] = plot_styles.black_pen(width)
        if width is not None:
            out["lineweight"] = min((w for w in VALID_DXF_LINEWEIGHTS if w > 0), key=lambda w: abs(w - width * 100))
        return out

    def _walk(self, el, m, parent, chain, in_marker=False) -> None:
        self._circle = el if el.tag == f"{SVG}circle" else None
        super()._walk(el, m, parent, chain, in_marker)

    def _draw(self, polys, m, style, in_marker) -> None:
        circle = self._circle
        moved = [(np.asarray(p, float) @ m[:2, :2].T + m[:2, 2], closed) for p, closed in polys]
        scale = math.sqrt(abs(np.linalg.det(m[:2, :2])))
        areas = [p for p, _closed in moved if len(p) > 2]
        fill = self._paint(style, "fill")
        hatch = re.search(r"url\(['\"]?#([\w-]+)", style.get("fill") or "")
        if areas and (hatch or (fill and fill[3] > 0)):
            self._fill(areas, fill, hatch.group(1) if hatch else None, m, style.get("fill-rule") == "evenodd")
        stroke = self._paint(style, "stroke")
        width = number(style.get("stroke-width"), 1.0) * scale
        if stroke and stroke[3] > 0 and width > 0:
            attribs = self._attribs(FRAME, stroke, width)
            text = style.get("stroke-dasharray") or "none"
            pattern = [] if text == "none" else [abs(float(v)) * scale for v in svg_scene._NUMBER.findall(text)]
            for p, closed in moved:
                if sum(pattern) > 1e-6:
                    ring = np.concatenate([p, p[:1]]) if closed else p
                    for a, b in svg_scene.dash(ring, pattern):
                        self.layout.add_line(*self._at((a, b)), dxfattribs=attribs)
                elif circle is not None:
                    centre = m[:2, :2] @ (number(circle.get("cx")), number(circle.get("cy"))) + m[:2, 2]
                    radius = number(circle.get("r")) * scale
                    self.layout.add_circle(self._at([centre])[0], radius, dxfattribs=attribs)
                elif len(p) == 2 and not closed:
                    self.layout.add_line(*self._at(p), dxfattribs=attribs)
                elif len(p) > 1:
                    self.layout.add_lwpolyline(self._at(p), close=closed, dxfattribs=attribs)
        if not in_marker:
            for (_p, closed), (raw, _c) in zip(moved, polys):
                self._markers(raw, closed, m, style, number(style.get("stroke-width"), 1.0))

    def _fill(self, rings, paint, hatch, m, evenodd) -> None:
        if hatch:
            self._hatch(rings, hatch)
            return
        if min(paint[:3]) > 0.99:  # white paper
            return
        solid = self.layout.add_hatch(dxfattribs=self._attribs(FRAME, paint))
        solid.set_solid_fill(color=256, rgb=None)
        if max(paint[:3]) > 0.01:
            solid.rgb = tuple(round(c * 255) for c in paint[:3])
        for ring in rings:
            solid.paths.add_polyline_path(self._at(ring), is_closed=True)

    def _triangles(self, corners, paint, text=None) -> None:
        """The white ground of a hatch or a text needs nothing in CAD; letters come here only without a font."""
        if text is not None:
            self.scene.notes["text that could not be written"] += 1

    def _stroke(self, seg, paint, width) -> None:  # the lines of a hatch
        attribs = self._attribs(FRAME, paint, width)
        for a, b in seg:
            self.layout.add_line(*self._at((a, b)), dxfattribs=attribs)

    def _style_of(self, font) -> str:
        family = self._families.get(id(font)) or Path(font.path).stem
        name = re.sub(r"[^\w -]", "", family) or "ARK"
        if name not in self.doc.styles:
            self.doc.styles.new(name, dxfattribs={"font": WINDOWS_FONTS.get(family.lower()) or Path(font.path).name})
        return name

    def _cap_height(self, font) -> float:
        family = self._families.get(id(font), "").lower()
        if not family.startswith("liberation") and WINDOWS_FONTS.get(family) in ("arial.ttf", "arialbd.ttf"):
            return ARIAL_CAP
        if font.path not in self._caps:
            from fontTools.pens.boundsPen import BoundsPen

            pen = BoundsPen(font.glyphs)
            font.glyphs[font.cmap.get(ord("H"), ".notdef")].draw(pen)
            self._caps[font.path] = (pen.bounds[3] / font.em) if pen.bounds else 0.7
        return self._caps[font.path]

    def _write(self, text, font, x, baseline, size, paint, m) -> bool:
        if not text.strip():
            return True
        at = m[:2, :2] @ (x, baseline) + m[:2, 2]
        attribs = self._attribs(TEXT, paint)
        attribs["style"] = self._style_of(font)
        attribs["rotation"] = -math.degrees(math.atan2(m[1, 0], m[0, 0]))
        height = size * self._cap_height(font) * math.hypot(m[0, 1], m[1, 1])
        entity = self.layout.add_text(text, height=height, dxfattribs=attribs)
        entity.set_placement(self._at([at])[0])
        return True

    def _image(self, el, m) -> None:
        href = unquote(el.get(XLINK) or el.get("href") or "")
        if not href or href.startswith("data:"):
            self.scene.notes["embedded picture"] += 1
            return
        source = (Path(self.folder) / href.replace("\\", "/")).resolve()
        found = self._picture_file(source)
        if found is None:
            self.scene.notes["missing picture"] += 1
            return
        image_def, pw, ph = found
        x, y, w, h = (number(el.get(k)) for k in ("x", "y", "width", "height"))
        w, h = w or pw * 25.4 / 96, h or ph * 25.4 / 96
        if "none" not in (el.get("preserveAspectRatio") or ""):
            fit = min(w / pw, h / ph)
            x, y, w, h = x + (w - pw * fit) / 2, y + (h - ph * fit) / 2, pw * fit, ph * fit
        corner = m[:2, :2] @ (x, y + h) + m[:2, 2]
        size = (w * math.hypot(m[0, 0], m[1, 0]), h * math.hypot(m[0, 1], m[1, 1]))
        self.layout.add_image(
            image_def,
            insert=self._at([corner])[0],
            size_in_units=size,
            rotation=-math.degrees(math.atan2(m[1, 0], m[0, 0])),
            dxfattribs={"layer": PICTURES},
        )

    def _picture_file(self, source: Path):
        """A copy beside the DXF, so the two can be sent together. CAD programs don't read WebP: that becomes PNG/JPG."""
        if source in self._image_defs:
            return self._image_defs[source]
        from PIL import Image, ImageOps

        try:
            with Image.open(source) as picture:
                turned = picture.getexif().get(0x0112, 1) != 1
                as_it_is = picture.format in ("PNG", "JPEG") and not turned
                suffix = {"PNG": ".png", "JPEG": ".jpg"}.get(picture.format, "")
                if not as_it_is:
                    picture = ImageOps.exif_transpose(picture)
                    see_through = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
                    suffix = ".png" if see_through else ".jpg"
                self.pictures.mkdir(parents=True, exist_ok=True)
                taken = {d.dxf.filename for d, _w, _h in self._image_defs.values()}
                stem, n = source.stem, 1
                while f"{self.pictures.name}/{stem}{suffix}" in taken:
                    n += 1
                    stem = f"{source.stem} ({n})"
                target = self.pictures / f"{stem}{suffix}"
                if as_it_is:
                    shutil.copyfile(source, target)
                elif suffix == ".png":
                    picture.convert("RGBA").save(target)
                else:
                    picture.convert("RGB").save(target, quality=92)
                width, height = picture.size
        except (OSError, ValueError):
            return None
        image_def = self.doc.add_image_def(f"{self.pictures.name}/{target.name}", (width, height))
        self._image_defs[source] = (image_def, width, height)
        return self._image_defs[source]


def _paper_to_model(svg_root) -> tuple[float, float, float, float]:
    """(model mm per paper mm, rotation, x, y) of a drawing's DXF, see tool.Drawing.convert_svg_to_dxf."""
    affine = [float(v) for v in (svg_root.get("data-world-affine") or "").split()]
    if len(affine) == 6:
        a, b, _c, _d, e, f = affine
        return math.hypot(a, b), math.atan2(b, a), e, f
    match = re.fullmatch(r"\s*1\s*:\s*([\d.]+)\s*", svg_root.get("data-scale", "") or "")
    return (float(match.group(1)) if match else 1.0), 0.0, 0.0, 0.0


def _bring_in(doc, source, matrix, linetype_scale: float) -> None:
    from ezdxf.addons.importer import Importer

    msp = doc.modelspace()
    before, blocks = len(msp), {b.name for b in doc.blocks}
    importer = Importer(source, doc)
    importer.import_modelspace()
    importer.finalize()
    new = list(msp)[before:]
    if len(new) != len(source.modelspace()):
        raise RuntimeError(f"{len(source.modelspace()) - len(new)} objects of a drawing could not be taken along")
    for entity in new:
        entity.transform(matrix)
    if abs(linetype_scale - 1) > 1e-6:
        inside = [e for b in doc.blocks if b.name not in blocks for e in b]
        for entity in (*new, *inside):
            if entity.dxf.is_supported("ltscale"):
                entity.dxf.ltscale = entity.dxf.get("ltscale", 1.0) * linetype_scale


def _with_clouds(svg: Path, sheet, copy: Path) -> Path:
    from bonsai.bim.module.revision import clouds

    drawing = clouds.index().drawing_at(str(svg)) if sheet is not None else None
    if drawing is None:
        return svg
    text = svg.read_text(encoding="utf-8")
    if (new := clouds.for_sheet(text, drawing, sheet)) == text:
        return svg
    copy.write_text(new, encoding="utf-8")
    return copy


def write(sheet_svg: Path, layout_svg: str, target: Path, name: str, sheet=None) -> dict[str, int]:
    """Returns what could not be shown faithfully, like the PDF writer. Raises on failure. sheet: its revision clouds are
    the ones in its views."""
    import tempfile

    import ezdxf
    from ezdxf.math import Matrix44

    from bonsai.bim.module.sheet_view import display

    root = svg_scene.ET.fromstring(sheet_svg.read_text(encoding="utf-8"))
    width, height, _block, entries = placement.read_layout(layout_svg)
    groups = {g.get("data-id"): g for g in root.findall(f"{SVG}g") if g.get("data-type") == "drawing"}
    views = []
    for entry in entries:
        group = groups.get(str(entry.ref))
        if entry.kind != "drawing" or group is None or not len(group):
            continue
        for child in list(group[0]):  # the drawing itself: shown by the viewport. A rendering behind it stays
            if child.tag != f"{SVG}image":
                group[0].remove(child)
        views.append((entry, *_paper_to_model(svg_scene.ET.parse(entry.path).getroot())))

    doc = ezdxf.new("R2010")
    for layer, aci, plot in ((FRAME, 1, 1), (TEXT, 3, 1), (PICTURES, 7, 1), (VIEWPORTS, 8, 0)):
        doc.layers.add(layer, color=aci).dxf.plot = plot
    doc.header["$INSUNITS"], doc.header["$MEASUREMENT"] = 4, 1
    base = max((k for _e, k, *_ in views), default=1.0)
    # The patterns are model size in the drawings, so they must not be scaled once more by the viewports.
    doc.header["$LTSCALE"], doc.header["$PSLTSCALE"] = base, 0
    title = re.sub(r'[<>/\\":;?*|=`,]', "-", name).strip() or "Ark"
    doc.layouts.rename("Layout1", title)
    paper = doc.layout(title)
    paper.page_setup(size=(width, height), margins=(0, 0, 0, 0), units="mm")

    pictures = target.parent / PICTURE_FOLDER / target.stem
    reader = SheetReader(root, str(sheet_svg.parent), display.font_for, display._tessellate, doc, paper, pictures)
    reader.read()
    for image_def, _w, _h in reader._image_defs.values():
        image_def.dxf.filename = f"{PICTURE_FOLDER}/{image_def.dxf.filename}"
    doc.set_raster_variables(frame=0)

    x = 0.0
    with tempfile.TemporaryDirectory() as folder:
        for i, (entry, k, turn, ex, ey) in enumerate(views):
            part = Path(folder) / f"{i}.dxf"
            tool.Drawing.convert_svg_to_dxf(_with_clouds(Path(entry.path), sheet, Path(folder) / f"{i}.svg"), part)
            # Model -> upright on the sheet's model space, the drawing's lower left corner at (x, 0).
            matrix = Matrix44.translate(-ex, -ey, 0) @ Matrix44.z_rotate(-turn)
            matrix = matrix @ Matrix44.translate(x, entry.height * k, 0)
            _bring_in(doc, ezdxf.readfile(part), matrix, k / base)
            viewport = paper.add_viewport(
                center=(entry.centre[0], height - entry.centre[1]),
                size=(entry.width, entry.height),
                view_center_point=(x + entry.width * k / 2, entry.height * k / 2),
                view_height=entry.height * k,
                status=i + 2,
                dxfattribs={"layer": VIEWPORTS},
            )
            viewport.dxf.flags = viewport.dxf.get("flags", 0) | 0x4000  # locked: zooming can't change its scale
            x += (entry.width + 20) * k
    if views:
        tall = max(e.height * k for e, k, *_ in views)
        doc.set_modelspace_vport(height=max(tall, x / 2), center=(x / 2, tall / 2))
    doc.layouts.set_active_layout(title)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(target)
    return dict(reader.scene.notes)
