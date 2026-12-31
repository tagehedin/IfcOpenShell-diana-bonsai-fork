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
"""The model as the daylight factor needs it: rooms, glass, and all that shades. From the open file and linked ones.

No bpy: the files come as Source, each with the matrix that puts it where it stands in the 3D view.
Glass is what the geometry itself says is glass (a transparent style, or a material with "glas" in its name), so frame
and bars are left out without any guess. A window without glass counts with its hole times Reading.hole_share."""

from __future__ import annotations

import multiprocessing
import re
from collections import defaultdict
from dataclasses import dataclass, field

import ifcopenshell.geom
import ifcopenshell.util.element as ue
import ifcopenshell.util.shape
import numpy as np
import shapely

from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.bim.module.status import quantities
from bonsai.bim.module.uppstallning.gather import _is_glass

from . import factor

# furniture, pipes and plants take no light away here; a closed door does
SKIPPED = ("IfcFurnishingElement", "IfcDistributionElement", "IfcVirtualElement", "IfcReinforcingElement", "IfcFeatureElement", "IfcElementAssembly", "IfcTransportElement", "IfcFastener", "IfcMechanicalFastener")  # fmt: skip
PLANT = re.compile(r"\b(träd|buske?|häck|växt|planta|tree|shrub|bush|hedge|plant|person|människ|people|bil|car)", re.I)
OUTDOORS = re.compile(r"balkong|loggia|uteplats|terrass|altan|innergård|\bbalcony|\bterrace|\bpatio", re.I)
GLAZED_DOOR = re.compile(r"glas|altan|fönsterdörr|balkong|fransk", re.I)
PROXY_LEAST = 2.0  # m each way: smaller unnamed objects are signs, people and the like
SAME_WAY, SAME_PLANE = 0.98, 0.35  # panes are one window plane when they face alike and lie within 0.35 m
SMALLEST = 0.06  # m: narrower glass is the edge of a pane
THROUGH_WALL = 1.3  # m from the glass to the room
NEIGHBOUR, NOT_OURS = 100.0, 8.0  # m: how far neighbours are looked for; nearer than 8 m it is taken for our own house
NEXT_TO = 0.7  # m between rooms that may be open to each other


@dataclass
class Source:
    name: str
    file: object
    matrix: np.ndarray = field(default_factory=lambda: np.eye(4))
    stamp: object = None  # changes when the file does
    shown: str = ""  # its name as it is told


@dataclass
class Space:
    """A room, wherever it lies."""

    element: object
    source: Source
    room: factor.Room
    area: float
    tall: float = 0.0  # from the floor to the highest point of the ceiling
    borrowed: float = 0.0  # m2 of glass towards other rooms
    doors: list = field(default_factory=list)
    windows: set = field(default_factory=set)  # GlobalIds


@dataclass
class Reading:
    spaces: list[Space] = field(default_factory=list)
    solid: np.ndarray = field(default_factory=lambda: np.zeros((0, 3, 3)))
    is_ground: np.ndarray = field(default_factory=lambda: np.zeros(0, bool))
    panes: np.ndarray = field(default_factory=lambda: np.zeros((0, 3, 3)))
    pane_owner: np.ndarray = field(default_factory=lambda: np.zeros(0, int))
    through: dict[int, float] = field(default_factory=dict)  # owner -> light let through, where the model says it
    owners: list = field(default_factory=list)  # the elements that have glass
    guessed: list = field(default_factory=list)  # windows without glass: their hole is used
    no_glass_doors: list = field(default_factory=list)  # doors that sound glazed but have none
    no_shape: list = field(default_factory=list)  # windows without a shape
    no_room: list = field(default_factory=list)  # windows that no room lies behind
    roomless: list = field(default_factory=list)  # rooms without a shape
    neighbours: bool = False  # something tall stands near the house
    demolished: int = 0
    skipped: int = 0  # small unnamed objects and plants
    broken: list = field(default_factory=list)  # parts whose shape could not be made


_shapes: dict = {}  # (name of the file, what was asked) -> (stamp, shapes)


def forget() -> None:
    _shapes.clear()


def _is_skipped(element) -> bool:
    if element.is_a("IfcGeographicElement"):
        return str(getattr(element, "PredefinedType", "")) != "TERRAIN"
    if any(_is(element, name) for name in SKIPPED):
        return True
    return element.is_a("IfcBuildingElementProxy") and bool(PLANT.search(f"{element.Name or ''} {element.ObjectType or ''}"))  # fmt: skip


def _is(element, name: str) -> bool:
    try:
        return element.is_a(name)
    except RuntimeError:  # not in this version of IFC
        return False


