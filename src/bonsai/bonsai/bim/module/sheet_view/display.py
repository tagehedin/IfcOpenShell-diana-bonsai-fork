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
"""Draw the open sheet: paper, title block, views and view titles as they print, from cached GPU batches."""

from __future__ import annotations

import os
import platform
from pathlib import Path

import bpy
import gpu
import ifcopenshell.util.geolocation
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from mathutils.geometry import tessellate_polygon

import bonsai.tool as tool
from bonsai.bim.module.sheet_view import marks, pictures, placement, session, svg_scene, up_to_date

MM = session.MM
SELECTED = (0.10, 0.45, 0.95, 1.0)
STALE = (0.95, 0.55, 0.05, 1.0)
FRAME = (0.72, 0.74, 0.78, 1.0)
DESK = (0.33, 0.34, 0.36, 1.0)
TEXT_PIXELS = 2.0  # font size on screen below which a text is shown as a bar
IMAGE_SHADER = "IMAGE_SCENE_LINEAR_TO_REC709_SRGB"  # a loaded picture is in Blender's linear colours
SCREEN_PIXELS = 2048  # a picture on the sheet is shown with at most so many; the export has them all
FINER = 4  # texts are drawn so many times larger and then made smaller, or their edges are ragged
MOST_PIXELS = 40_000_000
_handle = None
_later: list[tuple] = []  # texts of the sheet being drawn: (place, batch)
_smooth: dict = {}  # the last such picture of them, used again until something moves
untitled: set[int] = set()  # views shown without their title
_pictures: dict[str, Picture] = {}  # key -> what is on the graphics card
_stamps: dict[str, tuple] = {}
_fonts: dict[str, svg_scene.Font | None] = {}
_entries: dict[int, placement.Entry] = {}
_titleblock = ""
_layout = ""  # the layout file of the sheet that was loaded last
problems: list[str] = []
_last_centres: dict[int, tuple[float, float]] = {}  # to put back a view that was deleted
put_back = ""


# --- fonts -----------------------------------------------------------------------------------------------------


def _tessellate(rings) -> np.ndarray:
    """Triangle corners. Blender's tessellate_polygon takes one outline and its holes, so the dots of an "ö" and
    other separate parts go one by one."""
    out = []
    for part in _parts([r for r in rings if len(r) > 2]):
        points = np.concatenate(part)
        if found := tessellate_polygon([[(x, y, 0.0) for x, y in ring] for ring in part]):
            out.append(points[np.asarray(found, int).reshape(-1)])
    return np.concatenate(out) if out else np.zeros((0, 2))


def _parts(rings: list) -> list[list]:
    """[[outline, its holes]]: a ring inside an odd number of others is a hole in the smallest of them."""
    if len(rings) < 2:
        return [[r] for r in rings]
    import shapely

    areas = np.array([shapely.Polygon(r) for r in rings], object)
    shapely.prepare(areas)
    size = shapely.area(areas)
    around: list[list[int]] = [[] for _ in rings]
    ring_lines = shapely.boundary(areas)
    for i, j in shapely.STRtree(areas).query(ring_lines).T:
        if i != j and size[j] > size[i] and shapely.covers(areas[j], ring_lines[i]):
            around[i].append(j)
    parts = {i: [ring] for i, ring in enumerate(rings) if len(around[i]) % 2 == 0}
    for i, ring in enumerate(rings):
        if len(around[i]) % 2:
            outside = [j for j in around[i] if j in parts]
            parts[min(outside, key=lambda j: size[j])].append(ring)
    return list(parts.values())


def _font_folders() -> list[Path]:
    home = Path.home()
    return {
        "Windows": [
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
            Path(os.environ.get("LOCALAPPDATA", str(home))) / "Microsoft" / "Windows" / "Fonts",
        ],
        "Darwin": [Path("/System/Library/Fonts/Supplemental"), Path("/Library/Fonts"), home / "Library/Fonts"],
    }.get(platform.system(), [Path("/usr/share/fonts"), home / ".local/share/fonts"])


