# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Lines and texts drawn on the sheet itself: a frame around a note, a heading over the views, a revision cloud.

Each is an object on the open sheet, so G, R, X, Shift+D, Ctrl+Z and Tab (the points of a line) work as usual. What
belongs to the building goes into the drawing instead. Like the pictures they are kept as metadata on the IFC project,
never as geometry in the model, and they lie on top of everything in the exported sheet.
"""

from __future__ import annotations

import functools
import json
import math
import xml.etree.ElementTree as ET

import bmesh
import bpy
from mathutils import Matrix, Vector

from bonsai.bim.module.revision import cloud

from . import placement, session
from .svg_scene import SVG

PROPERTY = "Linjer"
KIND = "sheet_view_mark"  # on an object: "line", "text" or "cloud"
PEN, DASH, ARROW = "sheet_view_pen", "sheet_view_dash", "sheet_view_arrow"
TEXT, HEIGHT = "sheet_view_text", "sheet_view_text_height"
WIDTH = "sheet_view_text_width"  # of its column, mm; 0: lines are as long as they were typed
MEMO = "sheet_view_memo"  # the number of the change memo a cloud belongs to, see revision/clouds.py
OWN = "sheet_view_own"  # the name of a cloud when it was made: a copy still has that of the first one
PENS = (0.13, 0.18, 0.25, 0.35, 0.5, 0.7)
DASHES = {"SOLID": "", "DASHED": "3 1.5", "DASHDOT": "8 1.5 0.5 1.5"}
FONT = "Arial, Liberation Sans, sans-serif"
CLOUD_FONT = "'OpenGost Type B TT', Arial, sans-serif"  # as in the drawings
CAPITAL = 0.716  # of the font size, in Arial: a 2.5 mm text has capitals of 2.5 mm, as in CAD
SPACING = 1.6  # from line to line, in text heights
ABOVE = 0.0005  # over the views, so a click reaches the line and not the view behind it


# --- the objects -----------------------------------------------------------------------------------------------


def objects() -> list[bpy.types.Object]:
    col = session.collection()
    return sorted((o for o in col.objects if KIND in o), key=lambda o: o.name) if col else []


def _new(name: str, mesh, kind: str) -> bpy.types.Object:
    obj = session._add(session.collection(), name, mesh, KIND, kind)
    obj.lock_rotation = (True, True, False)
    for _window, _area, _region, space in session.shown_views(everywhere=True):
        obj.local_view_set(space, True)
    return obj


def add_line(points, closed: bool = False, pen: float = 0.25, dash: str = "SOLID", arrow: bool = False):
    """points: on the paper, mm. The object's origin is the first of them."""
    world = [session.to_world(*p) for p in points]
    n = len(world)
    edges = [(i, i + 1) for i in range(n - 1)] + ([(n - 1, 0)] if closed else [])
    mesh = bpy.data.meshes.new("Sheet Line")
    mesh.from_pydata([p - world[0] for p in world], edges, [])
    obj = _new("Sheet Line", mesh, "line")
    obj[PEN], obj[DASH], obj[ARROW] = pen, dash, int(arrow)
    obj.location = world[0] + Vector((0, 0, ABOVE))
    obj.matrix_world = Matrix.Translation(obj.location)
    return obj


def add_text(x: float, y: float, text: str, height: float = 2.5, turn: float = 0.0, width: float = 0.0):
    """x, y: the upper left corner on the paper, mm. turn: degrees, anticlockwise. width: of its column, 0: none."""
    obj = _new("Sheet Text", bpy.data.meshes.new("Sheet Text"), "text")
    obj[TEXT], obj[HEIGHT], obj[WIDTH] = text, height, width
    obj.location = session.to_world(x, y) + Vector((0, 0, ABOVE))
    obj.rotation_euler.z = math.radians(turn)
    obj.matrix_world = Matrix.Translation(obj.location) @ Matrix.Rotation(math.radians(turn), 4, "Z")
    fit(obj)
    return obj


