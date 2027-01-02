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
"""The plan and the views of a room with what is written on them: from the room and what stands in it to cameras, and to
dimensions, letters and marks in the IFC (fork, Martin 2027-01-02). Where on the paper things go is decided in marks.py.

Everything that is written here carries AS_Rumsuppstallning: what it is, where it was wanted and where it was put. What
somebody has moved since then stays where it is, the rest follows the room."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import bpy
import ifcopenshell.api.drawing
import ifcopenshell.api.geometry
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element as ue
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import crop as crop_
from bonsai.bim.module.rumsuppstallning import equipment, logic, marks, rooms

PSET = rooms.PSET
NAME = "Rumsuppställning"  # how everything that this tool has written begins
NAMES = (
    NAME,
    "Trappuppställning",
    "Balkonguppställning",
    "Objektuppställning",
)  # also by what makes other sheets with its help
MARK = 10.2  # mm on paper from the middle of the mark for the views to its corners
BEHIND = 0.4  # metres into the wall looked at, for a door that is set deep in it
DIM_MEASURES = "BBIM_Dimension"


@dataclass
class View:
    name: str  # PLAN, A, B, C or D
    matrix: np.ndarray  # of the camera
    box: tuple[float, float, float, float]  # what the camera shows, metres from the room's lower left corner
    crop: tuple[float, float, float, float]  # where the lines end, in the same way
    depth: float
    picture: logic.Picture
    notes: list[marks.Note] = field(default_factory=list)
    side: tuple = ()  # the wall looked at
    fixed: bool = True  # something that is no loose furniture stands at the wall
    room: np.ndarray | None = None  # the room's outline in a plan, metres from its lower left corner
    flat: bool = False  # a plan with another name than PLAN

    @property
    def is_plan(self) -> bool:
        return self.flat or self.name == "PLAN"

    @property
    def crop_text(self) -> str:
        """What cad2/crop.py reads, in metres from the middle of the frame."""
        x, y = (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2
        outline = None if self.room is None else self.room - (x, y)
        return crop_.text_of((self.crop[0] - x, self.crop[1] - y, self.crop[2] - x, self.crop[3] - y), outline)

    def world(self, x: float, y: float) -> np.ndarray:
        """Metres from the room's lower left corner in the picture -> the building, in the camera's own plane."""
        local = (x - (self.box[0] + self.box[2]) / 2, y - (self.box[1] + self.box[3]) / 2, 0.0, 1.0)
        return (self.matrix @ local)[:3]


def _measure(text: str) -> float:
    from bonsai.bim.module.uppstallning import drawing

    return drawing.measure(text, marks.TEXT)


def ceiling(room: dict) -> float:
    """The underside of the ceiling over the room, else the room's own top."""
    import shapely

    at = room["poly"].representative_point()
    found = [room["ceiling"]]
    for e in tool.Ifc.get().by_type("IfcCovering"):
        if ue.get_predefined_type(e) != "CEILING" or (obj := tool.Ifc.get_object(e)) is None or obj.type != "MESH":
            continue
        c = np.array([obj.matrix_world @ v.co for v in obj.data.vertices]) if len(obj.data.vertices) < 5000 else None
        if c is None:
            continue
        low = float(c[:, 2].min())
        if room["floor"] + 1.8 < low < room["ceiling"] and shapely.MultiPoint(c[:, :2]).convex_hull.contains(at):
            found.append(low)
    return min(found)


def _margins(notes: list[marks.Note], size: tuple[float, float], least: tuple) -> tuple[float, float, float, float]:
    """How far outside the room (left, bottom, right, top), mm on paper, a picture has to reach."""
    left, bottom, right, top = least
    for note in notes:
        x0, y0, x1, y1 = note.box(_measure)
        left, bottom = max(left, 0.5 - x0), max(bottom, 0.5 - y0)
        right, top = max(right, x1 - size[0] + 0.5), max(top, y1 - size[1] + 0.5)
    return left, bottom, right, top


def _finished(name, notes, size, crop, least, k: float) -> tuple:
    """(box, crop, picture): the two first in metres. crop: mm on paper"""
    left, bottom, right, top = _margins(notes, size, least)
    w, h = size
    box = tuple(v * k for v in (-left, -bottom, w + right, h + top))
    return box, tuple(v * k for v in crop), logic.Picture(w, h, left, top, right, bottom)


# ---------------------------------------------------------------- the four views


