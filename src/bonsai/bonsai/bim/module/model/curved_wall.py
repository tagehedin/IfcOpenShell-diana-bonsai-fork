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

"""Curved walls that are ordinary walls: they keep their wall type and layers.

IFC allows an IfcMaterialLayerSetUsage on a wall whose Axis is an arc; the layers are then concentric. Bonsai only
drew straight walls (and stripped type and layers from its rounded corners). Everything here rests on one idea: the
wall's own XY plane is "flattened" along the arc (ifcopenshell.util.arc_axis), where a curved wall is a straight one,
so the code that cuts straight walls into layers works unchanged between flatten and unflatten.

A curved wall is recognised by its Axis alone (one arc), so walls from other software count too. All lengths here
are metres unless said otherwise.

Known limits: two curved walls that meet at an angle get square ends; a curved wall cannot be split, merged,
stretched or slanted; doors and windows are straight and stand along the tangent at their middle, as in Revit.
"""

from __future__ import annotations

import json
import math

import bmesh
import bpy
import ifcopenshell
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.type
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np
from ifcopenshell.util.arc_axis import ArcAxis, create_arc_item, get_arc_axis
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool

TANGENT = math.sin(math.radians(1.0))  # walls that meet straighter than this get square ends
REFUSED = "Curved walls cannot be split, merged or stretched. Use Curve Wall to change the curve."


def _unit() -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())


def arc_of(element: ifcopenshell.entity_instance | None) -> ArcAxis | None:
    """The wall's arc in its own coordinates, or None for anything that is not a curved wall."""
    if element is None or not element.is_a("IfcWall"):
        return None
    arc = get_arc_axis(element)
    return arc.scaled(_unit()) if arc else None


def is_curved(element: ifcopenshell.entity_instance | None) -> bool:
    return bool(element is not None and element.is_a("IfcWall") and get_arc_axis(element))


def refuses(obj: bpy.types.Object | None) -> bool:
    """True, with a message to the user, when obj is a curved wall: for tools that only know straight walls."""
    if obj is None or not is_curved(tool.Ifc.get_entity(obj)):
        return False
    print(f"{obj.name}: {REFUSED}")
    if not bpy.app.background:
        bpy.context.window_manager.popup_menu(lambda menu, _: menu.layout.label(text=REFUSED), title=obj.name)
    return True


# ---- the wall itself ------------------------------------------------------------------------------------------------


def set_axis(element: ifcopenshell.entity_instance, arc: ArcAxis) -> None:
    ifc_file = tool.Ifc.get()
    context = ifcopenshell.util.representation.get_context(ifc_file, "Plan", "Axis", "GRAPH_VIEW")
    if context is None:
        plan = ifcopenshell.util.representation.get_context(ifc_file, "Plan")
        plan = plan or ifcopenshell.api.context.add_context(ifc_file, context_type="Plan")
        context = ifcopenshell.api.context.add_context(
            ifc_file, context_type="Plan", context_identifier="Axis", target_view="GRAPH_VIEW", parent=plan
        )
    item = create_arc_item(ifc_file, arc.scaled(1 / _unit()))
    new = ifc_file.createIfcShapeRepresentation(context, context.ContextIdentifier, "Curve2D", [item])
    old = ifcopenshell.util.representation.get_representation(element, context)
    if old and sum(1 for i in ifc_file.get_inverse(old) if i.is_a("IfcProductRepresentation")) > 1:
        # another wall (a copy) uses the same axis: it keeps the old one
        shape = element.Representation
        shape.Representations = [new if r == old else r for r in shape.Representations]
    elif old:
        ifcopenshell.util.element.replace_element(old, new)
        ifcopenshell.util.element.remove_deep2(ifc_file, old)
    else:
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=element, representation=new)


def mirror_axis(element: ifcopenshell.entity_instance) -> None:
    """Mirror a curved wall's arc in the wall's own Y, for a mirrored Block. Straight walls lie along X: no change."""
    if arc := arc_of(element):
        set_axis(element, ArcAxis(arc.center * (1.0, -1.0), arc.radius, -arc.start_angle, -arc.sweep))


