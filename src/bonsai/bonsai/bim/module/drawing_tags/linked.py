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
"""Walls, doors and windows of linked models, as far as a mark needs them (fork).

Our own tags are assigned to their element. An element of a linked file is not in our file, and no copy of it is put there:
its tag says what it is about in a set of its own, EPset_LinkedTag: the link, the GlobalId, and the type's name. What is
written on the drawing is a word, {{fork.linked_mark}}, filled in from the marks that we have given the types of linked
files. These marks are kept once, as JSON on the IfcProject: a mark holds for every drawing, also while the link is not
loaded, for every copy of the same link, and when the link is taken away and comes back. (The link's own document
reference has no free text in IFC2X3, and there is one of it for each copy.)

LinkedElement and Shape answer like an element and its object, so Tags can treat them as our own. They are read from the
link's cache, never from the linked IFC file, and hold nothing of Blender's: an undo or a reload can't break them."""

from __future__ import annotations

import json
import os
import sqlite3
from functools import cached_property, lru_cache

import ifcopenshell.util.element
import numpy as np
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_view
from bonsai.bim.module.littera.instances import is_own_mark
from bonsai.bim.module.project import link_axes, link_storeys

PSET = "EPset_LinkedTag"  # on a tag: File, Reference, Element, Class, Type, Proposed, Own, Fire
MARKS = "EPset_LinkedMarks"  # on the project. Marks: {file: {name of a type: our mark}}
MARK, OWN, FIRE = "{{fork.linked_mark}}", "{{fork.linked_own}}", "{{fork.linked_fire}}"
CLASSES = ("IfcWall", "IfcDoor", "IfcWindow")
TYPE_MARKS = (("", "Type Mark"), ("BIP", "TypeID"))  # (set, property), "" = any set. As Revit and BIP write it
ROUND = 1e-3  # m: a place inside an outline may be this far outside it


# ---------------------------------------------------------------- our marks for their types


def name_of_file(location: str) -> str:
    return os.path.basename((location or "").replace("\\", "/"))


def all_marks() -> dict[str, dict[str, str]]:
    ifc_file = tool.Ifc.get()
    projects = ifc_file.by_type("IfcProject") if ifc_file else ()
    text = ifcopenshell.util.element.get_pset(projects[0], MARKS, "Marks") if projects else None
    try:
        found = json.loads(text or "{}")
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _key_of(location: str, marks: dict) -> str:
    """The file's key among the marks. One that lies in another folder now is known by its name, if only one has it."""
    if location in marks:
        return location
    same = [k for k in marks if name_of_file(k) == name_of_file(location)]
    return same[0] if len(same) == 1 else location


def marks_of(location: str, marks: dict | None = None) -> dict[str, str]:
    marks = all_marks() if marks is None else marks
    return marks.get(_key_of(location, marks)) or {}


def set_marks(changes: dict[tuple[str, str], str]) -> bool:
    """{(file, name of the type): mark}, "" = as proposed. Inside an IFC operator. Returns whether anything changed."""
    marks = all_marks()
    before = json.dumps(marks, sort_keys=True)
    for (location, type_name), mark in changes.items():
        key = _key_of(location, marks)
        those = marks.setdefault(key, {})
        if mark.strip():
            those[type_name] = mark.strip()
        else:
            those.pop(type_name, None)
        if not those:
            del marks[key]
    if json.dumps(marks, sort_keys=True) == before:
        return False
    ifc_file = tool.Ifc.get()
    project = ifc_file.by_type("IfcProject")[0]
    found = ifcopenshell.util.element.get_pset(project, MARKS)
    pset = ifc_file.by_id(found["id"]) if found else tool.Ifc.run("pset.add_pset", product=project, name=MARKS)
    text = json.dumps(marks, ensure_ascii=False, sort_keys=True)
    tool.Ifc.run("pset.edit_pset", pset=pset, properties={"Marks": ifc_file.create_entity("IfcText", text)})
    return True


def proposal(type_name: str) -> str:
    """Basic Wall:XY01a 200 -> XY01a"""
    family, _colon, name = type_name.partition(":")
    words = (name.strip() or family.strip()).split()
    return words[0] if words else ""


# ---------------------------------------------------------------- what a tag says


def said_by(annotation) -> dict | None:
    """What a tag of ours says about its linked element. None: it is about something else."""
    return ifcopenshell.util.element.get_pset(annotation, PSET, should_inherit=False) or None