def _font_file(family: str) -> Path | None:
    from bonsai.bim.module.drawing import drawing_font

    if family in drawing_font.FONTS:
        return drawing_font.path_of(family)
    squeezed = family.replace(" ", "")
    names = {
        "Arial": ("arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf"),
        "Helvetica": ("arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf"),
        "sans-serif": ("arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf", "DejaVuSans.ttf"),
        "Arial Bold": ("arialbd.ttf", "Arial Bold.ttf", "LiberationSans-Bold.ttf"),
        "Arial Narrow": ("arialn.ttf", "ARIALN.TTF", "Arial Narrow.ttf", "LiberationSansNarrow-Regular.ttf"),
    }.get(family, (f"{squeezed}.ttf", f"{squeezed}-Regular.ttf", f"{squeezed.lower()}.ttf", f"{family}.ttf"))
    for folder in _font_folders():
        for name in names:
            if (folder / name).is_file():
                return folder / name
            if platform.system() == "Linux" and folder.is_dir() and (hit := next(folder.glob(f"*/**/{name}"), None)):
                return hit
    if family in ("Arial", "Helvetica", "sans-serif"):
        return drawing_font.path_of(drawing_font.FAMILY)
    return drawing_font.path_of(drawing_font.BOLD) if family == "Arial Bold" else None


def font_for(css: str) -> svg_scene.Font | None:
    """The first font of a CSS list this computer has, else the one Bonsai ships."""
    if css not in _fonts:
        _fonts[css] = None
        for family in [*(f.strip().strip("'\"") for f in css.split(",")), "sans-serif"]:
            path = _font_file(family) if family else None
            if path is not None and path.is_file():
                try:
                    _fonts[css] = svg_scene.Font(str(path), _tessellate)
                    _fonts[css].fallbacks = _fallback_fonts
                    break
                except Exception as e:  # a damaged font file must not stop the sheet
                    print(f"Sheet View: cannot read the font {path}: {e}")
    return _fonts[css]


def _fallback_fonts() -> tuple:
    """For a character the drawing font lacks (m\u00b2): the system's sans serif, then the font Blender ships."""
    if "fallback" not in _fonts:
        folder = Path(bpy.utils.system_resource("DATAFILES")) / "fonts"
        paths = [_font_file("sans-serif"), *sorted(folder.glob("*.ttf"))]
        found = []
        for path in paths:
            try:
                found.append(svg_scene.Font(str(path), _tessellate))
            except Exception:
                continue  # no such font here
        _fonts["fallback"] = tuple(found)
    return _fonts["fallback"]


# --- pictures: one SVG on the graphics card --------------------------------------------------------------------


class Picture:
    """An SVG in metres, y up, its top left corner in the origin."""

    def __init__(self, scene: svg_scene.Scene):
        self.scene: svg_scene.Scene | None = scene
        self.notes = dict(scene.notes)
        self.steps: list[tuple] = []  # ("fill", batch) or ("line", batch, colour, width mm)
        self.images: list[tuple] = []
        self.ends = np.zeros((0, 2), np.float32)  # where its lines begin and end, mm: Ctrl snaps to them

    def _build(self) -> None:
        scene, self.scene = self.scene, None
        for path, (x0, y0, x1, y1) in scene.images:
            try:
                image = bpy.data.images.load(path, check_existing=False)
            except RuntimeError:
                continue
            if (longest := max(image.size)) > SCREEN_PIXELS:  # a large rendering would fill the graphics card
                image.scale(*(max(1, round(v * SCREEN_PIXELS / longest)) for v in image.size))
            texture = gpu.texture.from_image(image)
            bpy.data.images.remove(image)
            corners = [(x0, y1), (x1, y1), (x1, y0), (x0, y1), (x1, y0), (x0, y0)]
            batch = batch_for_shader(
                gpu.shader.from_builtin(IMAGE_SHADER),
                "TRIS",
                {
                    "pos": [(x * MM, -y * MM, 0) for x, y in corners],
                    "texCoord": [(0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1)],
                },
            )
            self.images.append((batch, texture))
        ends = [np.concatenate(p).reshape(-1, 2) for by in scene.lines.values() for p in by.values() if p]
        if ends:
            self.ends = np.concatenate(ends).astype(np.float32)
        flat, thick = gpu.shader.from_builtin("FLAT_COLOR"), gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        for level in sorted(set(scene.fills) | set(scene.lines) | set(scene.texts)):
            if fills := scene.fills.get(level):
                self.steps.append(("fill", _coloured(flat, fills)))
            sizes: dict[float, list] = {}
            for paint, size, corners, bar in scene.texts.get(level, ()):
                sizes.setdefault(round(size, 1), []).append((paint, corners, bar))
            for size, texts in sizes.items():
                letters = _coloured(flat, [(p, c) for p, c, _b in texts])
                bars = _coloured(flat, [((*p[:3], p[3] * 0.22), b) for p, _c, b in texts])
                self.steps.append(("text", letters, bars, size))
            for (paint, width), parts in scene.lines.get(level, {}).items():
                seg = np.concatenate(parts).reshape(-1, 2)
                self.steps.append(("line", batch_for_shader(thick, "LINES", {"pos": _metres(seg)}), paint, width))

    def draw(self, at: Matrix, viewport, px_per_mm: float, weights: bool) -> None:
        if self.scene is not None:
            self._build()
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(at)
            gpu.state.blend_set("ALPHA_PREMULT")
            for batch, texture in self.images:
                shader = gpu.shader.from_builtin(IMAGE_SHADER)
                shader.bind()
                shader.uniform_sampler("image", texture)
                batch.draw(shader)
            gpu.state.blend_set("ALPHA")
            for step in self.steps:
                if step[0] == "text" and step[3] * px_per_mm >= TEXT_PIXELS:
                    _later.append((at.copy(), step[1]))
                elif step[0] in ("fill", "text"):
                    shader = gpu.shader.from_builtin("FLAT_COLOR")
                    shader.bind()
                    # Letters of a few pixels are only specks: show where the text is instead, as CAD programs do.
                    step[2 if step[0] == "text" else 1].draw(shader)
                else:
                    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
                    shader.bind()
                    shader.uniform_float("viewportSize", viewport)
                    shader.uniform_float("lineWidth", max(1.0, step[3] * px_per_mm) if weights else 1.0)
                    shader.uniform_float("color", step[2])
                    step[1].draw(shader)


