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
"""The model as the fire check sees it: rooms, the walls and doors between them, windows, stairs, ground. Reads any number of files (the open one
and the linked ones) into one set of coordinates; writes nothing."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import ifcopenshell
import ifcopenshell.util.element
import numpy as np
import shapely

from bonsai.bim.module.apartment import core as apartment
from bonsai.bim.module.fire_check import compartments, walking
from bonsai.bim.module.rooms import door_core
from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.bim.module.status import quantities

RATING = {"IfcWall": "Pset_WallCommon", "IfcDoor": "Pset_DoorCommon", "IfcWindow": "Pset_WindowCommon", "IfcSlab": "Pset_SlabCommon"}  # fmt: skip
FIRE_ZONE = re.compile(r"BRANDCELL|FIRE ?(COMPARTMENT|CELL)")
GLASS_DOOR = re.compile(
    r"\bSKJ\b|SKJUT|\bSLIDING|(ALTAN|BALKONG|TERRASS|FONSTER|GLAS)DORR|\b(PATIO|TERRACE|FRENCH|BALCONY|GLASS) ?DOOR"
)
"""Glazing that is often drawn as a window, by the name of the thing or its type (without accents)."""
HOME_ZONE = ("LAGENHET", "APARTMENT", "FLAT", "DWELLING")
PREMISES = ("LOKAL", "PREMISES", "SHOP", "RETAIL")
SAME_FLOOR = 0.6  # m: rooms whose floors differ less are on the same storey
THROUGH = 0.9  # m: the thickest wall, two leaves and their gap included, that is looked through
SAMPLE = 0.25  # m between the points where one looks through the wall
PIT = 0.8  # m: ground that rises more than this just outside a window makes a light well of the place
MOUND = 0.6  # m: a door this much above the ground still leads out to it


@dataclass
class Source:
    name: str
    file: ifcopenshell.file
    matrix: np.ndarray
    """The file's own coordinates in metres -> the 3D view."""
    open: bool = False


@dataclass
class Item:
    source: Source
    element: ifcopenshell.entity_instance

    @property
    def guid(self) -> str:
        return self.element.GlobalId

    @property
    def name(self) -> str:
        return self.element.Name or self.element.is_a()[3:]

    def own_class(self) -> str:
        """What is said on the thing itself: the requirement at this place."""
        return _rating(self.element, False)

    def type_class(self) -> str:
        """What its type can do."""
        element_type = ifcopenshell.util.element.get_type(self.element)
        return _rating(element_type, False, self.element) if element_type is not None else ""


def _rating(element, inherit: bool, like=None) -> str:
    kind = next((p for c, p in RATING.items() if (like or element).is_a(c)), None)
    value = ifcopenshell.util.element.get_pset(element, kind, "FireRating", should_inherit=inherit) if kind else None
    return str(value).strip() if value else ""


@dataclass
class Room(Item):
    outline: shapely.Polygon = None
    low: float = 0.0
    high: float = 0.0
    level: int = 0
    storey: object = None
    info: compartments.Info = None
    cell: compartments.Cell = None

    @property
    def label(self) -> str:
        return " ".join(x for x in (self.element.Name, self.element.LongName) if x) or "Room"

    def __hash__(self):
        return id(self)

    def __eq__(self, other):
        return self is other


@dataclass
class Wall(Item):
    shape: shapely.Polygon = None
    low: float = 0.0
    high: float = 0.0
    between: dict = field(default_factory=dict)
    """(cell no, cell no) -> metres along the wall."""


