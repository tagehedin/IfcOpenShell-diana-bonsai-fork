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

"""Rooms that follow their walls, room data (Rumsdata), numbering and room functions.

diana-bonsai-fork bolt-on. Everything in this file works on the IFC file alone (no bpy),
so it can be tested and reused outside Blender. All geometry is in IFC world coordinates,
in metres: Bonsai's Blender "false origin" offset never enters these calculations, so the
results are the same with or without an offset.

Where things are stored in the IFC:
- Room number: IfcSpace.Name (the usual Swedish/Revit convention, e.g. "1007").
- Room name: IfcSpace.LongName (e.g. "SOVRUM"), set from the function unless the user typed his own.
- Room function: pset AS_Rum, property "Rumsfunktion".
- "Keep this room's own shape": pset AS_Rum, property "Följer väggar" = False.
- Locked room number: pset AS_Rum, property "Låst nummer" = True (Number Rooms never changes it).
- Storey code used for numbering: pset AS_Våning, property "Våningskod" on the storey.
- Highest room number the storey has given out: AS_Våning, "Högsta rumsnummer" (for retired numbers).
- Room numbering rule of the project: IfcProject, pset AS_Rumsnumrering, "Spärra borttagna nummer".
- Net floor area and perimeter: Qto_SpaceBaseQuantities (standard IFC quantities).
- Room data: pset AS_Rumsdata (names as in A-Sidan's Revit tool, without the "AS." prefix).
"""

from __future__ import annotations

import math
import multiprocessing
import re
import statistics
from typing import Optional

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.shape
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np
import shapely
import shapely.geometry

PSET_ROOM = "AS_Rum"
PSET_DATA = "AS_Rumsdata"
PSET_STOREY = "AS_Våning"
QTO = "Qto_SpaceBaseQuantities"

BOUNDING_CLASSES = ("IfcWall", "IfcColumn", "IfcMember", "IfcVirtualElement", "IfcPlate", "IfcCurtainWall")
CEILING_CLASSES = ("IfcSlab", "IfcRoof", "IfcCovering")

# A room's outline counts as unchanged when it is within these tolerances of its walls.
MATCH_DISTANCE = 0.003  # m, largest distance between the old and the new outline
MATCH_AREA = 0.005  # m2
# The outline found must share this much with the room's current outline, both ways.
# Below it, the room was split by a new wall or would merge with a neighbour through a gap.
OVERLAP_RATIO = 0.6
# A new outline that covers more than this of another room means the rooms would merge.
MERGE_AREA = 0.1  # m2
MERGE_RATIO = 0.1
MIN_ROOM_AREA = 0.5  # m2, smaller closed areas are not offered as rooms
DOOR_SILL_MAX = 0.2  # m, openings whose bottom is at most this above the floor interrupt the skirting
# Free height is measured to the lowest slab, roof or ceiling more than this above the floor.
# Anything lower in the room (a step, a landing, a slab used as built-in furniture) is not a
# ceiling: in an exported model such parts gave free heights of a few decimetres.
RAY_START = 1.0  # m above the floor
CORNER_INSET = 0.3  # m, free height is also measured this far in from the room corners

# Room functions: (name, required free height in m). 2.40 m in rooms for more than temporary stay,
# 2.10 m in rooms for temporary stay (older BBR 3:3111/3:312, still current practice). The 2.10 list
# is the word list of an office's Revit tool. Gym, Bastu and Omklädningsrum are not in it: which of the two
# heights they have is our reading of the same rule (unverified).
ROOM_FUNCTIONS: list[tuple[str, float]] = [
    ("Sovrum", 2.40),
    ("Vardagsrum", 2.40),
    ("Allrum", 2.40),
    ("Kök", 2.40),
    ("Matplats", 2.40),
    ("Arbetsrum", 2.40),
    ("Kontor", 2.40),
    ("Mötesrum", 2.40),
    ("Personalrum", 2.40),
    ("Samlingslokal", 2.40),
    ("Gym", 2.40),
    ("Hall", 2.10),
    ("Entré", 2.10),
    ("Groventré", 2.10),
    ("Vindfång", 2.10),
    ("Korridor", 2.10),
    ("Passage", 2.10),
    ("Bad", 2.10),
    ("WC", 2.10),
    ("Dusch", 2.10),
    ("Bastu", 2.10),
    ("Omklädningsrum", 2.10),
    ("Tvätt", 2.10),
    ("Klädkammare", 2.10),
    ("Förråd", 2.10),
    ("Städ", 2.10),
    ("Trapphus", 2.10),
    ("Teknik", 2.10),
    ("Fläktrum", 2.10),
    ("Elcentral", 2.10),
    ("Miljörum", 2.10),
    ("Cykelrum", 2.10),
    ("Barnvagnsrum", 2.10),
    ("Garage", 2.10),
    ("Schakt", 2.10),
    ("Övrigt", 2.40),
]
FUNCTION_LIMITS = {name: limit for name, limit in ROOM_FUNCTIONS}
# English display names for the UI. The stored value (AS_Rum.Rumsfunktion and the room name) stays Swedish:
# it is IFC data that schedules, tags and other tools read.
FUNCTION_LABELS = {
    "Sovrum": "Bedroom",
    "Vardagsrum": "Living Room",
    "Allrum": "Family Room",
    "Kök": "Kitchen",
    "Matplats": "Dining Area",
    "Arbetsrum": "Study",
    "Kontor": "Office",
    "Mötesrum": "Meeting Room",
    "Personalrum": "Staff Room",
    "Samlingslokal": "Assembly Room",
    "Gym": "Gym",
    "Hall": "Hall",
    "Entré": "Entrance",
    "Groventré": "Utility Entrance",
    "Vindfång": "Vestibule",
    "Korridor": "Corridor",
    "Passage": "Passage",
    "Bad": "Bathroom",
    "WC": "WC",
    "Dusch": "Shower",
    "Bastu": "Sauna",
    "Omklädningsrum": "Changing Room",
    "Tvätt": "Laundry",
    "Klädkammare": "Walk-in Closet",
    "Förråd": "Storage",
    "Städ": "Cleaning Room",
    "Trapphus": "Stairwell",
    "Teknik": "Technical Room",
    "Fläktrum": "Fan Room",
    "Elcentral": "Electrical Room",
    "Miljörum": "Waste Room",
    "Cykelrum": "Bicycle Room",
    "Barnvagnsrum": "Pram Room",
    "Garage": "Garage",
    "Schakt": "Shaft",
    "Övrigt": "Other",
}


def function_label(function: str | None) -> str:
    """English display name of a stored room function (unknown values are shown as stored)."""
    return FUNCTION_LABELS.get(function or "", function or "")