def _shapes_of(source: Source) -> tuple[dict, dict, list, int, int]:
    """({id: (points, triangles, which are glass)}, room shapes, parts without a shape, demolished, left out), kept
    until the file changes."""
    if source.stamp is not None and (kept := _shapes.get(source.name)) and kept[0] == source.stamp:
        return kept[1]
    file = source.file
    wanted = [e for e in file.by_type("IfcElement") if e.Representation and not _is_skipped(e)]
    left = sum(e.is_a("IfcBuildingElementProxy") and _is_skipped(e) for e in file.by_type("IfcElement"))
    wanted, gone = quantities.split_counted(file, wanted)
    wanted += [e for e in file.by_type("IfcSite") if e.Representation]
    found = _make(file, wanted)
    broken = [e for e in wanted if e.id() not in found and _has_body(e)]
    for element in wanted:
        if element.is_a("IfcBuildingElementProxy") and element.id() in found:
            points = found[element.id()][0]
            if (points.max(0) - points.min(0)).min() < PROXY_LEAST:
                del found[element.id()]
                left += 1
    rooms = rc.build_shapes(file, file.by_type("IfcSpace"))
    out = found, rooms, broken, len(gone), left
    if source.stamp is not None:
        _shapes[source.name] = source.stamp, out
    return out


def _has_body(element) -> bool:
    return any(r.RepresentationIdentifier == "Body" for r in element.Representation.Representations)


def _make(file, elements) -> dict:
    if not elements:
        return {}
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    iterator = ifcopenshell.geom.iterator(settings, file, multiprocessing.cpu_count(), include=elements)
    found, more = {}, iterator.initialize()
    while more:
        shape = iterator.get()
        geometry = shape.geometry
        points = ifcopenshell.util.shape.get_shape_vertices(shape, geometry)
        faces = ifcopenshell.util.shape.get_faces(geometry)
        if len(faces):
            clear = np.array([_is_glass(m) for m in geometry.materials] + [False])  # -1: no material
            ids = np.array(geometry.material_ids, int)
            glass = clear[ids] if len(ids) == len(faces) else np.zeros(len(faces), bool)
            found[shape.id] = points, faces, glass
        more = iterator.next()
    return found


