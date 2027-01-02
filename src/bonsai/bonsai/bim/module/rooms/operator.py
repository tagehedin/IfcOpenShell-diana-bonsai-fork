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

"""Rooms panel operators (diana-bonsai-fork bolt-on). The logic is in rooms_core.py."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

import bpy
import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.boundary
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.shape_builder
import numpy as np
import shapely
from mathutils import Matrix

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.rooms import linked, low_walls, open_air
from bonsai.bim.module.rooms import rooms_core as rc

if TYPE_CHECKING:
    from bonsai.bim.module.rooms.prop import BIMRoomsProperties


def get_props() -> BIMRoomsProperties:
    return bpy.context.scene.BIMRoomsProperties


# ---------------------------------------------------------------- context helpers


def current_storey(context) -> Optional[ifcopenshell.entity_instance]:
    """The storey all Rooms buttons work on and the panel names: a selected room's storey, else the default container
    (the storey in the tool header). Not the last clicked object's: it stays active when nothing is selected, and the
    panel then named another storey than the one Place Rooms used."""
    obj = context.active_object
    for space in sorted(selected_spaces(context), key=lambda s: tool.Ifc.get_object(s) != obj):
        if (storey := rc.get_storey(space)) is not None:
            return storey
    container = tool.Root.get_default_container()
    if container is not None and container.is_a("IfcBuildingStorey"):
        return container
    return None


def selected_spaces(context) -> list[ifcopenshell.entity_instance]:
    spaces = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None and element.is_a("IfcSpace"):
            spaces.append(element)
    return spaces


def ifc_to_blender(x: float, y: float, z: float) -> tuple[float, float, float]:
    """IFC world coordinates (m) to Blender coordinates, applying Bonsai's false origin if any."""
    props = tool.Georeference.get_georeference_props()
    if not props.has_blender_offset:
        return x, y, z
    scale = rc.unit_scale(tool.Ifc.get())
    matrix = np.eye(4)
    matrix[:3, 3] = (x, y, z)
    matrix = ifcopenshell.util.geolocation.global2local(
        matrix,
        float(props.blender_offset_x) * scale,
        float(props.blender_offset_y) * scale,
        float(props.blender_offset_z) * scale,
        float(props.blender_x_axis_abscissa),
        float(props.blender_x_axis_ordinate),
    )
    return float(matrix[0, 3]), float(matrix[1, 3]), float(matrix[2, 3])


_OPENING_CACHE: dict = {}


def _opening_shapes(ifc_file, storey) -> dict:
    """Opening geometry of a storey, kept until any object in Blender moves or changes.

    Bonsai's space-geometry token (bumped by every object move, edit, undo and load) tells
    when it must be read again. Exported models can have thousands of openings.
    """
    import bonsai.tool.spatial as spatial_tool

    key = (ifc_file.file_pointer() if hasattr(ifc_file, "file_pointer") else id(ifc_file), storey.id())
    token = spatial_tool._GEOM_CACHE_TOKEN
    cached = _OPENING_CACHE.get(key)
    if cached and cached[0] == token:
        return cached[1]
    shapes = rc.build_shapes(ifc_file, rc.storey_openings(storey))
    _OPENING_CACHE.clear()
    _OPENING_CACHE[key] = (token, shapes)
    return shapes