def write_said(annotation, element: LinkedElement) -> bool:
    """Returns whether it said something else before."""
    found, wanted = said_by(annotation), element.said()
    if found and is_current(annotation, element):
        return False
    if not found:
        _write_new(annotation, {k: v for k, v in wanted.items() if v is not None})
        return True
    wanted = {k: v for k, v in wanted.items() if v is not None or k in found}
    pset = tool.Ifc.get().by_id(found["id"])
    tool.Ifc.run("pset.edit_pset", pset=pset, properties=wanted, should_purge=True)
    return True


def _write_new(annotation, values: dict) -> None:
    """The set of a new tag at once: property by property takes three times as long, and a plan has hundreds of them."""
    ifc_file = tool.Ifc.get()
    pset = tool.Ifc.run("pset.add_pset", product=annotation, name=PSET)
    pset.HasProperties = [
        ifc_file.create_entity(
            "IfcPropertySingleValue",
            Name=name,
            NominalValue=ifc_file.create_entity("IfcInteger" if isinstance(value, int) else "IfcLabel", value),
        )
        for name, value in values.items()
    ]


def is_current(annotation, element: LinkedElement) -> bool:
    found = said_by(annotation) or {}
    return bool(found) and all(found.get(k) == v for k, v in element.said().items())


def mark_in(about) -> str:
    """For the word {{fork.linked_mark}}: of a tag, or of a linked element."""
    if isinstance(about, LinkedElement):
        return about.mark
    if not (said := said_by(about)):
        return ""
    return marks_of(said.get("File") or "").get(said.get("Type") or "") or said.get("Proposed") or ""


def fire_in(about) -> str:
    return about.fire if isinstance(about, LinkedElement) else (said_by(about) or {}).get("Fire") or ""


def own_in(about) -> str:
    return about.own if isinstance(about, LinkedElement) else (said_by(about) or {}).get("Own") or ""


def text_of(literal: str, element: LinkedElement) -> str:
    """Somebody can have written another text by hand: that stays as it is."""
    return literal.replace(MARK, element.mark).replace(OWN, element.own).replace(FIRE, element.fire)


def is_by_hand(literals: list[str]) -> bool:
    return bool(literals) and not any(word in t for t in literals for word in (MARK, OWN, FIRE))


def card(annotation) -> str | None:
    """What a selected tag is about: Wall, XY01a 200 in structure.ifc"""
    if not (said := said_by(annotation)):
        return None
    kind = (said.get("Class") or "").removeprefix("Ifc").removesuffix("StandardCase")
    return f"{kind} {said.get('Type') or ''} in {name_of_file(said.get('File') or '')}".replace("  ", " ")


# ---------------------------------------------------------------- an element and its shape


class Shape:
    """Where a linked element is, in axes of its own: as much of a Blender object as Tags asks for. The axes lie in the
    middle of it on the floor plan, X along it."""

    type = "LINKED"

    def __init__(self, name: str, matrix: np.ndarray, low, high):
        self.name, self.matrix_world = name, Matrix(matrix)
        x0, y0, z0, x1, y1, z1 = (float(v) for v in (*low, *high))
        self.bound_box = [(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0), (x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0)]  # fmt: skip
        self.stretches: list[tuple[float, float]] = [(x0, x1)]  # along X, where the drawing cuts it: no door, no window
        self.length = x1 - x0  # of all of it: the box can be round a piece only


