# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2027 diana-bonsai-fork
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

"""The revision clouds of a project: which change memo each belongs to, which of them are shown, and how they come into a
drawing.

A cloud in a drawing is an IfcAnnotation, REVISION_CLOUD as Bonsai has it, with the class "pm-cloud": a closed line round
what was changed and, loose from it, a line to the small triangle. The words are its Description. It belongs to a memo by
an ordinary document association. A cloud drawn straight on a sheet is one of the sheet's own marks (sheet_view/marks.py)
and has the memo's number.

Only the newest matters on paper: a sheet shows the clouds of the last memo that touched it, the open one included.

Clouds are the last group in a drawing's SVG and are worked out from the IFC alone. So when a memo is issued or taken
back, that group is written anew without the whole drawing having to be made again. A view may be on two sheets that were
not changed by the same memo: so a sheet puts in its own clouds when it is shown or built, and the file is left alone."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
import zlib

import bpy
import ifcopenshell.api.document
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.drawing import drawing_font

from . import cloud, core

TYPE, CLASS = "REVISION_CLOUD", "pm-cloud"
IN_DRAWING, ON_SHEET = 3.0, 2.5  # mm, the height of the words
_GROUP = re.compile(r'<g\s(?:[^>]*\s)?data-type="revision-clouds"[^>]*>.*?</g>\n?', re.S)  # also as Inkscape saves it
failed: list[str] = []  # files that could not be written, for who wants to tell
looked_at = 0  # the memo whose clouds are looked at on the screen, 0: those that are printed


def is_ours(element) -> bool:
    """A cloud of this kind; the ones Bonsai had before are drawn as they were."""
    if element is None or not element.is_a("IfcAnnotation") or element.ObjectType != TYPE:
        return False
    classes = ifcopenshell.util.element.get_pset(element, "EPset_Annotation", "Classes")
    return CLASS in (classes or "").split()


def memo_of(element):
    for rel in element.HasAssociations or ():
        if rel.is_a("IfcRelAssociatesDocument") and getattr(rel.RelatingDocument, "Scope", None) == core.ISSUE:
            return rel.RelatingDocument
    return None


def give(ifc_file, element, memo) -> None:
    """The cloud belongs to this memo and to no other."""
    if (now := memo_of(element)) == memo:
        return
    if now is not None:
        ifcopenshell.api.document.unassign_document(ifc_file, products=[element], document=now)
    ifcopenshell.api.document.assign_document(ifc_file, products=[element], document=memo)


def copied(old_to_new: dict) -> None:
    """A copy is a new change: it is not in a memo that has been issued already."""
    new = [e for found in old_to_new.values() for e in found if is_ours(e)]
    if not new:
        return
    ifc_file = tool.Ifc.get()
    open_memo = core.open_memo(ifc_file)
    for element in new:
        if (memo := memo_of(element)) is None or memo == open_memo:
            continue
        ifcopenshell.api.document.unassign_document(ifc_file, products=[element], document=memo)
        if open_memo is not None:
            give(ifc_file, element, open_memo)
    forget()


# --- what belongs together -------------------------------------------------------------------------------------


class Index:
    """One look at the project: clouds, drawings, sheets and memos."""

    def __init__(self, ifc_file):
        self.file = ifc_file
        memo = core.open_memo(ifc_file)
        self.open = core.number_of(memo) if memo else 0
        memos = sorted(core.issues(ifc_file), key=lambda d: d.id()) if core.supported(ifc_file) else []
        self.order = {core.number_of(m): i for i, m in enumerate(memos, 1)}  # as they were made, see core.last
        self.clouds: dict[int, list] = {}  # by drawing
        self.numbers: dict[int, int] = {}  # of each cloud's memo; 0: none, always shown
        annotations = ifc_file.by_type("IfcAnnotation")
        for element in annotations:
            if element.ObjectType != TYPE or not is_ours(element):
                continue
            drawing = tool.Drawing.get_annotation_drawing(element)
            if drawing is None:
                continue
            self.clouds.setdefault(drawing.id(), []).append(element)
            # One that was copied has lost its memo: it belongs to the one being worked on.
            memo = memo_of(element)
            self.numbers[element.id()] = core.number_of(memo) if memo else self.open
        where = {}
        for drawing in annotations:
            if drawing.ObjectType == "DRAWING" and (document := tool.Drawing.get_drawing_document(drawing)):
                where[document.Location] = drawing
        self.where = where
        self.sheets = core.sheets(ifc_file)
        self.drawings: dict[int, list] = {}  # by sheet
        self.on: dict[int, list] = {}  # the sheets a drawing is on
        for sheet in self.sheets:
            found = []
            for reference in tool.Drawing.get_document_references(sheet):
                if tool.Drawing.get_reference_description(reference) == "DRAWING":
                    if (drawing := where.get(reference.Location)) is not None and drawing not in found:
                        found.append(drawing)
                        self.on.setdefault(drawing.id(), []).append(sheet)
            self.drawings[sheet.id()] = found
        self.marks = _marks_of(ifc_file, self.sheets)

    def drawing_at(self, path: str):
        """The drawing that has this SVG."""
        for location, drawing in self.where.items():
            if os.path.basename((location or "").replace("\\", "/")) != os.path.basename(path):
                continue
            if os.path.normcase(os.path.abspath(tool.Ifc.resolve_uri(location))) == os.path.normcase(
                os.path.abspath(path)
            ):
                return drawing
        return None

    def of_sheet(self, sheet, number: int) -> list[tuple[str, object]]:
        """(words, the cloud) of a memo's clouds on this sheet, in its views and on itself."""
        out = []
        for drawing in self.drawings.get(sheet.id(), ()):
            for element in self.clouds.get(drawing.id(), ()):
                if self.numbers[element.id()] == number:
                    out.append((words_of(element), element))
        out += [(d.get("note", ""), d) for d in self.marks.get(sheet.id(), ()) if self.number(d) == number]
        return out

    def number(self, mark: dict) -> int:
        try:
            return int(mark.get("pm") or self.open)
        except ValueError:
            return 0

    def newest(self, sheet) -> int:
        """The last memo that touched this sheet, 0 when none has."""
        if self.open and self.of_sheet(sheet, self.open):
            return self.open
        records = core.records(sheet) if core.supported(self.file) else []
        return core._num(records[-1].Purpose) if records else 0

    def printed(self, drawing, sheet=None) -> list:
        """The clouds that are to be seen in a drawing: on this sheet, or else in the drawing by itself."""
        clouds = self.clouds.get(drawing.id(), [])
        if not clouds:
            return []
        if sheet is not None:
            numbers = [self.newest(sheet)]
        else:
            sheets = self.on.get(drawing.id())
            numbers = [self.newest(s) for s in sheets] if sheets else [self.numbers[c.id()] for c in clouds]
        newest = max(numbers, key=lambda n: self.order.get(n, 0))
        return [c for c in clouds if self.numbers[c.id()] in (0, newest)]

    def on_screen(self, drawing, sheet=None) -> list:
        if number := looking():
            return [c for c in self.clouds.get(drawing.id(), ()) if self.numbers[c.id()] == number]
        return self.printed(drawing, sheet)

    def mark_is_printed(self, sheet, mark: dict) -> bool:
        return self.number(mark) in (0, self.newest(sheet))

    def mark_is_on_screen(self, sheet, mark: dict) -> bool:
        return self.number(mark) == number if (number := looking()) else self.mark_is_printed(sheet, mark)

    def count(self, number: int) -> int:
        return sum(n == number for n in self.numbers.values()) + sum(
            self.number(d) == number for marks in self.marks.values() for d in marks
        )