class StoreyGeometry:
    """Wall outlines and room footprints of one storey, read from the IFC in one go."""

    def __init__(self, storey: ifcopenshell.entity_instance):
        self.ifc_file = tool.Ifc.get()
        self.storey = storey
        committed = self._commit_moved_objects()
        # Bonsai's own space-geometry cache: walls, columns, slabs and roofs in IFC world coordinates.
        # It renews itself after any object move or edit (depsgraph token); it only has to be
        # dropped when this step wrote moved objects to the IFC.
        if committed:
            tool.Spatial._geom_cache.clear()
        self.wall_shapes = {
            **tool.Spatial.get_or_build_geom_cache()["shapes"],
            **linked.shapes(rc.storey_z(self.ifc_file, storey), rc.BOUNDING_CLASSES + rc.CEILING_CLASSES),
        }
        # fork: with 0 in the field the walls were cut exactly at the floor, and no area was closed
        above = tool.Model.get_model_props().rl3
        self.cut_z = rc.storey_z(self.ifc_file, storey) + (above if above >= 0.3 else 1.0)
        # Openings in the storey's elements: they close doorways in walls whose holes are
        # already cut (exported models), and give the door and window sizes for room data.
        self.opening_shapes = _opening_shapes(self.ifc_file, storey)
        floor_z = rc.storey_z(self.ifc_file, storey)
        self.regions = rc.wall_regions(self.ifc_file, self.wall_shapes, self.cut_z, self.opening_shapes)
        low_walls.add(self.ifc_file, self.regions, self.wall_shapes, floor_z, self.cut_z, self.opening_shapes)
        open_air.divide(self.ifc_file, self.regions, self.wall_shapes, floor_z)
        self.spaces = rc.storey_spaces(storey)
        self.space_shapes = rc.build_shapes(self.ifc_file, self.spaces)
        self.footprints = {}
        for space in self.spaces:
            shape = self.space_shapes.get(space.id())
            self.footprints[space] = rc.footprint(shape) if shape else (None, rc.storey_z(self.ifc_file, storey))
        self._openings = None
        self._ceiling_shapes = None

    def _commit_moved_objects(self) -> int:
        # A wall moved with G is only written to the IFC later; write it now, like Bonsai's
        # Generate Space does, so the rooms see where the walls really are.
        classes = rc.BOUNDING_CLASSES + rc.CEILING_CLASSES + ("IfcSpace", "IfcDoor", "IfcWindow", "IfcOpeningElement")
        committed = 0
        for element in ifcopenshell.util.element.get_decomposition(self.storey):
            if not any(element.is_a(c) for c in classes):
                continue
            obj = tool.Ifc.get_object(element)
            if obj is not None and tool.Ifc.is_moved(obj):
                tool.Geometry.commit_placement_if_moved(obj)
                committed += 1
        return committed

    def match(self, space) -> rc.RoomMatch:
        outline, base = self.footprints[space]
        others = [o for s, (o, _) in self.footprints.items() if s != space]
        return rc.match_room(outline, base, self.regions, others)

    @property
    def openings(self):
        if self._openings is None:
            self._openings = rc.collect_openings(self.ifc_file, self.opening_shapes, self.wall_shapes)
        return self._openings

    @property
    def ceiling_shapes(self):
        if self._ceiling_shapes is None:
            elements = []
            for ifc_class in rc.CEILING_CLASSES:
                elements.extend(self.ifc_file.by_type(ifc_class))
            # Slabs and roofs are already in Bonsai's cache; coverings (ceilings) are added.
            known = {
                k: v
                for k, v in self.wall_shapes.items()
                if any(rc.element_of(self.ifc_file, k, v).is_a(c) for c in rc.CEILING_CLASSES)
            }
            missing = [e for e in elements if e.id() not in known]
            known.update(rc.build_shapes(self.ifc_file, missing))
            self._ceiling_shapes = known
        return self._ceiling_shapes

    def room_data(self, space, outline, base_z) -> dict:
        triangles = rc.ceiling_triangles(self.ifc_file, self.ceiling_shapes, outline, base_z)
        return rc.compute_room_data(space, outline, base_z, self.openings, triangles)

    def reading_points(self) -> dict:
        return reading_points(self.spaces, self.footprints)


def reading_points(spaces, footprints) -> dict:
    points = {}
    for space in spaces:
        outline, base = footprints[space]
        if outline is None:
            points[space] = (0.0, 0.0, 0.0, 0.0)
            continue
        p = outline.representative_point()
        x, y, _ = ifc_to_blender(p.x, p.y, base)
        _, y0, _ = ifc_to_blender(p.x, outline.bounds[1], base)
        _, y1, _ = ifc_to_blender(p.x, outline.bounds[3], base)
        points[space] = (x, y, min(y0, y1), max(y0, y1))
    return points


def storey_rooms(storey) -> tuple[list, dict]:
    """The rooms of a storey and their reading points, without the wall analysis (numbering only needs where
    each room lies). Moved rooms are written to the IFC first."""
    ifc_file = tool.Ifc.get()
    spaces = rc.storey_spaces(storey)
    for space in spaces:
        obj = tool.Ifc.get_object(space)
        if obj is not None and tool.Ifc.is_moved(obj):
            tool.Geometry.commit_placement_if_moved(obj)
    shapes = rc.build_shapes(ifc_file, spaces)
    footprints = {}
    for space in spaces:
        shape = shapes.get(space.id())
        footprints[space] = rc.footprint(shape) if shape else (None, rc.storey_z(ifc_file, storey))
    return spaces, reading_points(spaces, footprints)


STATUS_TEXT = {
    rc.RoomMatch.OK: "Follows its walls.",
    rc.RoomMatch.MOVED: "The walls have moved. Update Rooms will reshape it.",
    rc.RoomMatch.OPEN: "No closed outline of walls around this room. Close the gap or add a room separation (virtual element).",
    rc.RoomMatch.MERGE: "The walls around this room have a gap, so it would merge with the space next to it. It is left as it is.",
    rc.RoomMatch.SPLIT: "A wall now divides this room. It is left as it is: split it by hand or place new rooms.",
    rc.RoomMatch.NO_GEOMETRY: "This room has no shape to compare.",
}