def _coloured(shader, parts: list[tuple]) -> gpu.types.GPUBatch:
    """Triangles of [(colour, corners)] in one batch."""
    colours = np.repeat(np.array([p for p, _c in parts], np.float32), [len(c) for _p, c in parts], axis=0)
    return batch_for_shader(shader, "TRIS", {"pos": _metres(np.concatenate([c for _p, c in parts])), "color": colours})


def _metres(p: np.ndarray) -> np.ndarray:
    out = np.zeros((len(p), 3), np.float32)
    out[:, 0], out[:, 1] = p[:, 0] * MM, -p[:, 1] * MM
    return out


# --- loading ---------------------------------------------------------------------------------------------------


def _stamp(path: str) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _picture(key: str, path: str, data: dict | None = None, drawing=None, sheet=None) -> None:
    """Read an SVG again only when the file, the texts put into it or the revision clouds of the view have changed."""
    from bonsai.bim.module.revision import clouds

    put_in = (
        repr(sorted(data.items(), key=str))
        if data
        else clouds.signature(drawing, sheet)
        if drawing is not None
        else None
    )
    stamp = (path, _stamp(path), put_in)
    if _stamps.get(key) == stamp:
        return
    _pictures.pop(key, None)
    if stamp[1] is None:
        _stamps[key] = stamp
        return
    _stamps[key] = (path, "unread")  # until it has been read, so that a file being written is tried again
    text = Path(path).read_text(encoding="utf-8")
    if data is not None:
        import pystache

        text = pystache.render(text, data)
    if key == "titleblock":
        text = _turn_north(text)
    if drawing is not None:
        text = clouds.instead(text, drawing, sheet)
    _pictures[key] = Picture(svg_scene.read_svg(text, os.path.dirname(path), font_for, _tessellate))
    _stamps[key] = stamp


def _load_image(file: str) -> None:
    """A picture of 1 x 1 mm around its centre; drawn in its object's size."""
    key, path = f"image:{file}", pictures.absolute(file)
    stamp = (path, _stamp(path))
    if stamp[1] is None or pictures.pixels(path) is None:
        problems.append(f"Picture missing: {file}")
        _pictures.pop(key, None)
    elif _stamps.get(key, ())[:2] != stamp:
        scene = svg_scene.Scene(1, 1)
        scene.images.append((path, (-0.5, -0.5, 0.5, 0.5)))
        _pictures[key] = Picture(scene)
    _stamps[key] = stamp