def warn(obj: bpy.types.Object, text: str) -> None:
    print(f"{obj.name}: {text}")
    if not bpy.app.background:
        bpy.context.window_manager.popup_menu(
            lambda menu, _: menu.layout.label(text=text), title=obj.name, icon="ERROR"
        )


def faces_y(element: ifcopenshell.entity_instance) -> tuple[float, float]:
    """Offsets from the reference line of the first layer's outside and the last layer's outside."""
    layers = tool.Model.get_material_layer_parameters(element)
    sense = 1.0 if layers["direction_sense"] == "POSITIVE" else -1.0
    return layers["offset"], layers["offset"] + sense * layers["thickness"]


def fits(arc: ArcAxis, ys: tuple[float, float]) -> bool:
    """Is there room for the wall's thickness on the inside of the curve?"""
    return min(arc.radius - arc.sense * y for y in ys) > 1e-3


def _outline(arc: ArcAxis, ys, before: float = 0.0, after: float = 0.0) -> np.ndarray:
    xs = list(arc.stations(0.0, arc.length))
    xs = ([-before] if before else []) + xs + ([arc.length + after] if after else [])
    return arc.from_flat([(x, min(ys)) for x in xs] + [(x, max(ys)) for x in reversed(xs)])


def _path_ends(element):
    """(own connection type, other element, its connection type) for every wall connected along the path."""
    for rel in element.ConnectedTo or ():
        if rel.is_a("IfcRelConnectsPathElements"):
            yield rel.RelatingConnectionType, rel.RelatedElement, rel.RelatedConnectionType
    for rel in element.ConnectedFrom or ():
        if rel.is_a("IfcRelConnectsPathElements"):
            yield rel.RelatedConnectionType, rel.RelatingElement, rel.RelatingConnectionType


def _placement(element) -> np.ndarray:
    return ifcopenshell.util.placement.get_placement(element.ObjectPlacement, should_return_si=True)


def _neighbour_footprint(element, other):
    """The straight neighbour's plan outline as a shapely polygon in element's own coordinates, or None."""
    import shapely

    body = tool.Geometry.get_body_representation(other)
    extrusion = tool.Model.get_extrusion(body) if body else None
    if not extrusion:
        return None
    unit = _unit()
    to_own = np.linalg.inv(_placement(element)) @ _placement(other)
    position = np.eye(4)
    if extrusion.Position:
        position = ifcopenshell.util.placement.get_axis2placement(extrusion.Position)
        position[:3, 3] *= unit
    builder = ifcopenshell.util.shape_builder.ShapeBuilder(tool.Ifc.get())
    area = extrusion.SweptArea
    polygons = []
    for profile in area.Profiles if area.is_a("IfcCompositeProfileDef") else [area]:
        if not (curve := getattr(profile, "OuterCurve", None)):
            return None
        if not (curve.is_a("IfcPolyline") or curve.is_a("IfcIndexedPolyCurve")):
            return None  # an outline from other software that the builder cannot read: a square end
        pts = np.array([tuple(p)[:2] for p in builder.get_polyline_coords(curve)], dtype=float) * unit
        pts = np.column_stack((pts, np.zeros(len(pts)), np.ones(len(pts))))
        polygons.append(shapely.make_valid(shapely.Polygon((pts @ (to_own @ position).T)[:, :2])))
    return shapely.union_all(polygons)