def add_cloud(points, tip=None, note: str = "", memo: str = "", height: float = 2.5, start=None):
    """A revision cloud round these corners, with a line from start to a triangle at tip and the words after it."""
    world = [session.to_world(*p) for p in points]
    n = len(world)
    edges = [(i, (i + 1) % n) for i in range(n)]
    if tip is not None:
        world += [session.to_world(*(start or cloud.start_of_line(list(points), tip))), session.to_world(*tip)]
        edges.append((n, n + 1))
    mesh = bpy.data.meshes.new("Revision Cloud")
    mesh.from_pydata([p - world[0] for p in world], edges, [])
    obj = _new("Revision Cloud", mesh, "cloud")
    obj[TEXT], obj[HEIGHT], obj[MEMO], obj[OWN] = note, height, memo, obj.name
    obj.location = world[0] + Vector((0, 0, ABOVE))
    obj.matrix_world = Matrix.Translation(obj.location)
    return obj


def memo_of(obj) -> str:
    """The number of the change memo a cloud belongs to. A copy is a new change: it belongs to none yet."""
    first = bpy.data.objects.get(own) if (own := str(obj.get(OWN, ""))) and own != obj.name else None
    return "" if first is not None and first.get(OWN) == own else str(obj.get(MEMO, "")).strip()


def _long(row: str, height: float) -> float:
    from . import display

    font, size = display.font_for(FONT), height / CAPITAL
    return font.layout(row)[1] * size if font else len(row) * size * 0.55


@functools.lru_cache(maxsize=500)
def rows_of(text: str, height: float, width: float = 0.0) -> tuple[tuple[int, int], ...]:
    """Where each line begins and ends in the text. In a column a line goes on to the next at a space."""
    out, at = [], 0
    for typed in text.split("\n"):
        begins, end = at, at + len(typed)
        while width > 0 and _long(text[begins:end], height) > width:
            fits, look = 0, begins
            while (space := text.find(" ", look, end)) >= 0 and (
                not fits or _long(text[begins:space], height) <= width
            ):
                if space > begins and _long(text[begins:space], height) <= width:
                    fits = space
                elif fits or space > begins:
                    fits = fits or space  # one word that is longer than the column stands alone
                    break
                look = space + 1
            if not fits:
                break
            out.append((begins, fits))
            begins = fits + 1
        out.append((begins, end))
        at = end + 1
    return tuple(out)


def text_size(text: str, height: float, width: float = 0.0) -> tuple[float, float]:
    rows = rows_of(text, height, width)
    wide = max(_long(text[a:b], height) for a, b in rows)
    return max(wide, height * 0.5, width), height * (1 + SPACING * (len(rows) - 1))


def fit(obj) -> None:
    """The area to click on follows the text."""
    w, h = text_size(str(obj[TEXT]), obj[HEIGHT], float(obj.get(WIDTH, 0.0)))
    m, mesh = session.MM, obj.data
    corners = [(0, -h * m * 1.25, 0), (w * m, -h * m * 1.25, 0), (w * m, h * m * 0.15, 0), (0, h * m * 0.15, 0)]
    if len(mesh.vertices) == 4 and all((v.co - Vector(c)).length < 1e-6 for v, c in zip(mesh.vertices, corners)):
        return
    mesh.clear_geometry()
    mesh.from_pydata(corners, [], [(0, 1, 2, 3)])
    mesh.update()


def chains(count: int, edges: list[tuple[int, int]]) -> list[tuple[list[int], bool]]:
    """[(points in order, closed?)] of a line's mesh, however the user has edited it."""
    near: dict[int, list[int]] = {i: [] for i in range(count)}
    for a, b in edges:
        near[a].append(b), near[b].append(a)
    left, out = {frozenset(e) for e in edges if e[0] != e[1]}, []

    def walk(i):
        path = [i]
        while (on := next((j for j in near[path[-1]] if frozenset((path[-1], j)) in left), None)) is not None:
            left.discard(frozenset((path[-1], on)))
            path.append(on)
            if len(near[on]) != 2:
                break
        return path

    for i in range(count):  # from the loose ends and the crossings first, then what is left: closed ones
        while len(near[i]) != 2 and any(i in e for e in left):
            out.append((walk(i), False))
    for i in range(count):
        if any(i in e for e in left):
            path = walk(i)
            closed = len(path) > 2 and path[0] == path[-1]
            out.append((path[:-1] if closed else path, closed))
    return out


def lines_of(obj) -> list[tuple[list[Vector], bool]]:
    """The line in Blender's coordinates, also while its points are being edited."""
    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.index_update()
        points, edges = [v.co.copy() for v in bm.verts], [(e.verts[0].index, e.verts[1].index) for e in bm.edges]
    else:
        points, edges = [v.co for v in obj.data.vertices], [tuple(e.vertices) for e in obj.data.edges]
    points = [obj.matrix_world @ p for p in points]
    return [([points[i] for i in path], closed) for path, closed in chains(len(points), edges)]