def describe(space, match: rc.RoomMatch) -> str:
    text = STATUS_TEXT[match.status]
    if match.status == rc.RoomMatch.MOVED:
        text = f"The walls have moved: {match.old_area:.2f} m² now, {match.new_area:.2f} m² after Update Rooms."
    if not rc.follows_walls(space) and match.status != rc.RoomMatch.OK:
        text += " This room keeps its own shape, so it is not updated."
    return text


def room_label(space) -> str:
    return " ".join(x for x in (space.Name, space.LongName) if x) or f"Room #{space.id()}"


def refresh_space_objects(spaces) -> None:
    """Reload the Blender meshes of rooms whose IFC shape changed.

    Called once, after all IFC edits of an operator: the geometry iterator that reloads a mesh
    re-indexes the whole IFC file after every edit (seconds on a large model), so editing and
    reloading room by room would pay that cost for every room.
    """
    for space in spaces:
        obj = tool.Ifc.get_object(space)
        if obj is None:
            continue
        body = ifcopenshell.util.representation.get_representation(space, "Model", "Body", "MODEL_VIEW")
        if body is not None:
            bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=body)


def reshape_room(geometry: StoreyGeometry, space, match: rc.RoomMatch) -> Optional[str]:
    """Give a room the outline of its walls. Returns an error text when it can't."""
    ifc_file = geometry.ifc_file
    solid = rc.get_body_extrusion(space)
    if solid is not None:
        rc.replace_extrusion_outline(ifc_file, space, solid, match.new)
    else:
        # A B-rep room (e.g. under a complex roof): Bonsai's own regeneration rebuilds it.
        if tool.Georeference.get_georeference_props().has_blender_offset:
            return "Its shape is not a simple extrusion, and Bonsai's regeneration does not support a false origin."
        obj = tool.Ifc.get_object(space)
        if obj is None:
            return "It is not loaded in Blender."
        container = rc.get_storey(space)
        tool.Spatial.set_space_representation_from_polygon(
            obj, space, match.new, obj.dimensions.z, polygon_is_si=True, container=container
        )
        return None
    # Space boundaries describe the old shape: remove them, as Bonsai's regeneration does.
    for boundary in list(space.BoundedBy or []):
        ifcopenshell.api.boundary.remove_boundary(ifc_file, boundary)
    return None


def rename_space_objects(spaces) -> None:
    """Give the objects of renumbered rooms their new names (review 2026-12-17). Two passes: renumbering can swap
    numbers (1002 -> 1003 while another room still has 1003), and Blender then gives the renamed object ".001",
    so the outliner would show a different number than the room has. First every object gets a temporary unique
    name, then its final one. The IFC is not written here (set_object_name / is_renaming)."""
    objects = [(obj, space) for space in spaces if (obj := tool.Ifc.get_object(space))]
    for i, (obj, space) in enumerate(objects):
        if obj.name != tool.Loader.get_name(space):
            tool.Blender.get_object_bim_props(obj).is_renaming = True
            obj.name = f"~renumber~{i}~{space.id()}"
    for obj, space in objects:
        tool.Root.set_object_name(obj, space)


def store_results(storey, rows: list[tuple]) -> None:
    props = get_props()
    props.results.clear()
    props.storey_name = storey.Name or ""
    for space, status, message in rows:
        item = props.results.add()
        item.space_id = space.id()
        item.label = room_label(space)
        item.status = status
        item.message = message
    props.active_result_index = 0


# ---------------------------------------------------------------- operators