# English display text for the stored AS_Rumsdata.Rumshöjd flag.
HEIGHT_FLAG_LABELS = {"Öppet uppåt": "open above", "Låg": "low", "Delvis låg": "partly low", "OK": "OK"}
# Fallback for rooms without a function: a word in the room name that starts with one of these
# gets 2.10 m (BAD matches BADRUM). Same list as the Revit tool.
LOW_HEIGHT_WORDS = (
    "FÖRRÅD FRD KLK KLÄDKAMMARE WC HWC RWC DUSCH BAD TVÄTT STÄD HALL ENTRÉ GROVENTRÉ VINDFÅNG KORRIDOR "
    "PASSAGE TRAPP GARAGE CYKEL BARNVAGN SOPRUM MILJÖRUM TEKNIK FLÄKT ELCENTRAL UC SCHAKT KÄLLARFÖRRÅD VINDSFÖRRÅD"
).split()


# ---------------------------------------------------------------- geometry helpers


def unit_scale(ifc_file: ifcopenshell.file) -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(ifc_file)


def _settings() -> ifcopenshell.geom.settings:
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("disable-opening-subtractions", True)
    return settings


def build_shapes(ifc_file: ifcopenshell.file, elements) -> dict:
    """World-coordinate triangle meshes (metres) keyed by element id.

    Same layout as Bonsai's space geometry cache: verts, faces, bottom_z, top_z. Uses the
    multi-threaded geometry iterator (it also converts openings and spaces when they are listed).
    """
    elements = [e for e in {e.id(): e for e in elements}.values() if getattr(e, "Representation", None)]
    shapes = {}
    if not elements:
        return shapes
    iterator = ifcopenshell.geom.iterator(_settings(), ifc_file, multiprocessing.cpu_count(), include=elements)
    if not iterator.initialize():
        return shapes
    while True:
        shape = iterator.get()
        verts = ifcopenshell.util.shape.get_shape_vertices(shape, shape.geometry)
        faces = ifcopenshell.util.shape.get_faces(shape.geometry)
        if len(verts) and len(faces):
            shapes[shape.id] = {
                "verts": verts,
                "faces": faces,
                "bottom_z": float(verts[:, 2].min()),
                "top_z": float(verts[:, 2].max()),
            }
        if not iterator.next():
            break
    return shapes


def clean_outline(polygon, eps: float = 1e-4):
    """Remove zero-width spikes and notches (left by cut lines that overshoot a corner).

    Closing then opening by 0.1 mm keeps every real corner and edge.
    """
    result = (
        polygon.buffer(eps, join_style="mitre").buffer(-2 * eps, join_style="mitre").buffer(eps, join_style="mitre")
    )
    if result.is_empty:
        return polygon
    if result.geom_type == "MultiPolygon":
        result = max(result.geoms, key=lambda p: p.area)
    return result.simplify(1e-6)


def footprint(shape: dict) -> tuple[Optional[shapely.Polygon], float]:
    """A space's floor outline (union of its lowest faces) and floor level."""
    verts, faces = shape["verts"], shape["faces"]
    base = shape["bottom_z"]
    tris = verts[faces]
    low = np.all(np.abs(tris[:, :, 2] - base) < 1e-4, axis=1)
    polys = [shapely.Polygon(t[:, :2]) for t in tris[low]]
    polys = [p for p in polys if p.is_valid and p.area > 1e-9]
    if not polys:
        return None, base
    union = shapely.union_all(polys)
    # Remove sliver gaps left by triangulation round-off.
    union = clean_outline(union)
    if union.geom_type == "MultiPolygon":
        union = max(union.geoms, key=lambda p: p.area)
    return shapely.Polygon(union.exterior.coords, [i.coords for i in union.interiors]), base


def storey_z(ifc_file: ifcopenshell.file, storey: ifcopenshell.entity_instance) -> float:
    """World Z of a storey in metres (IFC coordinates)."""
    if storey.ObjectPlacement:
        m = ifcopenshell.util.placement.get_local_placement(storey.ObjectPlacement)
        return float(m[2][3]) * unit_scale(ifc_file)
    return float(storey.Elevation or 0.0) * unit_scale(ifc_file)


