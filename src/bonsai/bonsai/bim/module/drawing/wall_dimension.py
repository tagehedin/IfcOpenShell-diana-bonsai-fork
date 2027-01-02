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

# This file was generated with the assistance of an AI coding tool.
"""Dimensions to wall faces (diana-bonsai-fork, Martin 2026-12-11: "måtten pekar inte på väggytor").

A dimension chain in a plan gets its points from the model, not from where the user clicked: every wall face
(the outline of the cut walls, so also the jambs of door and window openings) that stands square to the chain
and beside it is a point, as Revit/ArchiCAD dimension "entire walls". The chain keeps its line and its extent
(+ a little), and only the nearest walls beside it count, so the walls behind are not measured too.

"Dimension to Walls" (bim.dimension_to_walls) does it for the selected DIMENSION annotations of the active plan.
"""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import numpy as np
import shapely
from mathutils import Vector

import bonsai.tool as tool

SQUARE = 0.2  # |cos| between a face and the chain direction: a face counts if within ~78-102 degrees
EXTEND = 0.06  # m: the chain's ends may move this far out to the face they meant
REACH = 6.0  # m: a wall farther than this beside the chain is not measured (facade chains stand far out)
BAND = 0.25  # m: walls up to this much farther than the nearest one count (one wall's two faces, a jamb)
MERGE = 0.015  # m: faces closer than this are one point (walls joined 10-13 mm off each other)