def _caption(text: str, height: float = pictures.CAPTION_SIZE) -> Picture | None:
    """Made when first drawn: the text is typed while the sheet is open."""
    key = f"caption:{height}:{text}"
    if key not in _pictures:
        for old in [k for k in _pictures if k.startswith("caption:")][:-50]:  # one for every letter typed
            del _pictures[old]
        root = svg_scene.ET.Element(
            f"{svg_scene.SVG}svg", {"width": "4000mm", "height": "100mm", "viewBox": "0 0 4000 100"}
        )
        root.append(pictures.caption_svg(text, 0, 0, height))
        svg = svg_scene.ET.tostring(root, encoding="unicode")
        _pictures[key] = Picture(svg_scene.read_svg(svg, "", font_for, _tessellate))
    return _pictures[key]


def _mark(d: dict) -> tuple[Picture, float, float]:
    """(what it looks like, its left and top edge on the paper). Same SVG as in the export; kept while it is moved."""
    x0, y0, x1, y1 = marks.box(d)
    svg = marks.to_svg(d, x0, y0)
    key = "mark:" + svg_scene.ET.tostring(svg, encoding="unicode")
    if key not in _pictures:
        for old in [k for k in _pictures if k.startswith("mark:")][:-400]:
            del _pictures[old]
        w, h = f"{x1 - x0:.3f}", f"{y1 - y0:.3f}"
        root = svg_scene.ET.Element(
            f"{svg_scene.SVG}svg", {"width": f"{w}mm", "height": f"{h}mm", "viewBox": f"0 0 {w} {h}"}
        )
        root.append(svg)
        text = svg_scene.ET.tostring(root, encoding="unicode")
        _pictures[key] = Picture(svg_scene.read_svg(text, "", font_for, _tessellate))
    return _pictures[key], x0, y0


_clouds: dict[str, tuple] = {}  # by object: (what it was worked out from, what _mark gave)


def _look_of(obj) -> list[tuple[Picture, float, float]]:
    """A cloud takes some milliseconds to work out: only when it has changed."""
    if obj[marks.KIND] != "cloud" or obj.mode == "EDIT":
        return [_mark(d) for d in marks.as_data(obj)]
    corners, ends = np.empty(len(obj.data.vertices) * 3, np.float32), np.empty(len(obj.data.edges) * 2, np.int32)
    obj.data.vertices.foreach_get("co", corners)
    obj.data.edges.foreach_get("vertices", ends)
    where = tuple(v for row in obj.matrix_world for v in row)
    stamp = corners.tobytes(), ends.tobytes(), where, obj.get(marks.TEXT), obj.get(marks.HEIGHT)
    if (kept := _clouds.get(obj.name)) is None or kept[0] != stamp:
        kept = _clouds[obj.name] = stamp, [_mark(d) for d in marks.as_data(obj)]
    return kept[1]


def _draw_marks(space, viewport, px_per_mm: float, weights: bool) -> None:
    for obj in marks.objects():
        if not obj.visible_get(viewport=space):
            continue
        for picture, x, y in _look_of(obj):
            picture.draw(Matrix.Translation(session.to_world(x, y)), viewport, px_per_mm, weights)
        if obj.mode == "EDIT" or obj.select_get():
            if obj[marks.KIND] == "text":
                corners = [obj.matrix_world @ v.co for v in obj.data.vertices]
                frame = [p for i in range(len(corners)) for p in (corners[i], corners[(i + 1) % len(corners)])]
            else:
                frame = []
                for points, closed in marks.lines_of(obj):
                    ring = [*points, points[0]] if closed else points
                    frame += [p for pair in zip(ring, ring[1:]) for p in pair]
            if frame:
                _outline(frame, SELECTED, 1.5, viewport)
            if obj.mode == "EDIT":
                _handles(obj, px_per_mm, viewport)
    from . import draw_on_sheet

    if d := draw_on_sheet._overlay.get("mark"):  # the cloud that is being drawn
        picture, x, y = _mark(d)
        picture.draw(Matrix.Translation(session.to_world(x, y)), viewport, px_per_mm, weights)


def _handles(obj, px_per_mm: float, viewport) -> None:
    """The points of a line in Edit Mode. Blender draws them too, but under the sheet."""
    import bmesh

    r = 4 / px_per_mm * MM
    for v in bmesh.from_edit_mesh(obj.data).verts:
        p = obj.matrix_world @ v.co
        c = [Vector((p.x + x, p.y + y, 0)) for x, y in ((-r, -r), (r, -r), (r, r), (-r, r))]
        paint = SELECTED if v.select else (0.1, 0.1, 0.1, 1.0)
        _outline([q for i in range(4) for q in (c[i], c[(i + 1) % 4])], paint, 3.0 if v.select else 1.5, viewport)