@dataclass
class Hole(Item):
    """A door, a window, or an opening with nothing in it."""

    kind: str = "door"
    shape: shapely.Polygon = None
    low: float = 0.0
    high: float = 0.0
    width: float = 0.0
    rooms: tuple = (None, None)
    out: tuple[float, float] | None = None
    """A point a little outside, when there is a room on one side only."""
    outside: bool = False
    """That point lies outside the building and not in a place without a room."""
    glass: bool = False
    """Drawn as a window, but one walks through it: see is_glass_door."""

    @property
    def room(self) -> Room | None:
        return self.rooms[0] or self.rooms[1]

    @property
    def through(self) -> float:
        """How wide the part is that one walks through."""
        return self.width / self.panes[0] if self.glass else self.width

    def is_glass_door(self) -> bool:
        """A window that slides, or is called a door, and stands on the floor: high and wide enough to walk through."""
        if self.kind != "window" or self.room is None or self.low > self.room.low + 0.15 or self.high - max(self.low, self.room.low) < 1.9:  # fmt: skip
            return False
        across, up, fixed = self.panes
        element_type = ifcopenshell.util.element.get_type(self.element)
        slides = any("SLIDING" in str(p.OperationType) for e in (element_type, self.element) for p in (getattr(e, "HasPropertySets", None) or ()) if p.is_a("IfcWindowPanelProperties"))  # fmt: skip
        names = (self.element.Name, self.element.ObjectType, getattr(element_type, "Name", None))
        named = any(GLASS_DOOR.search(compartments.plain(n)) for n in names if n)
        return not fixed and up == 1 and self.width / across >= 0.8 and (slides or named)

    @property
    def panes(self) -> tuple[int, int, bool]:
        """(side by side, above each other, does the file say it can not be opened)"""
        element_type = ifcopenshell.util.element.get_type(self.element) or self.element
        kind = str(getattr(element_type, "PartitioningType", None) or getattr(self.element, "PartitioningType", None) or "")  # fmt: skip
        across, up = {
            "DOUBLE_PANEL_VERTICAL": (2, 1),
            "DOUBLE_PANEL_HORIZONTAL": (1, 2),
            "TRIPLE_PANEL_VERTICAL": (3, 1),
            "TRIPLE_PANEL_HORIZONTAL": (1, 3),
        }.get(kind, (2, 2) if kind.startswith("TRIPLE_PANEL") else (1, 1))
        panels = [p for e in (element_type, self.element) for p in (getattr(e, "HasPropertySets", None) or ()) if p.is_a("IfcWindowPanelProperties")]  # fmt: skip
        return across, up, bool(panels) and all(p.OperationType == "FIXEDCASEMENT" for p in panels)


@dataclass
class Stair(Item):
    landings: list = field(default_factory=list)
    """(level, x, y, z) from below."""