def _section(co: np.ndarray, tris: np.ndarray, point: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """(N, 2, 3) segments where a closed triangle mesh crosses the plane."""
    d = (co - point) @ normal
    t = tris[np.abs(np.sign(d[tris]).sum(axis=1)) < 3]  # triangles that touch both sides
    if not len(t):
        return np.zeros((0, 2, 3))
    out = []
    for tri in t:
        pts = []
        for i, j in ((0, 1), (1, 2), (2, 0)):
            di, dj = d[tri[i]], d[tri[j]]
            if (di > 0) != (dj > 0):
                pts.append(co[tri[i]] + (co[tri[j]] - co[tri[i]]) * (di / (di - dj)))
        if len(pts) == 2:
            out.append(pts)
    return np.array(out).reshape(-1, 2, 3)


def wall_faces(camera: bpy.types.Object) -> np.ndarray:
    """(N, 2, 2) world XY segments: the outline of all walls where the plan's cut plane crosses them, taken
    from each wall's own (closed) mesh and joined into one mass, so the layer lines inside a wall and the joins
    between walls are not faces. Door and window openings are holes in the wall meshes, so their jambs are."""
    from bonsai.bim.module.cad2 import drawing_view as dv

    point, normal = (np.asarray(v, float) for v in dv.cut_plane(camera))
    depsgraph = bpy.context.evaluated_depsgraph_get()
    polys = []
    for element in tool.Ifc.get().by_type("IfcWall"):
        obj = tool.Ifc.get_object(element)
        if not obj or obj.type != "MESH" or not obj.visible_get():
            continue
        mesh = obj.evaluated_get(depsgraph).data
        if not len(mesh.polygons):
            continue
        mesh.calc_loop_triangles()
        co = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        m = np.array(obj.matrix_world)
        co = co @ m[:3, :3].T + m[:3, 3]
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("vertices", tris)
        seg = _section(co, tris.reshape(-1, 3), point, normal)
        if not len(seg):
            continue
        lines = shapely.set_precision(shapely.linestrings(seg[:, :, :2]), 1e-6)
        polys.extend(shapely.make_valid(g) for g in shapely.polygonize(lines).geoms)
    if not polys:
        return np.zeros((0, 2, 2))
    mass = shapely.unary_union([p.buffer(2e-4) for p in polys]).buffer(-2e-4)
    out = []
    for g in getattr(mass, "geoms", [mass]):
        if g.geom_type != "Polygon":
            continue
        for ring in (g.exterior, *g.interiors):
            c = np.asarray(ring.coords)
            out.extend(zip(c[:-1], c[1:]))
    faces = np.array(out, dtype=float).reshape(-1, 2, 2)
    return faces[np.linalg.norm(faces[:, 1] - faces[:, 0], axis=1) > 1e-4]


def chain_stations(faces: np.ndarray, a, b, hint: list[float] | None = None) -> list[float]:
    """Distances along a->b (world XY) of the wall faces this chain measures.

    Beside a chain there can be several walls (a hall chain stands between the wardrobe wall and the WC wall).
    The faces are grouped by their distance beside the chain; without a hint the nearest group on each side is
    measured. With a hint (the chain's present points, distances along a->b) the group whose faces match those
    points best is measured: the user placed the chain at those faces, roughly."""
    a, b = np.asarray(a, float)[:2], np.asarray(b, float)[:2]
    length = np.linalg.norm(b - a)
    if length < 1e-6 or not len(faces):
        return []
    u = (b - a) / length
    n = np.array((-u[1], u[0]))
    d = faces[:, 1] - faces[:, 0]
    du = d / np.linalg.norm(d, axis=1)[:, None]
    p, q = faces[:, 0] - a, faces[:, 1] - a
    along = (p @ u + q @ u) / 2
    sp, sq = p @ n, q @ n
    crossing = sp * sq <= 0
    gap = np.where(crossing, 0.0, np.minimum(np.abs(sp), np.abs(sq)))  # sideways distance to the chain line
    side = np.where(crossing, 0, np.sign(np.where(np.abs(sp) < np.abs(sq), sp, sq)))
    ok = (np.abs(du @ u) < SQUARE) & (along > -EXTEND) & (along < length + EXTEND) & (gap <= REACH)
    if not ok.any():
        return []

    def merged(values):
        out = []
        for v in sorted(values):
            if not out or v - out[-1] > MERGE:
                out.append(float(v))
        return out

    # groups: per side, faces within BAND of each other in distance (one wall: its faces and jambs)
    groups = []
    for s in (-1, 1):
        idx = np.flatnonzero(ok & ((side == s) | crossing))
        idx = idx[np.argsort(gap[idx])]
        while len(idx):
            g0 = gap[idx[0]]
            take = idx[gap[idx] <= g0 + BAND]
            groups.append((s, g0, take))
            idx = idx[gap[idx] > g0 + BAND]
    if not hint:
        nearest = {}
        for s, g0, take in groups:
            nearest.setdefault(s, take)
        return merged(np.concatenate([along[t] for t in nearest.values()]))
    hint = np.asarray(hint, float)

    def matches(take):
        st = np.array(merged(along[take]))
        hit_st = np.abs(st[:, None] - hint[None, :]).min(axis=1) < 0.04  # stations at a point of the chain
        hit_hint = np.abs(hint[:, None] - st[None, :]).min(axis=1) < 0.04  # points of the chain at a station
        return hit_st, hit_hint

    # the walls the chain measures: greedily the groups that explain most of its points, each one only if at
    # least half of its faces are at a point of the chain (a wall measured, not one that happens to be near)
    covered = np.zeros(len(hint), bool)
    chosen = []
    for _ in range(len(groups)):
        best, gain = None, 0
        for g in groups:
            if any(g is c for c in chosen):
                continue
            hit_st, hit_hint = matches(g[2])
            new_hits = int((hit_hint & ~covered).sum())
            if hit_st.sum() * 2 >= len(hit_st) and (new_hits, -g[1]) > (gain, -(best[1] if best else 0)):
                best, gain = g, new_hits
        if best is None or gain == 0:
            break
        chosen.append(best)
        covered |= matches(best[2])[1]
    if covered.sum() < 2:
        return []
    best = (None, None, np.concatenate([g[2] for g in chosen]))

    # walls the chain line runs into (a chain usually starts or ends at one) count too, where the chain had a
    # point at them
    through = np.flatnonzero(ok & (gap < 0.02))
    through = through[np.abs(hint[None, :] - along[through][:, None]).min(axis=1) < 0.04]
    return merged(np.concatenate((along[best[2]], along[through])))


def set_chain(obj: bpy.types.Object, a, u, stations: list[float], z: float) -> None:
    """Rewrite a DIMENSION curve as one polyline through the stations and save it to IFC."""
    inv = obj.matrix_world.inverted()
    curve = obj.data
    curve.splines.clear()
    spline = curve.splines.new("POLY")
    spline.points.add(len(stations) - 1)
    for point, s in zip(spline.points, stations):
        w = a + u * s
        lc = inv @ Vector((w[0], w[1], z))
        point.co = (lc.x, lc.y, lc.z, 1.0)
    tool.Geometry.run_geometry_update_representation(obj=obj)


def dimension_to_walls(objs: list[bpy.types.Object], camera: bpy.types.Object, faces=None) -> tuple[int, int]:
    """Give each DIMENSION object its points from the wall faces. Returns (changed, skipped)."""
    faces = wall_faces(camera) if faces is None else faces
    changed = skipped = 0
    for obj in objs:
        if len(obj.data.splines) != 1:
            # Several chains in one dimension: they would be merged into one chain along a wrong direction.
            skipped += 1
            continue
        pts = [obj.matrix_world @ p.co.to_3d() for sp in obj.data.splines for p in sp.points]
        if len(pts) < 2:
            skipped += 1
            continue
        a = np.array(pts[0][:2])
        u = np.array(pts[-1][:2]) - a
        if np.linalg.norm(u) < 1e-6:
            skipped += 1
            continue
        u /= np.linalg.norm(u)
        al = [float((np.array(p[:2]) - a) @ u) for p in pts]
        lo, hi = min(al), max(al)
        start = a + u * lo
        stations = chain_stations(faces, start, a + u * hi, hint=[x - lo for x in al])
        if len(stations) < 2:
            skipped += 1
            continue
        set_chain(obj, start, u, stations, float(np.mean([p[2] for p in pts])))
        changed += 1
    return changed, skipped


class DimensionToWalls(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.dimension_to_walls"
    bl_label = "Dimension to Walls"
    bl_description = (
        "Give the selected dimensions their points from the model: every wall face beside the dimension line "
        "(also door and window jambs), as the plan's cut shows them"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not (tool.Ifc.get() and context.scene.camera):
            cls.poll_message_set("Activate a plan drawing first")
            return False
        return True

    def _execute(self, context):
        objs = [
            o
            for o in context.selected_objects
            if o.type == "CURVE"
            and (e := tool.Ifc.get_entity(o))
            and e.is_a("IfcAnnotation")
            and ifcopenshell.util.element.get_predefined_type(e) == "DIMENSION"
        ]
        if not objs:
            self.report({"WARNING"}, "Select one or more dimensions")
            return {"CANCELLED"}
        multi = [o for o in objs if len(o.data.splines) > 1]
        objs = [o for o in objs if o not in multi]
        changed, skipped = dimension_to_walls(objs, context.scene.camera) if objs else (0, 0)
        message = f"{changed} dimensions set to wall faces" + (f", {skipped} without walls" if skipped else "")
        if multi:
            message += f", {len(multi)} left unchanged (more than one chain in one dimension: {multi[0].name})"
        self.report({"WARNING"} if multi else {"INFO"}, message)


def draw_button(self, context):
    obj = context.active_object
    e = obj and tool.Ifc.get_entity(obj)
    if e and e.is_a("IfcAnnotation") and ifcopenshell.util.element.get_predefined_type(e) == "DIMENSION":
        self.layout.operator("bim.dimension_to_walls", icon="SNAP_EDGE")


def register():
    bpy.utils.register_class(DimensionToWalls)
    bpy.types.VIEW3D_MT_object_context_menu.append(draw_button)


def unregister():
    bpy.types.VIEW3D_MT_object_context_menu.remove(draw_button)
    bpy.utils.unregister_class(DimensionToWalls)