class LinkedElement:
    """Answers like an entity to what Tags asks."""

    def __init__(self, source: Source, guid: str, facts: dict):
        self.source, self.GlobalId, self.facts = source, guid, facts
        self.is_hidden = False
        self._points: np.ndarray | None = None  # (corners of its triangles, 3, 3) in the building, when it is in view
        self._scene: Scene | None = None

    def id(self) -> str:
        """A text, so that it is never the number of an element of ours."""
        return f"{self.source.reference}:{self.GlobalId}"

    def is_a(self, name: str | None = None):
        from bonsai.bim.module.rooms.linked import _parents

        return self.facts["class"] if name is None else name in _parents(self.facts["class"])

    @property
    def type_name(self) -> str:
        return self.facts["type"]

    @property
    def type_key(self) -> tuple[str, str]:
        return self.source.location, self.facts["type"]

    @property
    def proposed(self) -> str:
        return self.facts["mark"] or proposal(self.type_name)

    @cached_property
    def mark(self) -> str:
        return marks_of(self.source.location).get(self.type_name) or self.proposed

    @property
    def fire(self) -> str:
        return self.facts["fire"]

    @property
    def own(self) -> str:
        """The mark of this very door: D9-1-2"""
        return self.facts["own"]

    @property
    def sign(self) -> str:
        """The same after the project has been saved by a program that numbers everything anew."""
        return f"{name_of_file(self.source.location)} {self.source.number} {self.GlobalId}"

    def said(self) -> dict:
        return {
            "File": self.source.location,
            "Reference": self.source.reference,
            "Element": self.GlobalId,
            "Class": self.facts["class"],
            "Type": self.type_name or None,
            "Proposed": self.proposed or None,
            "Own": self.own or None,
            "Fire": self.fire or None,
        }

    @property
    def shape(self) -> Shape | None:
        if self._points is None:
            return None
        if (known := self._scene.shapes.get(self.id())) is None:
            known = _shape_of_wall(self) if self.is_a("IfcWall") else _shape_of_opening(self)
            self._scene.shapes[self.id()] = known
        return known

    @cached_property
    def host(self) -> Shape | None:
        """The wall of the same link that a door or a window stands in."""
        if self.shape is None or self.is_a("IfcWall"):
            return None
        return self._scene.wall_at(self.source, self.shape.matrix_world.translation)


def object_of(product):
    """The Blender object of an element of ours, the Shape of one in a linked model."""
    return product.shape if isinstance(product, LinkedElement) else tool.Ifc.get_object(product)


def is_linked(product) -> bool:
    return isinstance(product, LinkedElement)


def _smallest_box(flat: np.ndarray) -> np.ndarray:
    """The way of the long side of the smallest rectangle round points on the floor."""
    hull = drawing_view._convex_hull_2d(np.unique(flat.round(4), axis=0))
    if len(hull) < 3:
        way = hull[-1] - hull[0]
        return way / (np.linalg.norm(way) or 1.0) if np.linalg.norm(way) > 1e-9 else np.array((1.0, 0.0))
    edges = np.roll(hull, -1, axis=0) - hull
    ways = edges / np.linalg.norm(edges, axis=1)[:, None]
    u, v = hull @ ways.T, hull @ np.stack((-ways[:, 1], ways[:, 0]))
    wide, deep = np.ptp(u, axis=0), np.ptp(v, axis=0)
    i = int(np.argmin((wide * deep).round(6)))
    return ways[i] if wide[i] >= deep[i] else np.array((-ways[i][1], ways[i][0]))


def _fills_its_axes(flat: np.ndarray, axes: np.ndarray | None) -> np.ndarray | None:
    """The long way of an element whose corners are those of a rectangle in its own axes, as of nearly every wall."""
    if axes is None or abs(axes[2, 2]) < 0.9999:
        return None
    x = axes[:2, 0] / np.linalg.norm(axes[:2, 0])
    local = flat @ np.array((x, (-x[1], x[0]))).T
    low, high = local.min(axis=0), local.max(axis=0)
    at_x = [np.abs(local[:, 0] - v) < 1e-4 for v in (low[0], high[0])]
    at_y = [np.abs(local[:, 1] - v) < 1e-4 for v in (low[1], high[1])]
    if not all((a & b).any() for a in at_x for b in at_y):
        return None
    return x if high[0] - low[0] >= high[1] - low[1] else np.array((-x[1], x[0]))


def _upright(way: np.ndarray, like: np.ndarray | None) -> np.ndarray:
    """(3, 3) axes with X along way. like: the element's own axes, which say which of the two ways X and Y go."""
    x = np.array((way[0], way[1], 0.0))
    if like is not None and abs(like[:3, 0] @ x) > 0.5:
        x = x if like[:3, 0] @ x > 0 else -x
    elif like is not None and abs(like[:3, 1] @ x) > 0.5:
        x = x if like[:3, 1] @ x > 0 else -x
    elif x[0] < -1e-6 or abs(x[0]) <= 1e-6 and x[1] < 0:
        x = -x
    y = np.array((-x[1], x[0], 0.0))
    if like is not None and like[:3, 1] @ y < -0.5:  # a mirrored door: its Y is the side it opens to
        y = -y
    return np.column_stack((x, y, (0.0, 0.0, 1.0)))