def _marks_of(ifc_file, sheets: list) -> dict[int, list[dict]]:
    """The clouds drawn on the sheets themselves; of the open sheet as they are now."""
    from bonsai.bim.module.sheet_view import marks, placement, session

    data, now = placement._all(ifc_file, marks.PROPERTY), session.sheet()
    out = {s.id(): marks.stored(s, data, "cloud") for s in sheets} if data else {}
    if now is not None:
        out[now.id()] = [d for d in marks.placed("cloud") if "cloud" in d]
    return out


_index: tuple | None = None


def index() -> Index:
    """Kept until something in the project changes (see data.py)."""
    global _index
    from bonsai.bim.module.sheet_view import marks

    ifc_file = tool.Ifc.get()
    drawn = tuple((o.name, marks.memo_of(o), o.get(marks.TEXT)) for o in marks.objects() if o[marks.KIND] == "cloud")
    if _index is None or _index[0] is not ifc_file or _index[1] != drawn:
        _index = (ifc_file, drawn, Index(ifc_file))
    return _index[2]


def forget() -> None:
    global _index
    _index = None


def looking() -> int:
    """The memo whose clouds are looked at, 0 when it is gone (after Ctrl+Z)."""
    return looked_at if looked_at and looked_at in index().order else 0


def words_of(element) -> str:
    return element.Description or ""


def renumber(ifc_file, before: int, number: int) -> None:
    """The clouds on the sheets themselves know their memo by its number."""
    _marks(ifc_file, before, lambda mark: {**mark, "pm": str(number)})


