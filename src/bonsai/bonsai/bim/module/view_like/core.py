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

"""What one view hands on to another.

A note that is copied knows which one it is a copy of (pset BBIM_NoteCopy). Press again after changes, and the copies are
made anew, but one that somebody has changed or moved since stays as it is."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

import bpy
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.auto_dimension import operator as auto_dimension
from bonsai.bim.module.copy_storey import logic as storey_logic
from bonsai.bim.module.draw_dimension import locks, references
from bonsai.bim.module.drawing import titleblock_data, view_framing
from bonsai.bim.module.drawing_tags import autotag

COPY = "BBIM_NoteCopy"  # Of: the note it is a copy of, From: that one's drawing, As: what it was like when it was made
OWN = ("AssociatedLevel", "TargetView", "Width", "Height", "Depth", "Scale", "HumanScale", "Include")  # of every view
SAME = 0.002  # m


def storey_of(drawing):
    level = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "AssociatedLevel")
    try:
        storey = tool.Ifc.get().by_guid(level) if level else None
    except RuntimeError:
        storey = None
    if storey is not None and storey.is_a("IfcBuildingStorey"):
        return storey
    return titleblock_data._storey_below_plan_camera(drawing)


def is_plan(drawing) -> bool:
    return tool.Drawing.get_drawing_target_view(drawing) in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW")


def same_kind(a, b) -> bool:
    """They look the same way, so what stands in one can stand at the same place in the other."""
    views = {tool.Drawing.get_drawing_target_view(d) for d in (a, b)}
    return len(views) == 1 and is_plan(a) and not view_framing.part_of(a) and not view_framing.part_of(b)


# ---- scale, frame and look


def frame_as(source, drawing) -> None:
    """The same scale, and for plans the same part of the building, cut at the same height and as deep."""
    ifc_file = tool.Ifc.get()
    said = ifcopenshell.util.element.get_pset(source, "EPset_Drawing") or {}
    camera = tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)
    plans = same_kind(source, drawing)
    if plans:
        box = view_framing.crop_of(source)
        pset = ifcopenshell.util.element.get_pset(drawing, view_framing.PART)
        if box or pset:
            pset = (
                ifc_file.by_id(pset["id"])
                if pset
                else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=view_framing.PART)
            )
            ifcopenshell.api.pset.edit_pset(
                ifc_file, pset=pset, properties={"Crop": json.dumps(box) if box else None}, should_purge=True
            )
            if not pset.HasProperties:
                ifcopenshell.api.pset.remove_pset(ifc_file, product=drawing, pset=pset)
    if said.get("HumanScale") and said.get("Scale"):
        view_framing.set_scale(drawing, f"{said['HumanScale']}|{said['Scale']}")
    if plans:
        like = tool.Ifc.get_object(source)
        here, there = storey_of(source), storey_of(drawing)
        if here is not None and there is not None:
            above = tool.Misc.get_storey_elevation_in_si(there) - tool.Misc.get_storey_elevation_in_si(here)
            camera.matrix_world.translation.z = like.matrix_world.translation.z + above
        camera.data.clip_end = like.data.clip_end
        pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
        ifcopenshell.api.pset.edit_pset(
            ifc_file, pset=ifc_file.by_id(pset["id"]), properties={"Depth": camera.data.clip_end}
        )


def _values(element, name: str) -> dict:
    """{property: value, as it is written}"""
    found = ifcopenshell.util.element.get_pset(element, name)
    pset = tool.Ifc.get().by_id(found["id"]) if found else None
    return {
        p.Name: p.NominalValue
        for p in (pset.HasProperties if pset is not None else ())
        if p.is_a("IfcPropertySingleValue") and p.NominalValue is not None
    }


def look_as(source, drawing) -> None:
    """Lines, colours, crosses, hidden things and what the classic panels set."""
    from bonsai.bim.module.status import phase

    ifc_file, names = tool.Ifc.get(), {s.Name for s in tool.Ifc.get().by_type("IfcBuildingStorey")}
    for name in ("EPset_Drawing", "AS_Ritning"):
        there, now = _values(source, name), _values(drawing, name)
        changes = {}
        for key in set(there) | set(now):
            value = there.get(key)
            if name == "EPset_Drawing" and key in OWN:
                continue
            if key == "Exclude" and any(n and n in str(getattr(value, "wrappedValue", "")) for n in names):
                continue  # says something of a storey, and the other view has another
            if value is None or key not in now or now[key].wrappedValue != value.wrappedValue:
                changes[key] = None if value is None else ifc_file.create_entity(value.is_a(), value.wrappedValue)
        if not changes:
            continue
        found = ifcopenshell.util.element.get_pset(drawing, name)
        pset = (
            ifc_file.by_id(found["id"])
            if found
            else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=name)
        )
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=changes, should_purge=True)
        if not pset.HasProperties:  # an empty property set is not valid
            ifcopenshell.api.pset.remove_pset(ifc_file, product=drawing, pset=pset)
    if phase.get_phase(drawing) != (wanted := phase.get_phase(source)):
        phase.set_phase(ifc_file, drawing, wanted)


# ---- what is drawn by hand


def has_automatic_dimensions(drawing) -> bool:
    pset = ifcopenshell.util.element.get_pset
    return any(pset(a, references.PSET, auto_dimension.AUTOMATIC) for a in auto_dimension.dimensions(drawing))


def notes(drawing) -> list:
    """Everything drawn in the view by hand: not its tags, the marks of other views, the grid or what All Rooms made."""
    group = tool.Drawing.get_drawing_group(drawing)
    out = []
    for element in tool.Drawing.get_group_elements(group) if group else ():
        if not element.is_a("IfcAnnotation") or element.ObjectType == "DRAWING":
            continue
        if tool.Drawing.is_auto_annotation(element) or tool.Drawing.is_cloud_of_a_memo(element):
            continue
        if autotag.tag_category(element):
            continue
        if ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION" and auto_dimension.is_ours(element):
            continue
        out.append(element)
    return out


def likeness(element, up: float = 0.0) -> str:
    """Where a note is and what it says, seen from above, as a short text. The same for two that can't be told apart."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    m = np.array(ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement))
    m[:3, 3] *= unit
    points, words = [], [ifcopenshell.util.element.get_predefined_type(element) or "", element.Description or ""]
    for shape in element.Representation.Representations if element.Representation else ():
        for part in tool.Ifc.get().traverse(shape):
            if part.is_a("IfcCartesianPoint"):
                points.append((*part.Coordinates, 0.0)[:3])
            elif part.is_a("IfcCartesianPointList"):
                points.extend((*p, 0.0)[:3] for p in part.CoordList)
            elif part.is_a("IfcTextLiteral"):
                words.append(part.Literal)
    at = (np.array(points or [(0, 0, 0)], float) * unit) @ m[:3, :3].T + m[:3, 3]
    way = np.round(m[:2, 0], 3) + 0.0
    return json.dumps([words, (np.round(at[:, :2] * 200) + 0.0).tolist(), way.tolist()], ensure_ascii=False)