def wall_views(room: dict, found: list, scale: float) -> list[View]:
    frame, k = room["frame"], scale / 1000
    floor, height = room["floor"], ceiling(room) - room["floor"]
    out = []
    for name in "ABCD":
        wide, deep = frame.size(name)
        size = wide / k, height / k
        bodies, things = [], []
        for piece in found:
            seen = frame.seen(piece.verts, name)
            up = piece.verts[:, 2] - floor
            far, near = float(seen[:, 1].min()), float(seen[:, 1].max())
            at_wall = stands_at(piece, frame, name, seen)
            bodies.append(
                logic.Body(
                    far, near, logic.profile(np.column_stack((seen[:, 0], up)), piece.faces), at_wall, piece.loose
                )
            )
            if at_wall:
                level, part = equipment.level_of(piece, floor), equipment.part_of(piece)
                if part == "BASE" and level is not None and level > 1.0:  # a filler between cabinets on the wall
                    part = "WALL"
                top = up.max() if part != "BASE" or "height" not in piece.data else piece.data["height"] / 1000
                things.append(
                    marks.Thing(
                        piece.code,
                        tuple(v / k for v in (seen[:, 0].min(), up.min(), seen[:, 0].max(), min(top, height))),
                        None if level is None or part == "WORKTOP" else level / k,
                        piece.code.rstrip("0123456789") in ("WC", "TS"),
                        1000 * float(np.ptp(seen[:, 0])),
                        piece,
                        part,
                        piece.code.rstrip("0123456789") in ("WC", "TS"),
                    )
                )
        notes = marks.view_notes(size, things, _measure)
        reach = logic.stand(deep, bodies)
        edge = logic.EDGE / k
        least = (edge + 0.5,) * 4
        box, crop, picture = _finished(name, notes, size, (-edge, -edge, size[0] + edge, size[1] + edge), least, k)
        matrix = logic.wall_camera(frame, name, reach, (box[0], floor + box[1], box[2], floor + box[3]))
        a, b = frame.side(name)
        fixed = any(t.code and not t.what.loose for t in things)  # not for the end panel of a row
        out.append(View(name, matrix, box, crop, reach + BEHIND, picture, notes, (*a, *b), fixed))
    return out


def with_fixtures(views: list[View]) -> list[View]:
    """Without the walls where nothing fixed stands, unless that is all of them."""
    return [v for v in views if v.fixed] or views


def stands_at(piece, frame, name: str, seen: np.ndarray) -> bool:
    """seen: its points from the wall's left end, and from the wall (Frame.seen)"""
    if piece.back is not None and float(frame.axes @ piece.back @ logic.OUT[name]) <= 0.9:
        return False
    gap = frame.wall_behind(frame.uv(piece.middle), name) - float(np.ptp(seen[:, 1])) / 2
    gap = min(gap, float(seen[:, 1].min()))
    if piece.back is not None:
        return gap < 0.35
    if equipment.part_of(piece):  # a worktop stands along its wall, not where it ends
        return gap < 0.12 and np.ptp(seen[:, 0]) > np.ptp(seen[:, 1])
    return gap < 0.12


# ---------------------------------------------------------------- the plan