def _turn_north(text: str) -> str:
    if "-north" not in text:
        return text
    root = svg_scene.ET.fromstring(text)
    for kind, turn in (
        ("grid-north", ifcopenshell.util.geolocation.get_grid_north),
        ("true-north", ifcopenshell.util.geolocation.get_true_north),
    ):
        for arrow in root.iterfind(f'.//{svg_scene.SVG}g[@data-type="{kind}"]'):
            arrow.set("transform", f"rotate({-turn(tool.Ifc.get())})")
    return svg_scene.ET.tostring(root, encoding="unicode")


def _title_data(the_sheet, entry: placement.Entry, name: str) -> dict:
    """The words of a view title, as SheetBuilder.build_drawings puts them in."""
    reference = tool.Ifc.get().by_id(entry.ref)
    data = {k: v for k, v in reference.get_info(recursive=False).items() if isinstance(v, (str, int, float))}
    data.update(
        {f"Sheet{k}": v for k, v in the_sheet.get_info(recursive=False).items() if isinstance(v, (str, int, float))}
    )
    data["Name"] = data.get("Name") or name
    if entry.drawing:
        try:
            drawing = tool.Ifc.get().by_guid(entry.drawing)
            data["Scale"] = tool.Drawing.get_drawing_human_scale(drawing)
        except Exception:
            pass  # a perspective has no scale
    return data


def load() -> None:
    """Bring what is shown in line with the files. Cheap when nothing has changed."""
    global _titleblock, _layout
    from bonsai.bim.module.drawing import titleblock_data

    the_sheet = session.sheet()
    problems.clear()
    if the_sheet is None:
        forget()
        return
    _layout = path = placement.layout_path(the_sheet)
    if not os.path.exists(path):
        problems.append(f"The layout file is missing: {path}")
        return
    from bonsai.bim.module.revision import clouds
    from bonsai.bim.module.revision import pages as revision_pages

    clouds.forget()
    clouds.hide_marks(the_sheet)
    _clouds.clear()
    if trouble := revision_pages.freshen(the_sheet):
        problems.append(trouble)
    _w, _h, _titleblock, entries = placement.read_layout(path)
    _stamps["layout"] = (path, _stamp(path))
    _picture("titleblock", _titleblock, titleblock_data.collect(the_sheet))
    if "titleblock" not in _pictures:
        problems.append(f"The title block is missing: {os.path.basename(_titleblock)}")
    untitled.clear()
    untitled.update(placement.untitled(the_sheet))
    _entries.clear()
    for entry in entries:
        try:
            name = session.view_name(entry.ref)
        except RuntimeError:
            continue
        _entries[entry.ref] = entry
        _picture(f"view{entry.ref}", entry.path, drawing=clouds.index().drawing_at(entry.path), sheet=the_sheet)
        if f"view{entry.ref}" not in _pictures:
            problems.append(f"{name}: not created yet")
        if entry.title_path:
            _picture(f"title{entry.ref}", entry.title_path, _title_data(the_sheet, entry, name))
    for file in {obj[pictures.FILE] for obj in pictures.objects()}:
        _load_image(file)
    wanted = {
        *(k for k in _pictures if k.startswith(("caption:", "mark:"))),
        *(k for k in _pictures if k.startswith("image:")),
        "titleblock",
        *(f"{k}{ref}" for ref in _entries for k in ("view", "title")),
    }
    for key in [k for k in _pictures if k not in wanted]:
        del _pictures[key]
        _stamps.pop(key, None)
    notes: dict[str, int] = {}
    for picture in _pictures.values():
        for note, n in picture.notes.items():
            notes[note] = notes.get(note, 0) + n
    problems.extend(f"Not shown: {note} ({n})" for note, n in notes.items())
    from . import views

    views.check()


def changed() -> bool:
    """Has a file of the open sheet changed on disk since it was read?"""
    for key, stamp in list(_stamps.items()):
        if _stamp(stamp[0]) != stamp[1]:
            return True
    return False


def forget() -> None:
    global put_back
    up_to_date.stop()
    put_back = ""
    _last_centres.clear()
    _pictures.clear()
    _clouds.clear()
    _stamps.clear()
    _entries.clear()
    _smooth.clear()


