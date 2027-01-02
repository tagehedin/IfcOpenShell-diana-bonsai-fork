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

"""Is a view on a sheet still what the model looks like?

Every drawing carries a fingerprint of what it was made from: its frame and scale, and the shape, place, names, holes
and materials of everything inside its frame, and which version of the linked files. When a sheet is open the same is
worked out from the model as it is now. A difference means that the view should be created again. A drawing made before
this existed has no fingerprint, and nothing is said about it.
"""

from __future__ import annotations

import os
import re
import time
import zlib

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import above_cut, whole_stairs

ATTRIBUTE = "data-drawn-from"
SETTINGS = ("TargetView", "Scale", "HumanScale", "Width", "Height", "Depth", "Include", "Exclude")
RULES = "2"  # which way of working it out; what an older one says is not used
MARGIN = 1.0  # metres around where something stands
NOT_A_LOOK = ("Axis", "Box", "Clearance", "CoG", "Reference", "Lighting", "Profile")
HEAD = 8192  # bytes at the start of an SVG or IFC file that are read


def _crc(value, before: int = 0) -> int:
    return zlib.crc32(repr(value).encode(), before)


def _plain(value):
    """Numbers that were written to a file and read again must compare equal."""
    if isinstance(value, float):
        return round(value, 4) + 0.0
    if isinstance(value, tuple):
        return tuple(_plain(v) for v in value)
    return value


