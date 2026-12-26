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
"""Pictures on a sheet: renderings, photos, a map (diana-bonsai-fork).

A picture is copied into the project's "pictures" folder, so the project can be moved to another computer. The IFC
keeps which file, where and how large (metadata on the project, as for the views); the picture itself never goes into
the model. On the open sheet a picture is an object: G moves it, S scales it, X takes it away, Shift+D copies it.
Its caption stands under it, at the left edge, always in the same text size.
In the exported sheet pictures lie on the title block and under the views.
"""

import filecmp
import os
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

import bpy
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Vector

import bonsai.tool as tool

from . import add_views, placement, session
from .svg_scene import SVG, XLINK

PROPERTY = "Bilder"
FILE = "sheet_view_picture"  # on an object: its file, relative to the IFC
SIZE = "sheet_view_picture_size"  # its width and height in mm at scale 1
CAPTION = "sheet_view_picture_caption"
CAPTION_HEIGHT = "sheet_view_picture_caption_height"
CAPTION_SIZE = 3.0  # text height on paper, mm, until another is chosen
CAPTION_SIZES = (2.5, 3.0, 3.5, 5.0, 7.0)
CAPTION_SPACE = 7.0  # kept free under every picture
FOLDER = "pictures"
KINDS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp")


# --- files -----------------------------------------------------------------------------------------------------


def absolute(file: str) -> str:
    return os.path.normpath(os.path.join(os.path.dirname(tool.Ifc.get_path()), file.replace("\\", "/")))


def bring_into_project(path: str) -> str:
    """The picture's path relative to the IFC. One from outside the project's folder is copied into it."""
    home = os.path.dirname(os.path.abspath(tool.Ifc.get_path()))
    path = os.path.abspath(path)
    try:
        relative = os.path.relpath(path, home)
    except ValueError:  # another drive (Windows)
        relative = ".."
    if not relative.startswith(".."):
        return relative.replace("\\", "/")
    folder = Path(home, FOLDER)
    folder.mkdir(exist_ok=True)
    source, n = Path(path), 1
    target = folder / source.name
    while target.exists() and not filecmp.cmp(source, target, shallow=False):
        n += 1
        target = folder / f"{source.stem} {n}{source.suffix}"
    if not target.exists():
        shutil.copyfile(source, target)
    return f"{FOLDER}/{target.name}"


def pixels(path: str) -> tuple[int, int] | None:
    """The size as the picture is seen: a photo can be stored lying down. None: not a picture that can be read."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            w, h = image.size
            return (h, w) if image.getexif().get(0x0112, 1) in (5, 6, 7, 8) else (w, h)
    except Exception:
        return None


# --- the open sheet --------------------------------------------------------------------------------------------


def objects() -> list[bpy.types.Object]:
    col = session.collection()
    return sorted((o for o in col.objects if FILE in o), key=lambda o: o.name) if col else []


def size(obj) -> tuple[float, float]:
    """Width and height on paper. The height follows the width, so a picture is never squeezed."""
    w, h = obj[SIZE]
    scale = max(abs(obj.matrix_world.to_scale().x), 1e-4)
    return w * scale, h * scale


def set_width(obj, width: float) -> None:
    """mm on paper; its upper left corner stays where it is."""
    now = size(obj)[0]
    if width > 0 and abs(width - now) > 0.5:
        _now, high = size(obj)
        obj.scale *= width / now
        # its upper left corner stays: it is usually lined up with something
        more = (width - now) / 2 * session.MM
        obj.location += Vector((more, -more * high / now, 0.0))
        bpy.context.view_layer.update()


EDGE, STAMP = 20.0, 35.0  # mm round a picture that fills the sheet, and for the title below


def fill_sheet(obj) -> None:
    width, height = session.paper_size()
    w, h = size(obj)
    room = height - 2 * EDGE - STAMP
    set_width(obj, min(width - 2 * EDGE, room * w / h))
    at = session.to_world(width / 2, EDGE + room / 2)
    obj.location.x, obj.location.y = at.x, at.y
    bpy.context.view_layer.update()


def caption_height(obj) -> float:
    return float(obj.get(CAPTION_HEIGHT, CAPTION_SIZE))


def space_below(obj) -> float:
    """Kept free for the caption, if it has one."""
    return _space(caption_height(obj)) if str(obj.get(CAPTION, "")).strip() else 0.0


def _space(height: float) -> float:
    return CAPTION_SPACE * height / CAPTION_SIZE


def caption_svg(text: str, left: float, bottom: float, height: float = CAPTION_SIZE) -> ET.Element:
    """left, bottom: the picture's lower left corner on the paper, mm."""
    style = {"font-family": "Arial, Liberation Sans, sans-serif"}  # the drawing font has no Swedish letters
    at = {"x": f"{left:.3f}", "y": f"{bottom + height * 1.4:.3f}"}
    out = ET.Element(f"{SVG}text", {**at, "font-size": f"{height}", "fill": "#000000", **style})
    out.text = text
    return out