def adopt(ifc_file, memo) -> None:
    """A cloud without a memo, for instance a copy, is the open memo's from now on."""
    number = core.number_of(memo)
    for found in index().clouds.values():
        for element in found:
            if index().numbers[element.id()] == number and memo_of(element) is None:
                give(ifc_file, element, memo)
    _marks(ifc_file, 0, lambda mark: {**mark, "pm": str(number)})
    forget()


def delete(ifc_file, number: int) -> int:
    """All clouds of a memo, in drawings and on sheets. Returns how many."""
    count = index().count(number)
    for found in list(index().clouds.values()):
        for element in found:
            if index().numbers[element.id()] != number:
                continue
            if obj := tool.Ifc.get_object(element):
                tool.Geometry.delete_ifc_object(obj)
            else:
                ifcopenshell.api.root.remove_product(ifc_file, product=element)
    _marks(ifc_file, number, lambda mark: None)
    _marks(ifc_file, 0, lambda mark: None)
    forget()
    return count


def _marks(ifc_file, number: int, change) -> None:
    """Change the clouds of a memo on every sheet; on the open one what is seen as well. number 0: those without one."""
    from bonsai.bim.module.sheet_view import marks, session

    for sheet in core.sheets(ifc_file):
        before = marks.stored(sheet)
        after = [change(m) if "cloud" in m and (m.get("pm") or "0") == str(number) else m for m in before]
        if after != before:
            marks.store(sheet, [m for m in after if m is not None])
    if session.sheet() is not None:
        for obj in marks.objects():
            if obj[marks.KIND] == "cloud" and (marks.memo_of(obj) or "0") == str(number):
                if (data := change({})) is None:
                    bpy.data.objects.remove(obj, do_unlink=True)
                else:
                    obj[marks.MEMO], obj[marks.OWN] = data["pm"], obj.name


# --- where a cloud lies in its drawing -------------------------------------------------------------------------


class Place:
    """The outline and the line of a cloud, in whatever coordinates they were given in."""

    def __init__(self, chains: list[tuple[list, bool]]):
        closed, loose = [], []
        for points, is_closed in chains:
            points = [tuple(float(v) for v in p[:2]) for p in points]
            if not is_closed and len(points) > 3 and np.allclose(points[0], points[-1], atol=1e-6):
                points, is_closed = points[:-1], True
            (closed if is_closed else loose).append(points)
        loose.sort(key=len)
        if not closed and loose and len(loose[-1]) > 2:
            closed = [loose.pop()]  # its last side was taken away while editing: closed again
        self.outline = closed[0] if closed else []
        self.start = self.tip = None
        if loose and self.outline:
            ends = loose[0][0], loose[0][-1]
            self.start, self.tip = sorted(ends, key=self._away)

    def _away(self, point) -> float:
        ring, best = self.outline, np.inf
        p = np.array(point)
        for a, b in zip(ring, ring[1:] + ring[:1]):
            a, along = np.array(a), np.array(b) - np.array(a)
            t = np.clip((p - a) @ along / max(float(along @ along), 1e-18), 0, 1)
            best = min(best, float(np.linalg.norm(a + along * t - p)))
        return best

    def figure(self, to_paper, text: str, height: float) -> cloud.Figure:
        """to_paper: from a point to mm on the paper, y down."""
        if not self.outline:
            return cloud.Figure([], [], None)
        start, tip = (to_paper(self.start), to_paper(self.tip)) if self.tip else (None, None)
        return cloud.figure([to_paper(p) for p in self.outline], start, tip, text, height)


def _chains_in_ifc(element) -> list[tuple[list, bool]]:
    """The lines of an annotation, in the project's units and place."""
    from bonsai.bim.module.sheet_view import marks

    found = []
    for shape in element.Representation.Representations if element.Representation else ():
        items = list(shape.Items)
        while items:
            item = items.pop(0)
            if item.is_a("IfcGeometricSet"):
                items += item.Elements
            elif item.is_a("IfcPolyline"):
                found.append([p.Coordinates for p in item.Points])
            elif item.is_a("IfcIndexedPolyCurve"):
                points = item.Points.CoordList
                for indices in (
                    [s.wrappedValue for s in item.Segments] if item.Segments else [range(1, len(points) + 1)]
                ):
                    found.append([points[i - 1] for i in indices])
    # Bonsai joins points that lie on each other, and cuts lines where it likes: put together again by place.
    corners, edges = {}, set()
    for points in found:
        ids = [corners.setdefault(tuple(round(v, 4) for v in (*p, 0.0)[:3]), len(corners)) for p in points]
        edges |= {(a, b) for a, b in zip(ids, ids[1:]) if a != b and (b, a) not in edges}
    if not edges:
        return []
    matrix = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)
    flat = np.array(list(corners), float) @ matrix[:3, :3].T + matrix[:3, 3]
    return [([flat[i] for i in path], closed) for path, closed in marks.chains(len(flat), sorted(edges))]


