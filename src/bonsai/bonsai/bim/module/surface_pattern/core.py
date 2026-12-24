# This file was generated with the assistance of an AI coding tool.

"""Surface patterns of materials (fork, Martin 2026-12-23): tiles and boards that show in every view by themselves, as
Revit's model surface patterns, with one placement for the lines in drawings and the texture in the 3D view.

- The MATERIAL has the pattern: AS_Ytmönster on the IfcMaterial = Bredd, Höjd (mm, 0 = boards without cross joints),
  Fog (mm), Förband (how far every other course is shifted, 0-1), Tvärs (turned a quarter: upright boards).
- The ELEMENT has the placement: AS_Mönsterplacering = U, V (mm) and Vinkel (degrees), from where the pattern starts by
  itself: a corner of the surface, along a floor's longest side or upright on a wall.
Both the drawn joints and the texture coordinates are worked out from these two, in `Face.to_pattern`, and nothing else
stores a position. So moving one always moves the other."""

from __future__ import annotations

import math
from typing import NamedTuple

import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np

MATERIAL_PSET = "AS_Ytmönster"
PLACE_PSET = "AS_Mönsterplacering"
FLOOR_PSET = "AS_Golvmönster"  # the first version (room_finish/floor_pattern.py): on the floor's type
DRAWING_PSET, DRAWING_PROP, HIDDEN_PROP = "AS_Ritning", "VisaYtmönster", "DoldaYtmönster"
CLASSES = ("IfcWall", "IfcSlab", "IfcRoof", "IfcCovering", "IfcPlate", "IfcStairFlight", "IfcRamp", "IfcRampFlight")
CABINET_PSET = "AS_Skap"
BATTEN_PSET = "AS_Läkt"  # battens.py: they lie on the pattern and have none themselves


class Pattern(NamedTuple):
    material: str
    width: float  # mm
    height: float  # mm, 0: boards
    joint: float = 0.0
    shift: float = 0.0  # 0 stack bond, 0.5 half bond
    across: bool = False  # turned a quarter: upright boards on a wall, across the long side on a floor

    @property
    def pitch(self) -> tuple[float, float]:
        """Metres from one joint's middle to the next: along a course, and between courses."""
        if not self.height:
            return 0.0, (self.width + self.joint) / 1000
        return (self.width + self.joint) / 1000, (self.height + self.joint) / 1000


class Placement(NamedTuple):
    u: float = 0.0
    v: float = 0.0
    angle: float = 0.0


# ---------------------------------------------------------------- stored


def _edit(file, product, name: str, values: dict | None) -> None:
    found = ifcopenshell.util.element.get_pset(product, name, should_inherit=False)
    if values is None:
        if found:
            ifcopenshell.api.pset.remove_pset(file, product=product, pset=file.by_id(found["id"]))
        return
    pset = file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(file, product=product, name=name)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties=values)


def of_material(material) -> Pattern | None:
    values = ifcopenshell.util.element.get_pset(material, MATERIAL_PSET) if material is not None else None
    if not values or not values.get("Bredd"):
        return None
    numbers = [float(values.get(k) or 0.0) for k in ("Bredd", "Höjd", "Fog", "Förband")]
    return Pattern(material.Name or "", *numbers, across=bool(values.get("Tvärs")))


def set_on_material(file, material, pattern: Pattern | None) -> None:
    values = pattern and {
        "Bredd": float(pattern.width),
        "Höjd": float(pattern.height),
        "Fog": float(pattern.joint),
        "Förband": float(pattern.shift),
        "Tvärs": bool(pattern.across),
    }
    _edit(file, material, MATERIAL_PSET, values or None)


def placement_of(element) -> Placement:
    values = ifcopenshell.util.element.get_pset(element, PLACE_PSET, should_inherit=False) or {}
    return Placement(*(float(values.get(k) or 0.0) for k in ("U", "V", "Vinkel")))


def set_placement(file, element, place: Placement) -> None:
    keep = any(abs(x) > 1e-6 for x in place)
    values = {"U": float(place.u), "V": float(place.v), "Vinkel": float(place.angle)}
    _edit(file, element, PLACE_PSET, values if keep else None)


def is_shown(drawing) -> bool:
    return ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, DRAWING_PROP) is not False if drawing else True