def get_storey(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    parent = ifcopenshell.util.element.get_aggregate(element) or ifcopenshell.util.element.get_container(element)
    while parent is not None and not parent.is_a("IfcBuildingStorey"):
        parent = ifcopenshell.util.element.get_aggregate(parent)
    return parent


def is_outdoor(space: ifcopenshell.entity_instance) -> bool:
    """A balcony, a patio: has a name and an area, but no number, no walls to follow and no part in an apartment."""
    return "EXTERNAL" in (getattr(space, "PredefinedType", None), getattr(space, "InteriorOrExteriorSpace", None))


def storey_spaces(storey: ifcopenshell.entity_instance, outdoors: bool = False) -> list[ifcopenshell.entity_instance]:
    spaces = [e for e in ifcopenshell.util.element.get_decomposition(storey) if e.is_a("IfcSpace")]
    return spaces if outdoors else [s for s in spaces if not is_outdoor(s)]


def spaces_reaching(ifc_file: ifcopenshell.file, z: float, exclude=(), shapes: Optional[dict] = None) -> dict:
    """Rooms of other storeys that reach through height z (a double-height room, a stairwell
    modelled as one room): space -> (floor outline, floor level).

    :param exclude: spaces to leave out (normally the storey's own rooms).
    :param shapes: space shapes already built (build_shapes), to avoid reading them again.
    """
    skip = {s.id() for s in exclude}
    others = []
    storey_level: dict = {}
    for space in ifc_file.by_type("IfcSpace"):
        if space.id() in skip:
            continue
        # Rooms of storeys above z cannot reach down to it; skip them before reading any geometry.
        storey = get_storey(space)
        if storey is not None:
            if storey.id() not in storey_level:
                storey_level[storey.id()] = storey_z(ifc_file, storey)
            if storey_level[storey.id()] > z:
                continue
        others.append(space)
    if shapes is None:
        shapes = build_shapes(ifc_file, others)
    result = {}
    for space in others:
        shape = shapes.get(space.id())
        if shape is None or not (shape["bottom_z"] + 0.01 < z < shape["top_z"] - 0.01):
            continue
        outline, base = footprint(shape)
        if outline is not None:
            result[space] = (outline, base)
    return result


def element_of(ifc_file, element_id: int, data: dict):
    """An element of this file, or the stand-in for one in a linked file (those have numbers below zero)."""
    return data.get("element") or ifc_file.by_id(element_id)


THICKEST = 0.8  # m: a doorway is closed in a straight wall, not between the legs of something wide


def doorways(segments: np.ndarray) -> list:
    """The gaps in a straight wall whose holes are cut already, which is how links show them."""
    lines = shapely.union_all(shapely.linestrings(segments))
    parts = shapely.get_parts(shapely.polygonize(shapely.get_parts(lines)))
    if len(parts) < 2:
        return []
    whole = shapely.union_all(parts).minimum_rotated_rectangle
    if whole.geom_type != "Polygon":
        return []
    corners = np.array(whole.exterior.coords)
    sides = np.linalg.norm(np.diff(corners, axis=0), axis=1)[:2]
    if sides.min() > THICKEST:
        return []
    gaps = whole.difference(shapely.union_all(parts).buffer(1e-4, join_style="mitre"))
    return [gap for gap in shapely.get_parts(gaps) if gap.geom_type == "Polygon" and gap.area > 0.5 * sides.min() ** 2]


def middle_line(data: dict):
    """A virtual element that is a narrow band is a line that divides rooms: its middle. None: it isn't one."""
    box = shapely.MultiPoint(data["verts"][:, :2]).minimum_rotated_rectangle
    if box.geom_type == "LineString":
        return box
    if box.geom_type != "Polygon":
        return None
    a, b, c, d = (np.array(p) for p in list(box.exterior.coords)[:4])
    if np.linalg.norm(b - a) > np.linalg.norm(c - b):
        a, b, c, d = b, c, d, a
    return shapely.LineString([(a + b) / 2, (c + d) / 2]) if np.linalg.norm(b - a) < 0.05 else None


class WallRegions:
    """The closed areas of a storey's wall plan, with a spatial index."""

    def __init__(self, polygons: list, sections: list):
        self.polygons = polygons
        self.sections = sections
        self.voids: list = []  # see open_air.py
        self.low: list = []  # see low_walls.py
        self.tree = shapely.STRtree(polygons) if polygons else None

    def replace(self, whole, parts: list) -> None:
        self.polygons = [p for p in self.polygons if p is not whole] + parts
        self.tree = shapely.STRtree(self.polygons) if self.polygons else None

    def touching(self, geometry) -> list:
        if self.tree is None:
            return []
        return [self.polygons[i] for i in self.tree.query(geometry, predicate="intersects")]

    def rooms(self, min_area: float = MIN_ROOM_AREA) -> list:
        """Closed areas that can hold a room (not wall cross-sections, not tiny)."""
        return [p for p in self.polygons if p.area >= min_area and not is_wall_section(p, self.sections)]


def _cut(data: dict, cut_z: float, extend: float = 0.0, precision: int = 6) -> list:
    if cut_z <= data["bottom_z"] or cut_z >= data["top_z"]:
        return []
    return ifcopenshell.util.shape.bisect_mesh_plane_vf(
        data["verts"], data["faces"], cut_z, precision=precision, extend=extend
    )


def wall_regions(
    ifc_file: ifcopenshell.file, wall_shapes: dict, cut_z: float, opening_shapes=None, low: Optional[dict] = None
) -> WallRegions:
    """Closed areas between space-bounding elements, cut horizontally at cut_z.

    :param opening_shapes: openings in those elements. Many exported models (Archicad, Revit)
        have the door and window holes already cut into the wall body, so at the cut height
        each doorway is a gap and rooms would leak into each other. The part of each opening
        that lies within its wall's outline is therefore added as if it were wall, like Revit
        does. In Bonsai's own models the walls are whole, and this changes nothing.
    :param low: {id: height} of elements that are cut at a height of their own, see low_walls.py.
    """
    lines = []
    sections = []
    hulls = {}

    def close(ring: np.ndarray) -> None:
        """A doorway counts as wall."""
        segs = np.stack([ring[:-1], ring[1:]], axis=1)
        sections.append((ring.min(0), ring.max(0), segs))
        for start, end in segs:
            d = end - start
            n = np.linalg.norm(d)
            if n > 1e-9:
                u = d / n * 0.05
                lines.append(shapely.LineString([start - u, end + u]))

    for element_id, data in wall_shapes.items():
        element = element_of(ifc_file, element_id, data)
        if not any(element.is_a(c) for c in BOUNDING_CLASSES):
            continue
        if element.is_a("IfcVirtualElement") and data["bottom_z"] < cut_z and cut_z - data["bottom_z"] < 2.0:
            if (line := middle_line(data)) is not None:  # however low it is
                (x0, y0), (x1, y1) = line.coords
                over = 0.05 / max(line.length, 1e-6)
                dx, dy = (x1 - x0) * over, (y1 - y0) * over
                lines.append(shapely.LineString([(x0 - dx, y0 - dy), (x1 + dx, y1 + dy)]))
                # (fork) two lines in one straight row lie beside each other by a thousandth of a millimetre and never
                # cross: a short bar across each end ties them together
                tx, ty = -dy * 0.02, dx * 0.02
                for x, y in ((x0 - dx, y0 - dy), (x1 + dx, y1 + dy)):
                    lines.append(shapely.LineString([(x - tx, y - ty), (x + tx, y + ty)]))
                continue
        at = low.get(element_id, cut_z) if low else cut_z
        rough = _cut(data, at, extend=0.05, precision=3)
        if not rough:
            continue
        lines.extend(shapely.LineString([s[:2], e[:2]]) for s, e in rough)
        exact = _cut(data, at)
        if exact:
            segs = np.array([[s[:2], e[:2]] for s, e in exact], dtype=float)
            flat = segs.reshape(-1, 2)
            sections.append((flat.min(0), flat.max(0), segs))
            hulls[element_id] = shapely.MultiPoint(flat).convex_hull
            if element_id < 0 and element.is_a("IfcWall"):
                for gap in doorways(segs):
                    close(np.array(gap.exterior.coords))
    for opening_id, data in (opening_shapes or {}).items():
        opening = ifc_file.by_id(opening_id)
        voids = getattr(opening, "VoidsElements", None)
        host = voids[0].RelatingBuildingElement if voids else None
        if host is None or host.id() not in hulls:
            continue
        exact = _cut(data, cut_z)
        if not exact:
            continue
        hull = shapely.MultiPoint([p[:2] for seg in exact for p in seg]).convex_hull
        bridge = hull.intersection(hulls[host.id()])
        if bridge.geom_type != "Polygon" or bridge.area < 1e-6:
            continue
        close(np.array(bridge.exterior.coords))
    if not lines:
        return WallRegions([], [])
    merged = shapely.union_all(shapely.GeometryCollection(lines))
    polygons = shapely.get_parts(shapely.polygonize(shapely.get_parts(merged)))
    polygons = shapely.force_2d(polygons[shapely.area(polygons) > 1e-6])
    return WallRegions(list(polygons), sections)


def _inside_sections(x: float, y: float, sections) -> bool:
    """Whether (x, y) lies inside any element's cut outline (even-odd rule)."""
    y += 1.234e-7  # step off vertices that lie exactly on the test ray
    for lo, hi, segs in sections:
        if x < lo[0] or x > hi[0] or y < lo[1] or y > hi[1]:
            continue
        x0, y0 = segs[:, 0, 0], segs[:, 0, 1]
        x1, y1 = segs[:, 1, 0], segs[:, 1, 1]
        crosses = (y0 > y) != (y1 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            xs = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
        if np.count_nonzero(crosses & (xs > x)) % 2 == 1:
            return True
    return False


def is_wall_section(region: shapely.Polygon, sections) -> bool:
    """A closed area that is the cross-section of a wall (or column …) rather than a room."""
    point = region.representative_point()
    return _inside_sections(point.x, point.y, sections)


# ---------------------------------------------------------------- following the walls


class RoomMatch:
    """Result of comparing one room with the walls around it."""

    OK = "OK"
    MOVED = "MOVED"  # walls moved: the room can be updated
    OPEN = "OPEN"  # no closed outline of walls around the room
    MERGE = "MERGE"  # the outline found is much larger: a wall is missing or has a gap
    SPLIT = "SPLIT"  # the outline found is much smaller: a wall now divides the room
    NO_GEOMETRY = "NO_GEOMETRY"

    def __init__(self, status, old=None, new=None, base_z=0.0, distance=0.0):
        self.status = status
        self.old = old
        self.new = new
        self.base_z = base_z
        self.distance = distance

    @property
    def old_area(self):
        return self.old.area if self.old is not None else 0.0

    @property
    def new_area(self):
        return self.new.area if self.new is not None else 0.0


def match_room(old: Optional[shapely.Polygon], base_z: float, regions: WallRegions, others=()) -> RoomMatch:
    """Compare a room's floor outline with the closed areas between its walls.

    :param others: floor outlines of the other rooms on the storey. An outline that reaches into
        another room means the walls between them have a gap: the rooms would merge.
    """
    if old is None:
        return RoomMatch(RoomMatch.NO_GEOMETRY)
    best, best_overlap = None, 0.0
    # a room that was drawn over the open air on purpose is compared with the walls alone
    drawn_over = [whole for hole, whole in regions.voids if hole.intersection(old).area > 0.5 * hole.area]
    for region in drawn_over + regions.touching(old):
        if is_wall_section(region, regions.sections):
            continue
        overlap = region.intersection(old).area
        if overlap > best_overlap:
            best, best_overlap = region, overlap
    if best is None:
        return RoomMatch(RoomMatch.OPEN, old, None, base_z)
    best = clean_outline(best)
    for other in others:
        if other is None or other is old or not other.intersects(best):
            continue
        shared = other.intersection(best).area
        if shared > max(MERGE_AREA, MERGE_RATIO * other.area):
            return RoomMatch(RoomMatch.MERGE, old, best, base_z)
    if best_overlap < OVERLAP_RATIO * best.area:
        return RoomMatch(RoomMatch.MERGE, old, best, base_z)
    if best_overlap < OVERLAP_RATIO * old.area:
        return RoomMatch(RoomMatch.SPLIT, old, best, base_z)
    distance = max(old.hausdorff_distance(best), best.hausdorff_distance(old))
    if distance <= MATCH_DISTANCE and abs(best.area - old.area) <= MATCH_AREA:
        return RoomMatch(RoomMatch.OK, old, best, base_z, distance)
    return RoomMatch(RoomMatch.MOVED, old, best, base_z, distance)


def follows_walls(space: ifcopenshell.entity_instance) -> bool:
    value = ifcopenshell.util.element.get_pset(space, PSET_ROOM, "Följer väggar")
    return value is not False


def _find_extrusion(item):
    """The IfcExtrudedAreaSolid at the bottom of a (possibly clipped) body item."""
    while item is not None and item.is_a("IfcBooleanResult"):
        item = item.FirstOperand
    if item is not None and item.is_a("IfcExtrudedAreaSolid"):
        return item
    return None


def get_body_extrusion(space: ifcopenshell.entity_instance):
    """The single vertical extrusion of a space's body, or None when its shape is more complex."""
    if not space.Representation:
        return None
    bodies = [r for r in space.Representation.Representations if r.RepresentationIdentifier == "Body"]
    if len(bodies) != 1 or len(bodies[0].Items) != 1:
        return None
    solid = _find_extrusion(bodies[0].Items[0])
    if solid is None:
        return None
    direction = np.array(solid.ExtrudedDirection.DirectionRatios, dtype=float)
    position = ifcopenshell.util.placement.get_axis2placement(solid.Position) if solid.Position else np.eye(4)
    z_axis = position[:3, :3] @ (direction / np.linalg.norm(direction))
    if abs(abs(z_axis[2]) - 1.0) > 1e-6:
        return None
    return solid


def replace_extrusion_outline(
    ifc_file: ifcopenshell.file, space: ifcopenshell.entity_instance, solid, outline: shapely.Polygon
) -> None:
    """Give the space's extrusion a new outline, keeping its height, base and any clipping.

    The outline is in IFC world coordinates (metres). Only the profile is replaced, so a room
    clipped under a sloping roof keeps its clipping planes.
    """
    scale = unit_scale(ifc_file)
    placement = ifcopenshell.util.placement.get_local_placement(space.ObjectPlacement)
    position = ifcopenshell.util.placement.get_axis2placement(solid.Position) if solid.Position else np.eye(4)
    to_profile = np.linalg.inv(placement @ position)

    def ring(coords):
        pts = []
        for x, y in list(coords)[:-1]:
            p = to_profile @ np.array([x / scale, y / scale, 0.0, 1.0])
            pts.append((float(p[0]), float(p[1])))
        return pts

    builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
    outline = shapely.geometry.polygon.orient(outline, 1.0)
    outer = builder.polyline(ring(outline.exterior.coords), closed=True)
    inner = [builder.polyline(ring(i.coords), closed=True) for i in outline.interiors]
    profile = builder.profile(outer, inner_curves=inner)
    old = solid.SweptArea
    solid.SweptArea = profile
    if old is not None and ifc_file.get_total_inverses(old) == 0:
        ifcopenshell.util.element.remove_deep2(ifc_file, old)


# ---------------------------------------------------------------- room data (Rumsdata)


def _ray_points(outline: shapely.Polygon) -> list[tuple[float, float]]:
    """The room's centre point and four points CORNER_INSET in from its corners."""
    centre = outline.representative_point()
    points = [(centre.x, centre.y)]
    inner = outline.buffer(-CORNER_INSET, join_style="mitre")
    if inner.is_empty:
        return points
    # A room with a narrow neck falls apart into several parts here: use the corners of all of them.
    parts = inner.geoms if inner.geom_type == "MultiPolygon" else [inner]
    coords = np.concatenate([np.array(p.exterior.coords[:-1]) for p in parts])
    minx, miny, maxx, maxy = outline.bounds
    for cx, cy in ((minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)):
        i = int(np.argmin((coords[:, 0] - cx) ** 2 + (coords[:, 1] - cy) ** 2))
        point = (float(coords[i, 0]), float(coords[i, 1]))
        if point not in points:
            points.append(point)
    return points


def _ray_up(x: float, y: float, z0: float, triangles: list[np.ndarray]) -> Optional[float]:
    """Lowest Z above z0 where a vertical ray at (x, y) hits one of the triangle arrays."""
    best = None
    for tris in triangles:
        a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
        v0 = c[:, :2] - a[:, :2]
        v1 = b[:, :2] - a[:, :2]
        v2 = np.array([x, y]) - a[:, :2]
        d00 = (v0 * v0).sum(1)
        d01 = (v0 * v1).sum(1)
        d11 = (v1 * v1).sum(1)
        d20 = (v2 * v0).sum(1)
        d21 = (v2 * v1).sum(1)
        denom = d00 * d11 - d01 * d01
        ok = np.abs(denom) > 1e-12
        with np.errstate(divide="ignore", invalid="ignore"):
            u = (d11 * d20 - d01 * d21) / denom
            v = (d00 * d21 - d01 * d20) / denom
            inside = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
        if not inside.any():
            continue
        z = a[inside, 2] + u[inside] * (c[inside, 2] - a[inside, 2]) + v[inside] * (b[inside, 2] - a[inside, 2])
        z = z[z > z0]
        if len(z):
            zmin = float(z.min())
            if best is None or zmin < best:
                best = zmin
    return best


def ceiling_triangles(ifc_file: ifcopenshell.file, ceiling_shapes: dict, outline, base_z: float) -> list:
    """Triangles of slabs, roofs and ceilings above the room (floor coverings are left out)."""
    result = []
    for element_id, data in ceiling_shapes.items():
        element = element_of(ifc_file, element_id, data)
        if element.is_a("IfcCovering") and element.PredefinedType in ("FLOORING", "SKIRTINGBOARD", "CLADDING"):
            continue
        if data["top_z"] <= base_z + RAY_START:
            continue
        verts = data["verts"]
        minx, miny = verts[:, 0].min(), verts[:, 1].min()
        maxx, maxy = verts[:, 0].max(), verts[:, 1].max()
        ox0, oy0, ox1, oy1 = outline.bounds
        if maxx < ox0 or minx > ox1 or maxy < oy0 or miny > oy1:
            continue
        result.append(verts[data["faces"]])
    return result


def free_heights(outline, base_z: float, triangles) -> list[Optional[float]]:
    heights = []
    for x, y in _ray_points(outline):
        hit = _ray_up(x, y, base_z + RAY_START, triangles)
        heights.append(None if hit is None else hit - base_z)
    return heights


def height_limit(space: ifcopenshell.entity_instance) -> float:
    function = ifcopenshell.util.element.get_pset(space, PSET_ROOM, "Rumsfunktion")
    if function in FUNCTION_LIMITS:
        return FUNCTION_LIMITS[function]
    name = (space.LongName or "").upper()
    for word in re.findall(r"[\wÅÄÖÉ]+", name):
        if any(word.startswith(w) for w in LOW_HEIGHT_WORDS):
            return 2.10
    return 2.40


def _width_along(lines, hull, x_dir) -> float:
    """Width of an opening along the room's edge: the parts of the edge that run along the wall.

    Only edge pieces roughly parallel to the opening's own X axis (along its wall) count, each
    projected onto that axis and clipped to the hole's width. Without this, a hole that is deeper
    than its wall (Bonsai cuts door holes 1.2 m deep) and sits tight in a corner or fills a short
    wall end would also count the perpendicular wall beside it. The pieces are merged as intervals,
    so a room on both sides of a wall end does not count the opening twice, and a door in a curved
    wall is measured along its chord.
    """
    u = np.array([x_dir[0], x_dir[1]], dtype=float)
    hull_coords = np.asarray(hull.exterior.coords)[:, :2]
    umin, umax = float((hull_coords @ u).min()), float((hull_coords @ u).max())
    intervals = []
    for part in shapely.get_parts(lines):
        if part.geom_type != "LineString":
            continue
        coords = np.asarray(part.coords)[:, :2]
        for a, b in zip(coords[:-1], coords[1:]):
            d = b - a
            n = float(np.linalg.norm(d))
            if n < 1e-9 or abs(float(d @ u)) < 0.8 * n:  # more than ~37° off the wall direction
                continue
            lo, hi = sorted((float(a @ u), float(b @ u)))
            lo, hi = max(lo, umin), min(hi, umax)
            if hi > lo:
                intervals.append((lo, hi))
    total, end = 0.0, None
    for lo, hi in sorted(intervals):
        if end is None or lo > end:
            total += hi - lo
            end = hi
        elif hi > end:
            total += hi - end
            end = hi
    return total


def room_openings(space_outline, base_z: float, openings: list) -> list[dict]:
    """Doors and windows in the walls around the room.

    :param openings: dicts with keys element (the filling), hull (XY outline of the opening
        element), bottom_z, top_z, all in metres; optional x_dir (along the wall) and in_wall.
    :return: for each opening in the room's walls: kind ("door"/"window"), width along the
        room's boundary, height, bottom above floor.
    """
    boundary = space_outline.boundary
    pad = 0.01
    result = []
    for o in openings:
        # Only the part of the hole within its wall: a deep hole must not reach rooms further away.
        zone = (o.get("in_wall") or o["hull"]).buffer(pad, join_style="mitre")
        if not zone.intersects(boundary):
            continue
        clipped = zone.intersection(boundary)
        if o.get("x_dir") is not None:
            length = _width_along(clipped, o["hull"], o["x_dir"])
        else:
            # No placement to tell the wall direction: the longest connected piece of edge (a room
            # that wraps around a wall end must not count the opening twice).
            pieces = shapely.get_parts(shapely.line_merge(clipped))
            length = max((piece.length for piece in pieces), default=0.0) - 2 * pad
        if length < 0.1:
            continue
        result.append(
            {
                "element": o["element"],
                "kind": "door" if o["element"].is_a("IfcDoor") else "window",
                "width": length,
                "height": o["top_z"] - o["bottom_z"],
                "sill": o["bottom_z"] - base_z,
            }
        )
    return result


def storey_openings(storey) -> list:
    """All openings in the space-bounding elements (walls, columns …) of a storey."""
    openings = []
    for host in ifcopenshell.util.element.get_decomposition(storey):
        if not any(host.is_a(c) for c in BOUNDING_CLASSES):
            continue
        for rel in getattr(host, "HasOpenings", None) or []:
            openings.append(rel.RelatedOpeningElement)
    return openings


def _in_wall_part(opening, hull, wall_shapes: Optional[dict], wall_hulls: dict):
    """The part of an opening's plan outline that lies within its wall, or None when unknown.

    Opening elements are often much deeper than their wall: Bonsai cuts door holes 1.2 m deep and
    Archicad exports holes up to 24 m deep in plan. The whole outline would then reach rooms several
    metres away; only the part inside the wall touches the rooms the door or window belongs to.
    The wall is taken as the plan outline (convex hull) of its whole body, so a hole already cut into
    an exported wall, even at the wall's end, still lies inside it (the lintel above closes it).
    """
    if not wall_shapes:
        return None
    voids = getattr(opening, "VoidsElements", None)
    host = voids[0].RelatingBuildingElement if voids else None
    if host is None or host.id() not in wall_shapes:
        return None
    wall = wall_hulls.get(host.id())
    if wall is None:
        wall = wall_hulls[host.id()] = shapely.MultiPoint(wall_shapes[host.id()]["verts"][:, :2]).convex_hull
    part = hull.intersection(wall)
    return part if part.geom_type == "Polygon" and part.area > 1e-6 else None


def collect_openings(
    ifc_file: ifcopenshell.file, opening_shapes: dict, wall_shapes: Optional[dict] = None
) -> list[dict]:
    """Filled openings (doors and windows) with their hole size (the opening element, hålmått).

    :param wall_shapes: shapes of the walls (build_shapes layout); with them, each opening also gets
        "in_wall", the part of its hole inside its wall (see _in_wall_part).
    """
    openings = []
    wall_hulls: dict = {}
    for opening_id, data in opening_shapes.items():
        opening = ifc_file.by_id(opening_id)
        fillings = [r.RelatedBuildingElement for r in getattr(opening, "HasFillings", None) or []]
        fillings = [f for f in fillings if f.is_a("IfcDoor") or f.is_a("IfcWindow")]
        if not fillings:
            continue
        hull = shapely.MultiPoint(data["verts"][:, :2]).convex_hull
        if hull.area <= 0:
            continue
        openings.append(
            {
                "element": fillings[0],
                "hull": hull,
                "bottom_z": data["bottom_z"],
                "top_z": data["top_z"],
                "x_dir": _plan_x_axis(fillings[0]),
                "in_wall": _in_wall_part(opening, hull, wall_shapes, wall_hulls),
            }
        )
    return openings


def _plan_x_axis(element) -> Optional[np.ndarray]:
    """The element's local X axis in plan (along its wall, for a door or window), or None."""
    if not getattr(element, "ObjectPlacement", None):
        return None
    x = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)[:2, 0]
    n = float(np.linalg.norm(x))
    return x / n if n > 1e-6 else None


def compute_room_data(
    space: ifcopenshell.entity_instance, outline, base_z: float, openings: list, triangles: list
) -> dict:
    """Rumsdata for one room, in metres and square metres."""
    perimeter = outline.exterior.length + sum(i.length for i in outline.interiors)
    in_room = room_openings(outline, base_z, openings)
    doors = [o for o in in_room if o["kind"] == "door"]
    windows = [o for o in in_room if o["kind"] == "window"]
    # Doors, and windows that reach the floor (French windows), interrupt the skirting.
    at_floor = [o for o in in_room if o["sill"] <= DOOR_SILL_MAX]
    skirting = max(0.0, perimeter - sum(o["width"] for o in at_floor))
    heights = free_heights(outline, base_z, triangles)
    measured = [h for h in heights if h is not None]
    limit = height_limit(space)
    data = {
        "area": outline.area,
        "perimeter": perimeter,
        "skirting": skirting,
        "door_area": sum(o["width"] * o["height"] for o in doors),
        "window_area": sum(o["width"] * o["height"] for o in windows),
        "doors": len(doors),
        "windows": len(windows),
        "height_min": min(measured) if measured else None,
        "height_median": statistics.median(measured) if measured else None,
        "open_above": len(measured) < len(heights),
        "limit": limit,
    }
    if not measured:
        data["height_flag"] = "Öppet uppåt"
    elif data["height_median"] < limit - 1e-6:
        data["height_flag"] = "Låg"
    elif data["height_min"] < limit - 1e-6:
        data["height_flag"] = "Delvis låg"
    else:
        data["height_flag"] = "OK"
    return data


def room_data_values(ifc_file: ifcopenshell.file, data: dict) -> tuple[dict, dict]:
    """The Rumsdata values as written (rounded in project units): (quantities, AS_Rumsdata properties); a None
    property is removed."""
    scale = unit_scale(ifc_file)
    area_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
    mm_digits = max(0, round(-math.log10(0.001 / scale)))
    m2_digits = max(0, round(-math.log10(0.0001 / area_scale)))

    def length(m):
        return round(m / scale, mm_digits)

    def area(m2):
        return round(m2 / area_scale, m2_digits)

    qto = {"NetFloorArea": area(data["area"]), "NetPerimeter": length(data["perimeter"])}
    pset = {
        "Nettoomkrets": length(data["perimeter"]),
        "Sockellängd": length(data["skirting"]),
        "Dörrarea": area(data["door_area"]),
        "Fönsterarea": area(data["window_area"]),
        "Höjdgräns": length(data["limit"]),
        "Rumshöjd": data["height_flag"],
        "Fri rumshöjd": length(data["height_median"]) if data["height_median"] is not None else None,
        "Fri rumshöjd min": length(data["height_min"]) if data["height_min"] is not None else None,
    }
    return qto, pset


def room_data_differs(ifc_file: ifcopenshell.file, space, data: dict) -> bool:
    """True when writing ``data`` would change the room's quantities or AS_Rumsdata (Generera's check)."""
    qto, pset = room_data_values(ifc_file, data)
    current_qto = ifcopenshell.util.element.get_pset(space, QTO) or {}
    current = ifcopenshell.util.element.get_pset(space, PSET_DATA) or {}
    if any(current_qto.get(k) is None or abs(current_qto[k] - v) > 1e-9 for k, v in qto.items()):
        return True
    for key, value in pset.items():
        old = current.get(key)
        if value is None:
            if old is not None:
                return True
        elif isinstance(value, float):
            if not isinstance(old, (int, float)) or abs(old - value) > 1e-9:
                return True
        elif old != value:
            return True
    return False


def write_room_data(ifc_file: ifcopenshell.file, space, data: dict) -> None:
    """Write Rumsdata to the IFC: standard quantities plus the AS_Rumsdata property set."""
    scale = unit_scale(ifc_file)
    area_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")

    # Whole millimetres and hundredths of a square metre, as in the Revit tool, rounded in the
    # project's own unit so that 16072 mm is stored as 16072.0 and not 16071.999999.
    mm_digits = max(0, round(-math.log10(0.001 / scale)))
    m2_digits = max(0, round(-math.log10(0.0001 / area_scale)))

    def length_value(m):
        return round(m / scale, mm_digits)

    def area_value(m2):
        return round(m2 / area_scale, m2_digits)

    def length(m):
        return ifc_file.create_entity("IfcLengthMeasure", length_value(m))

    def area(m2):
        return ifc_file.create_entity("IfcAreaMeasure", area_value(m2))

    qto = ifcopenshell.util.element.get_pset(space, QTO)
    qto_entity = ifc_file.by_id(qto["id"]) if qto else ifcopenshell.api.pset.add_qto(ifc_file, product=space, name=QTO)
    ifcopenshell.api.pset.edit_qto(
        ifc_file,
        qto=qto_entity,
        properties={
            "NetFloorArea": area_value(data["area"]),
            "NetPerimeter": length_value(data["perimeter"]),
        },
    )

    pset = ifcopenshell.util.element.get_pset(space, PSET_DATA)
    pset_entity = (
        ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=space, name=PSET_DATA)
    )
    properties = {
        "Nettoomkrets": length(data["perimeter"]),
        "Sockellängd": length(data["skirting"]),
        "Dörrarea": area(data["door_area"]),
        "Fönsterarea": area(data["window_area"]),
        "Höjdgräns": length(data["limit"]),
        "Rumshöjd": data["height_flag"],
    }
    # An unmeasurable height removes the old value instead of leaving a stale one.
    properties["Fri rumshöjd"] = length(data["height_median"]) if data["height_median"] is not None else None
    properties["Fri rumshöjd min"] = length(data["height_min"]) if data["height_min"] is not None else None
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties=properties, should_purge=True)