class Building:
    """Everything the check needs, read once."""

    def __init__(self, sources: list[Source], rules, use: str, house: bool = False):
        """rules: a RuleSet, use: one of its uses."""
        self.sources = sources
        self.rules = rules
        self.rooms: list[Room] = []
        self.walls: list[Wall] = []
        self.holes: list[Hole] = []
        self.stairs: list[Stair] = []
        self.slabs: list[Wall] = []
        self.no_shape: list[Item] = []
        self.demolished = 0
        self.storey_names: dict[float, str] = {}
        """Height -> name, of the storeys that have doors."""
        self._ground: list[np.ndarray] = []
        self._tops: list[tuple[Item, bool, np.ndarray]] = []
        """(slab or roof, is it a roof, its triangles)"""
        self._raw_stairs: list = []
        for source in sources:
            self._read(source)
        self._levels()
        self._place_holes()
        self._place_stairs()
        self._entry()
        self.cells = self._cells(use, house)
        for cell in self.cells:
            for room in cell.rooms:
                room.cell = cell
        self.open_between: dict = {}  # (cell no, cell no) -> [metres without a wall, room, room]
        self._look_through()
        self.floors = self._floors()

    # --- reading

    def _shapes(self, source: Source, elements) -> dict:
        shapes = rc.build_shapes(source.file, elements)
        m = source.matrix
        for shape in shapes.values():
            shape["verts"] = shape["verts"] @ m[:3, :3].T + m[:3, 3]
            shape["bottom_z"], shape["top_z"] = float(shape["verts"][:, 2].min()), float(shape["verts"][:, 2].max())
        return shapes

    def _by_type(self, source: Source, *classes) -> list:
        found = []
        for c in classes:
            try:
                found += source.file.by_type(c)
            except RuntimeError:  # not in this version of IFC
                pass
        kept, gone = quantities.split_counted(source.file, [e for e in found if not _is_balcony(e)])
        self.demolished += len(gone)
        return kept

    def _read(self, source: Source) -> None:
        spaces = self._by_type(source, "IfcSpace")
        walls = self._by_type(source, "IfcWall", "IfcCurtainWall")
        slabs = self._by_type(source, "IfcSlab")
        fills = self._by_type(source, "IfcDoor", "IfcWindow")
        stairs = self._by_type(source, "IfcStair", "IfcStairFlight")
        kept_hosts = {e.id() for e in walls}
        openings, filled = [], {}
        for opening in source.file.by_type("IfcOpeningElement"):
            voids = opening.VoidsElements
            if not voids or voids[0].RelatingBuildingElement.id() not in kept_hosts:
                continue
            openings.append(opening)
            for rel in opening.HasFillings or ():
                filled[rel.RelatedBuildingElement.id()] = opening
        lone = [e for e in fills if e.id() not in filled]
        flights = [s for s in stairs if s.is_a("IfcStairFlight")]
        shapes = self._shapes(source, [*spaces, *walls, *slabs, *openings, *lone, *flights, *(s for s in stairs if s.is_a("IfcStair"))])  # fmt: skip
        self._read_rooms(source, spaces, shapes)
        for element in walls:
            shape = shapes.get(element.id()) or self._of_parts(source, element, shapes)
            outline = _plan(shape) if shape else None
            if outline is None:
                self.no_shape.append(Item(source, element))
                continue
            self.walls.append(Wall(source, element, outline, shape["bottom_z"], shape["top_z"]))
        for element in slabs:
            shape = shapes.get(element.id())
            if shape:
                self._tops.append((Item(source, element), str(element.PredefinedType) == "ROOF", shape["verts"][shape["faces"]]))  # fmt: skip
            if shape and (outline := _plan(shape)) is not None:
                self.slabs.append(Wall(source, element, outline, shape["bottom_z"], shape["top_z"]))
        for element in fills:
            shape = shapes.get(filled[element.id()].id() if element.id() in filled else element.id())
            self._add_hole(source, element, "door" if element.is_a("IfcDoor") else "window", shape)
        used = {o.id() for o in filled.values()}
        for opening in openings:
            shape = shapes.get(opening.id())
            if opening.id() not in used and shape and shape["top_z"] - shape["bottom_z"] > 1.8:
                self._add_hole(source, opening, "opening", shape)
        in_stairs = set()
        for stair in stairs:
            if stair.is_a("IfcStair"):
                parts = [p for p in ifcopenshell.util.element.get_parts(stair) if p.id() in shapes and p.is_a("IfcStairFlight")]  # fmt: skip
                in_stairs.update(p.id() for p in parts)
                points = [shapes[p.id()]["verts"] for p in parts] or ([shapes[stair.id()]["verts"]] if stair.id() in shapes else [])  # fmt: skip
                if points:
                    self._raw_stairs.append((source, stair, np.vstack(points)))
        for flight in flights:
            if flight.id() not in in_stairs and flight.id() in shapes:
                self._raw_stairs.append((source, flight, shapes[flight.id()]["verts"]))
        roofs = self._by_type(source, "IfcRoof")
        by_id = {e.id(): e for e in roofs}
        for key, shape in (self._shapes(source, roofs) if roofs else {}).items():
            self._tops.append((Item(source, by_id[key]), True, shape["verts"][shape["faces"]]))
        ground = [e for c in ("IfcSite", "IfcGeographicElement") for e in self._by_type(source, c)]
        if source.file.schema == "IFC2X3":
            ground += [e for e in source.file.by_type("IfcBuildingElementProxy") if str(e.ObjectType).upper() == "TERRAIN"]  # fmt: skip
        ground = [e for e in ground if not e.is_a("IfcGeographicElement") or e.PredefinedType == "TERRAIN"]
        for shape in self._shapes(source, ground).values():
            self._ground.append(shape["verts"][shape["faces"]])

    def _of_parts(self, source, element, shapes):
        """A curtain wall has its shape in its parts."""
        parts = self._shapes(source, ifcopenshell.util.element.get_parts(element) or [])
        if not parts:
            return None
        faces, verts, n = [], [], 0
        for p in parts.values():
            faces.append(np.asarray(p["faces"]) + n)
            verts.append(p["verts"])
            n += len(p["verts"])
        verts = np.vstack(verts)
        return {"verts": verts, "faces": np.vstack(faces), "bottom_z": float(verts[:, 2].min()), "top_z": float(verts[:, 2].max())}  # fmt: skip

    def _read_rooms(self, source: Source, spaces, shapes) -> None:
        given = {}
        for c in ("IfcZone", "IfcSpatialZone"):
            for zone in self._by_type(source, c):
                fire = getattr(zone, "PredefinedType", None) == "FIRESAFETY" or bool(FIRE_ZONE.search(compartments.plain(str(zone.ObjectType or ""))))  # fmt: skip
                if fire:
                    for space in _members(zone):
                        given[space.id()] = zone
        homes: dict = {}
        for space in spaces:
            shape = shapes.get(space.id())
            outline, base = rc.footprint(shape) if shape else (None, 0.0)
            if outline is None or outline.is_empty or outline.area < 0.3:
                self.no_shape.append(Item(source, space))
                continue
            home, zone = home_of(space), given.get(space.id())
            if home is not None and home.id() not in homes:
                homes[home.id()] = is_premises(home)
            room = Room(source, space, shapely.make_valid(outline) if not outline.is_valid else outline, base, shape["top_z"])  # fmt: skip
            if room.outline.geom_type != "Polygon":
                room.outline = max(shapely.get_parts(room.outline), key=lambda g: g.area)
            room.storey = rc.get_storey(space)
            room.info = compartments.Info(
                room,
                room.label if (space.Name or space.LongName) else "",
                apartment.room_function(space),
                area=room.outline.area,
                home=(id(source), home.id()) if home is not None else None,
                home_name=(home.Name or "") if home is not None else "",
                premises=homes[home.id()] if home is not None else False,
                given=(id(source), zone.id()) if zone is not None else None,
                given_name=(zone.Name or "") if zone is not None else "",
            )
            self.rooms.append(room)

    def _add_hole(self, source, element, kind, shape) -> None:
        if not shape or not element.ObjectPlacement:
            self.no_shape.append(Item(source, element))
            return
        hull = shapely.MultiPoint(shape["verts"][:, :2]).convex_hull
        x, y = door_core.world_axes(element)
        if hull.geom_type != "Polygon" or x is None:
            self.no_shape.append(Item(source, element))
            return
        turn = source.matrix[:3, :3]
        hole = Hole(source, element, kind, hull, shape["bottom_z"], shape["top_z"])
        if kind == "opening":  # its own axes say nothing: across the wall it cuts
            wall = next((w for w in reversed(self.walls) if w.source is source and w.element == element.VoidsElements[0].RelatingBuildingElement), None)  # fmt: skip
            along = long_side(wall.shape) if wall else None
            if along is None:
                return
        else:
            along = (turn @ x)[:2]
            along = along / (np.linalg.norm(along) or 1.0)
        hole.along = along
        hole.across = np.array([-along[1], along[0]])
        s = np.asarray(hull.exterior.coords)[:, :2] @ along
        hole.width = float(s.max() - s.min())
        self.holes.append(hole)

    # --- putting it together

    def _levels(self) -> None:
        self.level_z: list[float] = []
        for room in sorted(self.rooms, key=lambda r: r.low):
            if not self.level_z or room.low > self.level_z[-1] + SAME_FLOOR:
                self.level_z.append(room.low)
            room.level = room.info.level = len(self.level_z) - 1
        self.by_level: dict[int, list[Room]] = {}
        for room in self.rooms:
            self.by_level.setdefault(room.level, []).append(room)
        self._outlines: dict[int, object] = {}
        self.direction = walking.main_direction([r.outline for r in self.rooms])

    def outline(self, level: int):
        """What the building covers at this storey, courtyards filled in."""
        if level not in self._outlines:
            z = self.level_z[level] + 1.2
            shapes = [w.shape for w in self.walls if w.low < z < w.high] + [r.outline for r in self.rooms if r.low < z < r.high]  # fmt: skip
            whole = shapely.union_all([s.buffer(0.05) for s in shapes])
            whole = shapely.union_all([shapely.Polygon(p.exterior) for p in shapely.get_parts(whole)])
            shapely.prepare(whole)
            self._outlines[level] = whole
        return self._outlines[level]

    def _place_holes(self) -> None:
        kept = []
        for hole in self.holes:
            near = [r for r in self.rooms if r.low - 0.7 < max(hole.low, r.low) and hole.low < r.high - 0.3 and hole.high > r.low + 0.5 and r.outline.distance(hole.shape) < 1.0]  # fmt: skip
            placed = door_core.placed_from_hull(hole.shape, hole.across)
            if placed is None:
                continue
            found = door_core.sides(placed, [_Side(r) for r in near]) if near else (None, None)
            hole.rooms = tuple(s.space if s else None for s in found)
            if hole.rooms[0] is hole.rooms[1] and hole.rooms[0] is not None:
                continue  # both sides in the same room: nothing to pass
            if (hole.rooms[0] is None) != (hole.rooms[1] is None):
                back = hole.rooms[0] is None  # the outside is on the -Y side
                centre, room = placed.centre, hole.room
                edge = 0.0
                for step in np.arange(0.0, 1.6, 0.05):  # past the wall itself
                    p = centre + hole.across * (-step if back else step)
                    if any(w.low < hole.low + 1.0 < w.high and w.shape.intersects(shapely.Point(p)) for w in self._walls_near(centre)):  # fmt: skip
                        edge = step
                p = centre + hole.across * (-(edge + 0.5) if back else edge + 0.5)
                hole.out = float(p[0]), float(p[1])
                hole.outside = not self.outline(room.level).covers(shapely.Point(p))
            if hole.is_glass_door():
                hole.kind, hole.glass = "door", True
            kept.append(hole)
        self.holes = kept

    def _walls_near(self, centre) -> list[Wall]:
        if not hasattr(self, "_wall_tree"):
            self._wall_tree = shapely.STRtree([w.shape for w in self.walls])
        return [self.walls[i] for i in self._wall_tree.query(shapely.Point(centre).buffer(0.8))]

    def _place_stairs(self) -> None:
        for source, element, points in self._raw_stairs:
            landings = []
            for level, z in enumerate(self.level_z):
                off = np.abs(points[:, 2] - z)
                if off.min() < 0.5:  # the last riser may be the floor itself, and the finish may be missing
                    x, y = points[off < off.min() + 0.2, :2].mean(axis=0)
                    landings.append((level, float(x), float(y), z))
            self.stairs.append(Stair(source, element, landings))

    def _entry(self) -> None:
        """Where the ground is, as well as the file says it."""
        self.entry_z, self.entry_why = 0.0, "no storeys found"
        heights = []
        for source in self.sources:
            storeys = source.file.by_type("IfcBuildingStorey")
            z = {s.id(): self._storey_z(source, s) for s in storeys}
            chosen = apartment.entry_storey(source.file, storeys)
            if chosen is not None:
                self.entry_z, self.entry_why = z[chosen.id()], f"the entrance storey chosen in the project, {chosen.Name}"  # fmt: skip
                return
            marked = [s for s in storeys if ifcopenshell.util.element.get_pset(s, "AS_Areor", "OvanMark")]
            if marked:
                low = min(marked, key=lambda s: z[s.id()])
                self.entry_z, self.entry_why = z[low.id()], f"{low.Name}, the lowest storey marked as above ground in Areas"  # fmt: skip
                return
            scale = rc.unit_scale(source.file)
            for s in storeys:
                inside = any(
                    e.is_a("IfcDoor") or e.is_a("IfcSpace") for e in ifcopenshell.util.element.get_decomposition(s)
                )
                heights.append((z[s.id()], (s.Elevation or 0.0) * scale, s.Name or "", inside))
        used = [h for h in heights if h[3]] or heights  # a storey with only a height in it is a mark, not a storey
        used = [
            h
            for h in used
            if not any(w in compartments.plain(h[2]) for w in ("KALLARE", "SOUTERRANG", "BASEMENT", "LOWER GROUND"))
        ] or used
        if used:
            zero = [h for h in used if abs(h[1]) < 1.0]
            best = min(zero or used)
            self.entry_z, self.entry_why = best[0], f"{best[2]}, a guess"

    def _storey_z(self, source: Source, storey) -> float:
        return float((source.matrix @ np.array([0.0, 0.0, rc.storey_z(source.file, storey), 1.0]))[2])

    def storeys(self) -> tuple[list[float], list[float]]:
        """(above ground, below ground): the heights of the storeys that have rooms or doors. A storey within 1.5 m of another is no
        storey of its own."""
        zs = list(self.level_z)
        for source in self.sources:
            for storey in source.file.by_type("IfcBuildingStorey"):
                inside = ifcopenshell.util.element.get_decomposition(storey)
                if any(e.is_a("IfcDoor") for e in inside):
                    zs.append(self._storey_z(source, storey))
                    self.storey_names.setdefault(round(zs[-1], 3), storey.Name or "a storey without a name")
        out: list[float] = []
        for z in sorted(zs):
            if not out or z > out[-1] + 1.5:
                out.append(z)
        return [z for z in out if z >= self.entry_z - 0.3], [z for z in out if z < self.entry_z - 0.3]

    def name_of(self, z: float) -> str:
        """The storey at this height, as storeys() gives it."""
        near = min(self.storey_names, key=lambda k: abs(k - z), default=None)
        return self.storey_names[near] if near is not None else f"the storey at {z:.1f} m"

    def top_is_empty(self) -> bool:
        """Nobody stays on the top storey: it has only storage and plant rooms."""
        rooms = self.by_level.get(len(self.level_z) - 1, []) if len(self.level_z) > 1 else []
        return bool(rooms) and all(r.info.function in compartments.UNSTAYED for r in rooms)

    @property
    def has_terrain(self) -> bool:
        return bool(self._ground)

    def ground_at(self, x: float, y: float) -> tuple[float, bool]:
        """(height of the ground, is it from a terrain in the model)"""
        found = [z for tris in self._ground if (z := _highest(tris, x, y)) is not None]
        return (max(found), True) if found else (self.entry_z, False)

    def lands_on(self, hole: Hole) -> tuple[str, str]:
        """What a person who climbs out through this window comes down on: ("", "") the ground; "NO": no safe place; "ASK": the model cannot tell."""
        if not hole.outside:
            return "NO", "It does not lead to the open: a closed courtyard, a light well or a place without a room lies outside"  # fmt: skip
        room, out = hole.room, np.array(hole.out)
        ground, known = self.ground_at(*hole.out)
        away = hole.across if hole.rooms[1] is None else -hole.across
        spots = [out + away * d + hole.along * hole.width * k for d in (-0.1, 0.4, 0.9) for k in (-0.3, 0.0, 0.3)]
        for level, z in enumerate(self.level_z):
            if ground - 1.0 < z < room.low - 1.0 and any(self.outline(level).covers(shapely.Point(p)) for p in spots):
                return "NO", "A lower part of the building lies below it: its roof is no safe place"
        sill = max(hole.low, room.low)
        for item, roof, tris in self._tops_near(spots):
            for p in spots:
                z = _highest(tris, *p, below=sill + 0.1)
                if (
                    z is None or z < ground + MOUND or not roof and abs(z - room.low) < 0.25
                ):  # the ground, or the room's own balcony
                    continue
                if roof:
                    return "NO", f"A roof lies below it ({item.name}): that is no safe place"
                return "ASK", f"A slab lies below it ({item.name}): a balcony or a roof is no safe place to land"
        if hole.low < ground - 0.05:
            return "ASK", "It lies below the ground: is there a light well outside, or does the ground slope?"
        if known and self._in_a_pit(out, away, ground):
            return "ASK", "The ground outside lies in a hollow, like a light well: can one get up from it?"
        return "", ""

    def _tops_near(self, spots) -> list:
        if not self._tops:
            return []
        if not hasattr(self, "_top_tree"):
            self._top_tree = shapely.STRtree([shapely.box(*t[:, :, :2].min((0, 1)), *t[:, :, :2].max((0, 1))) for _i, _r, t in self._tops])  # fmt: skip
        return [self._tops[i] for i in sorted(self._top_tree.query(shapely.MultiPoint(spots)))]

    def _in_a_pit(self, out, away, ground: float) -> bool:
        """Does the ground rise too much to step up, whichever way one goes?"""
        side = np.array([-away[1], away[0]])
        near = [t[((t[:, :, :2].min(1) <= out + 4.5) & (t[:, :, :2].max(1) >= out - 4.5)).all(1)] for t in self._ground]
        for k in (-1.0, -0.5, 0.0, 0.5, 1.0):  # half a circle, from along the wall to straight out
            way, z = away * math.cos(k * 1.4) + side * math.sin(k * 1.4), ground
            for d in np.arange(0.25, 4.1, 0.25):
                there = max((h for t in near if (h := _highest(t, *(out + way * d))) is not None), default=None)
                if there is not None and there - z > PIT:
                    break
                z = z if there is None else there
            else:
                return False
        return True

    def shut_off(self, room: Room) -> bool | None:
        """Can the room be shut from the storeys below and above? False: a stair stands in it or in a room it is open to. None: no door was found."""
        if not hasattr(self, "_open_to"):
            self._open_to: dict = {}
            doorless = [h.rooms for h in self.holes if h.kind == "opening" and None not in h.rooms]
            for a, b in (*self.touching, *doorless):
                self._open_to.setdefault(a, []).append(b)
                self._open_to.setdefault(b, []).append(a)
        seen, todo = {room}, [room]
        while todo:
            for other in self._open_to.get(todo.pop(), ()):
                if other not in seen:
                    seen.add(other)
                    todo.append(other)
        for stair in self.stairs:
            for level, x, y, _z in stair.landings:
                if any(r.level == level and r.outline.buffer(0.3).contains(shapely.Point(x, y)) and not self._closer(r, level, x, y) for r in seen):  # fmt: skip
                    return False
        return True if any(h.kind == "door" and None not in h.rooms and (h.rooms[0] in seen) != (h.rooms[1] in seen) for h in self.holes) else None  # fmt: skip

    def _closer(self, room: Room, level: int, x: float, y: float) -> bool:
        """Does the point lie inside another room of the storey, and only near this one?"""
        point = shapely.Point(x, y)
        return not room.outline.covers(point) and any(r is not room and r.outline.covers(point) for r in self.by_level[level])  # fmt: skip

    def leads_out(self, hole: Hole) -> bool:
        """A door one can walk out of to the ground."""
        if hole.kind == "window" or not hole.outside or hole.room is None:
            return False
        ground, _known = self.ground_at(*hole.out)
        return -2.0 < hole.room.low - ground <= MOUND

    def _pairs(self):
        joined = [h.rooms for h in self.holes if h.kind != "window" and None not in h.rooms]
        touching, stacked = [], []
        tree = shapely.STRtree([r.outline for r in self.rooms]) if self.rooms else None
        if tree is not None:
            a, b = tree.query([r.outline.buffer(0.03) for r in self.rooms], predicate="intersects")
            for i, j in zip(a, b):
                if i >= j:
                    continue
                first, second = self.rooms[i], self.rooms[j]
                if first.level == second.level:
                    if first.outline.buffer(0.03).intersection(second.outline.boundary).length > 0.6:
                        touching.append((first, second))
                elif abs(first.level - second.level) == 1 and first.outline.intersection(second.outline).area > 0.5:
                    stacked.append((first, second))
        return joined, touching, stacked

    def _cells(self, use, house):
        joined, self.touching, self.stacked = self._pairs()
        return compartments.propose(
            [r.info for r in self.rooms], joined, self.touching, self.stacked, self.rules, use, house
        )

    def _look_through(self) -> None:
        """From every room straight out through its walls: which walls stand between two compartments."""
        if not self.walls:
            return
        starts, ends, rooms = [], [], []
        for room in self.rooms:
            for ring in (room.outline.exterior, *room.outline.interiors):
                p = np.asarray(ring.coords)[:, :2]
                if not shapely.is_ccw(ring):
                    p = p[::-1]
                sign = 1.0 if ring is room.outline.exterior or ring.equals(room.outline.exterior) else -1.0
                d = np.diff(p, axis=0)
                size = np.hypot(d[:, 0], d[:, 1])
                for a, v, length in zip(p[:-1], d, size):
                    if length < 0.1:
                        continue
                    count = max(int(length / SAMPLE), 1)
                    at = a + v * ((np.arange(count) + 0.5) / count)[:, None]
                    out = np.array([v[1], -v[0]]) / length * sign
                    starts.append(at - out * 0.01)
                    ends.append(at + out * THROUGH)
                    rooms += [(room, length / count)] * count
        if not starts:
            return
        starts, ends = np.vstack(starts), np.vstack(ends)
        lines, points = shapely.linestrings(np.stack([starts, ends], axis=1)), shapely.points(starts)
        first = np.full(len(lines), np.inf)
        other = np.full(len(lines), -1)
        height = np.array([r.low + min(1.2, (r.high - r.low) / 2) for r, _s in rooms])
        me = {id(r): i for i, r in enumerate(self.rooms)}
        mine = np.array([me[id(r)] for r, _s in rooms])
        outlines = np.array([r.outline for r in self.rooms])
        low, high = np.array([r.low for r in self.rooms]), np.array([r.high for r in self.rooms])
        i, j = shapely.STRtree(outlines).query(lines, predicate="intersects")
        fits = (mine[i] != j) & (low[j] < height[i]) & (height[i] < high[j])
        i, j = i[fits], j[fits]
        far = shapely.distance(points[i], shapely.intersection(lines[i], outlines[j]))
        for k in np.argsort(-far):  # the nearest one is written last
            first[i[k]], other[i[k]] = far[k], j[k]
        crossed: dict[int, list] = {}
        if self.walls:
            shapes = np.array([w.shape for w in self.walls])
            wlow, whigh = np.array([w.low for w in self.walls]), np.array([w.high for w in self.walls])
            i, j = shapely.STRtree(shapes).query(lines, predicate="intersects")
            fits = (wlow[j] < height[i]) & (height[i] < whigh[j]) & (other[i] >= 0)
            i, j = i[fits], j[fits]
            part = shapely.intersection(lines[i], shapes[j])
            near = (shapely.distance(points[i], part) < first[i]) & (shapely.length(part) > 0.02)
            for a, b in zip(i[near], j[near]):
                crossed.setdefault(int(a), []).append(int(b))
        for k in np.nonzero(other >= 0)[0]:
            a, b = self.rooms[mine[k]].cell, self.rooms[other[k]].cell
            if a is b:
                continue
            pair, size = (min(a.no, b.no), max(a.no, b.no)), rooms[k][1] / 2  # seen from both sides
            for w in crossed.get(int(k), ()):
                between = self.walls[w].between
                between[pair] = between.get(pair, 0.0) + size
            if int(k) not in crossed:
                found = self.open_between.setdefault(pair, [0.0, self.rooms[mine[k]], self.rooms[other[k]]])
                found[0] += size
        for wall in self.walls:  # a corner that is only grazed is no boundary
            wall.between = {p: s for p, s in wall.between.items() if s >= 0.3}
        self.open_between = {p: f for p, f in self.open_between.items() if f[0] >= 0.3}

    def _floors(self) -> list:
        """(slab, (cell no, cell no)) where one compartment lies above another."""
        out: dict = {}
        if not self.slabs:
            return []
        tree = shapely.STRtree([s.shape for s in self.slabs])
        for a, b in self.stacked:
            if a.cell is b.cell:
                continue
            below, above = (a, b) if a.low < b.low else (b, a)
            if above.low - below.high > 1.5:  # a storey without rooms lies between them
                continue
            common = a.outline.intersection(b.outline)
            for k in tree.query(common, predicate="intersects"):
                slab = self.slabs[k]
                middle = (slab.low + slab.high) / 2
                if below.high - 0.4 < middle < above.low + 0.1 and slab.shape.intersection(common).area > 0.5:
                    out[(int(k), min(a.cell.no, b.cell.no), max(a.cell.no, b.cell.no))] = None
        return [(self.slabs[k], (a, b)) for k, a, b in out]

    def bodies(self) -> list:
        """The outlines of the buildings that stand apart from each other, from the storeys above ground."""
        above = [self.outline(level) for level, z in enumerate(self.level_z) if z >= self.entry_z - 0.3]
        walls = [w.shape for w in self.walls if w.high > self.entry_z + 1.0]
        if not above and not walls:
            return []
        whole = shapely.union_all([*above, *(w.buffer(0.05) for w in walls)]).buffer(0.25).buffer(-0.3)
        return [shapely.Polygon(p.exterior) for p in shapely.get_parts(whole) if p.area > 3.0]