class Fingerprints:
    """For one look at the model: whatever two views have in common is worked out once."""

    def __init__(self):
        self.file = tool.Ifc.get()
        self.unit = ifcopenshell.util.unit.calculate_unit_scale(self.file)
        self._shapes: dict[int, int] = {}
        self._elements: dict[int, int] = {}
        self._links = self._linked_files()
        self._boxes = None

    def _shape(self, entity) -> int:
        """Of an entity and all it consists of, without its number in the file: another program may renumber them."""
        key = entity.id()
        if key and key in self._shapes:
            return self._shapes[key]
        total = _crc(entity.is_a())
        for value in entity:
            total = self._value(value, total)
        if key:
            self._shapes[key] = total
        return total

    def _value(self, value, total: int) -> int:
        if hasattr(value, "is_a"):
            return total if value.is_a("IfcOwnerHistory") else _crc(self._shape(value), total)
        if isinstance(value, tuple) and value and (hasattr(value[0], "is_a") or isinstance(value[0], tuple)):
            for v in value:
                total = self._value(v, total)
            return total
        return _crc(_plain(value), total)

    def _placed(self, entity) -> tuple:
        matrix = ifcopenshell.util.placement.get_local_placement(entity.ObjectPlacement)
        return tuple((np.round(matrix, 3) + 0.0).ravel().tolist())

    def element(self, e) -> int:
        if e.id() in self._elements:
            return self._elements[e.id()]
        total = _crc((e.GlobalId, e.is_a(), e.Name, e.ObjectType, getattr(e, "Tag", None), self._placed(e)))
        if e.Representation:
            total = _crc(self._shape(e.Representation), total)
        for rel in getattr(e, "HasOpenings", None) or ():
            hole = rel.RelatedOpeningElement
            total = _crc(self._placed(hole), total)
            if hole.Representation:
                total = _crc(self._shape(hole.Representation), total)
        if not e.is_a("IfcAnnotation") and (material := ifcopenshell.util.element.get_material(e)):
            total = _crc(self._shape(material), total)
        self._elements[e.id()] = total
        return total

    @staticmethod
    def _linked_files() -> int:
        """Their time of export is in the first lines, and stays the same when a file is copied to another computer."""
        found = []
        for link in tool.Project.get_project_props().links:
            path = tool.Ifc.resolve_uri(link.name) if link.is_loaded else ""
            if path and os.path.isfile(path):
                with open(path, "rb") as f:
                    found.append((os.path.basename(path), os.path.getsize(path), zlib.crc32(f.read(HEAD))))
        return _crc(sorted(found))

    def _in_model(self):
        """(elements, their boxes in Blender's coordinates)"""
        if self._boxes is None:
            elements, boxes = [], []
            for obj in bpy.data.objects:
                if obj.type != "MESH" or not (e := tool.Ifc.get_entity(obj)) or not e.is_a("IfcElement"):
                    continue
                if e.is_a("IfcFeatureElement"):
                    continue
                if _has_two_looks(e):
                    corners = np.tile(np.array(obj.matrix_world.translation), (8, 1))
                    corners[:4] -= MARGIN
                    corners[4:] += MARGIN
                    corners[:, 2] = obj.matrix_world.translation.z
                    elements.append(e)
                    boxes.append(corners)
                    continue
                corners = np.array(obj.bound_box) @ np.array(obj.matrix_world)[:3, :3].T + obj.matrix_world.translation
                elements.append(e)
                boxes.append(corners)
            self._boxes = elements, np.array(boxes).reshape(-1, 8, 3)
        return self._boxes

    def camera(self, drawing) -> np.ndarray:
        """Its place in Blender's coordinates, also when the drawing has not been opened in this session."""
        if (obj := tool.Ifc.get_object(drawing)) is not None:
            return np.array(obj.matrix_world)
        matrix = ifcopenshell.util.placement.get_local_placement(drawing.ObjectPlacement)
        matrix[:3, 3] *= self.unit
        props = tool.Georeference.get_georeference_props()
        if props.has_blender_offset:
            xyz = (
                float(v) * self.unit for v in (props.blender_offset_x, props.blender_offset_y, props.blender_offset_z)
            )
            turn = float(props.blender_x_axis_abscissa), float(props.blender_x_axis_ordinate)
            matrix = ifcopenshell.util.geolocation.global2local(matrix, *xyz, *turn)
        return np.array(matrix)

    def drawing(self, drawing) -> str:
        steps = self.steps(drawing)
        while True:
            try:
                next(steps)
            except StopIteration as done:
                return done.value

    def steps(self, drawing):
        """drawing() in small pieces, for a timer: a large model must not stop the user's hand."""
        pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
        total = _crc([_plain(pset.get(k)) for k in SETTINGS], self._links)
        total = _crc([_plain(v) for v in self._frame(drawing, pset)], _crc(self._placed(drawing), total))
        inside = self.inside(drawing, pset)
        group = tool.Drawing.get_drawing_group(drawing)
        from bonsai.bim.module.revision import clouds

        notes = [e for e in (tool.Drawing.get_group_elements(group) or ()) if e != drawing] if group else []
        notes = [e for e in notes if not clouds.is_ours(e)]  # they are put into the SVG without making it again
        parts = []
        for e in {*inside, *notes}:
            obj = tool.Ifc.get_object(e)
            if obj is not None and obj.type == "MESH" and tool.Ifc.is_moved(obj):
                parts.append(0)  # moved in Blender, and Bonsai has not written it down yet
            parts.append(self.element(e))
            yield
        return f"{_crc(sorted(parts), total):08x}"

    def _frame(self, drawing, pset: dict) -> tuple[float, float, float]:
        """Width, height and depth in metres. Older drawings have them only as the box that is the camera's shape."""
        size = [100.0, 100.0, 100.0]
        for item in self.file.traverse(drawing.Representation) if drawing.Representation else ():
            if item.is_a("IfcBlock"):
                size = [v * self.unit for v in (item.XLength, item.YLength, item.ZLength)]
        return tuple(float(pset.get(k) or v) for k, v in zip(("Width", "Height", "Depth"), size))

    def inside(self, drawing, pset: dict) -> list:
        elements, boxes = self._in_model()
        if not elements:
            return []
        inverse = np.linalg.inv(self.camera(drawing))
        seen = boxes @ inverse[:3, :3].T + inverse[:3, 3]
        low, high = seen.min(1), seen.max(1)
        width, height, depth = self._frame(drawing, pset)
        reach = np.array((width, height)) / 2
        ok = (low[:, :2] < reach).all(1) & (high[:, :2] > -reach).all(1) & (high[:, 2] > -depth)
        if pset.get("TargetView") != "PLAN_VIEW":
            ok &= low[:, 2] < 0
            return [elements[i] for i in np.flatnonzero(ok)]
        # A plan also shows some things above its cut, dash-dotted, but not the walls of the next storey.
        ok &= low[:, 2] < above_cut.ABOVE_RANGE
        return [elements[i] for i in np.flatnonzero(ok) if low[i, 2] <= 0 or _shown_above(elements[i])]