# ---------------------------------------------------------------- numbering and function


def storey_code(ifc_file: ifcopenshell.file, storey, storeys: list) -> str:
    """Two-digit storey code for room numbers.

    1. A code saved on the storey (AS_Våning.Våningskod) wins.
    2. A two-digit number in the storey name (PLAN 11 gives 11).
    3. Otherwise Lantmäteriet's rule: the storey nearest ground level (Z = 0) is 10, the ones
       above 11, 12 …, the ones below 09, 08 ….
    """
    saved = ifcopenshell.util.element.get_pset(storey, PSET_STOREY, "Våningskod")
    if saved:
        return str(saved)
    # Numbers that are part of a level such as "+12.40" or "-3,00" are not storey numbers.
    for token in re.findall(r"(?<![\d.,+\-])\d+(?![\d.,]\d)", storey.Name or ""):
        if len(token) == 2:
            return token
    ordered = sorted(storeys, key=lambda s: storey_z(ifc_file, s))
    entrance = min(range(len(ordered)), key=lambda i: abs(storey_z(ifc_file, ordered[i])))
    index = ordered.index(storey)
    return f"{max(0, 10 + index - entrance):02d}"


def reading_order(points: dict) -> list:
    """Room keys in reading order: rows from the top of the plan down, left to right in a row.

    :param points: key -> (x, y, ymin, ymax): a point inside the room and its Y extent.
    A room joins the current row when its point lies within the Y extent of the row's first room.
    """
    remaining = sorted(points, key=lambda k: -points[k][1])
    order = []
    while remaining:
        anchor = remaining[0]
        ymin, ymax = points[anchor][2], points[anchor][3]
        row = [k for k in remaining if ymin <= points[k][1] <= ymax]
        if anchor not in row:
            row.append(anchor)
        row.sort(key=lambda k: points[k][0])
        order.extend(row)
        remaining = [k for k in remaining if k not in row]
    return order