def as_data(obj) -> list[dict]:
    """What is stored and drawn, in mm on the paper. One line object can have several separate lines."""
    if obj[KIND] == "text":
        x, y = session.to_paper(obj.matrix_world.translation)
        turn = math.degrees(obj.matrix_world.to_euler().z)
        text = str(obj.get(TEXT, "")).rstrip()
        out = {"text": text, "x": round(x, 3), "y": round(y, 3), "h": round(float(obj[HEIGHT]), 3)}
        if abs(turn) > 0.01:
            out["turn"] = round(turn, 2)
        if obj.get(WIDTH, 0.0) > 0:
            out["w"] = round(float(obj[WIDTH]), 3)
        return [out] if text.strip() else []
    if obj[KIND] == "cloud":
        from bonsai.bim.module.revision import clouds

        place = clouds.Place([([session.to_paper(p) for p in points], closed) for points, closed in lines_of(obj)])
        out = {"cloud": [[round(v, 3) for v in p] for p in place.outline], "h": round(float(obj.get(HEIGHT, 2.5)), 3)}
        if place.tip:
            out["start"], out["tip"] = ([round(v, 3) for v in p] for p in (place.start, place.tip))
        out.update({k: text for k, text in (("note", str(obj.get(TEXT, "")).strip()), ("pm", memo_of(obj))) if text})
        return [out] if place.outline else []
    out = []
    for points, closed in lines_of(obj):
        data = {"points": [[round(v, 3) for v in session.to_paper(p)] for p in points], "pen": round(obj[PEN], 2)}
        if closed:
            data["closed"] = True
        if obj.get(DASH, "SOLID") != "SOLID":
            data["dash"] = obj[DASH]
        if obj.get(ARROW):
            data["arrow"] = True
        out.append(data)
    return out


def placed(kind: str = "") -> list[dict]:
    return [data for obj in objects() if kind in ("", obj[KIND]) for data in as_data(obj)]


def build(the_sheet) -> None:
    for d in stored(the_sheet):
        if "text" in d:
            add_text(d["x"], d["y"], d["text"], d["h"], d.get("turn", 0.0), d.get("w", 0.0))
        elif "cloud" in d:
            add_cloud(d["cloud"], d.get("tip"), d.get("note", ""), d.get("pm", ""), d["h"], d.get("start"))
        else:
            add_line(d["points"], d.get("closed", False), d["pen"], d.get("dash", "SOLID"), d.get("arrow", False))


# --- the IFC ---------------------------------------------------------------------------------------------------


def _checked(d: dict) -> dict | None:
    try:
        if "text" in d:
            out = {"text": str(d["text"]), **{k: float(d[k]) for k in ("x", "y", "h")}}
            if d.get("turn"):
                out["turn"] = float(d["turn"])
            if d.get("w"):
                out["w"] = max(float(d["w"]), 0.0)
            return out if out["h"] > 0 else None
        if "cloud" in d:
            out = {"cloud": [[float(x), float(y)] for x, y in d["cloud"]], "h": float(d["h"])}
            out.update({k: [float(d[k][0]), float(d[k][1])] for k in ("start", "tip") if d.get(k)})
            out.update({k: str(d[k]) for k in ("note", "pm") if d.get(k)})
            return out if out["h"] > 0 and len(out["cloud"]) > 1 else None
        out = {"points": [[float(x), float(y)] for x, y in d["points"]], "pen": float(d["pen"])}
        for key in ("closed", "arrow"):
            if d.get(key):
                out[key] = True
        if d.get("dash") in DASHES and d["dash"] != "SOLID":
            out["dash"] = d["dash"]
        return out if len(out["points"]) > 1 else None
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def stored(the_sheet, data: dict | None = None, kind: str = "") -> list[dict]:
    """data: what the project has for all its sheets, for who asks about many. kind: only those with this key."""
    _key, record = placement._record(data or placement._all(the_sheet.file, PROPERTY), the_sheet)
    found = [d for d in (record or {}).get("marks", ()) if isinstance(d, dict) and (not kind or kind in d)]
    return [ok for d in found if (ok := _checked(d))]


def _sorted(marks: list[dict]) -> list[str]:
    return sorted(json.dumps(m, sort_keys=True) for m in marks)


