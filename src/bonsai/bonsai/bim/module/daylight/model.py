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
and bars are left out without any guess. A window without glass counts with its hole less a frame of FRAME all round.

A renovation can be read as it is after (without what is demolished) and as it was before (without what is new)."""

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
from bonsai.bim.module.status import status as st
from bonsai.bim.module.uppstallning.gather import _is_glass

from . import factor

# furniture, pipes and plants take no light away here; a closed door does
SKIPPED = ("IfcFurnishingElement", "IfcDistributionElement", "IfcVirtualElement", "IfcReinforcingElement", "IfcFeatureElement", "IfcElementAssembly", "IfcTransportElement", "IfcFastener", "IfcMechanicalFastener")  # fmt: skip
PLANT = re.compile(r"\b(träd|buske?|häck|växt|planta|tree|shrub|bush|hedge|plant|person|människ|people|bil|car)", re.I)
OUTDOORS = re.compile(r"balkong|loggia|uteplats|terrass|altan|innergård|\bbalcony|\bterrace|\bpatio", re.I)
GLAZED_DOOR = re.compile(r"glas|altan|fönsterdörr|balkong|fransk", re.I)
FIXED = re.compile(r"skåp(?!s?säng)|garderob|diskbänk|bänkskiva|passbit|köksö|kyl|\bfrys|\bspis\b|\bugn|diskmaskin|cabinet|cupboard|wardrobe|worktop|countertop|kitchen unit|fridge|\bcooker|\boven|dishwasher", re.I)  # fmt: skip
FIXED_BELOW = 1.0  # m above the floor: what hangs higher does not take up floor
FRAME = 0.10  # m of frame and sash on each side, where a window has no glass: a judgment (notes/daylight_check.md)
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
    moves: object = None  # changes when anything in the 3D view does: its shapes are kept while it stands still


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
    glazed: list = field(default_factory=list)  # the elements that its own glass sits in
    furnished: float = 0.0  # m2 under fixed furnishing, of what would else have been measured
    rebuilt: bool = False  # a wall that is new or demolished stands at it: no room to compare with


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
    changed: int = 0  # parts that are new or demolished


_made: dict = {}  # name of the file -> (file, Source.moves and the looks, {id: (what it is made of, shape)})
_shapes: dict = {}  # (name of the file, what was asked) -> (stamp, shapes)


def forget() -> None:
    _shapes.clear()
    _made.clear()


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


@dataclass
class _Shapes:
    """What one file holds, kept until the file changes."""

    found: dict  # id -> (points, triangles, which are glass)
    rooms: dict
    broken: list
    left: int  # plants and small unnamed objects
    fixed: list  # [(outline in plan, underside)] of kitchen units and built-in wardrobes
    gone: set  # ids of what is demolished
    new: set
    uncounted: int  # demolished, and left out


def _shapes_of(source: Source) -> _Shapes:
    if source.stamp is not None and (kept := _shapes.get(source.name)) and kept[0] == source.stamp:
        return kept[1]
    file = source.file
    wanted = [e for e in file.by_type("IfcElement") if e.Representation and not _is_skipped(e)]
    left = sum(e.is_a("IfcBuildingElementProxy") and _is_skipped(e) for e in file.by_type("IfcElement"))
    fixed = [e for e in file.by_type("IfcElement") if e.Representation and _is_fixed(e)]
    statuses = st.effective_statuses(file, [*wanted, *fixed])
    gone = {key for key, status in statuses.items() if status == "DEMOLISH"}
    if quantities.include_demolished(file):
        gone = set()
    new = {key for key, status in statuses.items() if status == "NEW"}
    wanted += [e for e in file.by_type("IfcSite") if e.Representation]
    found = _kept_shapes(source, wanted)
    broken = [e for e in wanted if e.id() not in found and e.id() not in gone and _has_body(e)]
    for element in wanted:
        if element.is_a("IfcBuildingElementProxy") and element.id() in found:
            points = found[element.id()][0]
            if (points.max(0) - points.min(0)).min() < PROXY_LEAST:
                del found[element.id()]
                left += 1
    stands = [(shapely.MultiPoint(p[:, :2]).convex_hull, p[:, 2].min()) for p, _f, _g in _make(file, [e for e in fixed if e.id() not in gone]).values()]  # fmt: skip
    rooms = rc.build_shapes(file, file.by_type("IfcSpace"))
    out = _Shapes(found, rooms, broken, left, stands, gone, new, sum(e.id() in gone for e in wanted))
    if source.stamp is not None:
        _shapes[source.name] = source.stamp, out
    return out


def _is_fixed(element) -> bool:
    """Kitchen units with their appliances, and wardrobes: by their name, or drawn with Cabinets."""
    if not any(_is(element, name) for name in ("IfcFurnishingElement", "IfcElectricAppliance")):
        return False
    return bool(FIXED.search(_names(element)) or ue.get_pset(element, "AS_Skap"))


def _looks(file) -> tuple:
    """What decides which parts are glass: styles and materials, and where they are used."""
    shades = [(s.id(), s.Transparency) for s in file.by_type("IfcSurfaceStyleRendering")]
    if file.schema != "IFC2X3":
        shades += [(s.id(), s.Transparency) for s in file.by_type("IfcSurfaceStyleShading")]
    items = [(i.id(), tuple(s.id() for s in i.Styles)) for i in file.by_type("IfcStyledItem")]
    names = [(m.id(), m.Name) for m in file.by_type("IfcMaterial")]
    styles = [(s.id(), s.Name, tuple(x.id() for x in s.Styles)) for s in file.by_type("IfcSurfaceStyle")]
    used = [(r.id(), r.RelatingMaterial.id(), len(r.RelatedObjects)) for r in file.by_type("IfcRelAssociatesMaterial")]
    return tuple(shades), tuple(items), tuple(names), tuple(styles), tuple(used)


def _made_of(element) -> tuple:
    holes = [r.RelatedOpeningElement for r in getattr(element, "HasOpenings", None) or ()]
    parts = [r.id() for e in (element, *holes) if e.Representation for r in e.Representation.Representations]
    return tuple(parts), *(_placement(e).tobytes() for e in (element, *holes))


def _kept_shapes(source: Source, elements: list) -> dict:
    """The shapes of the open file are made once, and again only for what is new or changed: a second try with other
    settings then takes no time to read."""
    if source.moves is None:
        return _make(source.file, elements)
    now = source.moves, _looks(source.file)
    kept = _made.get(source.name)
    old = kept[2] if kept and kept[0] is source.file and kept[1] == now else {}
    marks = {e.id(): _made_of(e) for e in elements}
    missing = [e for e in elements if e.id() not in old or old[e.id()][0] != marks[e.id()]]
    new = _make(source.file, missing)
    all_ = {e.id(): (marks[e.id()], new.get(e.id())) for e in missing}
    all_ = {key: all_.get(key) or old[key] for key in marks}
    _made.clear()  # only one file is open
    _made[source.name] = source.file, now, all_
    return {key: shape for key, (_mark, shape) in all_.items() if shape is not None}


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
            # the front and the back of a pane are the same seen straight on: once is enough
            seen = np.column_stack((shapely.bounds(polygons), shapely.area(polygons), shapely.get_coordinates(shapely.centroid(polygons))))  # fmt: skip
            polygons = polygons[np.unique(seen.round(5), axis=0, return_index=True)[1]]
            if not len(polygons):
                continue
            whole = shapely.union_all(shapely.buffer(polygons, 1e-4, join_style="mitre"))
            whole = shapely.buffer(whole, -1e-4, join_style="mitre")
            wide = [p for p in shapely.get_parts(whole) if p.area > 1e-3 and _is_wide(p)]
            if wide:
                middle = (deep[part].min() + deep[part].max()) / 2
                out.append((shapely.MultiPolygon(wide), middle * n, side, up, n))
    return out


def _is_wide(polygon) -> bool:
    """A circle of SMALLEST across fits in it. One with the radius area / outline always does: quick for most."""
    return polygon.area >= polygon.length * SMALLEST / 2 or not polygon.buffer(-SMALLEST / 2).is_empty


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
    """The glass of a window that is drawn without any: its outline less a frame, in its own upright plane."""
    side = np.array((*(matrix[:2, 0]), 0.0))
    if np.linalg.norm(side) < 0.1:
        return []
    side /= np.linalg.norm(side)
    n = np.cross(side, (0.0, 0.0, 1.0))
    x, z, y = points @ side, points[:, 2], points @ n
    dx, dz = (min(FRAME, (v.max() - v.min()) / 4) for v in (x, z))
    pane = shapely.box(x.min() + dx, z.min() + dz, x.max() - dx, z.max() - dz)
    return [(shapely.MultiPolygon([pane]), (y.min() + y.max()) / 2 * n, side, np.array((0.0, 0, 1)), n)]


LIGHT_THROUGH = ("VisibleLightTransmittance", "Translucency")
"""Of Pset_DoorWindowGlazingType. IFC2X3 has only Translucency: "Fraction of the visible light that passes the glazing at
normal incidence" (Pset_IFC2X3.ifc). Its BeamRadiationTransmittance is about the sun's heat, and is never used."""