def plan_numbers(
    spaces: list,
    code: str,
    points: dict,
    renumber_all: bool,
    only: Optional[list] = None,
    after: Optional[int] = None,
    locked: Optional[set] = None,
) -> dict:
    """New Name for each space that needs one.

    Keeps a room's existing number when it already has this storey's code, unless renumber_all.
    A number used twice stays with the first of its rooms in reading order. The others get numbers
    in reading order:
    - after is None: the lowest free numbers, so the gaps left by deleted rooms are used again;
    - after = n (numbers are retired): numbers above n and above every number in use, never a gap.
    :param only: number only these spaces; all others keep their names (their numbers count as taken).
    :param locked: rooms whose number is locked (AS_Rum "Låst nummer"): never renumbered, also not by
        renumber_all, also when their number has another storey's code; their serial counts as taken.
    :return: space -> new number (only for spaces whose number changes).
    """
    pattern = number_pattern(code)
    order = reading_order({s: points[s] for s in spaces})
    targets = set(only) if only is not None else None
    locked = set(locked or ())
    kept = {}
    for space in order:
        if space in locked and (m := pattern.match(space.Name or "")):
            kept[space] = int(m.group(1))
    if not renumber_all:
        # Rooms that are not ours to change keep their numbers, even duplicates.
        for space in order:
            m = pattern.match(space.Name or "")
            if m and targets is not None and space not in targets:
                kept[space] = int(m.group(1))
        for space in order:
            m = pattern.match(space.Name or "")
            if m and space not in kept and int(m.group(1)) not in kept.values():
                kept[space] = int(m.group(1))
    used = set(kept.values())
    serial = 1 if after is None else max([after, *used]) + 1
    changes = {}
    for space in order:
        if space in kept or space in locked or (targets is not None and space not in targets):
            continue
        while serial in used:
            serial += 1
        used.add(serial)
        number = f"{code}{serial:02d}"
        if number != space.Name:
            changes[space] = number
    return changes