def plan_view(room: dict, found: list, doors: list, names: list[str], scale: float, height: float) -> View:
    """names: of the walls that have a view. height: of the cut, in the building"""
    import shapely

    frame, k = room["frame"], scale / 1000
    wide, high = frame.size("A")
    size = wide / k, high / k
    around = logic.AROUND / k
    crop = [-around, -around, size[0] + around, size[1] + around]
    line = room["poly"].exterior
    hung = []
    for door in doors:
        middle = door.matrix[:2, 3] + door.matrix[:2, 0] * door.width / 2
        if line.distance(shapely.Point(*middle)) > 0.45 or not room["floor"] - 0.3 < door.matrix[2, 3] < room["floor"] + 0.5:  # fmt: skip
            continue
        corners = [door.matrix[:2, 3] + door.matrix[:2, 0] * u + door.matrix[:2, 1] * v for u in (0.0, door.width) for v in (0.0, door.width)]  # fmt: skip
        uv = (frame.uv(corners) - frame.low) / k
        crop = [min(crop[0], uv[:, 0].min() - 1), min(crop[1], uv[:, 1].min() - 1), max(crop[2], uv[:, 0].max() + 1), max(crop[3], uv[:, 1].max() + 1)]  # fmt: skip
        hung.append((door, middle))
    things: dict[str, list[marks.Thing]] = {}
    for piece in found:
        if piece.code.rstrip("0123456789") not in ("WC", "TS"):
            continue
        for name in "ABCD":
            if stands_at(piece, frame, name, frame.seen(piece.verts, name)):
                uv = (frame.uv(piece.verts) - frame.low) / k
                box = uv[:, 0].min(), uv[:, 1].min(), uv[:, 0].max(), uv[:, 1].max()
                if name in "BD":  # along the wall is upwards there
                    box = box[1], box[0], box[3], box[2]
                things.setdefault(name, []).append(marks.Thing(piece.code, box, what=piece))
                break
    notes = marks.plan_notes(size, tuple(crop), things)
    notes.append(marks.Note("MARK", [_mark_place(room, found, size, k)], "".join(names)))
    for door, middle in hung:
        if door.source or not door.has_mark:
            continue
        x, y = (frame.uv(middle) - frame.low) / k
        way = frame.axes @ door.matrix[:2, 1]  # the side it opens to, where there is room for it
        along = frame.axes @ door.matrix[:2, 0]
        angle = float(np.degrees(np.arctan2(along[1], along[0])))
        angle = (angle + 90.0 - 1e-3) % 180.0 - 90.0 + 1e-3
        off = door.faces[1] / k + 2.7
        notes.append(marks.Note("DOOR", [(x + way[0] * off, y + way[1] * off)], "{{type.Tag}}", [door], turned=angle))
    edge = 1.0
    least = tuple(max(0.0, v) + edge for v in (-crop[0], -crop[1], crop[2] - size[0], crop[3] - size[1]))
    box, crop, picture = _finished("PLAN", [n for n in notes if n.kind == "DIMENSION"], size, crop, least, k)
    m = np.eye(4)
    m[:2, 0], m[:2, 1] = frame.axes
    m[:2, 3] = frame.world(frame.low + ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
    m[2, 3] = height
    outline = frame.uv(np.array(room["poly"].exterior.coords)) - frame.low
    return View("PLAN", m, box, crop, 0.0, picture, notes, room=outline)


def _mark_place(room: dict, found: list, size: tuple, k: float) -> tuple[float, float]:
    """Where the mark for the views stands on the fewest things, as near the middle as it can."""
    frame = room["frame"]
    boxes = []
    for piece in found:
        uv = (frame.uv(piece.verts) - frame.low) / k
        boxes.append((uv[:, 0].min(), uv[:, 1].min(), uv[:, 0].max(), uv[:, 1].max()))
    r = MARK * 0.8  # its corners may touch something
    best, middle = None, np.array(size) / 2
    for x in np.linspace(min(r, middle[0]), max(size[0] - r, middle[0]), 25):
        for y in np.linspace(min(r, middle[1]), max(size[1] - r, middle[1]), 25):
            cost = sum(marks._shared((x - r, y - r, x + r, y + r), b) for b in boxes) + 1.5 * float(np.hypot(*(middle - (x, y))))  # fmt: skip
            if best is None or cost < best[0] - 1e-6:
                best = cost, (float(x), float(y))
    return best[1]


# ---------------------------------------------------------------- into the IFC


def _about(element) -> dict:
    return ue.get_pset(element, PSET, should_inherit=False) or {}


def is_ours(element) -> bool:
    # a line of the grid is called what is written in its ring
    return (element.Name or "").startswith(NAMES) or (element.ObjectType == "GRID" and "Vad" in _about(element))


def _guid(what) -> str:
    return "rum" if what is None else getattr(what.element, "GlobalId", "") if hasattr(what, "element") else str(what)


def _place_now(element) -> list[float]:
    """Where it is: of an object in the view, which somebody may have moved, else as stored. Metres, rounded."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    obj = tool.Ifc.get_object(element)
    points = [(0.0, 0.0, 0.0)]
    if obj is not None:
        m = np.array(tool.Surveyor.get_absolute_matrix(obj))
        if (
            ifcopenshell.util.element.get_predefined_type(element) in ("DIMENSION", "SECTION_LEVEL")
            and obj.type == "CURVE"
        ):
            points = [tuple(p.co[:3]) for s in obj.data.splines for p in s.points]
    else:
        m = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement).astype(float)
        m[:3, 3] *= unit
        if ifcopenshell.util.element.get_predefined_type(element) in ("DIMENSION", "SECTION_LEVEL"):
            curve = element.Representation.Representations[0].Items[0].Elements[0]
            found = (
                curve.Points.CoordList if curve.is_a("IfcIndexedPolyCurve") else [p.Coordinates for p in curve.Points]
            )
            points = [(*(c * unit for c in p), 0.0, 0.0)[:3] for p in found]
    return [round(float(v), 3) for p in points for v in (m @ (*p, 1.0))[:3]]


def _far(a: list, b: list) -> float:
    return max((abs(x - y) for x, y in zip(a, b)), default=0.0) if len(a) == len(b) else np.inf


def _read(text) -> list:
    try:
        return json.loads(text or "[]")
    except ValueError:
        return []


def write(ifc_file, drawing, view: View, scale: float, in_drawing: list, name: str = NAME) -> None:
    """The view's notes into the drawing. in_drawing: what is there. name: what theirs begin with, one of NAMES"""
    camera = tool.Ifc.get_object(drawing)
    actual = np.array(camera.matrix_world)  # where somebody has moved it, perhaps
    before = {}
    for e in in_drawing:
        if is_ours(e):
            before[_about(e).get("Vad") or f"#{e.id()}"] = e  # one from before 2027-01-02 has no name and goes
    k, used = scale / 1000, {}
    wanted = []
    for note in view.notes:
        # a height and a place along the wall may measure the same thing
        points = note.points if note.kind in ("DIMENSION", "LEVEL", "LINE", "SECTION", "AXIS") else note.points[:1]
        level = len(points) > 1 and abs(points[0][1] - points[-1][1]) < abs(points[0][0] - points[-1][0])
        about = note.name or " ".join([_guid(m) for m in note.measures] or [note.text])
        text = _said(note)
        what = f"{note.kind} {'längs ' if level else ''}{about}"
        used[what] = n = used.get(what, 0) + 1
        if note.kind == "LEADER":
            points = note.points
        at = [view.world(x * k, y * k) for x, y in points]
        local = [np.linalg.inv(actual) @ (*p, 1.0) for p in at]
        local = [(float(p[0]), float(p[1])) for p in local]
        wish = [round(v, 3) for p in at for v in map(float, p)]
        wanted.append((f"{what} {n}" if n > 1 else what, note, at, local, [*wish, round(note.turned, 1)], text))
    made = []
    for what, note, at, local, wish, text in wanted:
        there = before.pop(what, None)
        if there is not None:
            about = _about(there)
            moved = _far(_place_now(there), _read(about.get("Lagd"))) > 0.002
            if moved or (_far(wish, _read(about.get("Plats"))) < 0.002 and about.get("Text", "") == text):
                continue
            _remove(ifc_file, there)
        made.append(_make(ifc_file, drawing, camera, actual, what, note, at, local, wish, name))
    for e in before.values():
        _remove(ifc_file, e)
    if made:
        ifcopenshell.api.group.assign_group(ifc_file, products=made, group=tool.Drawing.get_drawing_group(drawing))


def _said(note: marks.Note) -> str:
    """All that is written by it, to know whether it has to be made again."""
    storey = "" if note.storey is None else f"#{note.storey.GlobalId}"
    return f"{note.before}{note.text}{storey}"


def _remove(ifc_file, element) -> None:
    obj = tool.Ifc.get_object(element)
    tool.Ifc.unlink(element=element)  # first, so that Bonsai's maps hold no dead element
    ifcopenshell.api.root.remove_product(ifc_file, product=element)
    if obj is not None:
        bpy.data.objects.remove(obj)


STYLES = {
    "TEXT": {"Classes": "regular"},
    "LEADER": {"Classes": "regular dot-leader"},
    "DOOR": {"Classes": "regular"},
    "MARK": {"Classes": "regular", "Symbol": "view-mark"},
    "RING": {"Classes": "small", "Symbol": "letter-ring"},
    "HEIGHT": {"Classes": "regular", "Symbol": "height-arrow"},
    "LINE": {"Classes": "thin"},
    "VIEW": {"Classes": "regular", "Symbol": "view-arrow"},
    "AXIS": {"Bubbles": "FIRST"},
}
KINDS = {
    "DIMENSION": "DIMENSION",
    "LEADER": "TEXT_LEADER",
    "LEVEL": "SECTION_LEVEL",
    "LINE": "LINEWORK",
    "SECTION": "SECTION",
    "AXIS": "GRID",
}
SAYS = {
    "DIMENSION": "mått",
    "MARK": "vyer",
    "DOOR": "dörr",
    "LEVEL": "nivå",
    "HEIGHT": "höjd",
    "TEXT": "text",
    "SECTION": "snitt",
    "VIEW": "vy",
}


def _make(ifc_file, drawing, camera, actual, what: str, note: marks.Note, at: list, local: list, wish: list, name: str):
    from bonsai.bim.module.provision.operator import _to_project

    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    kind = KINDS.get(note.kind, "TEXT")
    target = tool.Drawing.get_drawing_target_view(drawing)
    context = tool.Drawing.get_annotation_context(target, kind) or tool.Drawing.create_annotation_context(target, kind)
    element = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcAnnotation", predefined_type=kind)
    letters = "littera" if name == NAME and note.kind == "TEXT" else SAYS.get(note.kind, "littera")
    element.Name = note.text if note.kind == "AXIS" else f"{name} {letters}"
    items = []
    if kind != "TEXT":
        x0, y0 = local[0]
        points = [((x - x0) / unit, (y - y0) / unit) for x, y in local]
        line = ifc_file.createIfcPolyline([ifc_file.createIfcCartesianPoint(p) for p in points])
        items.append(ifc_file.createIfcGeometricCurveSet([line]))
    if kind not in ("DIMENSION", "SECTION_LEVEL", "LINEWORK", "SECTION", "GRID"):
        words = [*(n if n in note.text else " " for n in "ABCD"), "VY"] if note.kind == "MARK" else [note.text]
        if note.kind == "VIEW":  # "VY A": its letter stands in the triangle
            words = note.text.split()[::-1]
        if note.kind == "DOOR":
            words = [f"{note.text}{{{{fork.hinge}}}}"]
        for word in words:
            items.append(
                ifc_file.createIfcTextLiteralWithExtent(
                    word,
                    ifc_file.createIfcAxis2Placement3D(ifc_file.createIfcCartesianPoint((0.0, 0.0, 0.0))),
                    "RIGHT",
                    ifc_file.createIfcPlanarExtent(1000.0, 1000.0),
                    note.align,
                )
            )
    flat = kind == "DIMENSION" and context.ContextType == "Plan"
    shape = ifc_file.createIfcShapeRepresentation(
        context, context.ContextIdentifier, "Annotation2D" if flat or kind == "TEXT" else "Annotation3D", items
    )
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=element, representation=shape)
    c, s = np.cos(np.radians(note.turned)), np.sin(np.radians(note.turned))
    m = np.array(((c, -s, 0, local[0][0]), (s, c, 0, local[0][1]), (0, 0, 1, -camera.data.clip_start - 0.05), (0, 0, 0, 1)))  # fmt: skip
    m = _to_project(actual @ m)
    m[:3, 3] /= unit
    ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=element, matrix=m, is_si=False)
    if note.kind in STYLES:
        pen = {"Classes": note.pen} if note.kind == "LINE" else {}
        _edit(ifc_file, element, "EPset_Annotation", STYLES[note.kind] | pen)
    if note.kind == "DOOR":
        ifcopenshell.api.drawing.assign_product(
            ifc_file, relating_product=note.measures[0].element, related_object=element
        )
    elif measures := _measures(note, at):
        _edit(ifc_file, element, DIM_MEASURES, {"Measures": ifc_file.createIfcText(measures)})
    if note.kind == "DIMENSION" and note.text:
        element.Description = note.text
        _edit(ifc_file, element, DIM_MEASURES, {"ShowDescriptionOnly": True})
    elif note.kind == "DIMENSION" and note.before:
        _edit(ifc_file, element, DIM_MEASURES, {"TextPrefix": note.before})
    elif note.kind == "SECTION":  # drawing/section_mark.py writes it at both ends
        element.Description = note.text
        _edit(ifc_file, element, "BBIM_Section", {"HasConnectedSectionLine": False})  # only its ends
    elif note.kind == "LEVEL":
        ifcopenshell.api.drawing.assign_product(ifc_file, relating_product=note.storey, related_object=element)
    about = {"Vad": what, "Plats": _json(wish), "Lagd": _json(_place_now(element)), "Text": _said(note)}
    _edit(ifc_file, element, PSET, {k: ifc_file.createIfcText(v) for k, v in about.items()})
    return element


def _json(value) -> str:
    return json.dumps(value, separators=(",", ":"))


def _measures(note: marks.Note, at: list) -> str | None:
    """What a dimension measures, so that it follows when a basin is moved (draw_dimension/references.py)."""
    out = []
    for what, place in zip(note.measures, at):
        if what is None or what.source or what.matrix is None:
            out.append(None)
            continue
        own = np.linalg.inv(what.matrix) @ (*place, 1.0)
        out.append([what.element.GlobalId, *(round(float(v), 5) for v in own[:3])])
    return _json(out) if any(out) else None


def _edit(ifc_file, product, name: str, properties: dict) -> None:
    pset = ue.get_pset(product, name, should_inherit=False)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=product, name=name)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=properties)