def light_through(element) -> float | None:
    """What the model says that the glass lets through (LT)."""
    for source in (element, ue.get_type(element)):
        if source is None:
            continue
        for name in LIGHT_THROUGH:
            value = ue.get_pset(source, "Pset_DoorWindowGlazingType", name)
            if isinstance(value, (int, float)) and 1 < value <= 100:  # typed as percent
                value = value / 100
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


def read(sources: list[Source], before: bool = False, margin: float = 0.5) -> Reading:
    """before: as it was, with what is demolished and without what is new. margin: of the strip along the walls."""
    out = Reading()
    solids, grounds, panes, pane_owner, planes_of = [], [], [], [], []
    for source in sources:
        shapes = _shapes_of(source)
        away = shapes.new if before else shapes.gone
        found = {key: shape for key, shape in shapes.found.items() if key not in away}
        out.demolished += shapes.uncounted
        out.changed += sum(key in shapes.new or key in shapes.gone for key in shapes.found)
        out.skipped += shapes.left
        out.broken += shapes.broken
        rebuilt = [shapely.MultiPoint(shapes.found[key][0][:, :2]).convex_hull for key in shapes.new | shapes.gone if key in shapes.found and source.file.by_id(key).is_a("IfcWall")]  # fmt: skip
        for space in source.file.by_type("IfcSpace"):
            if is_outdoors(space):
                continue
            shape = shapes.rooms.get(space.id())
            outline, floor = rc.footprint(shape) if shape else (None, 0.0)
            if outline is None or outline.area < 0.2:
                out.roomless.append(space)
                continue
            m = source.matrix
            height = _volume(shape["verts"], shape["faces"]) / outline.area
            tall = shape["top_z"] - shape["bottom_z"]
            room = factor.Room(_turned(outline, m), floor + m[2, 3], height if 0.3 * tall < height <= tall else tall)
            one = Space(space, source, room, outline.area, tall)
            _furnish(one, shapes.fixed, outline, floor, m, margin)
            one.rebuilt = any(w.intersects(outline.buffer(0.05)) for w in rebuilt)
            out.spaces.append(one)
        for key, (points, faces, glass) in found.items():
            element = source.file.by_id(key)
            points = _moved(points, source.matrix)
            if element.is_a("IfcWindow") and not glass.any():
                place = source.matrix @ _placement(element)
                out.guessed.append(element)
                if (let := light_through(element)) is not None:
                    out.through[len(out.owners)] = let
                planes_of.append((len(out.owners), _hole(points, place)))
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
                if (let := light_through(element)) is not None:
                    out.through[len(out.owners)] = let
                planes_of.append((len(out.owners), sheets))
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


def _furnish(space: Space, fixed: list, outline, floor: float, matrix, margin: float) -> None:
    under = [plan for plan, low in fixed if -0.3 < low - floor < FIXED_BELOW and plan.intersects(outline)]
    if not under:
        return
    space.room.fixed = _turned(shapely.union_all(under).intersection(outline), matrix)
    inner = factor.without_strip(space.room, margin)
    space.furnished = float(inner.area - factor.measured_floor(space.room, margin).area)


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
    for owner, shapes in planes_of:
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
                    space.borrowed += float(sizes[inner & (others != index)].sum())
                    mine &= others < 0
                    if mine.any():
                        if element.GlobalId not in space.windows:
                            space.windows.add(element.GlobalId)
                            space.glazed.append(element)
                        through = out.through.get(owner)
                        space.room.glass.append(factor.Glass(points[mine], sizes[mine], way, through, owner))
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
    around.ours = {pane.owner for space in reading.spaces for pane in space.room.glass}
    open_to_each_other(reading, around)
    return around


def by_storey(reading: Reading) -> dict:
    out = defaultdict(list)
    for space in reading.spaces:
        out[rc.get_storey(space.element)].append(space)
    return out