def has_title(ref: int) -> bool:
    entry = _entries.get(ref)
    return entry is not None and bool(entry.title_path)


def drawn_at(ref: int) -> float | None:
    entry = _entries.get(ref)
    stamp = _stamp(entry.path) if entry else None
    return stamp[0] / 1e9 if stamp else None


# --- drawing ---------------------------------------------------------------------------------------------------


def _rectangle(x0, y0, x1, y1, paint) -> None:
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("color", paint)
    corners = [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)]
    batch_for_shader(shader, "TRI_FAN", {"pos": corners}).draw(shader)


def _outline(points, paint, width, viewport) -> None:
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("viewportSize", viewport)
    shader.uniform_float("lineWidth", width)
    shader.uniform_float("color", paint)
    batch_for_shader(shader, "LINES", {"pos": points}).draw(shader)


def _target(size: tuple[int, int]) -> tuple[gpu.types.GPUFrameBuffer, gpu.types.GPUTexture]:
    """To draw a picture on. Not a GPUOffScreen: making one while the view is drawn takes the view's own target away, and
    the rest of that frame, Blender's buttons too, was lost (fork 2027-01-02)."""
    texture = gpu.types.GPUTexture(size, format="RGBA8")
    return gpu.types.GPUFrameBuffer(color_slots=[texture]), texture


def _half(size: tuple[int, int], texture) -> gpu.types.GPUTexture:
    """The picture at half its size: every pixel the mean of four."""
    target, small = _target(size)
    with target.bind():
        target.clear(color=(0, 0, 0, 0))
        _over_everything(texture, "NONE")
    return small


def _over_everything(texture, blend: str) -> None:
    corners = [(-1, -1), (1, -1), (1, 1), (-1, -1), (1, 1), (-1, 1)]
    shader = gpu.shader.from_builtin("IMAGE")
    where = [(x / 2 + 0.5, y / 2 + 0.5) for x, y in corners]
    batch = batch_for_shader(shader, "TRIS", {"pos": [(*c, 0) for c in corners], "texCoord": where})
    with gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
        gpu.matrix.load_matrix(Matrix.Identity(4))
        gpu.matrix.load_projection_matrix(Matrix.Identity(4))
        gpu.state.blend_set(blend)
        texture.filter_mode(True)
        shader.bind()
        shader.uniform_sampler("image", texture)
        batch.draw(shader)
        gpu.state.blend_set("ALPHA")


def _plain_texts() -> None:
    shader = gpu.shader.from_builtin("FLAT_COLOR")
    shader.bind()
    for at, batch in _later:
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(at)
            batch.draw(shader)


def _draw_texts(region, r3d) -> None:
    """All texts of the sheet, last. Blender does not smooth the edges of what an add-on draws, and small letters
    could hardly be read."""
    if not _later:
        return
    size, finer = (region.width, region.height), FINER
    while finer > 1 and size[0] * size[1] * finer**2 > MOST_PIXELS:
        finer //= 2
    if finer == 1 or _smooth.get("failed"):
        _plain_texts()
        return
    look = [tuple(tuple(row) for row in m) for m in (r3d.window_matrix, r3d.view_matrix, *(at for at, _b in _later))]
    batches = [b for _at, b in _later]
    before = _smooth.get("batches", ())
    same = len(before) == len(batches) and all(a is b for a, b in zip(before, batches))
    if not same or _smooth["look"] != look or _smooth["size"] != size:
        try:
            target, large = _target((size[0] * finer, size[1] * finer))
            with target.bind(), gpu.matrix.push_pop(), gpu.matrix.push_pop_projection():
                target.clear(color=(0, 0, 0, 0))
                gpu.matrix.load_matrix(r3d.view_matrix)
                gpu.matrix.load_projection_matrix(r3d.window_matrix)
                gpu.state.blend_set("ALPHA")
                _plain_texts()
            if finer == 4:
                large = _half((size[0] * 2, size[1] * 2), large)
        except Exception as e:  # too little memory on the graphics card: ragged letters are better than none
            print(f"Sheet View: texts are shown without smooth edges: {e!r}")
            _smooth.clear()
            _smooth["failed"] = True
            _plain_texts()
            return
        _smooth.update(look=look, size=size, batches=batches, picture=large)
    for _ in range(2):  # once leaves thin black letters pale grey
        _over_everything(_smooth["picture"], "ALPHA_PREMULT")