def _boxed(name: str, axes: np.ndarray, points: np.ndarray) -> Shape:
    local = points @ axes
    low, high = local.min(axis=0), local.max(axis=0)
    at = (low + high) / 2
    at[2] = low[2]
    matrix = np.eye(4)
    matrix[:3, :3], matrix[:3, 3] = axes, axes @ at
    return Shape(name, matrix, low - at, high - at)


def _shape_of_opening(element: LinkedElement) -> Shape:
    points, own = element._points.reshape(-1, 3), element.axes
    if own is not None and abs(own[2, 2]) > 0.99:
        way = own[:2, 0] / np.linalg.norm(own[:2, 0])
        tight = _smallest_box(points[:, :2])
        turned = abs(float(way @ tight))
        if turned < 0.999 and turned > 0.05:  # drawn in the axes of the building, not in its own
            way = tight
    else:  # an old cache: along its wall, for the leaf of a door can stand open
        middle = Vector((points.min(axis=0) + points.max(axis=0)) / 2)
        wall = element._scene.wall_at(element.source, middle)
        way = _smallest_box(points[:, :2]) if wall is None else np.array(wall.matrix_world)[:2, 0]
        own = None
    return _boxed(element.id(), _upright(way, own), points)


def _shape_of_wall(element: LinkedElement) -> Shape:
    """Of a straight wall all of it. Of a curved or bent one its longest straight piece at the middle of it: the dot of a
    mark must stand in the wall."""
    import shapely

    triangles = element._points
    points = triangles.reshape(-1, 3)
    if (way := _fills_its_axes(points[:, :2], element.axes)) is None:
        way = _smallest_box(points[:, :2])
    shape = _boxed(element.id(), _upright(way, element.axes), points)
    if (cut := element._scene.cut_of(triangles)) is None:
        return shape
    back = np.linalg.inv(np.array(shape.matrix_world))
    flat = (cut.reshape(-1, 3) @ back[:3, :3].T + back[:3, 3])[:, :2].reshape(-1, 2, 2)
    flat = flat[np.linalg.norm(flat[:, 1] - flat[:, 0], axis=1) > 1e-4]
    if not len(flat):
        return shape
    (x0, y0, _z0), (x1, y1, _z1) = shape.bound_box[0], shape.bound_box[6]
    round_it = float(np.linalg.norm(flat[:, 1] - flat[:, 0], axis=1).sum())
    on_edge = np.minimum(np.abs(flat - (x0, y0)), np.abs(flat - (x1, y1))) < 1e-3
    if on_edge.all(axis=1).any(axis=1).all() and abs(round_it - 2 * (x1 - x0 + y1 - y0)) < 4e-3:
        return shape  # a rectangle without a hole
    lines = shapely.union_all(shapely.linestrings(flat.round(4)), grid_size=1e-4)
    faces = shapely.union_all(list(shapely.polygonize(shapely.get_parts(lines)).geoms))
    if faces.is_empty:
        return shape
    middle = (y0 + y1) / 2
    along = _inside(faces, (x0 - 1, middle), (x1 + 1, middle))
    if sum(b - a for a, b in along) * (y1 - y0) > 0.8 * faces.area:
        shape.stretches = along
        return shape
    return _piece(element, shape, faces, flat)


def _inside(faces, a, b) -> list[tuple[float, float]]:
    """Where a line is in the outline, as distances from a plus the x of a."""
    import shapely

    line = shapely.LineString([a, b])
    parts = [g for g in shapely.get_parts(line.intersection(faces.buffer(1e-5))) if g.length > ROUND]
    start = shapely.Point(a)
    found = sorted((start.distance(shapely.Point(g.coords[0])), start.distance(shapely.Point(g.coords[-1]))) for g in parts)  # fmt: skip
    merged: list[tuple[float, float]] = []
    for s, t in found:
        s, t = min(s, t) + a[0], max(s, t) + a[0]
        if merged and s - merged[-1][1] < 2 * ROUND:  # the layers of one wall
            merged[-1] = merged[-1][0], max(t, merged[-1][1])
        else:
            merged.append((s, t))
    return merged