def _short(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def is_untouched(copy, said: dict) -> bool:
    """A copy that stands as it was made. said: its pset COPY"""
    return said.get("As") == _short(likeness(copy))


class _Twins:
    """What stands on the storey of one view at the same place as on that of another."""

    def __init__(self, source, drawing):
        here, there = storey_of(source), storey_of(drawing)
        self.same = here == there
        self.up, self.found = Matrix.Identity(4), defaultdict(list)
        self.known: dict[str, str | None] = {}
        if self.same or here is None or there is None:
            return
        rise = tool.Misc.get_storey_elevation_in_si(there) - tool.Misc.get_storey_elevation_in_si(here)
        self.up = Matrix.Translation((0.0, 0.0, rise))
        for element in ifcopenshell.util.element.get_decomposition(there):
            if isinstance(obj := tool.Ifc.get_object(element), bpy.types.Object):
                self.found[self._kind(element)].append((np.array(obj.matrix_world), element.GlobalId))

    @staticmethod
    def _kind(element) -> tuple:
        kind = ifcopenshell.util.element.get_type(element)
        return element.is_a(), kind.id() if kind else 0

    def of(self, guid: str) -> str | None:
        """Its GlobalId there, or None when nothing like it stands there."""
        if self.same:
            return guid
        if guid not in self.known:
            self.known[guid] = self._look(guid)
        return self.known[guid]

    def _look(self, guid: str) -> str | None:
        try:
            element = tool.Ifc.get().by_guid(guid)
        except RuntimeError:
            return None
        obj = tool.Ifc.get_object(element)
        if obj is None:
            return None
        world = np.array(self.up @ obj.matrix_world)
        for matrix, other in self.found.get(self._kind(element), ()):
            if np.abs(matrix - world).max() < SAME:
                return other
        return None


def _point_at(note, twins: _Twins) -> None:
    """Dimensions measure the walls of their own storey; what has nothing like it there is left as a plain point."""
    ifc_file = tool.Ifc.get()
    for name, values in {n: _values(note, n) for n in ifcopenshell.util.element.get_psets(note, psets_only=True)}.items():  # fmt: skip
        changes = {}
        for key, value in values.items():
            text = value.wrappedValue
            if not isinstance(text, str) or len(text) < 22:
                continue
            if name == references.PSET and key == references.NAME:
                try:
                    measured = json.loads(text)
                except ValueError:
                    continue
                there = [[twins.of(m[0]), *m[1:]] if m else None for m in measured]
                now = json.dumps([m if m and m[0] else None for m in there], separators=(",", ":"))
            elif name == COPY:
                continue
            else:
                ids = {g: t for g in re.findall(r"[0-9A-Za-z_$]{22}", text) if (t := twins.of(g))}
                now = storey_logic.swap_ids(text, ids)
            if now != text:
                changes[key] = ifc_file.create_entity(value.is_a(), now)
        if name == references.PSET and locks.NAME in values:
            changes[locks.NAME] = None  # a lock is something one sets
        if changes:
            pset = ifc_file.by_id(ifcopenshell.util.element.get_pset(note, name)["id"])
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=changes, should_purge=True)