class _Side(door_core.Room):
    """A room as door_core.sides wants it, with our own room in the place of the IfcSpace."""

    def __init__(self, room: Room):
        c = room.outline.centroid
        super().__init__(room, room.outline, room.outline.buffer(door_core.ROOM_TOLERANCE), (c.x, c.y))


def home_of(space):
    """The zone that is the apartment of this room."""
    for rel in getattr(space, "HasAssignments", None) or ():
        if rel.is_a("IfcRelAssignsToGroup"):
            zone = rel.RelatingGroup
            if zone.is_a("IfcZone") and compartments.plain(str(zone.ObjectType or "")) in HOME_ZONE:
                return zone
    return None


def is_premises(zone) -> bool:
    """Every room in it is called LOKAL ... or Shop ...: no apartment, but a shop or an office."""
    rooms = _members(zone)
    return bool(rooms) and all(any(compartments.plain(str(t or "")).strip().startswith(PREMISES) for t in (r.Name, r.LongName)) for r in rooms)  # fmt: skip


def _is_balcony(element) -> bool:
    """A room outdoors, which a door to it leads out to. An open walkway is the way out, and stays."""
    if not element.is_a("IfcSpace") or not rc.is_outdoor(element):
        return False
    return not compartments.ROUTE_WORDS.search(compartments.plain(f"{element.Name or ''} {element.LongName or ''}"))