class CheckRooms(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_check"
    bl_label = "Check Rooms"
    bl_description = (
        "Check every room on the current storey against its walls, and list the rooms that no longer "
        "match, have no number or have no function. Nothing is changed"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True

    def _execute(self, context):
        storey = current_storey(context)
        if storey is None:
            self.report({"ERROR"}, "Set a storey as the default container, or select a room, first.")
            return {"CANCELLED"}
        t = time.perf_counter()
        geometry = StoreyGeometry(storey)
        rows = []
        numbers: dict[str, int] = {}
        for space in geometry.spaces:
            numbers[space.Name or ""] = numbers.get(space.Name or "", 0) + 1
        counts = {}
        for space in rc.reading_order(geometry.reading_points()):
            match = geometry.match(space)
            notes = []
            if not space.Name or space.Name in ("Space", "Rum", "Room"):
                notes.append("It has no room number.")
            elif numbers[space.Name] > 1:
                notes.append(f"Its number {space.Name} is used more than once.")
            if not ifcopenshell.util.element.get_pset(space, rc.PSET_ROOM, "Rumsfunktion"):
                notes.append("It has no room function.")
            status = match.status
            if status == rc.RoomMatch.OK and notes:
                status = "NOTE"
            message = describe(space, match) if match.status != rc.RoomMatch.OK or not notes else ""
            message = " ".join(x for x in [message] + notes if x)
            rows.append((space, status, message))
            counts[status] = counts.get(status, 0) + 1
        store_results(storey, rows)
        moved = counts.get(rc.RoomMatch.MOVED, 0)
        problems = sum(counts.get(s, 0) for s in (rc.RoomMatch.OPEN, rc.RoomMatch.MERGE, rc.RoomMatch.SPLIT))
        self.report(
            {"INFO"} if not (moved or problems) else {"WARNING"},
            f"{storey.Name}: {len(rows)} rooms checked, {moved} need updating, {problems} need your attention "
            f"({time.perf_counter() - t:.1f} s).",
        )


def update_storey_rooms(
    geometry: StoreyGeometry, spaces=None, write: bool = True, reshape: bool = True, data: bool = True
) -> dict:
    """Update Rooms on one storey: reshape rooms whose walls moved (if they follow walls) and write their room data.
    ``write=False`` only counts what would change (Generera's check). Returns counts, problems, result rows and
    the rooms whose Blender mesh must be reloaded (refresh_space_objects, once, after all edits)."""
    result = {"reshaped": 0, "data_written": 0, "data_changed": 0, "problems": [], "rows": [], "to_refresh": []}
    for space in spaces if spaces is not None else geometry.spaces:
        match = geometry.match(space)
        outline, base = geometry.footprints[space]
        if reshape and match.status == rc.RoomMatch.MOVED and rc.follows_walls(space):
            error = reshape_room(geometry, space, match) if write else None
            if error:
                result["problems"].append(f"{room_label(space)}: {error}")
                result["rows"].append((space, "ERROR", error))
            else:
                result["reshaped"] += 1
                if write and rc.get_body_extrusion(space) is not None:
                    result["to_refresh"].append(space)
                outline = match.new
                text = "Reshaped to its walls; room data recalculated." if write else "Will be reshaped to its walls."
                result["rows"].append((space, "UPDATED", text))
        elif match.status in (rc.RoomMatch.OPEN, rc.RoomMatch.MERGE, rc.RoomMatch.SPLIT):
            result["problems"].append(f"{room_label(space)}: {STATUS_TEXT[match.status]}")
            result["rows"].append((space, match.status, describe(space, match)))
        else:
            result["rows"].append((space, match.status, describe(space, match)))
        if outline is None or not data:
            continue
        values = geometry.room_data(space, outline, base)
        if rc.room_data_differs(geometry.ifc_file, space, values):
            result["data_changed"] += 1
        if write:
            rc.write_room_data(geometry.ifc_file, space, values)
            result["data_written"] += 1
    return result


class UpdateRooms(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_update"
    bl_label = "Update Rooms"
    bl_description = (
        "Reshape rooms whose walls have moved and recalculate their room data (area, perimeter, skirting "
        "length, door and window area, free height). Rooms set to keep their own shape, and rooms whose "
        "walls have a gap, are not reshaped"
    )
    bl_options = {"REGISTER", "UNDO"}

    scope: bpy.props.EnumProperty(
        name="Rooms",
        items=(
            ("STOREY", "All Rooms on the Storey", "Every room on the current storey"),
            ("SELECTED", "Selected Rooms", "Only the selected rooms"),
        ),
        default="STOREY",
    )

    if TYPE_CHECKING:
        scope: str

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True

    def _execute(self, context):
        if self.scope == "SELECTED":
            spaces = selected_spaces(context)
            if not spaces:
                self.report({"ERROR"}, "Select one or more rooms first.")
                return {"CANCELLED"}
            storeys = {}
            for space in spaces:
                storey = rc.get_storey(space)
                if storey is None:
                    self.report({"WARNING"}, f"{room_label(space)} is not on a storey and was skipped.")
                    continue
                storeys.setdefault(storey, []).append(space)
        else:
            storey = current_storey(context)
            if storey is None:
                self.report({"ERROR"}, "Set a storey as the default container, or select a room, first.")
                return {"CANCELLED"}
            storeys = {storey: None}

        t = time.perf_counter()
        reshaped, data_written, problems, to_refresh = 0, 0, [], []
        rows_storey, rows = None, []
        for storey, spaces in storeys.items():
            result = update_storey_rooms(StoreyGeometry(storey), spaces)
            reshaped += result["reshaped"]
            data_written += result["data_written"]
            problems += result["problems"]
            to_refresh += result["to_refresh"]
            rows += result["rows"]
            rows_storey = storey
        refresh_space_objects(to_refresh)
        if rows_storey is not None:
            store_results(rows_storey, rows)
        for problem in problems[:5]:
            self.report({"WARNING"}, problem)
        self.report(
            {"INFO"},
            f"{reshaped} rooms reshaped, room data written for {data_written}, {len(problems)} need your attention "
            f"({time.perf_counter() - t:.1f} s).",
        )


# fork review: an area whose walls have a gap gets no room, silently; say so.
NOT_CLOSED_HINT = (
    " An area whose walls do not close it (a gap, a missing wall) gets no room: close the gap or add a "
    "room separation (virtual element), then place rooms again."
)


class PlaceRooms(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_place"
    bl_label = "Place Rooms"
    bl_description = (
        "Place a room in every closed area between walls on the default storey that has no room yet, "
        "and give the new rooms numbers. Areas smaller than 0.5 m² are skipped"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        if current_storey(context) is None:
            cls.poll_message_set("Set a storey as the default container first.")
            return False
        return True

    def _execute(self, context):
        storey = current_storey(context)
        ifc_file = tool.Ifc.get()
        geometry = StoreyGeometry(storey)
        taken = [outline for outline, _ in geometry.footprints.values() if outline is not None]
        # fork review: a double-height room (or a stairwell modelled as one room) of another storey
        # already fills its area on this storey; placing a room there would double-count the area.
        reaching = rc.spaces_reaching(ifc_file, geometry.cut_z, exclude=geometry.spaces)
        taken += [outline for outline, _ in reaching.values()]
        base_z = rc.storey_z(ifc_file, storey)
        from bonsai.bim.module.balcony_sheets import gather
        from bonsai.bim.module.balcony_sheets import operator as balconies

        outdoors = balconies.rooms_on(storey)  # a glazed balcony is closed too, but no room with a number
        taken += [gather.in_project(one.outline, one.floor)[0] for one in outdoors]
        also = f"{len(outdoors)} balcon{'ies' if len(outdoors) > 1 else 'y'}" if outdoors else ""
        created = []
        self.outlines = {}
        for region in geometry.regions.rooms():
            if any(region is area for area in geometry.regions.low) and not low_walls.is_covered(geometry, region):
                continue  # a yard or a terrace inside low walls
            region = rc.clean_outline(region)
            if any(region.intersection(t).area > 0.5 * region.area for t in taken):
                continue
            space = self.create_room(geometry, region, base_z)
            self.outlines[space] = region
            created.append(space)
            taken.append(region)
        if not created:
            if outdoors:
                self.report({"INFO"}, f"{also} on {storey.Name}. Every other closed area already has a room")
            elif taken:
                self.report({"INFO"}, "Every closed area between the walls already has a room." + NOT_CLOSED_HINT)
            else:  # fork: said that every area had one, also when no area was closed
                self.report(
                    {"WARNING"}, f"No closed area was found on {storey.Name or 'this storey'}." + NOT_CLOSED_HINT
                )
            return
        # Number the new rooms; existing numbers are kept.
        for space in created:
            geometry.spaces.append(space)
            geometry.footprints[space] = (self.outlines[space], base_z)
        # The project's numbering rule decides between the lowest free number and one above the highest.
        code = rc.storey_code(ifc_file, storey, ifc_file.by_type("IfcBuildingStorey"))
        changes = rc.assign_numbers(ifc_file, storey, geometry.spaces, code, geometry.reading_points(), only=created)
        rename_space_objects(changes)
        for space in created:
            outline, base = geometry.footprints[space]
            if outline is not None:
                rc.write_room_data(ifc_file, space, geometry.room_data(space, outline, base))
        refresh_space_objects(created)
        tool.Spatial.import_spatial_decomposition()
        from bonsai.bim.module.simple import modes

        # Simple's Spaces shows them by itself
        seen = tool.Spatial.get_spatial_props().is_visible or modes.mode_of(context.workspace) in ("SPACES", "ANALYSIS")
        hidden = "" if seen else " Rooms are hidden: click Show Rooms to see them."
        self.report(
            {"INFO"},
            f"{len(created)} rooms{f' and {also}' if also else ''} placed on {storey.Name}.{hidden}{NOT_CLOSED_HINT}",
        )

    def create_room(self, geometry: StoreyGeometry, region: shapely.Polygon, base_z: float):
        ifc_file = geometry.ifc_file
        # Height: to the underside of the slab or roof above (lowest of the measuring points),
        # otherwise the space height set in the Spatial tool.
        slabs = {
            k: v for k, v in geometry.ceiling_shapes.items() if not rc.element_of(ifc_file, k, v).is_a("IfcCovering")
        }
        triangles = rc.ceiling_triangles(ifc_file, slabs, region, base_z)
        heights = [h for h in rc.free_heights(region, base_z, triangles) if h is not None]
        height = min(heights) if heights else tool.Spatial.get_spatial_props().space_height
        return make_room(ifc_file, geometry.storey, region, base_z, height)


def make_room(ifc_file, storey, region: shapely.Polygon, base_z: float, height: float, outdoors: bool = False):
    """A room with this outline (the project's coordinates, metres) on a storey."""
    scale = rc.unit_scale(ifc_file)
    point = region.representative_point()
    obj = bpy.data.objects.new("Room", bpy.data.meshes.new("Room"))
    # Set matrix_world, not only location: the object is not in the scene yet, so its matrix
    # would stay at the origin and Bonsai would write that as the room's placement.
    obj.matrix_world = Matrix.Translation(ifc_to_blender(point.x, point.y, base_z))
    tool.Spatial.assign_ifcspace_class_to_obj(obj)
    space = tool.Ifc.get_entity(obj)
    # Bonsai's own placement writer (it reverses the false origin, if any).
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    if rc.get_storey(space) != storey:
        ifcopenshell.api.aggregate.assign_object(ifc_file, products=[space], relating_object=storey)
    kind = "EXTERNAL" if outdoors else "INTERNAL"
    if ifc_file.schema == "IFC2X3":
        space.InteriorOrExteriorSpace = kind
    else:
        space.PredefinedType = kind

    placement = ifcopenshell.util.placement.get_local_placement(space.ObjectPlacement)
    to_local = np.linalg.inv(placement)

    def ring(coords):
        pts = []
        for x, y in list(coords)[:-1]:
            p = to_local @ np.array([x / scale, y / scale, base_z / scale, 1.0])
            pts.append((float(p[0]), float(p[1])))
        return pts

    outline = shapely.geometry.polygon.orient(region, 1.0)
    builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
    outer = builder.polyline(ring(outline.exterior.coords), closed=True)
    inner = [builder.polyline(ring(i.coords), closed=True) for i in outline.interiors]
    profile = builder.profile(outer, inner_curves=inner)
    local_z = float((to_local @ np.array([0, 0, base_z / scale, 1.0]))[2])
    item = builder.extrude(profile, magnitude=height / scale, position=[0.0, 0.0, local_z])
    context = tool.Spatial._get_or_create_body_context(ifc_file)
    body = builder.get_representation(context, item)
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=space, representation=body)
    return space


def _apartment_number(space) -> str:
    from bonsai.bim.module.apartment import core

    zone = core.apartment_of(space)
    return core.number_of(zone) if zone is not None else ""


class NumberRooms(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_number"
    bl_label = "Number Rooms"
    bl_description = (
        "Give the rooms on the current storey numbers: storey code plus a running number (1001, 1002 …), "
        "in reading order (top of the plan first, left to right). Existing numbers are kept unless you "
        "choose to renumber all"
    )
    bl_options = {"REGISTER", "UNDO"}

    storey_code: bpy.props.StringProperty(
        name="Storey Code",
        description=(
            "Two digits in front of every room number on this storey. Suggested from the storey name, "
            "otherwise 10 for the storey at ground level, 11 above, 09 below. It is saved on the storey"
        ),
        maxlen=3,
    )
    renumber_all: bpy.props.BoolProperty(
        name="Renumber All Rooms",
        description="Also give new numbers to rooms that already have a correct number on this storey",
        default=False,
    )

    by_apartment: bpy.props.BoolProperty(
        name="Rooms of an Apartment after Its Number",
        description=(
            "Such as 1103-1, 1103-2, also for those that have another number now. Numbers that are locked stay. The "
            "other rooms on the storey get running numbers"
        ),
        default=False,
    )

    if TYPE_CHECKING:
        storey_code: str
        renumber_all: bool
        by_apartment: bool

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        if current_storey(context) is None:
            cls.poll_message_set("Set a storey as the default container, or select a room, first.")
            return False
        return True

    def invoke(self, context, event):
        storey = current_storey(context)
        self.storey_code = rc.storey_code(tool.Ifc.get(), storey, tool.Ifc.get().by_type("IfcBuildingStorey"))
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        storey = current_storey(context)
        self.layout.label(text=f"Storey: {storey.Name if storey else '-'}")
        self.layout.prop(self, "storey_code")
        self.layout.prop(self, "renumber_all")
        if storey and any(_apartment_number(s) for s in rc.storey_spaces(storey)):
            self.layout.prop(self, "by_apartment")
        if rc.retire_numbers(tool.Ifc.get()):
            text = "Renumber all starts again at 01" if self.renumber_all else "New numbers come after the highest one"
        else:
            text = "New numbers fill the gaps of deleted rooms"
        self.layout.label(text=text, icon="INFO")

    def _execute(self, context):
        storey = current_storey(context)
        ifc_file = tool.Ifc.get()
        code = self.storey_code.strip() or rc.storey_code(ifc_file, storey, ifc_file.by_type("IfcBuildingStorey"))
        if not code.isdigit():
            self.report({"ERROR"}, "The storey code must be digits only, for example 10 or 11.")
            return {"CANCELLED"}
        geometry = StoreyGeometry(storey)
        if not geometry.spaces:
            self.report({"INFO"}, f"{storey.Name} has no rooms.")
            return
        if ifcopenshell.util.element.get_pset(storey, rc.PSET_STOREY, "Våningskod") != code:
            rc.set_storey_code(ifc_file, storey, code)
        points, rest = geometry.reading_points(), geometry.spaces
        changes = {}
        if self.by_apartment:
            rest = [s for s in rest if not _apartment_number(s)]
            changes = rc.numbers_after_apartments(geometry.spaces, points, _apartment_number)
            for space, number in changes.items():
                space.Name = number
        changes.update(rc.assign_numbers(ifc_file, storey, rest, code, points, renumber_all=self.renumber_all))
        rename_space_objects(changes)
        self.report({"INFO"}, f"{len(changes)} of {len(geometry.spaces)} rooms on {storey.Name} got a new number.")


def storeys_with_rooms(ifc_file) -> list:
    from bonsai.bim.module.spatial import storey_order

    return [s for s in storey_order.sorted_storeys(ifc_file) if rc.storey_spaces(s)]


class NumberRoomsAllStoreys(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_number_all"
    bl_label = "Number Rooms on All Storeys"
    bl_description = (
        "Number the rooms on every storey in one go, lowest storey first, each with its own storey code. "
        "Existing numbers and locked numbers are kept unless you choose to renumber all (locked ones are always kept)"
    )
    bl_options = {"REGISTER", "UNDO"}

    renumber_all: bpy.props.BoolProperty(
        name="Renumber All Rooms",
        description="Also give new numbers to rooms that already have a correct number (locked numbers are kept)",
        default=False,
    )

    if TYPE_CHECKING:
        renumber_all: bool

    @classmethod
    def poll(cls, context):
        ifc_file = tool.Ifc.get()
        if not ifc_file:
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        if not any(rc.storey_spaces(s) for s in ifc_file.by_type("IfcBuildingStorey")):
            cls.poll_message_set("No storey has rooms yet. Place rooms first.")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context):
        ifc_file = tool.Ifc.get()
        storeys = ifc_file.by_type("IfcBuildingStorey")
        col = self.layout.column(align=True)
        for storey in storeys_with_rooms(ifc_file):
            row = col.row()
            row.label(text=storey.Name or "Storey")
            row.label(text=f"{rc.storey_code(ifc_file, storey, storeys)}..  ({len(rc.storey_spaces(storey))} rooms)")
        self.layout.prop(self, "renumber_all")
        self.layout.label(text="Storey codes: change one with Number Rooms on that storey.", icon="INFO")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        storeys = ifc_file.by_type("IfcBuildingStorey")
        report, total = [], 0
        for storey in storeys_with_rooms(ifc_file):
            code = rc.storey_code(ifc_file, storey, storeys)
            if ifcopenshell.util.element.get_pset(storey, rc.PSET_STOREY, "Våningskod") != code:
                rc.set_storey_code(ifc_file, storey, code)
            spaces, points = storey_rooms(storey)
            changes = rc.assign_numbers(ifc_file, storey, spaces, code, points, renumber_all=self.renumber_all)
            rename_space_objects(changes)
            total += len(changes)
            report.append(f"{storey.Name}: {len(changes)} new")
        self.report({"INFO"}, f"{total} rooms got a new number. " + ", ".join(report))


class SetRoomNumberLocked(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_set_number_locked"
    bl_label = "Lock Room Number"
    bl_description = (
        "A locked room keeps its number when rooms are numbered, also with Renumber All. "
        "Saved in the IFC (AS_Rum, Låst nummer)"
    )
    bl_options = {"REGISTER", "UNDO"}

    locked: bpy.props.BoolProperty(name="Locked", default=True)

    if TYPE_CHECKING:
        locked: bool

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        if not selected_spaces(context):
            cls.poll_message_set("Select one or more rooms first.")
            return False
        return True

    def _execute(self, context):
        spaces = selected_spaces(context)
        for space in spaces:
            rc.set_number_locked(tool.Ifc.get(), space, self.locked)
        text = "keep their numbers" if self.locked else "can be renumbered again"
        self.report({"INFO"}, f"{len(spaces)} rooms now {text}.")


class SetRetireRoomNumbers(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_set_retire_numbers"
    bl_label = "Never Reuse Room Numbers"
    bl_description = (
        "Off: a new room gets the lowest free number on its storey, so the number of a deleted room is "
        "used again. On: numbers of deleted rooms are retired, a new room always gets a number above the "
        "highest one the storey has had. Saved in the IFC project"
    )
    bl_options = {"REGISTER", "UNDO"}

    retire: bpy.props.BoolProperty(name="Never Reuse", default=True)

    if TYPE_CHECKING:
        retire: bool

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        return True

    def _execute(self, context):
        rc.set_retire_numbers(tool.Ifc.get(), self.retire)
        if self.retire:
            self.report({"INFO"}, "Numbers of deleted rooms are never used again.")
        else:
            self.report({"INFO"}, "New rooms get the lowest free number on their storey.")


def function_items(self, context):
    return [
        (name, rc.function_label(name), f"Required free height {limit:.2f} m. Stored as '{name}'")
        for name, limit in rc.ROOM_FUNCTIONS
    ]


class SetRoomFunction(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_set_function"
    bl_label = "Set Room Function"
    bl_description = (
        "Set the function of the selected rooms (Bedroom, Kitchen, Bathroom …). It sets the required free height "
        "(2.40 or 2.10 m) and, unless you typed your own room name, the room name. The function is stored in the "
        "IFC in Swedish (Sovrum, Kök, Bad …)"
    )
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "function"

    function: bpy.props.EnumProperty(name="Function", items=function_items)

    if TYPE_CHECKING:
        function: str

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        if not selected_spaces(context):
            cls.poll_message_set("Select one or more rooms first.")
            return False
        return True

    def _execute(self, context):
        spaces = selected_spaces(context)
        ifc_file = tool.Ifc.get()
        for space in spaces:
            rc.set_function(ifc_file, space, self.function)
        self.report({"INFO"}, f"{len(spaces)} rooms set to {rc.function_label(self.function)}.")


class SetRoomFollowsWalls(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rooms_set_follows_walls"
    bl_label = "Room Follows Walls"
    bl_description = "Choose whether Update Rooms may reshape the selected rooms to their walls"
    bl_options = {"REGISTER", "UNDO"}

    follows: bpy.props.BoolProperty(name="Follows Walls", default=True)

    if TYPE_CHECKING:
        follows: bool

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or start an IFC project first.")
            return False
        if not selected_spaces(context):
            cls.poll_message_set("Select one or more rooms first.")
            return False
        return True

    def _execute(self, context):
        spaces = selected_spaces(context)
        for space in spaces:
            rc.set_follows_walls(tool.Ifc.get(), space, self.follows)
        text = "follow their walls" if self.follows else "keep their own shape"
        self.report({"INFO"}, f"{len(spaces)} rooms now {text}.")


class SelectRoom(bpy.types.Operator):
    bl_idname = "bim.rooms_select"
    bl_label = "Select Room"
    bl_description = "Select this room and frame it in the 3D view"
    bl_options = {"REGISTER", "UNDO"}

    space_id: bpy.props.IntProperty()

    if TYPE_CHECKING:
        space_id: int

    def execute(self, context):
        try:
            space = tool.Ifc.get().by_id(self.space_id)
        except RuntimeError:
            self.report({"ERROR"}, "This room no longer exists. Run Check Rooms again.")
            return {"CANCELLED"}
        obj = tool.Ifc.get_object(space)
        if obj is None or obj.name not in context.view_layer.objects:
            self.report({"ERROR"}, "This room is not loaded in the 3D view.")
            return {"CANCELLED"}
        if not obj.visible_get():
            # Bonsai hides all rooms unless spatial elements are switched on.
            tool.Spatial.set_space_visibility(True)
        for o in context.selected_objects:
            o.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        for area in context.screen.areas if context.screen else []:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region is not None:
                    with context.temp_override(area=area, region=region):
                        bpy.ops.view3d.view_selected()
                break
        return {"FINISHED"}