def _piece(element: LinkedElement, whole: Shape, faces, flat: np.ndarray) -> Shape:
    import shapely

    ways = flat[:, 1] - flat[:, 0]
    long = np.linalg.norm(ways, axis=1)
    middles = flat.mean(axis=1)
    centre = np.average(middles, axis=0, weights=long)
    # a long side, and of those as long the one nearest to the middle
    good = long > 0.7 * long.max()
    i = int(np.flatnonzero(good)[np.argmin(np.linalg.norm(middles[good] - centre, axis=1))])
    x = ways[i] / long[i]
    y = np.array((-x[1], x[0]))
    if not faces.contains(shapely.Point(middles[i] + y * 2e-3)):
        y = -y
    ray = shapely.LineString([middles[i] - y * 1e-3, middles[i] + y * 3.0]).intersection(faces)
    first = min(shapely.get_parts(ray), key=lambda g: g.distance(shapely.Point(middles[i])), default=None)
    thick = first.length if first is not None else 0.1
    at = middles[i] + y * thick / 2
    turn = np.eye(4)
    turn[:2, 0], turn[:2, 1], turn[:2, 3] = x, (-x[1], x[0]), at
    half = long[i] / 2
    low, high = whole.bound_box[0], whole.bound_box[6]
    shape = Shape(
        whole.name, np.array(whole.matrix_world) @ turn, (-half, -thick / 2, low[2]), (half, thick / 2, high[2])
    )
    shape.length = whole.length
    return shape


# ---------------------------------------------------------------- the links


class Source:
    """A link as it is now."""

    def __init__(self, reference, number: int, link):
        self.reference, self.location, self.number = reference.id(), reference.Location or "", number
        self.name = name_of_file(self.location)
        self.path, self.changed, self.handle = None, 0.0, None
        self.matrix = np.eye(4)
        self.why_not = "is not loaded"  # "" when its elements can be seen in drawings
        if link is None or not link.is_loaded:
            return
        handle = tool.Project.get_link_empty_handle(link)
        if handle is None or not handle.instance_collection:
            return
        root = handle.instance_collection
        self.matrix = np.array(handle.matrix_world @ Matrix.Translation(-root.instance_offset), dtype=np.float64)
        first = next((o for o in root.all_objects if tool.Project.Link.is_linked_element(o)), None)
        self.path = tool.Project.Link.get_link_cache_sidecar(first, ".cache.sqlite") if first else None
        if self.path is None:
            return
        self.changed, self.handle = os.path.getmtime(self.path), handle
        if link.is_hidden or handle.hide_viewport or link_storeys._hide_get(handle):
            self.why_not = "is hidden"
        elif not link.include_in_drawings or not tool.Drawing.get_document_props().should_draw_linked_projects:
            self.why_not = "is left out of drawings"
        else:
            self.why_not = ""

    def chunks(self) -> list[tuple]:
        """(mesh object, is its storey hidden), without the plan symbols."""
        found, seen = [], set()

        def walk(collection, hidden: bool, storey: str) -> None:
            if collection.name.endswith(" (2D)"):
                return
            is_swapped = collection.name.endswith(" (3D for 2D)") and storey in swapped
            for obj in collection.objects:
                if obj.name not in seen and obj.type == "MESH" and "guids" in obj and len(obj.data.polygons):
                    seen.add(obj.name)
                    found.append((obj, hidden or obj.hide_viewport and not is_swapped))
            for child in collection.children:
                walk(child, hidden or link_storeys.is_hidden(self.handle, child), collection.name)

        swapped = set(self.handle.get("bim_2d_swapped_storeys") or ())
        walk(self.handle.instance_collection, False, "")
        return found


def sources() -> list[Source]:
    """Every link of the project, loaded or not."""
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        return []
    links = {}
    for link in tool.Project.get_project_props().links:
        if (reference := tool.Project.get_link_reference(link)) is not None:
            links.setdefault(reference.id(), link)
    found, count = [], {}
    for document in ifc_file.by_type("IfcDocumentInformation"):
        if document.Scope != "LINKED_MODEL":
            continue
        for reference in sorted(tool.Drawing.get_document_references(document), key=lambda r: r.id()):
            name = name_of_file(reference.Location or "")
            count[name] = count.get(name, 0) + 1
            found.append(Source(reference, count[name], links.get(reference.id())))
    return found


def any_in_drawings() -> bool:
    return any(not s.why_not for s in sources())