# Room numbers per storey: the shared base for Place Rooms, Number Rooms and everything that needs
# a room number (door numbers, apartments, tags). One series per storey: storey code + serial.
# Project option (IfcProject, pset AS_Rumsnumrering, "Spärra borttagna nummer"): off = a new room takes
# the lowest free number of its storey (a deleted room's number is used again); on = numbers are
# retired, a new room always gets a number above the highest one the storey has ever had. That highest
# number is kept on the storey (AS_Våning, "Högsta rumsnummer"), in both modes, so turning the option on
# later still knows the numbers of rooms deleted before.
PSET_NUMBERING = "AS_Rumsnumrering"
RETIRE_OPTION = "Spärra borttagna nummer"
HIGHEST_NUMBER = "Högsta rumsnummer"


def number_pattern(code: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(code)}(\d{{2,3}})$")


def _project(ifc_file: ifcopenshell.file):
    projects = ifc_file.by_type("IfcProject")
    return projects[0] if projects else None


def retire_numbers(ifc_file: ifcopenshell.file) -> bool:
    """True when the project retires room numbers (a deleted room's number is never given again)."""
    project = _project(ifc_file)
    return bool(project and ifcopenshell.util.element.get_pset(project, PSET_NUMBERING, RETIRE_OPTION) is True)