def footprint(element: ifcopenshell.entity_instance, arc: ArcAxis) -> np.ndarray:
    """The wall's plan outline. Where it meets a straight wall at an angle it goes on along its tangent to that wall
    and leaves out what that wall already fills, so the two fit whatever the angle and the layers' priorities."""
    import shapely

    ys = faces_y(element)
    thickness = abs(ys[1] - ys[0])
    reach = {"ATSTART": 0.0, "ATEND": 0.0}
    others = []
    for own, other, other_end in _path_ends(element):
        if own not in reach or other_end == "NOTDEFINED" or is_curved(other):
            continue
        x_axis = (np.linalg.inv(_placement(element)) @ _placement(other))[:2, 0]
        along = arc.direction(0.0 if own == "ATSTART" else arc.length)
        sine = abs(along[0] * x_axis[1] - along[1] * x_axis[0])
        polygon = _neighbour_footprint(element, other) if sine > TANGENT else None
        if polygon is None:
            continue
        other_thickness = tool.Model.get_material_layer_parameters(other)["thickness"]
        reach[own] = max(reach[own], min(1.5 * (thickness + other_thickness) / sine, 20 * thickness))
        others.append(polygon.buffer(1e-5, join_style="mitre"))
    plain = _outline(arc, ys)
    if not others:
        return plain
    wall = shapely.Polygon(_outline(arc, ys, reach["ATSTART"], reach["ATEND"])).difference(shapely.union_all(others))
    middle = shapely.Point(arc.from_flat([(arc.length / 2, (ys[0] + ys[1]) / 2)])[0])
    part = next((p for p in getattr(wall, "geoms", [wall]) if p.geom_type == "Polygon" and p.contains(middle)), None)
    if part is None:
        return plain
    ring = np.array(part.exterior.coords)[:-1]
    x = arc.to_flat(ring)[:, 0]
    if x.min() < -reach["ATSTART"] + 1e-4 < -1e-3 or x.max() > arc.length + reach["ATEND"] - 1e-4 > arc.length + 1e-3:
        return plain  # the neighbour did not stop it (they do not really meet)
    return _without_tiny_edges(ring)


def _without_tiny_edges(ring: np.ndarray, shortest: float = 2e-4) -> np.ndarray:
    """Merge corners that nearly coincide. Bonsai's default geometry kernel gives no shape at all for an outline with
    edges of a thousandth of a millimetre, so the wall would be missing the next time the file is opened."""
    kept: list[np.ndarray] = []
    for point in ring:
        if not kept or np.linalg.norm(point - kept[-1]) > shortest:
            kept.append(point)
    while len(kept) > 3 and np.linalg.norm(kept[0] - kept[-1]) <= shortest:
        kept.pop()
    return np.array(kept)


def _clips(element) -> list[ifcopenshell.entity_instance]:
    """The user's own cuts (e.g. to a slab's underside), innermost first, as regenerate_wall_representation has them."""
    pset = ifcopenshell.util.element.get_pset(element, "BBIM_Boolean")
    present = {b.id(): b for b in tool.Model.get_manual_booleans(element)}
    return [present[i] for i in json.loads(pset["Data"]) if i in present] if present else []


def build_body(element: ifcopenshell.entity_instance, obj: bpy.types.Object, height: float, keep_clips=True) -> bool:
    """Draw the wall's body from its arc and layers. height: along the vertical."""
    ifc_file = tool.Ifc.get()
    arc = arc_of(element)
    context = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    ys = faces_y(element)
    if arc is None or context is None or abs(ys[1] - ys[0]) < 1e-6 or not fits(arc, ys):
        return False
    unit = _unit()
    builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
    points = [Vector((float(x), float(y))) for x, y in footprint(element, arc) / unit]
    item = builder.extrude(builder.polyline(points, closed=True), magnitude=height / unit)
    if keep_clips:
        for clip in _clips(element):
            clip.FirstOperand = item
            item = clip
    new = builder.get_representation(context, items=[item])
    if old := ifcopenshell.util.representation.get_representation(element, context):
        ifcopenshell.util.element.replace_element(old, new)
        ifcopenshell.util.element.remove_deep2(ifc_file, old)
    else:
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=element, representation=new)
    bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=new)
    tool.Geometry.record_object_materials(obj)
    return True


def regenerate(element: ifcopenshell.entity_instance, obj: bpy.types.Object) -> None:
    """Redraw a curved wall after a change of its layers, height, arc or neighbours."""
    body = tool.Geometry.get_body_representation(element)
    extrusion = tool.Model.get_extrusion(body) if body else None
    if not extrusion or not build_body(element, obj, extrusion.Depth * _unit()):
        warn(obj, "The curved wall could not be redrawn. Its layers may be too thick for the radius.")