def with_rooms(scene: Scene) -> list[str]:
    """Names of the loaded links that have rooms, or may have."""
    known = {s.location: s for s in scene.sources}
    found = []
    for link in tool.Project.get_project_props().links:
        if link.is_loaded and not link.is_hidden:
            source = known.get(link.filepath)
            if source is None or source.path is None or _has_rooms(source.path, source.changed):
                found.append(name_of_file(link.filepath or link.name))
    return list(dict.fromkeys(found))


@lru_cache(maxsize=32)
def _has_rooms(path: str, _changed: float) -> bool:
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT 1 FROM elements WHERE ifc_class = 'IfcSpace' LIMIT 1").fetchone() is not None
    except sqlite3.Error:
        return True
    finally:
        db.close()


@lru_cache(maxsize=16)
def _facts(path: str, _changed: float) -> dict[str, dict]:
    """{GlobalId: what its type is, ...} of the walls, doors and windows in a link's data file"""
    from bonsai.bim.module.rooms.linked import _parents

    db = sqlite3.connect(path)
    try:
        classes = [c for (c,) in db.execute("SELECT DISTINCT ifc_class FROM elements") if c]
        classes = [c for c in classes if not _parents(c).isdisjoint(CLASSES)]
        marks = ",".join("?" * len(classes))
        rows = db.execute(
            "SELECT e.id, e.global_id, e.ifc_class, e.name, t.id, t.global_id, t.name FROM elements e "
            "LEFT JOIN relationships r ON r.from_id = e.id AND r.type = 'IfcRelDefinesByType' "
            f"LEFT JOIN elements t ON t.id = r.to_id WHERE e.ifc_class IN ({marks})",
            classes,
        ).fetchall()
        properties: dict[int, dict] = {}
        for i, pset, name, value in db.execute(
            "SELECT element_id, set_name, name, value FROM properties WHERE name IN ('Type Mark', 'TypeID', 'FireRating')"
        ):
            properties.setdefault(i, {})[pset, name] = str(value or "").strip()
        axes = link_axes.read(db)
    except sqlite3.Error as error:
        print(f"Linked model {path} could not be read for marks: {error!r}")
        return {}
    finally:
        db.close()

    def type_mark(i) -> str:
        for (pset, name), value in properties.get(i, {}).items():
            if value and any(name == n and pset == (s or pset) for s, n in TYPE_MARKS):
                return value
        return ""

    found = {}
    for i, guid, ifc_class, name, type_id, type_guid, type_name in rows:
        if type_id is None and (name or "").count(":") >= 2:  # Basic Wall:XY01a 200:123456, a Revit file without types
            type_name = name.rpartition(":")[0]
        tag = (axes.get(type_guid, (None,))[0] or "").strip()
        mark = tag if tag and not tag.isdigit() else ""  # a number is Revit's own of the type, nobody's mark
        common = next(s for c, s in (("IfcDoor", "Pset_DoorCommon"), ("IfcWindow", "Pset_WindowCommon"), ("IfcWall", "Pset_WallCommon")) if c in _parents(ifc_class))  # fmt: skip
        found[guid] = {
            "class": ifc_class,
            "type": (type_name or "").strip(),
            "mark": mark or type_mark(type_id) or type_mark(i),
            "own": own if is_own_mark(own := (axes.get(guid, (None,))[0] or "").strip()) else "",
            "fire": next((v for k in (i, type_id) if (v := properties.get(k, {}).get((common, "FireRating")))), ""),
            "axes": axes.get(guid, (None, None))[1],
        }
    return found


# ---------------------------------------------------------------- what a drawing shows of them