def hidden_materials(drawing) -> set[str]:
    text = ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, HIDDEN_PROP) if drawing else None
    return {name for name in (text or "").split("; ") if name}


def set_shown(file, drawing, shown: bool, hidden: set[str]) -> None:
    values = {DRAWING_PROP: bool(shown), HIDDEN_PROP: "; ".join(sorted(hidden))}
    _edit(file, drawing, DRAWING_PSET, values)


# ---------------------------------------------------------------- which side of an element shows which material


def takes_patterns(element) -> bool:
    if any(element.is_a(c) for c in CLASSES):
        return not (element.is_a("IfcCovering") and ifcopenshell.util.element.get_pset(element, BATTEN_PSET))
    return element.is_a("IfcFurnishingElement") and (
        ifcopenshell.util.element.get_type(element) is None
        or bool(ifcopenshell.util.element.get_pset(element, CABINET_PSET))
    )


def sides(element) -> list[tuple[np.ndarray | None, Pattern]]:
    """[(outward direction in the element's own axes, pattern)]; None: every side. Layers show their outermost
    material, on the two sides across them."""
    if element is None or not takes_patterns(element):
        return []
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=False)
    usage = material if material is not None and material.is_a("IfcMaterialLayerSetUsage") else None
    layers = usage.ForLayerSet if usage else material
    out = []
    if layers is not None and layers.is_a("IfcMaterialLayerSet") and layers.MaterialLayers:
        axis = {"AXIS1": 0, "AXIS2": 1, "AXIS3": 2}[usage.LayerSetDirection] if usage else _across(element)
        sign = -1.0 if usage and usage.DirectionSense == "NEGATIVE" else 1.0
        direction = np.zeros(3)
        direction[axis] = sign
        for layer, side in ((layers.MaterialLayers[0], -direction), (layers.MaterialLayers[-1], direction)):
            if pattern := of_material(layer.Material):
                out.append((side, pattern))
    else:
        for one in ifcopenshell.util.element.get_materials(element):
            if pattern := of_material(one):
                out.append((None, pattern))
                break
    if not out and (old := ifcopenshell.util.element.get_pset(element, FLOOR_PSET)) and old.get("Bredd"):
        owner = ifcopenshell.util.element.get_type(element) or element
        numbers = float(old["Bredd"]), float(old.get("Längd") or 0)
        pattern = Pattern(owner.Name or "", *numbers, across=bool(old.get("Tvärs")))
        out.append((np.array((0.0, 0.0, 1.0)), pattern))
    return out


def _across(element) -> int:
    return 1 if element.is_a("IfcWall") else 2


# ---------------------------------------------------------------- one flat side