def adopt_wall_layers(corner: ifcopenshell.entity_instance, wall: ifcopenshell.entity_instance) -> None:
    """Give a rounded corner the type of the wall it continues, and lay its layers in line with that wall's.
    Corners made before 2026-12-22 have no type; they get it here. A corner the user gave another type keeps it."""
    wall_type = ifcopenshell.util.element.get_type(wall)
    if wall_type is None:
        return
    if ifcopenshell.util.element.get_type(corner) is None:
        ifcopenshell.api.material.unassign_material(tool.Ifc.get(), products=[corner])
        ifcopenshell.api.type.assign_type(tool.Ifc.get(), related_objects=[corner], relating_type=wall_type)
    if ifcopenshell.util.element.get_type(corner) != wall_type:
        return
    source = ifcopenshell.util.element.get_material(wall)
    usage = ifcopenshell.util.element.get_material(corner)
    arc = arc_of(corner)
    if not (arc and source and usage and source.is_a("IfcMaterialLayerSetUsage")):
        return
    if not usage.is_a("IfcMaterialLayerSetUsage"):
        return
    along = arc.direction(0.0)
    left = _placement(corner)[:2, :2] @ np.array((-along[1], along[0]))
    same = float(left @ _placement(wall)[:2, 1]) >= 0
    usage.LayerSetDirection = "AXIS2"
    usage.DirectionSense = source.DirectionSense if same else _opposite(source.DirectionSense)
    usage.OffsetFromReferenceLine = source.OffsetFromReferenceLine * (1 if same else -1)


def _opposite(sense: str) -> str:
    return "NEGATIVE" if sense == "POSITIVE" else "POSITIVE"


def flip(element: ifcopenshell.entity_instance, obj: bpy.types.Object) -> None:
    """Turn the layers round. The wall stays where it is, and so does its reference line."""
    usage = ifcopenshell.util.element.get_material(element)
    if not usage or not usage.is_a("IfcMaterialLayerSetUsage"):
        return
    thickness = sum(layer.LayerThickness for layer in usage.ForLayerSet.MaterialLayers)
    usage.OffsetFromReferenceLine += thickness * (1 if usage.DirectionSense == "POSITIVE" else -1)
    usage.DirectionSense = _opposite(usage.DirectionSense)
    tool.Model.recreate_wall(element, obj)


def _world_ends(element) -> list[np.ndarray]:
    line = ifcopenshell.util.representation.get_reference_line(element)
    unit, matrix = _unit(), _placement(element)
    return [(matrix @ np.array((p[0] * unit, p[1] * unit, 0.0, 1.0)))[:2] for p in line]


def connect(joiner, obj1: bpy.types.Object, obj2: bpy.types.Object, at_path: bool = False) -> bool:
    """Join two walls of which at least one is curved, at their nearest ends. at_path: obj1 ends at obj2's side."""
    ifc_file = tool.Ifc.get()
    walls = [tool.Ifc.get_entity(o) for o in (obj1, obj2)]
    arcs = [arc_of(w) for w in walls]
    # the arc's own direction, not the +X order of get_reference_line
    ends = []
    for wall, arc in zip(walls, arcs):
        if arc:
            local = arc.from_flat([(0.0, 0.0), (arc.length, 0.0)])
            ends.append([(_placement(wall) @ np.array((*p, 0.0, 1.0)))[:2] for p in local])
        else:
            ends.append(_world_ends(wall))
    names = ("ATSTART", "ATEND")
    if at_path:
        if arcs[1] and not arcs[0]:
            i, point = _meet_curve(ends[0], arcs[1], _placement(walls[1]))
            if point is None:
                return False
            line = [Vector(e) for e in ends[0]]
            line[i] = Vector(point)
            _set_straight(joiner, walls[0], line)
        else:
            i = int(_distance_to_wall(ends[0][1], walls[1], arcs[1]) < _distance_to_wall(ends[0][0], walls[1], arcs[1]))
            if _distance_to_wall(ends[0][i], walls[1], arcs[1]) > 0.5:
                return False
        kinds = (names[i], "ATPATH")
    else:
        gaps = {(i, j): float(np.linalg.norm(ends[0][i] - ends[1][j])) for i in (0, 1) for j in (0, 1)}
        i, j = min(gaps, key=gaps.get)
        if gaps[i, j] > 0.05:
            return False
        kinds = (names[i], names[j])
    ifcopenshell.api.geometry.connect_path(
        ifc_file,
        relating_element=walls[0],
        related_element=walls[1],
        relating_connection=kinds[0],
        related_connection=kinds[1],
    )
    # a curved wall fits itself to its straight neighbours, so those come first
    for wall, obj in sorted(zip(walls, (obj1, obj2)), key=lambda pair: is_curved(pair[0])):
        tool.Model.recreate_wall(wall, obj)
    return True