class Scene:
    """The linked walls, doors and windows in one drawing."""

    _last: tuple = (
        None,
        None,
        None,
    )  # (what it was read for, the elements, their shapes). One press of Tags asks several times

    def __init__(self, frame):
        camera = frame.camera
        props = tool.Drawing.get_camera_props(camera)
        self.half = np.array((props.width, props.height), float) / 2
        self.near, self.far = float(camera.data.clip_start), float(camera.data.clip_end)
        self.back = np.array(frame.inverse, dtype=np.float64)
        ahead = np.array(frame.matrix, dtype=np.float64)
        self.normal = -ahead[:3, 2]
        self.point = ahead[:3, 3] + self.normal * self.near
        self.sources = sources()
        self.by_reference = {s.reference: s for s in self.sources}
        self.elements: dict[str, LinkedElement] = {}
        self.tagged: set[str] = set()  # ids of those that have a tag in the drawing
        self.waiting: list = []  # tags whose link can't be seen now: they are left as they are
        self._walls: dict[int, list] = {}
        self._places: dict[int, tuple] = {}
        self._read()

    @property
    def seen(self) -> list[Source]:
        return [s for s in self.sources if not s.why_not]

    def _read(self) -> None:
        state = json.dumps(
            [self.half.tolist(), self.near, self.far, self.back.round(6).tolist()]
            + [[s.reference, s.path, s.changed, s.matrix.round(7).tolist()] for s in self.seen]
        )
        if Scene._last[0] != state:
            Scene._last = (state, {s.reference: self._in_view(s) for s in self.seen}, {})
        self.shapes: dict[str, Shape] = Scene._last[2]
        for source in self.seen:
            hidden = self._hidden(source)
            for guid, points in Scene._last[1][source.reference].items():
                element = LinkedElement(source, guid, _facts(source.path, source.changed)[guid])
                element._points, element._scene = points, self
                element.axes = self._axes(element)
                element.is_hidden = guid in hidden
                self.elements[element.id()] = element

    @staticmethod
    def _axes(element: LinkedElement) -> np.ndarray | None:
        own = link_axes.matrix(element.facts["axes"])
        return None if own is None else element.source.matrix @ own

    @staticmethod
    def _hidden(source: Source) -> set[str]:
        found = set()
        for obj, hidden in source.chunks():
            if hidden:
                found.update(obj["guids"])
            elif those := obj.get("hidden_indices"):
                guids = obj["guids"]
                found.update(guids[i] for i in those)
        return found

    def _in_view(self, source: Source) -> dict[str, np.ndarray]:
        """{GlobalId: its triangles in the building} of what the camera's box holds."""
        facts, found = _facts(source.path, source.changed), {}
        for obj, _hidden in source.chunks():
            guids = list(obj["guids"])
            wanted = [i for i, guid in enumerate(guids) if guid in facts]
            if not wanted:
                continue
            world = source.matrix @ np.array(obj.matrix_world, dtype=np.float64)
            to_camera = self.back @ world
            corners = np.array(obj.bound_box, dtype=np.float64) @ to_camera[:3, :3].T + to_camera[:3, 3]
            if not self._sees(corners.min(axis=0), corners.max(axis=0)):
                continue
            points, triangles, polygons = drawing_view._mesh_arrays(obj.data)
            ends = np.searchsorted(polygons, np.asarray(obj["guid_ids"]))
            starts = np.concatenate(([0], ends[:-1]))
            flat = points @ to_camera[:3, :3].T + to_camera[:3, 3]
            points = points @ world[:3, :3].T + world[:3, 3]
            for i in wanted:
                own = triangles[starts[i] : ends[i]]
                if not len(own):
                    continue
                there = flat[own].reshape(-1, 3)
                if self._sees(there.min(axis=0), there.max(axis=0)):
                    more = found.get(guids[i])
                    found[guids[i]] = points[own] if more is None else np.concatenate((more, points[own]))
        return found

    def _sees(self, low, high) -> bool:
        return bool(
            (low[:2] <= self.half).all() and (high[:2] >= -self.half).all() and low[2] <= -self.near and high[2] >= -self.far
        )  # fmt: skip

    def cut_of(self, triangles: np.ndarray) -> np.ndarray | None:
        """(N, 2, 3) lines where the drawing cuts it. None: it does not."""
        points = triangles.reshape(-1, 3)
        found, _which = drawing_view.slice_mesh(
            points, np.arange(len(points)).reshape(-1, 3), np.eye(4), self.point, self.normal
        )
        return found.astype(float) if len(found) else None

    def walls_of(self, source: Source) -> list[LinkedElement]:
        if source.reference not in self._walls:
            self._walls[source.reference] = [
                e for e in self.elements.values() if e.source is source and e.is_a("IfcWall") and e.shape is not None
            ]
        return self._walls[source.reference]

    def wall_at(self, source: Source, middle) -> Shape | None:
        """The wall of this link that a place is in, seen from above."""
        if source.reference not in self._places:
            shapes = [w.shape for w in self.walls_of(source)]
            self._places[source.reference] = (
                shapes,
                np.array([np.linalg.inv(np.array(s.matrix_world)) for s in shapes]).reshape(-1, 4, 4),
                np.array([(s.bound_box[0], s.bound_box[6]) for s in shapes]).reshape(-1, 2, 3),
            )
        shapes, back, boxes = self._places[source.reference]
        at = (back @ np.array((*middle, 1.0)))[:, :2]
        inside = ((at >= boxes[:, 0, :2] - 0.05) & (at <= boxes[:, 1, :2] + 0.05)).all(axis=1)
        return shapes[int(np.argmax(inside))] if inside.any() else None

    def at(self, place: np.ndarray, way: np.ndarray) -> LinkedElement | None:
        """The one whose outline goes through a place, as the drawing cuts it. way: the direction that is measured"""
        best = None
        for element in self.elements.values():
            shape = element.shape
            here = np.array(shape.matrix_world.inverted() @ Vector(place))[:2]
            low, high = np.array(shape.bound_box[0])[:2], np.array(shape.bound_box[6])[:2]
            if shape.length <= high[0] - low[0] + ROUND and not ((here > low - ROUND) & (here < high + ROUND)).all():
                continue
            if (cut := self.cut_of(element._points)) is None:
                continue
            flat = self.back[:2, :3] @ (place - cut).reshape(-1, 3).T  # on the paper, from the ends to the place
            a, b = flat.T.reshape(-1, 2, 2).transpose(1, 0, 2)
            step = a - b
            part = np.clip((a * step).sum(axis=1) / np.maximum((step**2).sum(axis=1), 1e-12), 0, 1)
            far = float(np.linalg.norm(a - step * part[:, None], axis=1).min())
            if far > ROUND:
                continue
            along = abs(float(np.array(shape.matrix_world)[:3, 0] @ way)) if element.is_a("IfcWall") else 0.5
            if best is None or along < best[0]:
                best = along, element
        return best[1] if best else None

    def about(self, said: dict) -> tuple[Source | None, LinkedElement | None]:
        """(its link, the element) of what a tag says. No link: it is gone from the project."""
        source = self.source_of(said)
        return source, self.elements.get(f"{source.reference}:{said.get('Element')}") if source else None

    def source_of(self, said: dict) -> Source | None:
        source = self.by_reference.get(said.get("Reference"))
        return source if source and source.name == name_of_file(said.get("File") or "") else None

    def adopt(self, annotations, only_look: bool = False) -> bool:
        """A link that was taken away and added again has another number: its tags get that, in all drawings. Returns
        whether there is anything to do."""

        def orphan(said: dict | None) -> bool:
            return said is not None and self.source_of(said) is None

        if not any(orphan(said_by(a)) for a in annotations):
            return False
        told = {a: said for a in tool.Ifc.get().by_type("IfcAnnotation") if (said := said_by(a))}
        taken = {s.reference for said in told.values() if (s := self.source_of(said))}
        new: dict[tuple, Source] = {}
        for key in sorted({(said["Reference"], name_of_file(said["File"])) for said in told.values() if orphan(said)}):
            free = [s for s in self.sources if s.reference not in taken and s.name == key[1]]
            if free:
                new[key] = free[0]
                taken.add(free[0].reference)
        if not only_look:
            for annotation, said in told.items():
                if orphan(said) and (source := new.get((said["Reference"], name_of_file(said["File"])))):
                    pset = tool.Ifc.get().by_id(said["id"])
                    values = {"Reference": source.reference, "File": source.location}
                    tool.Ifc.run("pset.edit_pset", pset=pset, properties=values)
        return bool(new)


class Axes:
    """Where the elements of linked models lie now, for the dimensions that measure them."""

    def __init__(self):
        self.sources = [s for s in sources() if s.handle is not None]

    def of(self, who: str, location: str) -> np.ndarray | None:
        """who: GlobalId@number of the link. None: the link is not loaded, or the element is gone from it."""
        guid, _at, reference = who.partition("@")
        named = [s for s in self.sources if s.name == name_of_file(location)]
        source = next((s for s in named if str(s.reference) == reference), None)
        if source is None and len(named) == 1 and not _is_link(reference):  # it was taken away and added again
            source = named[0]
        facts = _facts(source.path, source.changed).get(guid) if source else None
        axes = link_axes.matrix(facts["axes"]) if facts else None
        return None if axes is None else source.matrix @ axes


def _is_link(reference: str) -> bool:
    """Whether the project still has the link with that number, loaded or not."""
    return any(str(s.reference) == reference for s in sources())