def place(element, drawing) -> Place:
    """In metres from the middle of the drawing, y up. As it lies in Blender when it is loaded: it may have been moved
    and not been written down yet."""
    from bonsai.bim.module.sheet_view import marks

    obj, camera = tool.Ifc.get_object(element), tool.Ifc.get_object(drawing)
    if obj is not None and camera is not None and obj.type == "MESH":
        chains, matrix = marks.lines_of(obj), np.array(camera.matrix_world)
    else:
        unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        chains = [([p * unit for p in points], closed) for points, closed in _chains_in_ifc(element)]
        matrix = ifcopenshell.util.placement.get_local_placement(drawing.ObjectPlacement)
        matrix[:3, 3] *= unit
    inverse = np.linalg.inv(matrix)
    return Place([([inverse[:3, :3] @ np.array(p) + inverse[:3, 3] for p in points], c) for points, c in chains])


# --- in the drawing's SVG --------------------------------------------------------------------------------------


def _group(drawing, clouds: list, width: float, height: float, scale: float) -> str:
    """scale: mm on the paper for a metre"""
    ET.register_namespace("", "http://www.w3.org/2000/svg")  # without ns0: before every name
    parts = []
    for element in sorted(clouds, key=lambda e: e.GlobalId):
        classes = f"GlobalId-{element.GlobalId} IfcAnnotation {CLASS} PredefinedType-REVISIONCLOUD"
        figure = place(element, drawing).figure(
            lambda p: (width / 2 + p[0] * scale, height / 2 - p[1] * scale), words_of(element), IN_DRAWING
        )
        for part in cloud.svg(figure, drawing_font.CSS, classes):
            parts.append(ET.tostring(part, encoding="unicode").replace(' xmlns="http://www.w3.org/2000/svg"', ""))
    if not parts:
        return ""
    body = "\n".join(parts)
    return f'<g data-type="revision-clouds" data-clouds="{zlib.crc32(body.encode()):08x}">\n{body}\n</g>\n'


def _size(text: str, drawing) -> tuple[float, float, float] | None:
    """(width, height, mm for a metre) of a drawing, from the beginning of its SVG. That says no scale when it is not to
    be measured in (NTS): then as the IFC has it."""
    root = re.search(r"<svg\b[^>]*>", text)
    box = (
        re.search(r'viewBox="\s*[\d.e+-]+[\s,]+[\d.e+-]+[\s,]+([\d.e+-]+)[\s,]+([\d.e+-]+)', root.group(0))
        if root
        else None
    )
    scale = re.search(r'data-scale="\s*([\d.]+)\s*:\s*([\d.]+)', root.group(0)) if root else None
    if box is None:
        return None
    if scale is not None:
        ratio = float(scale.group(1)) / float(scale.group(2))
    else:
        try:
            ratio = tool.Drawing.get_scale_ratio(ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Scale"))
        except (AttributeError, ValueError, ZeroDivisionError):
            return None
    return float(box.group(1)), float(box.group(2)), 1000 * ratio


def _with(text: str, drawing, wanted: list) -> str:
    """The SVG of a drawing with these clouds and no others. As it was when it can't be done."""
    if not wanted and not _GROUP.search(text):
        return text
    size, end = _size(text, drawing), text.rfind("</svg>")
    if (
        size is None
        or end < 0
        or ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "HasAnnotation") is False
    ):
        return text
    new, now = _group(drawing, wanted, *size), _GROUP.findall(text)
    if now == [new] or not now and not new:
        return text
    text = _GROUP.sub("", text)
    end = text.rfind("</svg>")
    return text[:end] + new + text[end:]


def freshen(drawing, path: str = "") -> bool:
    """The right clouds in the drawing's SVG. False when they were there already."""
    document = None if path else tool.Drawing.get_drawing_document(drawing)
    path = path or (tool.Drawing.get_document_uri(document) if document else "") or ""
    if not os.path.isfile(path):
        return False
    with open(path, encoding="utf-8") as file:
        text = file.read()
    if (new := _with(text, drawing, index().printed(drawing))) == text:
        return False
    with open(path, "w", encoding="utf-8") as file:
        file.write(new)
    return True


def for_sheet(text: str, drawing, sheet) -> str:
    """The SVG of a drawing as it is printed on this sheet."""
    return _with(text, drawing, index().printed(drawing, sheet))