def add_object(
    file: str, x: float, y: float, width: float, height: float, caption: str = "", caption_size: float = CAPTION_SIZE
) -> bpy.types.Object:
    """x, y: its centre on the paper, mm."""
    w, h = width * session.MM / 2, height * session.MM / 2
    obj = session._add(session.collection(), Path(file).stem, session._quad("Picture", -w, -h, w, h), FILE, file)
    obj[SIZE] = (width, height)
    obj[CAPTION], obj[CAPTION_HEIGHT] = caption, caption_size
    obj.id_properties_ui(CAPTION).update(description="The text under the picture")
    obj.lock_scale = (False, False, False)
    obj.location = session.to_world(x, y)
    obj.matrix_world = Matrix.Translation(obj.location)  # known at once, for the next picture's free spot
    return obj


def build(the_sheet) -> None:
    for p in stored(the_sheet):
        add_object(p["file"], p["x"], p["y"], p["w"], p["h"], p.get("text", ""), p.get("size", CAPTION_SIZE))


def placed() -> list[dict]:
    """The pictures as they lie on the open sheet now."""
    out = []
    for obj in objects():
        x, y = session.to_paper(obj.matrix_world.translation)
        w, h = size(obj)
        out.append({"file": obj[FILE], **{k: round(v, 3) for k, v in zip("xywh", (x, y, w, h))}})
        if text := str(obj.get(CAPTION, "")).strip():
            out[-1]["text"] = text
        if abs(caption_height(obj) - CAPTION_SIZE) > 1e-3:
            out[-1]["size"] = round(caption_height(obj), 2)
    return out


# --- the IFC ---------------------------------------------------------------------------------------------------