def _has_two_looks(element) -> bool:
    """Furniture, plants and doors have a shape for 3D and others for plans and elevations. Which one Blender shows
    depends on the last drawing that was made, so its size says nothing: these count by where they stand."""
    shapes = element.Representation.Representations if element.Representation else ()
    return sum(1 for r in shapes if r.RepresentationIdentifier not in NOT_A_LOOK) > 1


def _shown_above(element) -> bool:
    if element.is_a("IfcRailing"):  # the handrail of a stair that is drawn whole
        return whole_stairs.shown()
    return above_cut.is_drawn_above(element) or any(element.is_a(c) for c in ("IfcSlab", "IfcRoof", "IfcStair"))


def _settle_notes(drawing) -> None:
    """The first time a drawing is made it gets its grid lines and section marks, and they are moved into place without
    being written to the project. That came later, and the drawing counted as old from the start."""
    import bonsai.core.geometry

    group = tool.Drawing.get_drawing_group(drawing)
    for e in (tool.Drawing.get_group_elements(group) or ()) if group else ():
        obj = tool.Ifc.get_object(e) if e != drawing else None
        if obj is not None and tool.Ifc.is_moved(obj):
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)


def sign(drawing, path: str) -> None:
    """After a drawing has been created. Never stops it."""
    try:
        _settle_notes(drawing)
        mark = Fingerprints().drawing(drawing)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        text = re.sub(rf' {ATTRIBUTE}="[^"]*"', "", text, count=1)
        text = text.replace("<svg ", f'<svg {ATTRIBUTE}="{RULES}-{mark}" ', 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception as e:
        print(f"Sheet View: this drawing gets no fingerprint: {e!r}")


def signature(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            found = re.search(rf'{ATTRIBUTE}="{RULES}-([^"]*)"', f.read(HEAD))
    except OSError:
        return ""
    return found.group(1) if found else ""


def is_stale(drawing, path: str) -> bool:
    made = signature(path)
    return bool(made) and made != Fingerprints().drawing(drawing)


# --- the open sheet: worked out bit by bit while the user looks at it ------------------------------------------

stale: set[int] = set()  # reference ids of the views that no longer match the model
_work = None


def _all_views(views):
    prints = Fingerprints()
    for ref, drawing, path in views:
        if made := signature(path):
            now = yield from prints.steps(drawing)
            if now != made:
                stale.add(ref)
                from bonsai.bim.module.sheet_view import display

                display.redraw()


def start(views: list[tuple]) -> None:
    """views: (reference id, drawing, its SVG)"""
    global _work
    stale.clear()
    _work = _all_views(views)
    if not bpy.app.background and not bpy.app.timers.is_registered(_step):
        bpy.app.timers.register(_step, first_interval=0.3)


def stop() -> None:
    global _work
    _work = None
    stale.clear()


def _step() -> float | None:
    global _work
    until = time.perf_counter() + 0.02
    try:
        while _work is not None and time.perf_counter() < until:
            next(_work)
    except StopIteration:
        _work = None
    except Exception as e:  # the model changed meanwhile: said nothing rather than something wrong
        print(f"Sheet View: could not compare the views with the model: {e!r}")
        _work = None
    return None if _work is None else 0.04


def finish() -> None:
    """All of it now."""
    while _work is not None:
        _step()