def rooms_only(sources) -> list:
    """What is known of the rooms without working out any shape: quick enough for a dialog."""
    out = []
    for source in sources:
        for space in quantities.split_counted(source.file, source.file.by_type("IfcSpace"))[0]:
            if _is_balcony(space):
                continue
            name = " ".join(x for x in (space.Name, space.LongName) if x)
            out.append(compartments.Info(space, name, apartment.room_function(space), home=home_of(space)))
    return out


def _members(zone) -> list:
    out = []
    for rel in getattr(zone, "IsGroupedBy", None) or ():
        out += [o for o in rel.RelatedObjects if o.is_a("IfcSpace")]
    for rel in getattr(zone, "ReferencesElements", None) or ():
        out += [o for o in rel.RelatedElements if o.is_a("IfcSpace")]
    for rel in getattr(zone, "IsDecomposedBy", None) or ():
        out += [o for o in rel.RelatedObjects if o.is_a("IfcSpace")]
    return out


def _highest(tris, x: float, y: float, below: float = math.inf) -> float | None:
    """The highest point of these triangles straight above or below (x, y)."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
    with np.errstate(divide="ignore", invalid="ignore"):
        u = ((b[:, 1] - c[:, 1]) * (x - c[:, 0]) + (c[:, 0] - b[:, 0]) * (y - c[:, 1])) / d
        v = ((c[:, 1] - a[:, 1]) * (x - c[:, 0]) + (a[:, 0] - c[:, 0]) * (y - c[:, 1])) / d
    hit = (np.abs(d) > 1e-9) & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
    z = u[hit] * a[hit, 2] + v[hit] * b[hit, 2] + (1 - u[hit] - v[hit]) * c[hit, 2]
    z = z[z <= below]
    return float(z.max()) if len(z) else None


def _plan(shape):
    """A thing seen from above, as one outline."""
    tris = np.asarray(shape["verts"])[np.asarray(shape["faces"])][:, :, :2]
    a, b = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    turn = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    up, down = turn > 1e-7, turn < -1e-7  # what faces up covers the same as what faces down: one of them is enough
    if up.any() and down.any() and abs(turn[up].sum() + turn[down].sum()) < 1e-3 * turn[up].sum():
        down[:] = False
    tris = tris[up | down]
    if not len(tris):
        return None
    whole = shapely.union_all(shapely.polygons(tris), grid_size=1e-4)
    parts = [p for p in shapely.get_parts(whole) if p.geom_type == "Polygon" and p.area > 1e-4]
    return (parts[0] if len(parts) == 1 else shapely.MultiPolygon(parts)) if parts else None


def long_side(shape) -> np.ndarray | None:
    box = shape.minimum_rotated_rectangle
    if box.geom_type != "Polygon":
        return None
    d = np.diff(np.asarray(box.exterior.coords)[:3, :2], axis=0)
    v = d[int(np.hypot(d[:, 0], d[:, 1]).argmax())]
    return v / math.hypot(*v)