def instead(text: str, drawing, sheet=None) -> str:
    """The SVG of a drawing as it is to be seen on the screen: with the clouds that are looked at."""
    return _with(text, drawing, index().on_screen(drawing, sheet))


def signature(drawing, sheet) -> int:
    """Changes when other clouds are to be seen in this view of the sheet."""
    return zlib.crc32(_group(drawing, index().on_screen(drawing, sheet), 1000.0, 1000.0, 10.0).encode())


def freshen_at(path) -> str:
    """Before the SVG of a drawing is opened, or made a PDF or DXF of. Any other file is left alone. Never stops it, but
    says what went wrong, which is kept in failed too."""
    if tool.Ifc.get() is None:
        return ""
    forget()
    try:
        if (drawing := index().drawing_at(str(path))) is not None:
            freshen(drawing, str(path))
    except (OSError, UnicodeDecodeError) as e:
        why = f"{os.path.basename(str(path))} could not be written, so it may have old revision clouds ({e.__class__.__name__}). Is it open in another program?"
        print("Revision clouds:", why)
        if why not in failed:
            failed.append(why)
        return why
    return ""


def follow() -> None:
    """After a change to a memo or a cloud: the open drawing and the open sheet. The SVG files of the drawings follow when
    they are used, so that a cloud costs nothing in a large project."""
    global looked_at
    forget()
    looked_at = looking()
    show_right_ones()


# --- on the screen ---------------------------------------------------------------------------------------------


def show_right_ones() -> None:
    """Hide the clouds of earlier memos in the open drawing and on the open sheet."""
    from bonsai.bim.module.drawing.data import DecoratorData
    from bonsai.bim.module.sheet_view import display, session

    if (drawing := active_drawing()) is not None:
        hide_earlier(drawing)
        DecoratorData.is_loaded = False
    if session.collection() is not None:
        display.load()
        display.redraw()


def hide_earlier(drawing) -> None:
    """The clouds of earlier memos in an open drawing."""
    shown = index().on_screen(drawing)
    for element in index().clouds.get(drawing.id(), ()):
        _hide(tool.Ifc.get_object(element), element not in shown)


def hide_marks(sheet) -> None:
    """The same for the clouds on the open sheet itself."""
    from bonsai.bim.module.sheet_view import marks

    for obj in marks.objects():
        if obj[marks.KIND] == "cloud" and (data := marks.as_data(obj)):
            _hide(obj, not index().mark_is_on_screen(sheet, data[0]))


def _hide(obj, yes: bool) -> None:
    layer = bpy.context.view_layer
    if obj is not None and layer is not None and obj.name in layer.objects and obj.hide_get() != yes:
        obj.hide_set(yes)


def active_drawing():
    props = tool.Drawing.get_document_props()
    return props.get_active_drawing() if tool.Ifc.get() else None


def look_at(number: int) -> None:
    global looked_at
    looked_at = number
    show_right_ones()


def draw_view(decorator, context, obj) -> None:
    """As it will be printed, in the open drawing."""
    from mathutils import Vector

    from bonsai.bim.module.drawing.decoration import worldspace_to_winspace
    from bonsai.bim.module.sheet_view import marks

    mm = decorator._mm_to_px(context) / 1000.0
    chains = [(worldspace_to_winspace(points, context), closed) for points, closed in marks.lines_of(obj)]
    element = tool.Ifc.get_entity(obj)
    figure = Place(chains).figure(lambda p: (p[0] / mm, -p[1] / mm), words_of(element), IN_DRAWING)
    vertices, edges = [], []
    for points, closed in figure.lines:
        n = len(vertices)
        vertices += [Vector((x * mm, -y * mm, 0.0)) for x, y in points]
        edges += [(n + i, n + i + 1) for i in range(len(points) - 1)] + ([(len(vertices) - 1, n)] if closed else [])
    if edges:
        decorator.draw_lines(context, obj, vertices, edges)
    for points in figure.filled:
        corners = [Vector((x * mm, -y * mm, 0.0)) for x, y in points]
        decorator.base_shader.bind()
        decorator.draw_batch("TRIS", corners, decorator._prefs_value("decorations_colour"), [(0, 1, 2)])
    if words := figure.words:
        from math import cos, radians, sin

        turn = radians(words.turn)
        decorator.draw_label(
            context,
            words.text,
            Vector((words.at[0] * mm, -words.at[1] * mm)),
            Vector((cos(turn), -sin(turn))),
            gap=0,
            center=False,
            font_size_mm=words.height,
            box_alignment="bottom-left" if words.anchor == "start" else "bottom-right",
        )