def stored(the_sheet) -> list[dict]:
    _key, record = placement._record(placement._all(the_sheet.file, PROPERTY), the_sheet)
    out = []
    for p in (record or {}).get("pictures", ()):
        try:
            out.append({"file": str(p["file"]), **{k: float(p[k]) for k in "xywh"}})
            if p.get("text"):
                out[-1]["text"] = str(p["text"])
            if p.get("size"):
                out[-1]["size"] = float(p["size"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def store(the_sheet, pictures: list[dict]) -> bool:
    """False (and nothing touched) when the IFC has them so already."""
    if pictures == stored(the_sheet):
        return False
    data = placement._all(the_sheet.file, PROPERTY)
    key, _record = placement._record(data, the_sheet)
    if key is not None:
        del data[key]
    data = placement.of_known_sheets(the_sheet.file, data)
    if pictures:
        placement.put(data, the_sheet, {"pictures": pictures})
    placement.write(the_sheet.file, PROPERTY, data)
    return True


def add_to_svg(root: ET.Element, the_sheet, folder: str) -> None:
    """Into the sheet that is being exported to `folder`, above the title block and under the views."""
    children = list(root)
    at = next((i + 1 for i, g in enumerate(children) if g.get("data-type") == "titleblock"), 0)
    for i, p in enumerate(stored(the_sheet)):
        path = absolute(p["file"])
        try:
            path = os.path.relpath(path, folder)
        except ValueError:
            pass
        group = ET.Element(f"{SVG}g", {"data-type": "picture"})
        box = {"x": p["x"] - p["w"] / 2, "y": p["y"] - p["h"] / 2, "width": p["w"], "height": p["h"]}
        image = ET.SubElement(group, f"{SVG}image", {k: f"{v:.3f}" for k, v in box.items()})
        image.set(XLINK, quote(path.replace("\\", "/"), safe="/:"))
        if p.get("text"):
            group.append(caption_svg(p["text"], box["x"], box["y"] + p["h"], p.get("size", CAPTION_SIZE)))
        root.insert(at + i, group)


# --- buttons ---------------------------------------------------------------------------------------------------


def _taken() -> list[tuple[float, float, float, float]]:
    width, height = session.paper_size()
    taken = [(width - add_views.STAMP[0], height - add_views.STAMP[1], width, height)]
    _w, _h, _t, entries = placement.read_layout(placement.layout_path(session.sheet()))
    centres = session.centres()
    for entry in entries:
        box = add_views._box(entry)
        x, y = centres.get(entry.ref, entry.centre)
        dx, dy = x - entry.centre[0], y - entry.centre[1]
        taken.append((box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy))
    for obj in objects():
        (x, y), (w, h) = session.to_paper(obj.matrix_world.translation), size(obj)
        taken.append((x - w / 2, y - h / 2, x + w / 2, y + h / 2 + _space(caption_height(obj))))
    return taken


def _spots(shapes: list[float]) -> list[tuple[float, float, float, float]]:
    """(x, y, width, height) for pictures with these height/width: all equally high, as large as the free paper allows,
    but never more than half the sheet. In one row, unless that makes them much smaller than spread out. Where there is
    no room they lie in the middle, to be moved by hand."""
    paper, before, gap = session.paper_size(), _taken(), add_views.GAP

    def row(height):
        spot = add_views.free_spot(
            (sum(height / s for s in shapes) + gap * (len(shapes) - 1), height + CAPTION_SPACE), before, paper
        )
        if spot is None:
            return None
        x, out = spot[0], []
        for shape in shapes:
            out.append((x + height / shape / 2, spot[1] + height / 2, height / shape, height))
            x += height / shape + gap
        return out

    def spread(height):
        taken, out = list(before), []
        for shape in shapes:
            width = height / shape
            spot = add_views.free_spot((width, height + CAPTION_SPACE), taken, paper)
            if spot is None:
                return None
            taken.append((spot[0], spot[1], spot[0] + width, spot[1] + height + CAPTION_SPACE))
            out.append((spot[0] + width / 2, spot[1] + height / 2, width, height))
        return out

    def largest(way):
        height = min(paper[1] - 30, paper[0] / 2 * min(shapes), paper[1] / (2 if len(shapes) > 1 else 1))
        while height > 25:
            if found := way(height):
                return found
            height *= 0.92
        return None

    in_row, spread_out = largest(row), largest(spread)
    if in_row and in_row[0][3] >= 0.6 * spread_out[0][3]:
        return in_row
    if spread_out:
        return spread_out
    width = paper[0] / 4
    return [(paper[0] / 2 + 10 * i, paper[1] / 2 + 10 * i, width, width * shape) for i, shape in enumerate(shapes)]


def add(paths: list[str]) -> tuple[list[bpy.types.Object], list[str]]:
    """The new pictures, and the names of the files that are no pictures."""
    sizes = {path: pixels(path) for path in paths}
    good = [path for path in paths if sizes[path]]
    out = []
    for path, (x, y, w, h) in zip(good, _spots([sizes[p][1] / sizes[p][0] for p in good]) if good else ()):
        obj = add_object(bring_into_project(path), x, y, w, h)
        for _window, _area, _region, space in session.shown_views(everywhere=True):
            obj.local_view_set(space, True)
        out.append(obj)
    return out, [os.path.basename(path) for path in paths if not sizes[path]]


def _select_only(context, chosen) -> None:
    for obj in list(context.view_layer.objects.selected):
        if obj is not None:  # a view of the sheet that was open before is gone, but still counted
            obj.select_set(False)
    for obj in chosen:
        obj.select_set(True)
        context.view_layer.objects.active = obj


class AddPicture(bpy.types.Operator, ImportHelper):
    bl_idname = "bim.fork_sheet_picture_add"
    bl_label = "Add Picture"
    bl_description = (
        "Put a rendering, a photo or another picture on the sheet. You can also drop picture files on the sheet. "
        "G moves it, S scales it, X takes it away"
    )
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: bpy.props.StringProperty(default=";".join(f"*{k}" for k in KINDS), options={"HIDDEN"})
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: bpy.props.StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})
    display_type: bpy.props.EnumProperty(  # Blender's file window reads it: thumbnails, not names
        items=[
            ("DEFAULT", "Default", "", 0),
            ("LIST_VERTICAL", "Vertical List", "", 1),
            ("LIST_HORIZONTAL", "Horizontal List", "", 2),
            ("THUMBNAIL", "Thumbnails", "", 3),
        ],
        default="THUMBNAIL",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def invoke(self, context, event):
        if self.directory and self.files:  # dropped
            return self.execute(context)
        if not self.filepath and (path := tool.Ifc.get_path()):
            views = os.path.join(os.path.dirname(path), "Views")  # where Picture from Here puts them
            if os.path.isdir(views):
                self.filepath = os.path.join(views, "")
        return super().invoke(context, event)

    def execute(self, context):
        names = [f.name for f in self.files if f.name]
        paths = [os.path.join(self.directory, n) for n in names] or [self.filepath]
        return _add_all(self, context, paths)


def _add_all(operator, context, paths):
    try:
        done, failed = add(paths)
    except OSError as e:  # no room, no right to write in the project's folder
        operator.report({"ERROR"}, f"{os.path.basename(e.filename or paths[0])}: {e.strerror or e}")
        return {"CANCELLED"}
    if failed:
        operator.report({"WARNING"}, f"Not a picture that can be read: {', '.join(failed)}")
    if not done:
        return {"CANCELLED"}
    _select_only(context, done)
    from . import display

    display.load()
    display.redraw()
    return {"FINISHED"}


class PastePicture(bpy.types.Operator):
    bl_idname = "bim.fork_sheet_picture_paste"
    bl_label = "Paste Picture"
    bl_description = "Put the picture you have copied in another program on the sheet"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def execute(self, context):
        from PIL import Image, ImageGrab

        try:
            found = ImageGrab.grabclipboard()
        except Exception as e:  # Linux without wl-paste or xclip
            self.report({"ERROR"}, f"The clipboard can't be read here ({e}). Use Add Picture")
            return {"CANCELLED"}
        if isinstance(found, list):  # files copied in the file manager
            return _add_all(self, context, [f for f in found if f.lower().endswith(KINDS)])
        if not isinstance(found, Image.Image):
            self.report({"WARNING"}, "There is no picture on the clipboard")
            return {"CANCELLED"}
        folder = Path(absolute(FOLDER))
        folder.mkdir(exist_ok=True)
        n = 1
        while (path := folder / f"Pasted {n}.png").exists():
            n += 1
        found.save(path)
        return _add_all(self, context, [str(path)])


class DropPicture(bpy.types.FileHandler):
    bl_idname = "BIM_FH_fork_sheet_picture"
    bl_label = "Picture on Sheet"
    bl_import_operator = "bim.fork_sheet_picture_add"
    bl_file_extensions = ";".join(KINDS)

    @classmethod
    def poll_drop(cls, context):
        space = context.space_data
        return space is not None and space.type == "VIEW_3D" and session.is_shown(space)