def set_retire_numbers(ifc_file: ifcopenshell.file, retire: bool) -> None:
    project = _project(ifc_file)
    if project is None:
        raise RuntimeError("The IFC file has no IfcProject")
    pset = ifcopenshell.util.element.get_pset(project, PSET_NUMBERING)
    if retire:
        pset_entity = (
            ifc_file.by_id(pset["id"])
            if pset
            else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET_NUMBERING)
        )
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={RETIRE_OPTION: True})
    elif pset and RETIRE_OPTION in pset:
        pset_entity = ifc_file.by_id(pset["id"])
        if len(pset_entity.HasProperties or ()) <= 1:
            ifcopenshell.api.pset.remove_pset(ifc_file, product=project, pset=pset_entity)  # never an empty pset
        else:
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={RETIRE_OPTION: None})


def highest_serial(storey, code: str) -> Optional[int]:
    """Serial of the highest room number this storey has given out under this code (None if unknown)."""
    saved = ifcopenshell.util.element.get_pset(storey, PSET_STOREY, HIGHEST_NUMBER)
    m = number_pattern(code).match(str(saved or ""))
    return int(m.group(1)) if m else None


def assign_numbers(
    ifc_file: ifcopenshell.file,
    storey,
    spaces: list,
    code: str,
    points: dict,
    renumber_all: bool = False,
    only: Optional[list] = None,
    dry_run: bool = False,
) -> dict:
    """Plan room numbers on a storey with the project's numbering rule and remember the highest one.
    ``dry_run``: only return the changes (Generera's check), write nothing.

    Writes IfcSpace.Name for the rooms that change and AS_Våning."Högsta rumsnummer" on the storey.
    Renumber all starts the series again from 01 (also when numbers are retired): it is an explicit
    request for a clean series, and the highest number remembered becomes the new last one.
    :return: space -> new number (only for spaces whose number changed).
    """
    previous = highest_serial(storey, code)
    after = None
    if retire_numbers(ifc_file) and not renumber_all:
        after = previous or 0
    locked = {s for s in spaces if is_number_locked(s)}
    changes = plan_numbers(spaces, code, points, renumber_all, only=only, after=after, locked=locked)
    if dry_run:
        return changes
    for space, number in changes.items():
        space.Name = number
    pattern = number_pattern(code)
    serials = [int(m.group(1)) for s in spaces if (m := pattern.match(s.Name or ""))]
    if previous is not None and not renumber_all:
        serials.append(previous)
    if serials and max(serials) != previous:
        _set_highest(ifc_file, storey, f"{code}{max(serials):02d}")
    return changes