def _set_straight(joiner, wall, line) -> None:
    to_local, unit = np.linalg.inv(_placement(wall)), _unit()
    pts = [(to_local @ np.array((p[0], p[1], 0.0, 1.0)))[:2] / unit for p in line]
    joiner.set_axis(wall, *[np.array(p, dtype=float) for p in pts])


def _distance_to_wall(point, wall, arc) -> float:
    local = (np.linalg.inv(_placement(wall)) @ np.array((*point, 0.0, 1.0)))[:2]
    if arc:
        return abs(float(arc.to_flat([local])[0][1]))
    return abs(float(local[1]))


def _meet_curve(ends, arc: ArcAxis, matrix) -> tuple[int, np.ndarray | None]:
    """Where the straight line through ends meets the arc, nearest to one of its ends: (which end, point)."""
    inverse = np.linalg.inv(matrix)
    a, b = ((inverse @ np.array((*e, 0.0, 1.0)))[:2] for e in ends)
    d = (b - a) / np.linalg.norm(b - a)
    rel = a - arc.center
    half, c = float(rel @ d), float(rel @ rel) - arc.radius**2
    if half * half < c:
        return 0, None
    best = (math.inf, 0, None)
    for t in (-half - math.sqrt(half * half - c), -half + math.sqrt(half * half - c)):
        point = a + d * t
        x = float(arc.to_flat([point])[0][0])
        if not -1e-3 <= x <= arc.length + 1e-3:
            continue
        for i, end in enumerate((a, b)):
            if (gap := float(np.linalg.norm(point - end))) < best[0]:
                best = (gap, i, (matrix @ np.array((*point, 0.0, 1.0)))[:2])
    return best[1], best[2]


# ---- layers in the 3D view and in drawings --------------------------------------------------------------------------


def _map_bmesh(bm: bmesh.types.BMesh, convert) -> None:
    if not bm.verts:
        return
    flat = convert([(v.co.x, v.co.y) for v in bm.verts])
    for vert, (x, y) in zip(bm.verts, flat):
        vert.co.x, vert.co.y = x, y


def flatten_bmesh(bm: bmesh.types.BMesh, arc: ArcAxis) -> None:
    """Straighten a mesh in the wall's own coordinates. First it is cut across at every facet: a long straight edge (a
    mitred end, a layer line) has points close enough to come out straight, or curved, again afterwards."""
    for x in arc.stations(0.0, arc.length):
        geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
        point, along = arc.from_flat([(x, 0.0)])[0], arc.direction(x)
        bmesh.ops.bisect_plane(bm, geom=geom, dist=0.0001, plane_co=(*point, 0.0), plane_no=(*along, 0.0))
    _map_bmesh(bm, arc.to_flat)


def unflatten_bmesh(bm: bmesh.types.BMesh, arc: ArcAxis) -> None:
    _map_bmesh(bm, arc.from_flat)


def curve_line(arc: ArcAxis, x0: float, x1: float, y: float) -> np.ndarray:
    """Segments (N,2,2) in the wall's own coordinates along the curve at offset y."""
    xs = np.unique(np.concatenate(([x0, x1], [x for x in arc.stations(0.0, arc.length) if x0 < x < x1])))
    pts = arc.from_flat([(x, y) for x in xs])
    return np.stack((pts[:-1], pts[1:]), axis=1)


# ---- doors and windows ----------------------------------------------------------------------------------------------


def _frame(arc: ArcAxis | None, x: float) -> Matrix:
    """The wall's coordinates at flat x: X along the wall, Y to its left."""
    if arc is None:
        return Matrix.Translation((x, 0.0, 0.0))
    (ox, oy), (dx, dy) = arc.from_flat([(x, 0.0)])[0], arc.direction(x)
    return Matrix(((dx, -dy, 0, ox), (dy, dx, 0, oy), (0, 0, 1, 0), (0, 0, 0, 1)))