def draw() -> None:
    if session.collection() is None:
        return
    context = bpy.context
    space, region, r3d = context.space_data, context.region, context.region_data
    if space is None or r3d is None or not session.is_shown(space):
        return
    width, height = session.paper_size()
    a = location_3d_to_region_2d(region, r3d, Vector((0, 0, 0)))
    b = location_3d_to_region_2d(region, r3d, Vector((0.1, 0, 0)))
    if a is None or b is None:
        return
    px_per_mm = (b - a).length / 100
    viewport = (region.width, region.height)
    weights = context.window_manager.fork_sheet_view.line_weights
    _later.clear()
    gpu.state.depth_test_set("NONE")
    gpu.state.depth_mask_set(False)
    gpu.state.blend_set("ALPHA")
    big = 100 * max(width, height) * MM
    _rectangle(-big, -big, big, big, DESK)
    _rectangle(0, 0, width * MM, height * MM, (1, 1, 1, 1))
    if "titleblock" in _pictures:
        _pictures["titleblock"].draw(Matrix.Translation((0, height * MM, 0)), viewport, px_per_mm, weights)
    for obj in pictures.objects():
        if not obj.visible_get(viewport=space):
            continue
        middle, (w, h) = obj.matrix_world.translation, pictures.size(obj)
        x, y = w * MM / 2, h * MM / 2
        corners = [Vector((middle.x + a, middle.y + b, 0)) for a, b in ((-x, -y), (x, -y), (x, y), (-x, y))]
        frame = [p for i in range(4) for p in (corners[i], corners[(i + 1) % 4])]
        if picture := _pictures.get(f"image:{obj[pictures.FILE]}"):
            at = Matrix.Translation((middle.x, middle.y, 0)) @ Matrix.Diagonal((w, h, 1, 1))
            picture.draw(at, viewport, px_per_mm, weights)
        else:
            _outline([*frame, corners[0], corners[2], corners[1], corners[3]], FRAME, 1.0, viewport)
        if text := str(obj.get(pictures.CAPTION, "")).strip():
            under = Matrix.Translation((middle.x - x, middle.y - y, 0))
            _caption(text, pictures.caption_height(obj)).draw(under, viewport, px_per_mm, weights)
        if obj.select_get():
            _outline(frame, SELECTED, 2.0, viewport)
    for ref, obj in session.view_objects().items():
        entry = _entries.get(ref)
        if entry is None or not obj.visible_get(viewport=space):
            continue
        middle = obj.matrix_world.translation
        w, h = entry.width * MM / 2, entry.height * MM / 2
        corners = [Vector((middle.x + x, middle.y + y, 0)) for x, y in ((-w, -h), (w, -h), (w, h), (-w, h))]
        frame = [p for i in range(4) for p in (corners[i], corners[(i + 1) % 4])]
        if picture := _pictures.get(f"view{ref}"):
            picture.draw(Matrix.Translation((middle.x - w, middle.y + h, 0)), viewport, px_per_mm, weights)
        else:
            _outline([*frame, corners[0], corners[2], corners[1], corners[3]], FRAME, 1.0, viewport)
        if ref not in untitled and (title := _pictures.get(f"title{ref}")):
            dx, dy = entry.title_offset
            title.draw(Matrix.Translation((middle.x + dx * MM, middle.y - dy * MM, 0)), viewport, px_per_mm, weights)
        if obj.select_get():
            _outline(frame, SELECTED, 2.0, viewport)
        elif ref in up_to_date.stale:
            _outline(frame, STALE, 2.0, viewport)
        elif context.window_manager.fork_sheet_view.view_frames:
            _outline(frame, FRAME, 1.0, viewport)
    _draw_marks(space, viewport, px_per_mm, weights)
    _draw_texts(region, r3d)
    from . import draw_on_sheet

    draw_on_sheet.draw_overlay(viewport, px_per_mm)
    gpu.state.depth_mask_set(True)
    gpu.state.blend_set("NONE")