def numbers_after_apartments(spaces: list, points: dict, apartment_of) -> dict:
    """Numbers such as 1103-1: the apartment's and a running one in it. Returns room -> number for those that change.
    apartment_of: the number of a room's apartment, empty for a room in none."""
    groups: dict = {}
    for space in spaces:
        if number := apartment_of(space):
            groups.setdefault(number, []).append(space)
    out = {}
    for number, rooms in groups.items():
        locked = {s.Name for s in rooms if is_number_locked(s)}
        i = 0
        for space in reading_order({s: points[s] for s in rooms}):
            if is_number_locked(space):
                continue
            i += 1
            while f"{number}-{i}" in locked:
                i += 1
            if space.Name != f"{number}-{i}":
                out[space] = f"{number}-{i}"
    return out


def _set_highest(ifc_file: ifcopenshell.file, storey, number: str) -> None:
    pset = ifcopenshell.util.element.get_pset(storey, PSET_STOREY)
    pset_entity = (
        ifc_file.by_id(pset["id"])
        if pset
        else ifcopenshell.api.pset.add_pset(ifc_file, product=storey, name=PSET_STOREY)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={HIGHEST_NUMBER: number})


def set_function(ifc_file: ifcopenshell.file, space, function: str) -> None:
    old = ifcopenshell.util.element.get_pset(space, PSET_ROOM, "Rumsfunktion")
    pset = ifcopenshell.util.element.get_pset(space, PSET_ROOM)
    pset_entity = (
        ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=space, name=PSET_ROOM)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={"Rumsfunktion": function})
    # The room name follows the function unless the user typed his own name.
    if not space.LongName or (old and space.LongName == old.upper()):
        space.LongName = function.upper()


LOCK_PROPERTY = "Låst nummer"


def is_number_locked(space) -> bool:
    return ifcopenshell.util.element.get_pset(space, PSET_ROOM, LOCK_PROPERTY) is True


def set_number_locked(ifc_file: ifcopenshell.file, space, value: bool) -> None:
    """AS_Rum "Låst nummer": a locked room keeps its number when the storey is numbered (batch 7a-3)."""
    pset = ifcopenshell.util.element.get_pset(space, PSET_ROOM)
    if not value:
        if pset and LOCK_PROPERTY in pset:
            pset_entity = ifc_file.by_id(pset["id"])
            if len(pset_entity.HasProperties or ()) <= 1:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=space, pset=pset_entity)  # never an empty pset
            else:
                ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={LOCK_PROPERTY: None})
        return
    pset_entity = (
        ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=space, name=PSET_ROOM)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={LOCK_PROPERTY: True})


def set_follows_walls(ifc_file: ifcopenshell.file, space, value: bool) -> None:
    pset = ifcopenshell.util.element.get_pset(space, PSET_ROOM)
    pset_entity = (
        ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=space, name=PSET_ROOM)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={"Följer väggar": bool(value)})


def set_storey_code(ifc_file: ifcopenshell.file, storey, code: str) -> None:
    pset = ifcopenshell.util.element.get_pset(storey, PSET_STOREY)
    pset_entity = (
        ifc_file.by_id(pset["id"])
        if pset
        else ifcopenshell.api.pset.add_pset(ifc_file, product=storey, name=PSET_STOREY)
    )
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={"Våningskod": code})