def _rigid(matrix: Matrix) -> Matrix:
    loc, rot, _ = matrix.decompose()
    return Matrix.LocRotScale(loc, rot, None)


def _local_centre(obj: bpy.types.Object) -> Vector:
    from bonsai.bim.module.window_trim import karm_box

    return sum(karm_box.local_corners(obj), Vector()) / 8


def _flat(arc: ArcAxis | None, point: Vector) -> tuple[float, float]:
    return tuple(float(v) for v in arc.to_flat([(point.x, point.y)])[0]) if arc else (point.x, point.y)


def _facing(arc: ArcAxis, x: float, local: Matrix) -> float:
    """0 or pi: how a filling is turned, whichever is nearer to its present direction."""
    along = arc.direction(x)
    return 0.0 if local.col[0].x * along[0] + local.col[0].y * along[1] >= 0 else math.pi


def _stand(arc: ArcAxis, x: float, y: float, z: float, turn: float, centre: Vector) -> Matrix:
    """Local matrix of a filling whose middle is at flat x and whose own y = 0 plane is at offset y there."""
    return (
        _frame(arc, x)
        @ Matrix.Translation((0.0, y, z))
        @ Matrix.Rotation(turn, 4, "Z")
        @ Matrix.Translation((-centre.x, 0.0, 0.0))
    )


def aimed_matrix(wall_obj: bpy.types.Object, point: Vector, width_centre: Vector) -> Matrix | None:
    """World matrix for a door or window placed at a point on a curved wall, standing in the nearer face and with
    its first side at the point, as in a straight wall. None if the wall is not curved."""
    element = tool.Ifc.get_entity(wall_obj)
    arc = arc_of(element)
    if arc is None:
        return None
    wall = _rigid(wall_obj.matrix_world)
    x, y = _flat(arc, wall.inverted() @ point)
    base, side = faces_y(element)
    at_base = abs(y - base) <= abs(y - side)
    x += width_centre.x if at_base else -width_centre.x
    half = min(abs(width_centre.x), arc.length / 2)
    x = min(max(x, half), arc.length - half)
    return wall @ _stand(arc, x, base if at_base else side, 0.0, 0.0 if at_base else math.pi, width_centre)


def distances(wall_obj: bpy.types.Object, matrix: Matrix, centre: Vector) -> tuple[float, float] | None:
    """How far a door or window stands from both ends, along the reference line."""
    arc = arc_of(tool.Ifc.get_entity(wall_obj))
    if arc is None:
        return None
    x, _ = _flat(arc, _rigid(wall_obj.matrix_world).inverted() @ (matrix @ centre))
    return x - centre.x, arc.length - x - centre.x


def follow_curve(obj: bpy.types.Object, wall_obj: bpy.types.Object, previous: Matrix | None) -> str | None:
    """After a door or window was moved by hand in a curved wall: put it back into the wall at its new place, turned
    along the curve. Returns None, "flipped", or "left" when it was moved out of the wall (nothing is changed then)."""
    element = tool.Ifc.get_entity(wall_obj)
    arc = arc_of(element)
    wall = _rigid(wall_obj.matrix_world)
    centre = _local_centre(obj)
    local = wall.inverted() @ _rigid(obj.matrix_world)
    x, y = _flat(arc, local @ centre)
    ys = faces_y(element)
    if not (0.0 <= x <= arc.length) or not (min(ys) - 0.5 <= y <= max(ys) + 0.5):
        return "left"
    turn, turned = _facing(arc, x, local), False
    if previous is not None:
        before = wall.inverted() @ previous
        x0, y = _flat(arc, before @ centre)
        turned = _facing(arc, x0, before) != turn
    half = min(abs(obj.dimensions.x) / 2, arc.length / 2)
    x = min(max(x, half), arc.length - half)
    # y is where the middle of the frame is; _stand wants the filling's own y = 0
    y -= centre.y * (1 if turn == 0.0 else -1)
    scale = Matrix.Diagonal(obj.matrix_world.to_scale()).to_4x4()
    obj.matrix_world = wall @ _stand(arc, x, y, local.translation.z, turn, centre) @ scale
    return "flipped" if turned else None