def nearest_end(x: float, y: float, reach: float) -> tuple[float, float] | None:
    """The end of a drawn line nearest to a point on the paper (mm), in the title block, a view or a view title."""
    best, found = reach, None
    height = session.paper_size()[1]
    placed = [("titleblock", 0.0, 0.0)]
    for ref, obj in session.view_objects().items():
        if (entry := _entries.get(ref)) is None:
            continue
        cx, cy = session.to_paper(obj.matrix_world.translation)
        placed.append((f"view{ref}", cx - entry.width / 2, cy - entry.height / 2))
        placed.append((f"title{ref}", cx + entry.title_offset[0], cy + entry.title_offset[1]))
    for key, left, top in placed:
        picture = _pictures.get(key)
        if picture is None or not len(picture.ends):
            continue
        away = picture.ends - np.array((x - left, y - top), np.float32)
        far = np.abs(away).max(axis=1)
        i = int(far.argmin())
        if far[i] < best and 0 <= top + picture.ends[i][1] <= height:
            best, found = float(far[i]), (left + float(picture.ends[i][0]), top + float(picture.ends[i][1]))
    return found


def _put_back_deleted() -> None:
    """X takes the object but not the view: it would still be on the sheet in the IFC and come back in the export.
    So it returns at once, and the panel says how to really remove it."""
    global put_back
    missing = _entries.keys() - session.centres().keys()
    stored = placement.stored(session.sheet()) if missing and session.sheet() else {}
    for ref in missing:
        obj = session.add_view(
            _entries[ref], session.view_name(ref), _last_centres.get(ref) or stored.get(ref, _entries[ref].centre)
        )
        for _window, _area, _region, space in session.shown_views(everywhere=True):
            obj.local_view_set(space, True)
        put_back = obj.name
        redraw()
    _last_centres.clear()
    _last_centres.update(session.centres())


def watch_tabs() -> float | None:
    """Often, because the paper would otherwise lie in the model for a moment after a change of workspace tab."""
    if session.collection() is None:
        return None
    if session.follow_tab():
        redraw()
    return 0.1


def watch() -> float | None:
    """Runs only while a sheet is open: picks up redrawn views, and tidies up when the user left the sheet."""
    if session.collection() is None:
        session.restore_snap()
        session.leave()  # Ctrl+Z took the sheet away: back to the model
        forget()
        return None
    if not session.shown_views(everywhere=True):
        bpy.ops.bim.fork_sheet_view_close("EXEC_DEFAULT")  # left with numpad /
        return None
    try:
        if changed():
            load()
            redraw()
    except Exception as e:  # a file that another program is still writing: once more in a second
        problems.append(f"Could not read a file, trying again: {e}")
        redraw()
        return 1.0
    _put_back_deleted()
    return 1.0


def _open_again() -> None:
    """Ctrl+Z just after Close Sheet brings the paper back: show it again instead of leaving it in the model."""
    if session.collection() is None or bpy.app.timers.is_registered(watch):
        return
    if session.sheet() is None:
        session.close()
        return
    placement.reconcile(session.sheet())
    load()
    session.snap_to_corners()
    if session.show(bpy.context):
        start()
        _put_back_deleted()
        global put_back
        put_back = ""
        redraw()


@bpy.app.handlers.persistent
def undo_post(*_args) -> None:
    if session.collection() is None:
        return
    again = _follow_undo if bpy.app.timers.is_registered(watch) else _open_again
    if not bpy.app.timers.is_registered(again):
        bpy.app.timers.register(again, first_interval=0.05)  # Blender is not ready inside the handler


def _follow_undo() -> None:
    """Ctrl+Z took back a view that was added or removed: the layout file, which it can't reach, follows."""
    if (the_sheet := session.sheet()) is None:
        return
    before = _layout
    placement.reconcile(the_sheet)
    load()
    if _layout != before:  # it is another sheet, and may be larger or smaller
        for _window, _area, region, space in session._views():
            if session.is_shown(space):
                session.frame(space, region)
    redraw()


def start() -> None:
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
    _handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), "WINDOW", "POST_VIEW")  # last added = drawn on top
    if not bpy.app.timers.is_registered(watch):
        bpy.app.timers.register(watch, first_interval=1.0)
    if not bpy.app.timers.is_registered(watch_tabs):
        bpy.app.timers.register(watch_tabs, first_interval=0.1)


def stop() -> None:
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
    if bpy.app.timers.is_registered(watch):
        bpy.app.timers.unregister(watch)
    if bpy.app.timers.is_registered(watch_tabs):
        bpy.app.timers.unregister(watch_tabs)
    forget()


def redraw() -> None:
    for _window, area, _region, _space in session._views():
        area.tag_redraw()