def store(the_sheet, marks: list[dict]) -> bool:
    """False (and nothing touched) when the IFC has them so already."""
    if _sorted(marks) == _sorted(stored(the_sheet)):
        return False
    data = placement._all(the_sheet.file, PROPERTY)
    key, _found = placement._record(data, the_sheet)
    if key is not None:
        del data[key]
    data = placement.of_known_sheets(the_sheet.file, data)
    if marks:
        placement.put(data, the_sheet, {"marks": marks})
    placement.write(the_sheet.file, PROPERTY, data)
    return True


# --- as SVG: on screen, in the PDF and in the DXF --------------------------------------------------------------


def _figure(d: dict) -> cloud.Figure:
    return cloud.figure(d["cloud"], d.get("start"), d.get("tip"), d.get("note", ""), d["h"])


def to_svg(d: dict, dx: float = 0.0, dy: float = 0.0) -> ET.Element:
    group = ET.Element(f"{SVG}g", {"data-type": "sheet-mark"})
    if "cloud" in d:
        group.set("transform", f"translate({-dx:.3f} {-dy:.3f})")
        group.extend(cloud.svg(_figure(d), CLOUD_FONT))
        return group
    if "text" in d:
        turn = f" rotate({-d['turn']:g})" if d.get("turn") else ""
        group.set("transform", f"translate({d['x'] - dx:.3f} {d['y'] - dy:.3f}){turn}")
        rows = rows_of(d["text"], d["h"], d.get("w", 0.0))
        for i, row in enumerate(d["text"][a:b] for a, b in rows):
            at = {"x": "0", "y": f"{d['h'] * (1 + SPACING * i):.3f}", "font-size": f"{d['h'] / CAPITAL:.4f}"}
            text = ET.SubElement(group, f"{SVG}text", {**at, "font-family": FONT, "fill": "#000000"})
            text.text = row
        return group
    points = [(x - dx, y - dy) for x, y in d["points"]]
    style = {"fill": "none", "stroke": "#000000", "stroke-width": f"{d['pen']:g}", "stroke-linejoin": "miter"}
    if pattern := DASHES.get(d.get("dash", "SOLID")):
        style["stroke-dasharray"] = pattern
    tag = "polygon" if d.get("closed") else "polyline"
    ET.SubElement(group, f"{SVG}{tag}", {"points": " ".join(f"{x:.3f},{y:.3f}" for x, y in points), **style})
    if d.get("arrow") and not d.get("closed"):
        (ax, ay), (bx, by) = points[-2], points[-1]
        length = math.hypot(bx - ax, by - ay)
        if length > 1e-6:
            ux, uy = (bx - ax) / length, (by - ay) / length
            long, half = 2.2 + 2 * d["pen"], 0.6 + 0.5 * d["pen"]
            tip = [(bx, by), *((bx - ux * long + s * uy * half, by - uy * long - s * ux * half) for s in (1, -1))]
            corners = " ".join(f"{x:.3f},{y:.3f}" for x, y in tip)
            ET.SubElement(group, f"{SVG}polygon", {"points": corners, "fill": "#000000", "stroke": "none"})
    return group


def box(d: dict) -> tuple[float, float, float, float]:
    """Left, top, right, bottom on the paper with some room around."""
    if "text" in d:
        w, h = text_size(d["text"], d["h"], d.get("w", 0.0))
        reach = math.hypot(w, h) + d["h"]
        if not d.get("turn"):
            return d["x"] - d["h"], d["y"] - d["h"], d["x"] + w + d["h"], d["y"] + h + d["h"]
        return d["x"] - reach, d["y"] - reach, d["x"] + reach, d["y"] + reach
    if "cloud" in d:
        from . import display

        font, size = display.font_for(CLOUD_FONT), d["h"] / cloud.CAPITAL
        note = d.get("note", "")
        x0, y0, x1, y1 = cloud.box(_figure(d), font.layout(note)[1] * size if font else len(note) * size * 0.6)
        return x0 - 5, y0 - 5, x1 + 5, y1 + 5
    xs, ys = [p[0] for p in d["points"]], [p[1] for p in d["points"]]
    return min(xs) - 5, min(ys) - 5, max(xs) + 5, max(ys) + 5


def add_to_svg(root: ET.Element, the_sheet) -> None:
    from bonsai.bim.module.revision import clouds

    for d in stored(the_sheet):
        if "cloud" not in d or clouds.index().mark_is_printed(the_sheet, d):
            root.append(to_svg(d))