class Face:
    """The faces of an element that look the same way, laid flat. All in the element's own axes, metres."""

    def __init__(self, normal: np.ndarray, corners: np.ndarray, triangles: np.ndarray, pattern: Pattern, at: Placement):
        """corners: (T,3,3) of the faces; triangles: their numbers in the mesh."""
        self.normal, self.triangles, self.pattern = normal, triangles, pattern
        up = np.array((0.0, 0.0, 1.0))
        self.level = abs(normal @ up) > 0.7
        first = np.array((1.0, 0.0, 0.0)) - normal * normal[0] if self.level else np.cross(up, normal)
        self.x = first / np.linalg.norm(first)
        self.y = np.cross(normal, self.x)
        self.offset = corners.reshape(-1, 3) @ normal
        flat = np.stack((corners @ self.x, corners @ self.y), axis=-1)
        self.flat = flat
        start, turn = self._corner(flat.reshape(-1, 2))
        self.turn = turn + math.radians(at.angle) + (math.pi / 2 if pattern.across else 0.0)
        c, s = math.cos(turn), math.sin(turn)
        self.start = start + np.array(((c, -s), (s, c))) @ (np.array((at.u, at.v)) / 1000)

    def _corner(self, points: np.ndarray) -> tuple[np.ndarray, float]:
        """Where the pattern starts by itself: (corner, direction)."""
        if not self.level:
            return points.min(axis=0), 0.0
        import shapely

        box = shapely.MultiPoint(points).minimum_rotated_rectangle
        if box.geom_type != "Polygon":
            return points.min(axis=0), 0.0
        ring = np.array(box.exterior.coords)[:4]
        if shapely.Polygon(ring).exterior.is_ccw is False:
            ring = ring[::-1]
        length = np.linalg.norm(np.roll(ring, -1, axis=0) - ring, axis=1)
        # the longest side; of two alike the lowest, then the leftmost: the same corner every time
        best = min(range(4), key=lambda i: (-round(length[i], 3), *np.round(ring[i][::-1], 3)))
        along = ring[(best + 1) % 4] - ring[best]
        return ring[best], math.atan2(along[1], along[0])

    def flatten(self, points: np.ndarray) -> np.ndarray:
        return np.stack((points @ self.x, points @ self.y), axis=-1)

    def to_pattern(self, flat: np.ndarray) -> np.ndarray:
        """Metres along and across the courses from the pattern's start. The one place both users go through."""
        c, s = math.cos(self.turn), math.sin(self.turn)
        d = flat - self.start
        return np.stack((d[..., 0] * c + d[..., 1] * s, d[..., 1] * c - d[..., 0] * s), axis=-1)

    def from_pattern(self, uv: np.ndarray) -> np.ndarray:
        c, s = math.cos(self.turn), math.sin(self.turn)
        return np.stack((uv[..., 0] * c - uv[..., 1] * s, uv[..., 0] * s + uv[..., 1] * c), axis=-1) + self.start

    def planes(self) -> list[tuple[float, np.ndarray]]:
        """[(distance along the normal, triangles laid flat)], one per level."""
        level = np.round(self.offset.reshape(-1, 3).mean(axis=1), 3)
        return [(float(value), self.flat[level == value]) for value in np.unique(level)]

    def joints(self, shape) -> np.ndarray:
        """Joint lines (N,2,2) inside a flat shapely shape."""
        import shapely

        if shape.is_empty:
            return np.empty((0, 2, 2))
        ring = np.array(shape.envelope.exterior.coords)
        # the pattern's own extent of the shape, a little generous when it is turned
        uv = self.to_pattern(ring)
        (u0, v0), (u1, v1) = uv.min(axis=0), uv.max(axis=0)
        along, between = self.pattern.pitch
        rows = np.arange(math.floor(v0 / between), math.ceil(v1 / between) + 1)
        lines = [((u0, r * between), (u1, r * between)) for r in rows]
        if along:
            for r in rows if self.pattern.shift else rows[:1]:
                low, high = (r * between, (r + 1) * between) if self.pattern.shift else (v0, v1)
                shift = self.pattern.shift * along * (r % 2) if self.pattern.shift else 0.0
                columns = np.arange(math.floor((u0 - shift) / along), math.ceil((u1 - shift) / along) + 1)
                lines += [((c * along + shift, low), (c * along + shift, high)) for c in columns]
        flat = self.from_pattern(np.array(lines))
        inner = shape.buffer(-0.001)  # a joint along the edge is the edge's own line
        shapely.prepare(inner)
        strings = shapely.linestrings(flat)
        whole = shapely.contains_properly(inner, strings)  # nearly all in a running bond, and quickly told
        near = strings[~whole]
        near = near[shapely.intersects(inner, near)]
        parts = shapely.get_parts(shapely.intersection(near, inner))
        out = [np.array(p.coords)[[0, -1]] for p in parts if p.geom_type == "LineString" and p.length > 0.005]
        return np.concatenate([flat[whole], np.array(out).reshape(-1, 2, 2)])


def faces(element, co: np.ndarray, tris: np.ndarray) -> list[Face]:
    """The patterned sides of an element. co, tris: its mesh in its own axes, metres."""
    wanted = sides(element)
    if not wanted or not len(tris):
        return []
    corners = co[tris].astype(np.float64)
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(normals, axis=1)
    good = size > 1e-9
    normals[good] /= size[good][:, None]
    at, out, taken = placement_of(element), [], np.zeros(len(tris), bool)
    for side, pattern in wanted:
        mask = good & ~taken
        if side is not None:
            mask &= normals @ side > 0.7
        taken |= mask
        numbers = np.flatnonzero(mask)
        keys = np.round(normals[numbers], 2) + 0.0
        for key in np.unique(keys, axis=0) if len(numbers) else ():
            group = numbers[(keys == key).all(axis=1)]
            normal = normals[group].mean(axis=0)
            out.append(Face(normal / np.linalg.norm(normal), corners[group], group, pattern, at))
    return out