def measure_inset(obj: bpy.types.Object, wall_obj: bpy.types.Object, frame_y: float | None) -> float | None:
    """Inset (see fill_inset) in a curved wall: from the face at the middle of the door or window to its frame.
    frame_y: the frame's front in the filling's own coordinates, or None for its outermost geometry."""
    from bonsai.bim.module.window_trim import karm_box

    element = tool.Ifc.get_entity(wall_obj)
    arc = arc_of(element)
    local = _rigid(wall_obj.matrix_world).inverted() @ obj.matrix_world
    x, _ = _flat(arc, local @ _local_centre(obj))
    in_wall = _frame(arc, x).inverted() @ local
    facing = (in_wall.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized().y
    if abs(facing) < math.cos(math.radians(30)):
        return None
    side = 1.0 if facing > 0 else -1.0
    if frame_y is not None:
        front = side * (in_wall @ Vector((_local_centre(obj).x, frame_y, 0.0))).y
    else:
        front = max(side * (in_wall @ c).y for c in karm_box.local_corners(obj))
    return max(side * y for y in faces_y(element)) - front


def flipped_matrix(obj: bpy.types.Object, wall_obj: bpy.types.Object) -> Matrix | None:
    """World matrix of a door or window turned to the other side of a curved wall; None for a straight wall."""
    element = tool.Ifc.get_entity(wall_obj)
    arc = arc_of(element)
    if arc is None:
        return None
    wall = _rigid(wall_obj.matrix_world)
    local = wall.inverted() @ obj.matrix_world
    x, _ = _flat(arc, local @ _local_centre(obj))
    middle = _frame(arc, x) @ Matrix.Translation((0.0, sum(faces_y(element)) / 2, 0.0))
    return wall @ middle @ Matrix.Rotation(math.pi, 4, "Z") @ middle.inverted() @ local


class KeepFillings:
    """Around a change of a wall's curve: its openings, doors and windows keep their place along the wall."""

    def __init__(self, element: ifcopenshell.entity_instance, obj: bpy.types.Object):
        self.element, self.obj = element, obj

    def _state(self) -> tuple[ArcAxis | None, float, Matrix, Matrix]:
        """Arc, length, the wall's placement and where the reference line starts in it."""
        arc, wall = arc_of(self.element), Matrix(_placement(self.element).tolist())
        if arc:
            return arc, arc.length, wall, Matrix()
        p1, p2 = (p * _unit() for p in ifcopenshell.util.representation.get_reference_line(self.element))
        return None, float(p2[0] - p1[0]), wall, Matrix.Translation((float(p1[0]), float(p1[1]), 0.0))

    def __enter__(self):
        self.arc, self.length, self.wall, start = self._state()
        to_line = start.inverted()
        self.items = []
        for rel in self.element.HasOpenings or ():
            opening = rel.RelatedOpeningElement
            world = Matrix(_placement(opening).tolist())
            fillings = [tool.Ifc.get_object(r.RelatedBuildingElement) for r in opening.HasFillings or ()]
            fillings = [o for o in fillings if o]
            # objects are measured from the wall's object, IFC placements from its IFC placement: with a false origin
            # the two differ
            to_wall = to_line @ _rigid(self.obj.matrix_world).inverted()
            if fillings:
                x, _ = _flat(self.arc, to_wall @ (fillings[0].matrix_world @ _local_centre(fillings[0])))
            else:
                x, _ = _flat(self.arc, to_line @ self.wall.inverted() @ world.translation)
            back = _frame(self.arc, x).inverted()
            local = [(o, back @ to_wall @ o.matrix_world) for o in fillings]
            self.items.append((opening, back @ to_line @ self.wall.inverted() @ world, local, x))
        return self

    def __exit__(self, *error):
        if error[0] is not None:
            return
        arc, length, wall, start = self._state()
        for opening, local, fillings, x in self.items:
            frame = start @ _frame(arc, x * length / self.length if self.length else x)
            ifcopenshell.api.geometry.edit_object_placement(
                tool.Ifc.get(), product=opening, matrix=np.array(wall @ frame @ local), should_transform_children=False
            )
            for obj, filling_local in fillings:
                obj.matrix_world = _rigid(self.obj.matrix_world) @ frame @ filling_local
                bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