def copy_notes(source, drawing) -> tuple[int, int, int, int]:
    """To the same place in another plan. (copied, were there already, left out: what they tell of isn't there, left
    out: they stand in rooms that are others there)"""
    from . import same_rooms

    ifc_file = tool.Ifc.get()
    twins = _Twins(source, drawing)
    drawn = notes(source)
    lines = [n for n in drawn if ifcopenshell.util.element.get_predefined_type(n) != "DIMENSION"]  # see measured.py
    strange = same_rooms.elsewhere(lines, storey_of(source), storey_of(drawing))
    ours = {n: likeness(n) for n in drawn if n not in strange}
    there, copies = set(), defaultdict(list)
    for element in notes(drawing):
        text = likeness(element)
        said = ifcopenshell.util.element.get_pset(element, COPY) or {}
        if said.get("From") == source.GlobalId:
            copies[said.get("Of")].append((element, text, said.get("As") == _short(text)))
        else:
            there.add(text)
    wanted, kept, gone = [], 0, []
    for note, text in ours.items():
        known = copies.pop(note.GlobalId, ())
        if any(not untouched or now == text for _e, now, untouched in known) or text in there:
            kept += 1  # somebody has changed the copy, or it is as it should be
            continue
        gone += [e for e, _t, _u in known]
        wanted.append(note)
    gone += [e for rest in copies.values() for e, _t, untouched in rest if untouched]  # its note is gone
    for element in gone:
        autotag.remove_tag(element)
    left = [n for n in wanted if (p := tool.Drawing.get_assigned_product(n)) and not twins.of(p.GlobalId)]
    wanted = [n for n in wanted if n not in left and tool.Ifc.get_object(n) is not None]
    if not wanted:
        return 0, kept, len(left), len(strange)

    camera = tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)
    rise = camera.matrix_world.translation.z - tool.Ifc.get_object(source).matrix_world.translation.z
    made, _ = tool.Geometry.duplicate_ifc_objects([tool.Ifc.get_object(n) for n in wanted])
    new = []
    for note, those in made.items():
        for one in those:
            obj = tool.Ifc.get_object(one)
            world = tool.Ifc.get_object(note).matrix_world.copy()
            world.translation.z += rise
            obj.matrix_world = world
            tool.Drawing.sync_object_placement(obj)
            _point_at(one, twins)
            if (product := tool.Drawing.get_assigned_product(one)) is not None:
                other = ifc_file.by_guid(twins.of(product.GlobalId))
                if other != product:
                    tool.Ifc.run("drawing.unassign_product", relating_product=product, related_object=one)
                    tool.Ifc.run("drawing.assign_product", relating_product=other, related_object=one)
            if old := ifcopenshell.util.element.get_pset(one, COPY):  # the copy of a copy
                ifcopenshell.api.pset.remove_pset(ifc_file, product=one, pset=ifc_file.by_id(old["id"]))
            pset = ifcopenshell.api.pset.add_pset(ifc_file, product=one, name=COPY)
            said = {"Of": note.GlobalId, "From": source.GlobalId, "As": _short(likeness(one))}
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=said)
            new.append(one)
            tool.Blender.remove_object(obj)  # comes back when its drawing is opened
    for group, run in (
        (tool.Drawing.get_drawing_group(source), ifcopenshell.api.group.unassign_group),
        (tool.Drawing.get_drawing_group(drawing), ifcopenshell.api.group.assign_group),
    ):
        run(ifc_file, products=new, group=group)
    references.forget()
    locks.read_again()
    return len(new), kept, len(left), len(strange)
