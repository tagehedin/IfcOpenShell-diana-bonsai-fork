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

"""Window host rules part 4: re-hosting and "Superglue" (slide a window or door along its wall).

diana-bonsai-fork 2026-12-16 (audit proposal 24, memory project_window_host_rules).

Re-hosting. A window/door moved (G) so that its centre now lies in ANOTHER wall moves into that wall: the old
opening is removed (the old wall closes), a new opening is made in the new wall, the element keeps its type.
fill_autoregen.update_fillings calls ``find_target_wall`` before its other rules. The element is set straight in
the new wall:
- depth: the same Inset as it had in the old wall (distance from the wall face it faces to its frame, see
  fill_inset), so a window 50 mm in from the facade stays 50 mm in, whatever the new wall's thickness;
- facing: if it already faces one of the new wall's faces (within 45 deg), it keeps facing that way, so what you
  see is what you get; if it would stand sideways (moved into a wall at right angles), it faces the same side of
  the wall build-up as before (towards the first material layer, or away from it), which keeps facade windows
  facing out when the walls share a layer order;
- height: unchanged; along the wall: where it was dropped, pulled inside the wall's ends if it stuck out.
A filling dropped where no other wall is follows the older rules (put back if it left its own wall completely).

Superglue (explicit): select windows/doors, then the wall last (active), "Move into Active Wall". Also places a
free-standing door or window into a wall (Inset 0 mm, Martin's default for new placements).

Slide: "Slide Along Wall" moves the selected windows/doors along their wall only, and stops at the wall's ends
(the clear length where both wall faces exist, so a corner's overlap does not count). Confirming regenerates the
openings in one undo step.

Refused, with a message, and the element is put back: elements of a Block (a Block copy would no longer match its
definition), an opening shared by several elements (a door with sidelights), a wall that is not straight, and an
element wider than the new wall's clear length.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import bpy
import ifcopenshell.api.feature
import ifcopenshell.util.element
import numpy as np
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.core.spatial
import bonsai.tool as tool

# A filling's centre within this distance outside a wall's faces still counts as "in" that wall (m).
CENTRE_TOLERANCE = 0.1
FACE_TOLERANCE = 0.002  # m: vertices this close to a face plane belong to that face
KEEP_FACING_COS = math.cos(math.radians(45))
FILLING_CLASSES = ("IfcWindow", "IfcDoor")
BLOCK_ROLE = "bim_block_role"

# Messages for the user from the last update (fill_autoregen's operator reports them).
messages: list[str] = []


@dataclass
class WallFrame:
    """A straight wall in its own axes: X along the wall, Y through it, Z up (Bonsai's wall convention)."""

    obj: bpy.types.Object
    matrix: Matrix  # world matrix without scale
    inverse: Matrix
    base_y: float  # local Y of the face where the first material layer is (or the -Y face)
    side_y: float  # local Y of the other face
    x0: float  # clear length: where both faces exist
    x1: float
    z0: float
    z1: float

    @property
    def y_min(self) -> float:
        return min(self.base_y, self.side_y)

    @property
    def y_max(self) -> float:
        return max(self.base_y, self.side_y)

    @property
    def base_sign(self) -> int:
        """+1 if the first layer's face is on the wall's +Y side, else -1."""
        return 1 if self.base_y > self.side_y else -1

    def to_local(self, point: Vector) -> Vector:
        return self.inverse @ point


def _without_scale(matrix: Matrix) -> Matrix:
    loc, rot, _ = matrix.decompose()
    return Matrix.LocRotScale(loc, rot, None)


def is_wall(element) -> bool:
    return bool(element and element.is_a("IfcWall"))


def is_block_element(obj: bpy.types.Object | None) -> bool:
    return bool(obj is not None and obj.get(BLOCK_ROLE))


def wall_frame(host_obj: bpy.types.Object | None) -> WallFrame | None:
    """The wall's faces and clear length, or None if it is not a straight wall along its own X axis."""
    if host_obj is None or host_obj.type != "MESH" or not host_obj.data or not len(host_obj.data.vertices):
        return None
    element = tool.Ifc.get_entity(host_obj)
    if not is_wall(element):
        return None
    scale = host_obj.matrix_world.to_scale()
    if any(abs(s - 1.0) > 1e-4 for s in scale):
        return None  # Bonsai keeps walls unscaled; local lengths would not be metres
    box = [Vector(c) for c in host_obj.bound_box]
    bx0, bx1 = min(c.x for c in box), max(c.x for c in box)
    by0, by1 = min(c.y for c in box), max(c.y for c in box)
    bz0, bz1 = min(c.z for c in box), max(c.z for c in box)
    layers = tool.Model.get_material_layer_parameters(element)
    if layers["layer_set_direction"] == "AXIS2" and layers["thickness"] > 1e-6:
        sense = 1 if layers["direction_sense"] == "POSITIVE" else -1
        base_y = layers["offset"]
        side_y = layers["offset"] + layers["thickness"] * sense
    else:
        base_y, side_y = by0, by1
    if bx1 - bx0 <= abs(side_y - base_y):
        return None  # longer through than along: not a wall drawn along its X axis
    co = np.empty(len(host_obj.data.vertices) * 3, dtype=np.float64)
    host_obj.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    spans = []
    for face_y in (base_y, side_y):
        xs = co[np.abs(co[:, 1] - face_y) <= FACE_TOLERANCE, 0]
        if len(xs) < 2:
            return None  # no flat face there (curved or sloped wall, or layers that don't match the shape)
        spans.append((float(xs.min()), float(xs.max())))
    x0 = max(s[0] for s in spans)
    x1 = min(s[1] for s in spans)
    if x1 - x0 <= 1e-4:
        return None
    matrix = _without_scale(host_obj.matrix_world)
    return WallFrame(host_obj, matrix, matrix.inverted(), base_y, side_y, x0, x1, bz0, bz1)


def _box_contains(host_obj: bpy.types.Object, point: Vector, tolerance: float) -> tuple[bool, float]:
    """Is point inside host_obj's own-axes box (tolerance through the wall only)? Also returns how far it is
    from the box's middle plane through the wall (to choose between two walls)."""
    local = host_obj.matrix_world.inverted() @ point
    box = host_obj.bound_box
    xs, ys, zs = [c[0] for c in box], [c[1] for c in box], [c[2] for c in box]
    inside = (
        min(xs) <= local.x <= max(xs)
        and min(ys) - tolerance <= local.y <= max(ys) + tolerance
        and min(zs) <= local.z <= max(zs)
    )
    return inside, abs(local.y - (min(ys) + max(ys)) / 2)


def filling_centre(obj: bpy.types.Object, matrix: Matrix | None = None) -> Vector:
    matrix = obj.matrix_world if matrix is None else matrix
    return matrix @ (sum((Vector(c) for c in obj.bound_box), Vector()) / 8)


def find_target_wall(obj: bpy.types.Object, host_obj: bpy.types.Object | None) -> bpy.types.Object | None:
    """The other wall a moved filling now sits in, or None.

    Only when the filling's centre has left its own wall: a window moved along its wall, or carried with its wall,
    stays. Candidates are the visible walls of this IFC (linked models are never touched)."""
    from bonsai.bim.module.model import fill_autoregen

    host = tool.Ifc.get_entity(host_obj) if host_obj else None
    if host_obj is None or not is_wall(host):
        return None  # roof windows, hatches in slabs: not re-hosted
    centre = filling_centre(obj)
    if _box_contains(host_obj, centre, 0.0)[0]:
        return None
    # Only a filling that sat in its wall before: one whose centre was already outside (e.g. a window hosted by
    # the inner leaf of a facade drawn as two walls, centred in the cladding) would otherwise jump to the other
    # wall on any move.
    reference = fill_autoregen._reference_matrix(obj, host_obj)
    if reference is not None and not _box_contains(host_obj, filling_centre(obj, reference), CENTRE_TOLERANCE)[0]:
        return None
    best, best_distance = None, None
    for wall in tool.Ifc.get().by_type("IfcWall"):
        if wall == host:
            continue
        wall_obj = tool.Ifc.get_object(wall)
        if wall_obj is None or wall_obj.type != "MESH" or not wall_obj.visible_get():
            continue
        inside, distance = _box_contains(wall_obj, centre, CENTRE_TOLERANCE)
        if inside and (best_distance is None or distance < best_distance):
            best, best_distance = wall_obj, distance
    return best


def _local_corners(obj: bpy.types.Object, rotation: Matrix) -> list[Vector]:
    """The filling's box corners turned by rotation (3x3, in wall axes), relative to its origin."""
    scale = Matrix.Diagonal(obj.matrix_world.to_scale())
    return [rotation @ (scale @ Vector(c)) for c in obj.bound_box]


def _facing_sign(obj: bpy.types.Object, frame: WallFrame, world_matrix: Matrix) -> float:
    """Wall-local Y component of the way the filling faces (its own -Y, see fill_inset)."""
    facing = world_matrix.to_3x3().normalized() @ Vector((0.0, -1.0, 0.0))
    return (frame.inverse.to_3x3() @ facing).y


def choose_facing(
    obj: bpy.types.Object, frame: WallFrame, old_frame: WallFrame | None, old_matrix: Matrix | None
) -> int:
    """Which face of the new wall the filling faces: +1 = its +Y face, -1 = its -Y face."""
    current = _facing_sign(obj, frame, obj.matrix_world)
    if abs(current) >= KEEP_FACING_COS:
        return 1 if current > 0 else -1
    # Sideways (moved into a wall at right angles): the same side of the build-up as in the old wall.
    if old_frame is not None and old_matrix is not None:
        old = _facing_sign(obj, old_frame, old_matrix)
        if abs(old) >= KEEP_FACING_COS:
            faced_base = (old > 0) == (old_frame.base_sign > 0)
            return frame.base_sign if faced_base else -frame.base_sign
    return frame.base_sign


def placement_in_wall(
    obj: bpy.types.Object, frame: WallFrame, facing: int, inset: float | None
) -> tuple[Matrix | None, str | None]:
    """World matrix (without scale) that puts the filling straight in the wall, or (None, reason).

    Keeps the filling's centre where it is along the wall and in height, pulled inside the wall's clear length."""
    from bonsai.bim.module.model import fill_inset

    rotation = Matrix.Identity(3) if facing < 0 else Matrix.Rotation(math.pi, 3, "Z")
    corners = _local_corners(obj, rotation)
    centre_rel = sum(corners, Vector()) / 8
    centre = frame.to_local(filling_centre(obj))
    p = Vector((centre.x - centre_rel.x, 0.0, centre.z - centre_rel.z))
    xmin = min(c.x for c in corners)
    xmax = max(c.x for c in corners)
    if xmax - xmin > frame.x1 - frame.x0 + 1e-6:
        width = round((xmax - xmin) * 1000)
        clear = round((frame.x1 - frame.x0) * 1000)
        return None, f"{obj.name} ({width} mm) does not fit in {frame.obj.name} ({clear} mm between its ends)"
    p.x = min(max(p.x, frame.x0 - xmin), frame.x1 - xmax)
    if inset is None:
        p.y = (frame.y_min + frame.y_max) / 2 - centre_rel.y
    else:
        element = tool.Ifc.get_entity(obj)
        face_y = frame.y_max if facing > 0 else frame.y_min
        frame_y = fill_inset.frame_front_local_y(element) if element else None
        if frame_y is not None:
            front = facing * (rotation @ Vector((0.0, frame_y, 0.0))).y
        else:
            front = max(facing * c.y for c in corners)
        p.y = face_y - facing * (inset + front)
    return frame.matrix @ Matrix.Translation(p) @ rotation.to_4x4(), None


def last_inset(obj: bpy.types.Object, reference: Matrix | None) -> float | None:
    """The filling's Inset in its current host at the reference matrix (where it last was), in metres."""
    from bonsai.bim.module.model import fill_inset

    if reference is None:
        return fill_inset.measure_inset(obj)
    current = obj.matrix_world.copy()
    try:
        obj.matrix_world = reference @ Matrix.Diagonal(current.to_scale()).to_4x4()
        return fill_inset.measure_inset(obj)
    finally:
        obj.matrix_world = current


def refusal(obj: bpy.types.Object, host_obj: bpy.types.Object | None, target_obj: bpy.types.Object) -> str | None:
    """Why this filling cannot move into target_obj, or None."""
    element = tool.Ifc.get_entity(obj)
    if element is None or not element.is_a("IfcElement"):
        return f"{obj.name} is not an IFC element"
    if not (element.is_a("IfcWindow") or element.is_a("IfcDoor") or getattr(element, "FillsVoids", None)):
        return f"{obj.name} is not a window or door"
    if any(is_block_element(o) for o in (obj, host_obj, target_obj)):
        return f"{obj.name}: elements of a Block cannot change wall (edit the Block instead)"
    for rel in element.FillsVoids or ():
        if len(rel.RelatingOpeningElement.HasFillings or ()) > 1:
            return f"{obj.name} shares its opening with other elements (e.g. sidelights) and cannot change wall alone"
    if target_obj.library is not None or tool.Ifc.get_entity(target_obj) is None:
        return f"{target_obj.name} is not a wall of this model"
    return None


def rehost(obj: bpy.types.Object, target_obj: bpy.types.Object, matrix: Matrix) -> str | None:
    """Move the filling into target_obj at matrix: old opening removed, new opening made. Inside an IFC operator.

    Returns None on success, else the reason (nothing changed then)."""
    from bonsai.bim.module.model import fill_inset
    from bonsai.bim.module.model.opening import FilledOpeningGenerator

    ifc_file = tool.Ifc.get()
    element = tool.Ifc.get_entity(obj)
    target = tool.Ifc.get_entity(target_obj)
    obj.matrix_world = matrix @ Matrix.Diagonal(obj.matrix_world.to_scale()).to_4x4()
    bpy.context.view_layer.update()
    with tool.Geometry.batch_host_recut():
        old_openings = [rel.RelatingOpeningElement for rel in element.FillsVoids or ()]
        if old_openings:
            # Detach first and write the element's placement relative to its storey, so the old opening's
            # placement is no longer used and goes with the opening (no orphan IfcLocalPlacement).
            ifcopenshell.api.feature.remove_filling(ifc_file, element=element)
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
            for opening in old_openings:
                tool.Geometry.remove_opening_feature(opening)
        error = FilledOpeningGenerator().generate(
            obj, target_obj, target=obj.matrix_world.translation.copy(), preserve_placement=True
        )
        if error:
            return error
        _fill_owner_history(element)
        # Relative to the new opening now (ifcopenshell's edit_object_placement follows FillsVoids).
        previous_rel_to = getattr(element.ObjectPlacement, "PlacementRelTo", None)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        _remove_if_unused(ifc_file, previous_rel_to)
    container = ifcopenshell.util.element.get_container(target)
    if container and ifcopenshell.util.element.get_container(element) != container:
        bonsai.core.spatial.assign_container(tool.Ifc, tool.Collector, tool.Spatial, container=container, objs=[obj])
    bpy.context.view_layer.update()
    fill_inset.write_inset_pset(obj)
    _update_trim(element)
    return None


def _fill_owner_history(element) -> None:
    """IFC2X3 requires OwnerHistory on every relationship; ifcopenshell.api.feature.add_filling leaves it empty
    (upstream gap, found on a real ArchiCAD IFC2X3 file 2026-12-16). Reuse the one of the void relationship."""
    for rel in element.FillsVoids or ():
        if rel.OwnerHistory is None:
            opening = rel.RelatingOpeningElement
            history = next((r.OwnerHistory for r in opening.VoidsElements or () if r.OwnerHistory), None)
            rel.OwnerHistory = history or opening.OwnerHistory or element.OwnerHistory


def _remove_if_unused(ifc_file, placement) -> None:
    """A placement left behind by an opening removed earlier (upstream bim.remove_filling keeps the element's
    placement relative to the removed opening's placement): drop it once nothing uses it."""
    try:
        if placement is not None and not placement.PlacesObject and not ifc_file.get_total_inverses(placement):
            ifcopenshell.util.element.remove_deep2(ifc_file, placement)
    except RuntimeError:  # already removed
        pass


def _update_trim(element) -> None:
    """Window trim (smyg, fönsterbänk...) depends on the wall: rebuild it now if the window has any."""
    try:
        from bonsai.bim.module.model import reveal_trim

        if element.is_a("IfcWindow") and reveal_trim.existing(element):
            reveal_trim.sync_blender([element])
            # reveal_trim keeps an existing trim part's storey; after a move to another storey it must follow the
            # window, or schedules per storey list the sill on the wrong floor (review 2026-12-16).
            container = ifcopenshell.util.element.get_container(element)
            stale = [
                obj
                for covering in reveal_trim.existing(element).values()
                if ifcopenshell.util.element.get_container(covering) != container
                and (obj := tool.Ifc.get_object(covering)) is not None
            ]
            if container and stale:
                bonsai.core.spatial.assign_container(
                    tool.Ifc, tool.Collector, tool.Spatial, container=container, objs=stale
                )
    except Exception as e:  # the trim is also rebuilt on save
        print(f"Re-host: window trim not updated now ({e!r})")


def rehost_moved(obj: bpy.types.Object, host_obj: bpy.types.Object, target_obj: bpy.types.Object) -> str | None:
    """A filling the user moved into target_obj (fill_autoregen): straighten it there and re-host it.

    Returns None on success, else the reason (the caller puts the filling back)."""
    from bonsai.bim.module.model import fill_autoregen

    if reason := refusal(obj, host_obj, target_obj):
        return reason
    frame = wall_frame(target_obj)
    if frame is None:
        return f"{target_obj.name} is not a straight wall; {obj.name} stays in {host_obj.name}"
    reference = fill_autoregen._reference_matrix(obj, host_obj)
    inset = last_inset(obj, reference)
    facing = choose_facing(obj, frame, wall_frame(host_obj), reference)
    matrix, reason = placement_in_wall(obj, frame, facing, inset)
    if matrix is None:
        return reason
    return rehost(obj, target_obj, matrix)


# ---------------------------------------------------------------------------------------------------------------------
# Slide along the wall


def slide_limits(obj: bpy.types.Object, frame: WallFrame) -> tuple[float, float]:
    """How far (m) the filling may move along the wall's X before its box leaves the wall's clear length.

    A filling that already sticks out past an end (e.g. a corner window) may still move inwards."""
    xs = [frame.to_local(obj.matrix_world @ Vector(c)).x for c in obj.bound_box]
    low = frame.x0 - min(xs)
    high = frame.x1 - max(xs)
    return min(low, 0.0), max(high, 0.0)


def hosted_frame(obj: bpy.types.Object) -> WallFrame | None:
    from bonsai.bim.module.model import fill_autoregen

    element = tool.Ifc.get_entity(obj)
    if not element or not getattr(element, "FillsVoids", None):
        return None
    return wall_frame(fill_autoregen.get_host_obj(element))


def slide_group(objs: list[bpy.types.Object]) -> tuple[list[bpy.types.Object], WallFrame | None, str | None]:
    """The fillings that slide together (those in the same wall as the first), their wall and a reason if none."""
    if not objs:
        return [], None, "Select a window or door in a wall"
    frame = hosted_frame(objs[0])
    if frame is None:
        return [], None, f"{objs[0].name} is not in a straight wall"
    group = [o for o in objs if (f := hosted_frame(o)) is not None and f.obj == frame.obj]
    if any(is_block_element(o) for o in group):
        return [], None, "Elements of a Block cannot slide on their own (edit the Block instead)"
    return group, frame, None


def group_limits(objs: list[bpy.types.Object], frame: WallFrame) -> tuple[float, float]:
    limits = [slide_limits(o, frame) for o in objs]
    return max(lo for lo, _ in limits), min(hi for _, hi in limits)


def slide(objs: list[bpy.types.Object], frame: WallFrame, distance: float) -> tuple[float, bool]:
    """Move the fillings by distance (m) along the wall, stopped at its ends. Returns (moved, stopped)."""
    low, high = group_limits(objs, frame)
    moved = min(max(distance, low), high)
    step = frame.matrix.to_3x3() @ Vector((moved, 0.0, 0.0))
    for obj in objs:
        obj.matrix_world.translation += step
    return moved, abs(moved - distance) > 1e-6


def distances_to_ends(objs: list[bpy.types.Object], frame: WallFrame) -> tuple[float, float]:
    """Clear distance (m) from the group's box to the wall's start (x0) and end (x1)."""
    xs = [frame.to_local(o.matrix_world @ Vector(c)).x for o in objs for c in o.bound_box]
    return min(xs) - frame.x0, frame.x1 - max(xs)


def selected_fillings(context) -> list[bpy.types.Object]:
    out = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if element and getattr(element, "FillsVoids", None):
            out.append(obj)
    active = context.active_object
    if active in out:  # the active one first: it decides the wall
        out.remove(active)
        out.insert(0, active)
    return out


def glue_candidates(context) -> list[bpy.types.Object]:
    """Selected windows/doors (hosted or free) other than the active object."""
    out = []
    for obj in context.selected_objects:
        if obj == context.active_object:
            continue
        element = tool.Ifc.get_entity(obj)
        if element and (element.is_a("IfcWindow") or element.is_a("IfcDoor") or getattr(element, "FillsVoids", None)):
            out.append(obj)
    return out


def glue(obj: bpy.types.Object, target_obj: bpy.types.Object) -> str | None:
    """Superglue: put obj (hosted elsewhere, or free-standing) into target_obj at the nearest place."""
    from bonsai.bim.module.model import fill_autoregen

    element = tool.Ifc.get_entity(obj)
    host_obj = fill_autoregen.get_host_obj(element) if element and element.FillsVoids else None
    if host_obj == target_obj:
        return f"{obj.name} is already in {target_obj.name}"
    if reason := refusal(obj, host_obj, target_obj):
        return reason
    frame = wall_frame(target_obj)
    if frame is None:
        return f"{target_obj.name} is not a straight wall"
    old_frame = wall_frame(host_obj) if host_obj else None
    current = _without_scale(obj.matrix_world)
    # Martin 2026-12-14: Inset 0 mm for new placements; a hosted element keeps its Inset.
    inset = last_inset(obj, current) if host_obj else 0.0
    facing = choose_facing(obj, frame, old_frame, current)
    matrix, reason = placement_in_wall(obj, frame, facing, inset)
    if matrix is None:
        return reason
    # A free element far above or below the wall: put it at the tool's default height in this wall.
    local = frame.to_local(matrix.translation)
    height = obj.dimensions.z
    if local.z + height < frame.z0 or local.z > frame.z1:
        props = tool.Model.get_model_props()
        local.z = frame.z0 + (props.rl1 if element.is_a("IfcDoor") else props.rl2)
        matrix = matrix.copy()
        matrix.translation = frame.matrix @ local
    return rehost(obj, target_obj, matrix)


# ---------------------------------------------------------------------------------------------------------------------
# Operators


class RehostFilling(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.rehost_filling"
    bl_label = "Move into Active Wall"
    bl_description = (
        "Superglue: move the selected windows/doors into the active wall (select the wall last).\n"
        "The old hole closes, a new one opens; type, height and Inset are kept. Also places free-standing ones"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        active = context.active_object
        if not active or not is_wall(tool.Ifc.get_entity(active)):
            cls.poll_message_set("Select the windows/doors, then the wall last (active)")
            return False
        if not glue_candidates(context):
            cls.poll_message_set("Select at least one window or door besides the wall")
            return False
        return True

    def _execute(self, context):
        target_obj = context.active_object
        done, problems = 0, []
        for obj in glue_candidates(context):
            if reason := glue(obj, target_obj):
                problems.append(reason)
            else:
                done += 1
        for reason in problems:
            self.report({"WARNING"}, reason)
        if done:
            self.report({"INFO"}, f"{done} element(s) moved into {target_obj.name}")
            return {"FINISHED"}
        return {"CANCELLED"}


class SlideFillingApply(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.slide_filling_apply"
    bl_label = "Slide Along Wall"
    bl_description = "Move the selected windows/doors along their wall by a distance, stopping at the wall's ends"
    bl_options = {"REGISTER", "UNDO"}

    names: bpy.props.StringProperty(options={"SKIP_SAVE"})
    distance: bpy.props.FloatProperty(name="Distance", subtype="DISTANCE", unit="LENGTH")

    def _execute(self, context):
        from bonsai.bim.module.model import fill_autoregen

        objs = [bpy.data.objects.get(n) for n in self.names.split("\n") if n] if self.names else []
        objs = [o for o in objs if o] or selected_fillings(context)
        group, frame, reason = slide_group(objs)
        if not group:
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        moved, stopped = slide(group, frame, self.distance)
        if stopped:
            self.report({"WARNING"}, f"Stopped at the end of {frame.obj.name} after {moved * 1000:.0f} mm")
        context.view_layer.update()
        moved_objs = fill_autoregen.moved_fillings(group)
        if moved_objs:
            fill_autoregen.update_fillings(moved_objs, allow_rehost=False)
        return {"FINISHED"}


class SlideFilling(bpy.types.Operator):
    bl_idname = "bim.slide_filling"
    bl_label = "Slide Along Wall"
    bl_description = (
        "Superglue: move the selected windows/doors along their wall with the mouse.\n"
        "They stop at the wall's ends. Type a distance in mm, Enter or click to confirm, Esc or right-click to cancel"
    )
    # No REGISTER/UNDO here: confirming runs bim.slide_filling_apply, which is the single undo step.

    @classmethod
    def poll(cls, context):
        if not context.area or context.area.type != "VIEW_3D":
            return False
        if not selected_fillings(context):
            cls.poll_message_set("Select a window or door that sits in a wall")
            return False
        return True

    def invoke(self, context, event):
        group, frame, reason = slide_group(selected_fillings(context))
        if not group:
            self.report({"WARNING"}, reason)
            return {"CANCELLED"}
        self.objs = group
        self.frame = frame
        self.start = {o.name: o.matrix_world.copy() for o in group}
        self.anchor = filling_centre(group[0])
        self.start_t = self._axis_parameter(context, event)
        self.typed = ""
        self.distance = 0.0
        self.stopped = False
        context.window_manager.modal_handler_add(self)
        self._update_header(context)
        return {"RUNNING_MODAL"}

    def _axis_parameter(self, context, event) -> float | None:
        """Where the mouse ray passes closest to the line along the wall through the filling (m along it)."""
        from bpy_extras import view3d_utils
        from mathutils.geometry import intersect_line_line

        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None:
            return None
        co = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, co)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, co)
        axis = (self.frame.matrix.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
        if abs(direction.normalized().dot(axis)) > 0.999:
            return None  # looking along the wall
        hit = intersect_line_line(self.anchor, self.anchor + axis, origin, origin + direction)
        if hit is None:
            return None
        return (hit[0] - self.anchor).dot(axis)

    def _restore(self) -> None:
        for obj in self.objs:
            obj.matrix_world = self.start[obj.name]

    def _move_to(self, context, distance: float) -> None:
        self._restore()
        self.distance, self.stopped = slide(self.objs, self.frame, distance)
        self._update_header(context)

    def _update_header(self, context) -> None:
        start, end = distances_to_ends(self.objs, self.frame)
        wall = tool.Ifc.get_entity(self.frame.obj)
        text = f"Slide along wall {getattr(wall, 'Name', None) or self.frame.obj.name}: {self.distance * 1000:.0f} mm"
        if self.typed:
            text += f" (typed {self.typed} mm)"
        text += f"   |   to the wall's start {start * 1000:.0f} mm, to its end {end * 1000:.0f} mm"
        if self.stopped:
            text += "   |   stopped at the end of the wall"
        text += "   |   type mm, Enter/click: confirm, Esc/right-click: cancel"
        context.area.header_text_set(text)

    def modal(self, context, event):
        if event.type == "INBETWEEN_MOUSEMOVE":
            return {"RUNNING_MODAL"}  # ~500/s on some systems (memory issue_snap_slows_with_mouse_movement)
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self._restore()
            context.area.header_text_set(None)
            return {"CANCELLED"}
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"} and event.value == "PRESS":
            return self._confirm(context)
        if event.value == "PRESS" and self._typing(event):
            if self.typed in ("", "-", ".", "-."):
                self._move_to(context, 0.0)
            else:
                try:
                    self._move_to(context, float(self.typed) / 1000.0)
                except ValueError:
                    pass
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE" and not self.typed:
            if self.start_t is None:
                self.start_t = self._axis_parameter(context, event)
                return {"RUNNING_MODAL"}
            t = self._axis_parameter(context, event)
            if t is not None:
                self._move_to(context, t - self.start_t)
            return {"RUNNING_MODAL"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"}:
            return {"PASS_THROUGH"}  # navigate while sliding
        return {"RUNNING_MODAL"}

    def _typing(self, event) -> bool:
        digits = {
            "ZERO": "0", "ONE": "1", "TWO": "2", "THREE": "3", "FOUR": "4",
            "FIVE": "5", "SIX": "6", "SEVEN": "7", "EIGHT": "8", "NINE": "9",
        }  # fmt: skip
        key = event.type.removeprefix("NUMPAD_")
        if key in digits:
            self.typed += digits[key]
        elif key in {"PERIOD", "COMMA"} and "." not in self.typed:
            self.typed += "."
        elif key == "MINUS":
            self.typed = self.typed[1:] if self.typed.startswith("-") else "-" + self.typed
        elif event.type == "BACK_SPACE":
            self.typed = self.typed[:-1]
        else:
            return False
        return True

    def _confirm(self, context):
        context.area.header_text_set(None)
        distance = self.distance
        self._restore()
        if abs(distance) < 1e-6:
            return {"CANCELLED"}
        bpy.ops.bim.slide_filling_apply(
            "EXEC_DEFAULT", not bpy.app.background, names="\n".join(o.name for o in self.objs), distance=distance
        )
        return {"FINISHED"}


def object_menu(self, context) -> None:
    """Right-click menu: shown only when it applies."""
    try:
        fillings = selected_fillings(context)
        active = context.active_object
        glue_ok = bool(active and is_wall(tool.Ifc.get_entity(active)) and glue_candidates(context))
    except Exception:
        return
    if not fillings and not glue_ok:
        return
    self.layout.separator()
    if fillings and active in fillings:
        self.layout.operator("bim.slide_filling", icon="ARROW_LEFTRIGHT")
    if glue_ok:
        self.layout.operator("bim.rehost_filling", icon="MOD_SHRINKWRAP")