def _moved(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def planes(tris: np.ndarray) -> list[tuple[object, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """[(outline, origin, along, up, normal)]: the glass of one element, plane by plane, glass behind glass once."""
    cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(cross, axis=1)
    tris, cross, size = tris[size > 1e-9], cross[size > 1e-9], size[size > 1e-9]
    normal = cross / size[:, None]
    out, left = [], np.ones(len(tris), bool)
    while left.any() and len(out) < 200:
        n = normal[np.argmax(np.where(left, size, 0))]
        same = left & (np.abs(normal @ n) > SAME_WAY)
        left &= ~same
        side = np.cross((0.0, 0.0, 1.0), n) if abs(n[2]) < 0.99 else np.array((1.0, 0, 0))
        side = side / np.linalg.norm(side)
        up = np.cross(n, side)
        chosen = tris[same]
        deep = chosen.mean(1) @ n
        order = np.argsort(deep)
        cuts = np.nonzero(np.diff(deep[order]) > SAME_PLANE)[0] + 1
        for part in np.split(order, cuts):
            flat = np.stack((chosen[part] @ side, chosen[part] @ up), 2)
            polygons = shapely.polygons(flat)
            polygons = polygons[shapely.area(polygons) > 1e-7]
            if not len(polygons):
                continue
            whole = shapely.union_all(shapely.buffer(polygons, 1e-4, join_style="mitre"))
            whole = shapely.buffer(whole, -1e-4, join_style="mitre")
            wide = [p for p in shapely.get_parts(whole) if p.area > 1e-3 and not p.buffer(-SMALLEST / 2).is_empty]
            if wide:
                middle = (deep[part].min() + deep[part].max()) / 2
                out.append((shapely.MultiPolygon(wide), middle * n, side, up, n))
    return out


def _sheets(found: list) -> list[np.ndarray]:
    """Two or three panes as one sheet in the middle: triangles, quick to look for."""
    out = []
    for outline, origin, side, up, _normal in found:
        for part in shapely.get_parts(outline):
            ring = np.asarray(part.convex_hull.exterior.coords)[:-1]
            at = origin + ring[:, :1] * side + ring[:, 1:] * up
            out += [at[[0, i, i + 1]] for i in range(1, len(at) - 1)]
    return out


def _hole(points: np.ndarray, matrix: np.ndarray) -> list:
    """The outline of a window without glass, in its own upright plane."""
    side = np.array((*(matrix[:2, 0]), 0.0))
    if np.linalg.norm(side) < 0.1:
        return []
    side /= np.linalg.norm(side)
    n = np.cross(side, (0.0, 0.0, 1.0))
    x, z, y = points @ side, points[:, 2], points @ n
    return [(shapely.MultiPolygon([shapely.box(x.min(), z.min(), x.max(), z.max())]), (y.min() + y.max()) / 2 * n, side, np.array((0.0, 0, 1)), n)]  # fmt: skip


def _light_through(element) -> float | None:
    for source in (element, ue.get_type(element)):
        if source is None:
            continue
        for pset, name in (("Pset_DoorWindowGlazingType", "VisibleLightTransmittance"),):
            value = ue.get_pset(source, pset, name)
            if isinstance(value, (int, float)) and 0 < value <= 1:
                return float(value)
    return None


def _volume(points, faces) -> float:
    a, b, c = (points[faces[:, i]] - points.mean(0) for i in range(3))
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6


def name_of(space) -> str:
    return " ".join(str(x) for x in (space.Name, space.LongName) if x)


def is_outdoors(space) -> bool:
    if getattr(space, "PredefinedType", None) in ("EXTERNAL", "PARKING"):
        return True
    if getattr(space, "InteriorOrExteriorSpace", None) == "EXTERNAL":
        return True
    return bool(OUTDOORS.search(f"{space.LongName or ''} {ue.get_pset(space, rc.PSET_ROOM, 'Rumsfunktion') or ''}"))


def read(sources: list[Source], hole_share: float = 0.7) -> Reading:
    out = Reading()
    solids, grounds, panes, pane_owner, planes_of = [], [], [], [], []
    for source in sources:
        found, room_shapes, broken, gone, left = _shapes_of(source)
        out.demolished += gone
        out.skipped += left
        out.broken += broken
        for space in source.file.by_type("IfcSpace"):
            if is_outdoors(space):
                continue
            shape = room_shapes.get(space.id())
            outline, floor = rc.footprint(shape) if shape else (None, 0.0)
            if outline is None or outline.area < 0.2:
                out.roomless.append(space)
                continue
            m = source.matrix
            height = _volume(shape["verts"], shape["faces"]) / outline.area
            tall = shape["top_z"] - shape["bottom_z"]
            room = factor.Room(_turned(outline, m), floor + m[2, 3], height if 0.3 * tall < height <= tall else tall)
            out.spaces.append(Space(space, source, room, outline.area, tall))
        for key, (points, faces, glass) in found.items():
            element = source.file.by_id(key)
            points = _moved(points, source.matrix)
            if element.is_a("IfcWindow") and not glass.any():
                place = source.matrix @ _placement(element)
                shapes = _hole(points, place)
                out.guessed.append(element)
                planes_of.append((len(out.owners), shapes, hole_share))
                out.owners.append(element)
                continue
            solids.append(points[faces[~glass]])
            ground = element.is_a("IfcSite") or element.is_a("IfcGeographicElement")
            grounds.append(np.full(len(solids[-1]), ground))
            if glass.any():
                tris = points[faces[glass]]
                sheets = planes(tris)
                panes += (sheet := _sheets(sheets))
                pane_owner += [len(out.owners)] * len(sheet)
                if (let := _light_through(element)) is not None:
                    out.through[len(out.owners)] = let
                planes_of.append((len(out.owners), sheets, 1.0))
                out.owners.append(element)
            elif element.is_a("IfcDoor") and GLAZED_DOOR.search(_names(element)):
                out.no_glass_doors.append(element)
        windows = quantities.split_counted(source.file, source.file.by_type("IfcWindow"))[0]
        out.no_shape += [w for w in windows if w.id() not in found]
    if solids:
        out.solid, out.is_ground = np.concatenate(solids), np.concatenate(grounds)
    if panes:
        out.panes, out.pane_owner = np.array(panes), np.array(pane_owner)
    _give(out, planes_of)
    out.neighbours = _has_neighbours(out)
    return out


def _has_neighbours(out: Reading) -> bool:
    """Something else than ground that stands higher than the lowest floor, outside the house itself."""
    if not out.spaces or not len(out.solid):
        return False
    home = shapely.union_all([s.room.outline for s in out.spaces]).convex_hull
    floor = min(s.room.floor for s in out.spaces)
    middle, top = out.solid.mean(1), out.solid[:, :, 2].max(1)
    tall = ~out.is_ground & (top > floor + 2.0)
    far = shapely.distance(home, shapely.points(middle[tall][:, :2]))
    return bool(((far > NOT_OURS) & (far < NEIGHBOUR)).any())


def _names(element) -> str:
    of_type = ue.get_type(element)
    return f"{element.Name or ''} {getattr(of_type, 'Name', '') or ''}"


def _placement(element) -> np.ndarray:
    import ifcopenshell.util.placement

    if not element.ObjectPlacement:
        return np.eye(4)
    return np.array(ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement), float)


def _turned(outline, matrix):
    return shapely.transform(outline, lambda c: c @ matrix[:2, :2].T + matrix[:2, 3])


def _give(out: Reading, planes_of: list) -> None:
    """Every piece of glass to the room behind it."""
    behind = _Rooms(out.spaces)
    for owner, shapes, share in planes_of:
        element, reached = out.owners[owner], False
        for outline, origin, side, up, normal in shapes:
            size = float(np.clip(np.sqrt(outline.area / 40), 0.1, 0.3))
            flat, sizes = factor.pieces(outline, size)
            points = origin + flat[:, :1] * side + flat[:, 1:] * up
            front, back = behind.at(points, normal), behind.at(points, -normal)
            reached = reached or bool((front >= 0).any() or (back >= 0).any())
            for rooms, others, way in ((front, back, -normal), (back, front, normal)):
                for index in np.unique(rooms[rooms >= 0]):
                    space, mine = out.spaces[index], rooms == index
                    inner = mine & (others >= 0)
                    if element.is_a("IfcDoor") and element not in space.doors:
                        space.doors.append(element)
                    space.borrowed += float(sizes[inner & (others != index)].sum()) * share
                    mine &= others < 0
                    if mine.any():
                        space.windows.add(element.GlobalId)
                        through = out.through.get(owner)
                        space.room.glass.append(factor.Glass(points[mine], sizes[mine], way, through, owner, share))
        if not reached and element.is_a("IfcWindow"):
            out.no_room.append(element)


class _Rooms:
    def __init__(self, spaces: list[Space]):
        self.spaces = spaces
        self.boxes = np.array([(*s.room.outline.bounds, s.room.floor, s.room.floor + s.tall) for s in spaces]).reshape(-1, 6)  # fmt: skip
        for space in spaces:
            shapely.prepare(space.room.outline)

    def at(self, points: np.ndarray, way: np.ndarray) -> np.ndarray:
        """The first room that each point meets on its way straight ahead, or -1."""
        found = np.full(len(points), -1)
        if not len(self.boxes):
            return found
        end = points + way * THROUGH_WALL
        low, high = np.minimum(points, end).min(0), np.maximum(points, end).max(0)
        b = self.boxes
        near = np.nonzero((b[:, 0] <= high[0]) & (b[:, 2] >= low[0]) & (b[:, 1] <= high[1]) & (b[:, 3] >= low[1]) & (b[:, 4] - 0.05 <= high[2]) & (b[:, 5] + 0.3 >= low[2]))[0]  # fmt: skip
        for step in np.arange(0.0, THROUGH_WALL + 0.01, 0.1) if len(near) else ():
            at = points + way * step
            for index in near:
                open_ = found < 0
                if not open_.any():
                    return found
                inside = shapely.contains_xy(self.spaces[index].room.outline, at[:, 0], at[:, 1])
                inside &= (at[:, 2] >= b[index, 4] - 0.05) & (at[:, 2] <= b[index, 5] + 0.3)
                found[open_ & inside] = index
        return found


def open_to_each_other(reading: Reading, around: factor.Surroundings) -> None:
    """Light also comes through an opening from the next room: its glass is added where it can be seen."""
    height = around.setup.height
    for space in reading.spaces:
        room = space.room
        room.beside = []
        near = room.outline.buffer(NEXT_TO)
        for other in reading.spaces:
            if other is space or not other.room.glass or not near.intersects(other.room.outline):
                continue
            if (
                other.room.floor > room.floor + room.height
                or other.room.floor + other.room.height < room.floor + height
            ):
                continue
            points = _some(factor.grid(room, around.setup)[0], 12)
            for pane in other.room.glass:
                to = _some(pane.points, 6)
                a, b = np.repeat(points, len(to), 0), np.tile(to, (len(points), 1))
                far = np.linalg.norm(b - a, axis=1)
                way = (b - a) / far[:, None]
                if around.solid.is_free(a, way, far - 1e-3).any():
                    room.beside.append(pane)


def _some(points: np.ndarray, most: int) -> np.ndarray:
    return points[np.unique(np.linspace(0, len(points) - 1, min(most, len(points))).round().astype(int))]


def surroundings(reading: Reading, setup: factor.Setup) -> factor.Surroundings:
    # flat ground at the lowest floor, where the model has none
    level = min((s.room.floor for s in reading.spaces), default=0.0)
    shine = np.where(reading.is_ground, setup.ground, setup.facades)
    around = factor.Surroundings(reading.solid, shine, reading.panes, reading.pane_owner, reading.through, setup, level)
    open_to_each_other(reading, around)
    return around


def by_storey(reading: Reading) -> dict:
    out = defaultdict(list)
    for space in reading.spaces:
        out[rc.get_storey(space.element)].append(space)
    return out
