# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2024 Bruno Perdigão <contact@brunopo.com>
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
"""Snap Setup 2: the fork's snapping for PolylineOperator-based tools (walls, slabs, profiles,
measure...), kept out of upstream's polyline.py so merges never conflict. PolylineOperator inherits
these methods.

Object snapping (Ctrl switches it on and off, fork_snap_switch.py) uses one clip-aware scene ray (tool.Raycast.visible_ray_cast) and checks the
hit face's vertices, midpoints, perpendicular feet and edges in screen space. When no corner is right under
the pointer, a ring of rays around it finds corners of neighbouring objects and outlines just missed. Upstream's
tool.Snap.detect_snapping_points is only asked for planes, axes, polylines and measure points (an
empty object list).
"""

import functools
import math
import time
import traceback

import bpy
import bpy_extras.view3d_utils
import numpy as np
from mathutils import Vector

import bonsai
import bonsai.tool as tool
from bonsai.bim.module.model import (
    fork_cut_snaps,
    fork_direction_lock,
    fork_grid_snap,
    fork_snap_choice,
    fork_snap_switch,
    fork_space_ends,
    fork_start_from,
)
from bonsai.bim.module.model.decorator import PolylineDecorator


def _guard_modal(modal_step):
    """diana-bonsai-fork audit 2026-12-15: wraps a polyline tool's _modal (the step that
    IfcStore.execute_ifc_operator runs). If a step raises, the tool cleans up after itself (timer,
    decorators, status text) and ends as CANCELLED instead of crashing. Upstream's except branch leaves
    the IFC transaction open and modal_in_progress set when any step but the first raises, so every
    later IFC operator in the session would record no IFC undo history. Returning CANCELLED lets
    execute_ifc_operator close the transaction and push an undo step the normal way."""

    @functools.wraps(modal_step)
    def guarded(self, context, event):
        event = fork_space_ends.read(self, event)
        if event.type in ENDS:  # one that was pressed before the tool started, in a list or a menu, does not end it
            if event.value == "PRESS":
                self._fork_ended_by = event.type
            elif event.value == "RELEASE" and getattr(self, "_fork_ended_by", None) != event.type:
                return {"RUNNING_MODAL"}
        try:
            if fork_start_from.read(self, event):
                return {"RUNNING_MODAL"}
            return modal_step(self, context, event)
        except Exception:
            bonsai.last_error = traceback.format_exc()
            traceback.print_exc()
            try:
                self.cleanup(context)
            except Exception:
                traceback.print_exc()
            self.report({"ERROR"}, "The tool stopped after an internal error (details in the console).")
            return {"CANCELLED"}

    guarded._fork_guarded = True
    return guarded


STARTS_TYPING = {"D", "A", "TAB", "ZERO", "ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE"}
STARTS_TYPING |= {f"NUMPAD_{n}" for n in range(10)}
ENDS = {"RET", "NUMPAD_ENTER", "RIGHTMOUSE"}
RING_RADIUS = 12  # px, how far beside the pointer other objects are looked for
RING = [Vector((math.cos(math.radians(a)), math.sin(math.radians(a)))) * RING_RADIUS for a in range(0, 360, 45)]
SLOW_RAY = 0.0015  # s
ON_A_CORNER = 6  # px: this close to a corner nothing better is looked for
MOST_CORNERS = 4  # how many corners are checked for being hidden behind something, each costs a ray
CLEARLY_CLOSER = 2  # px a neighbour's corner has to win by, so coinciding corners don't flicker


class ForkPolylineSnap:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        modal_step = cls.__dict__.get("_modal")
        if modal_step is not None and not getattr(modal_step, "_fork_guarded", False):
            cls._modal = _guard_modal(modal_step)
        elif modal_step is None and (step := cls.__dict__.get("modal")) is not None:  # the measuring tools
            cls.modal = functools.wraps(step)(
                lambda self, context, event: step(self, context, fork_space_ends.read(self, event))
            )

    def cancel(self, context: bpy.types.Context) -> None:
        # Blender calls cancel() when it ends a running modal itself (file load, window closed). Without
        # it the 0.1 s snap timer, the snap/preview decorators and the status text stayed behind.
        try:
            self.cleanup(context)
        except Exception:
            traceback.print_exc()

    def _set_snap_indicator(self, state: str) -> None:
        colors = {
            "idle": (0.35, 0.35, 0.35),
            "timer": (0.9, 0.8, 0.1),
            "rebuilding": (0.8, 0.2, 0.2),
            "done": (0.2, 0.8, 0.2),
        }
        if color := colors.get(state):
            bpy.context.window_manager.bonsai_snap_color = color

    # A tool that needs corners from the start (Draw a Room) sets this. What the switch was before comes back after it.
    snaps_from_the_start = False
    _switch_before = None

    def _has_switch(self) -> bool:
        return not self._use_gpu_snapping()

    def _wants_snap(self, event: bpy.types.Event) -> bool:
        return fork_snap_switch.on

    def _snapped_to_a_point(self) -> bool:
        kind = self.snapping_points[0].get("type") if self.snapping_points else None
        return kind not in {None, "Plane", "Axis", "Face"}

    def _switch_keys(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        """Ctrl switches snapping, W goes to the next point near the pointer. True when the key was for this."""
        if not self._has_switch():
            fork_snap_switch.hide(context)
            return False
        if self.snaps_from_the_start and self._switch_before is None:
            self._switch_before, fork_snap_switch.on = fork_snap_switch.on, True
        fork_snap_switch.show(context)
        if event.type not in {"TIMER", "MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self._key_since = True
        if self.tool_state.is_input_on:
            return False
        if fork_snap_switch.follow(event):
            self._choice = None
            self._do_snap(context, event)
            fork_snap_switch.redraw(context)
            return False
        if self._choice is not None and event.type in {"TIMER", "MOUSEMOVE"} and self._choice.clicked:
            self._choice = None  # the point is placed
        if self._choice is not None and event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self._choice.clicked = True
        if event.type in fork_snap_choice.KEYS and event.value == "PRESS" and self._wants_snap(event):
            if self._next_point(context, event):
                self._do_snap(context, event)  # the measuring tools show it their own way
            return True
        return False

    def _remove_snap_timer(self, context: bpy.types.Context) -> None:
        fork_snap_switch.hide(context)
        if self._switch_before is not None:
            fork_snap_switch.on, self._switch_before = self._switch_before, None
        self._drop_direction()
        if self._snap_timer is not None:
            context.window_manager.event_timer_remove(self._snap_timer)
            self._snap_timer = None
        self._set_snap_indicator("idle")

    # 100ms timer: keeps snap live when the mouse is stationary.
    # Without this, _do_snap only fires on MOUSEMOVE, so holding CTRL on a
    # wall without moving would show no snap. scene.ray_cast() is a cheap C
    # call so running it at 10Hz idle is negligible.
    def _handle_snap_timer(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        # Coalesce mouse events: Blender sends hundreds of INBETWEEN_MOUSEMOVE per second (measured
        # 2026-12-08: ~490/s, 1.9 ms each in the wall tool = 94% busy, viewport redraws starved, lag
        # growing with every long move). The next MOUSEMOVE carries the latest position anyway.
        if event.type == "INBETWEEN_MOUSEMOVE":
            return True
        if self._switch_keys(context, event):
            return True
        self._follow_shift(context, event)
        if event.type != "TIMER":
            return False
        if self.tool_state.is_input_on or self._keeps_choice(context, event):
            return True  # while a number is typed the point is where the number says, not at the pointer
        if self._wants_snap(event) and not self._is_navigating and not self._use_gpu_snapping():
            if not self._timer_may_look(context, event):
                return True
            aim = self._aim(context, event)
            self._snapped_with_ctrl = True
            self._snapped_at = aim  # so letting go of Ctrl before the click keeps this snap
            self._run_scene_ray_snap(context, event)
        elif not self._is_navigating and not self.tool_state.is_input_on and not getattr(self, "_snap_picked", False):
            # the last move was one of the skipped ones (see _snap_at_click): the marker and label catch up here
            last = getattr(self, "_snapped_at", None)
            if last and last != self._aim(context, event):
                self._do_snap(context, event)
        return True

    _rested_at = None  # where the pointer was at the last tick
    _key_since = False  # a key or button since the timer looked: an axis may be locked, a point placed

    def _timer_may_look(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        """Snapping stays on now, so the timer looks once when the pointer has come to rest, and not again until the
        pointer, the view or a key does something. In a large project one look takes 150 to 300 ms."""
        aim, before = self._aim(context, event), self._rested_at
        self._rested_at = aim
        if getattr(self, "_rays_are_slow", False) and aim != before:
            return False  # still moving: the moves themselves show the marker
        if getattr(self, "_ring_done_at", None) == aim and not self._key_since:
            return False
        self._key_since = False
        return True

    _locked_line = None  # fork_direction_lock.Line while Shift is held
    _shift_used = False  # this press of Shift has done its work: a point was placed, or the wheel turned the angle

    def _drop_direction(self) -> None:
        self._locked_line = None
        PolylineDecorator.direction_locked = False

    def _follow_shift(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        """Lock the direction while Shift is held. Letting go moves nothing until the mouse does, so a length can be
        typed or the point clicked right after."""
        if not event.shift:
            self._shift_used = False
            if self._locked_line:
                self._drop_direction()
            return
        if self._locked_line:
            if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"} or (
                self._locked_line.start != fork_direction_lock.last_point()
            ):
                self._shift_used = True
                self._drop_direction()
            return
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self._shift_used = True
        bending = (
            getattr(self, "arc_bend", None) is not None
        )  # the wall tool: the pointer sets a radius, not a direction
        if self._shift_used or self._is_navigating or self.tool_state.is_input_on or bending:
            return
        self._locked_line = fork_direction_lock.from_marker(self.tool_state)
        if self._locked_line:
            PolylineDecorator.direction_locked = True
            self._do_snap(context, event)

    def _keep_direction(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        """Move what was just snapped to onto the locked line."""
        line = self._locked_line
        if line is None or line.start != fork_direction_lock.last_point():
            return
        snap = self.snapping_points[0]
        placed = fork_direction_lock.on_line(context, event, line, snap)
        point, from_geometry = placed or (line.start + line.direction, False)
        PolylineDecorator.set_angle_axis_line(line.start + line.direction * 1000, line.start - line.direction * 1000)
        kind, obj = ("Mix", snap.get("object")) if from_geometry else ("Axis", None)
        if from_geometry:
            tool.Snap.update_snapping_ref(snap["point"], snap["type"])
        else:
            tool.Snap.clear_snapping_ref()
        self.snapping_points = [{"point": point, "type": kind, "object": obj, "group": "Axis", "distance": 0}]
        tool.Snap.update_snapping_point(point, kind, obj)

    # Plane + axis intersection only — no object raycasting.
    def _run_plane_snap(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        detected_snaps = tool.Snap.detect_snapping_points(context, event, [], self.tool_state)
        # in a drawing the outlines of what is cut come along, whatever objects one asks for
        if self._wants_snap(event):
            detected_snaps = fork_cut_snaps.best(context, event, detected_snaps, None)
        else:
            detected_snaps = [snap for snap in detected_snaps if snap["group"] not in {"Object", "Wireframe"}]
        self.snapping_points = tool.Snap.select_snapping_points(context, event, self.tool_state, detected_snaps)
        self._onto_the_paper(context)
        self._update_distance_and_angle(context, event)
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()

    def _ring_hits(self, context, depsgraph, cursor_2d: Vector) -> list[tuple]:
        """(pixels from the pointer, hit) for each different face around the pointer, nearest first."""
        out, seen = [], set()
        for offset in RING:
            origin, _, direction = tool.Raycast.get_viewport_ray_data(context, tuple(cursor_2d + offset))
            hit = tool.Raycast.visible_ray_cast(context, depsgraph, Vector(origin), Vector(direction))
            if not hit[0]:
                continue
            key = (hit[4].name_full, hit[3], tuple(round(v, 4) for v in hit[5].translation))
            if key not in seen:
                seen.add(key)
                out.append((offset.length, hit))
        return out

    @staticmethod
    def _is_in_view(context, depsgraph, point: Vector, screen: Vector) -> bool:
        """Nothing stands in front of the point (a neighbour's corner may be hidden behind the object pointed at)."""
        origin, _, direction = tool.Raycast.get_viewport_ray_data(context, tuple(screen))
        origin = Vector(origin)
        hit = tool.Raycast.visible_ray_cast(context, depsgraph, origin, Vector(direction))
        if not hit[0]:
            return tool.Raycast.point_is_visible_in_clipping_plane(point)
        distance = (point - origin).length
        return (hit[1] - origin).length >= distance - max(0.005, distance * 0.001)

    def _closer_corner(self, context, depsgraph, hits: list[tuple], cursor_2d: Vector, limit: float):
        """The corner nearest the pointer among the faces hit around it: (px, point, hit), or None."""
        found = []
        for _, hit in hits:
            _, _, _, face_index, obj, matrix = hit
            mesh = obj.evaluated_get(depsgraph).data
            if not isinstance(mesh, bpy.types.Mesh) or not (0 <= face_index < len(mesh.polygons)):
                continue
            for vi in mesh.polygons[face_index].vertices:
                point = matrix @ mesh.vertices[vi].co
                screen = bpy_extras.view3d_utils.location_3d_to_region_2d(context.region, context.region_data, point)
                if screen and (d := (screen - cursor_2d).length) < limit:
                    found.append((d, point, hit, screen))
        tried = set()  # neighbouring faces share corners; every check costs a ray, so only the nearest few
        for d, point, hit, screen in sorted(found, key=lambda f: f[0]):
            place = tuple(round(v, 4) for v in point)
            if place in tried:
                continue
            if len(tried) == MOST_CORNERS:
                break
            tried.add(place)
            if self._is_in_view(context, depsgraph, point, screen):
                return d, point, hit
        return None

    # Object snap via Blender's C-level scene BVH (context.scene.ray_cast).
    # One ray gives the hit face; we check the face's vertices, midpoints, and
    # edges in screen space. Replaces a custom Python BVH pipeline that needed
    # a background thread and per-frame bbox rebuilds.
    # Priority: vertex (30px) > midpoint (20px) > edge sliding (15px).
    def _run_scene_ray_snap(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        if self._keeps_choice(context, event):
            return
        origin, _, direction = tool.Raycast.get_viewport_ray_data(context, (event.mouse_region_x, event.mouse_region_y))
        depsgraph = context.evaluated_depsgraph_get()
        started = time.perf_counter()
        hit, location, face_normal, face_index, obj, matrix = tool.Raycast.visible_ray_cast(
            context, depsgraph, origin, direction
        )
        # In a very large model one ray takes milliseconds. The rays around the pointer then wait until it rests
        # (the timer) or clicks, or the marker would lag behind the mouse.
        self._rays_are_slow = time.perf_counter() - started > SLOW_RAY
        may_look_around = not self._rays_are_slow or event.type not in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}
        self._ring_done_at = self._aim(context, event) if may_look_around else None

        cursor_2d = Vector((event.mouse_region_x, event.mouse_region_y))
        ring = None
        grid = fork_grid_snap.nearest(context, cursor_2d)
        just_outside = not hit
        if just_outside:  # beside an outline: use the face next to the pointer
            ring = self._ring_hits(context, depsgraph, cursor_2d) if may_look_around else []
            if not ring:
                self._snap_to_grid(context, event, grid)
                return
            nearest = self._closer_corner(context, depsgraph, ring, cursor_2d, 30)
            hit, location, face_normal, face_index, obj, matrix = nearest[2] if nearest else ring[0][1]

        # diana-bonsai-fork audit 2026-12-15: the scene ray also hits text and filled/extruded curves
        # (DXF underlays, labels); their evaluated data has no polygons. Snap to the hit point on them.
        eval_mesh = obj.evaluated_get(depsgraph).data
        if not isinstance(eval_mesh, bpy.types.Mesh) or not (0 <= face_index < len(eval_mesh.polygons)):
            if just_outside or grid:
                self._snap_to_grid(context, event, grid)
                return
            self._finish_object_snap(context, event, obj, location, "Face", 9, face_index, face_normal.normalized())
            return
        face = eval_mesh.polygons[face_index]
        world_verts = [matrix @ eval_mesh.vertices[vi].co for vi in face.vertices]
        face_vert_indices = list(face.vertices)
        face_normal_world = (matrix.to_3x3() @ face.normal).normalized()

        region = context.region
        rv3d = context.region_data
        n = len(world_verts)
        # Snap Target toggles (snap menu): skip a phase that is switched off, so the next one can still
        # snap on this face instead of the whole object snap being filtered away afterwards.
        targets = tool.Snap.get_snap_props()

        # Three-phase priority: vertices beat midpoints beat edge-sliding.
        # Larger threshold on vertices makes them "stickier" — intentional.
        best_3d = None
        best_type = "Face"
        best_dist = 9
        best_edge_verts = None
        v_threshold = 30
        best_v_dist = v_threshold
        for v in world_verts if targets.vertex else ():
            v2d = bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, v)
            if v2d and (d := (v2d - cursor_2d).length) < best_v_dist:
                best_v_dist, best_3d, best_type, best_dist = d, v.copy(), "Vertex", d

        # A corner of the object next to this one can be closer to the pointer than this face's own.
        if may_look_around and targets.vertex and best_v_dist > ON_A_CORNER:
            if ring is None:
                ring = self._ring_hits(context, depsgraph, cursor_2d)
            closer = self._closer_corner(context, depsgraph, ring, cursor_2d, best_v_dist - CLEARLY_CLOSER)
            if closer:
                best_dist, best_3d, (_, _, face_normal_world, face_index, obj, _) = closer
                best_type = "Vertex"

        # Phase 2 — midpoints: only if no vertex found. Labelled "Edge Center" (Snap Target toggle,
        # midpoint marker); select_snapping_points still weights them like vertices.
        if best_3d is None and targets.edge_center:
            best_m_dist = 20
            for i in range(n):
                v1, v2 = world_verts[i], world_verts[(i + 1) % n]
                mid = v1.lerp(v2, 0.5)
                m2d = bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, mid)
                if m2d and (d := (m2d - cursor_2d).length) < best_m_dist:
                    best_m_dist, best_3d, best_type, best_dist = d, mid, "Edge Center", d
                    best_edge_verts = (v1.copy(), v2.copy())

        # Phases 2.5 and 2.6 both need last_pt — extract once.
        if best_3d is None and targets.perpendicular:
            polyline_props = tool.Model.get_polyline_props()
            try:
                last_pt_prop = polyline_props.insertion_polyline[0].polyline_points[-1]
                last_pt = Vector((last_pt_prop.x, last_pt_prop.y, last_pt_prop.z))
            except (IndexError, AttributeError):
                last_pt = None

            # Phase 2.5 — face-normal XY: fires when the XY design line is parallel to the
            # XY face normal. Self-gating: snap_pt drifts from the cursor as the angle drifts.
            # Skips horizontal faces (floor/ceiling) — XY normal is near-zero there.
            if last_pt is not None:
                normal_xy = Vector((face_normal.x, face_normal.y))
                normal_xy_len = normal_xy.length
                if normal_xy_len > 1e-6:
                    normal_xy /= normal_xy_len
                    t = (location.x - last_pt.x) * normal_xy.x + (location.y - last_pt.y) * normal_xy.y
                    snap_pt = Vector((last_pt.x + t * normal_xy.x, last_pt.y + t * normal_xy.y, last_pt.z))
                    snap_pt_screen = Vector((snap_pt.x, snap_pt.y, location.z))
                    p2d = bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, snap_pt_screen)
                    if p2d and (d := (p2d - cursor_2d).length) < 35:
                        best_3d, best_type, best_dist = snap_pt, "Perpendicular", d
                        best_edge_verts = None

            # Phase 2.6 — edge XY perpendicularity: fires when the XY design line is
            # perpendicular to an edge's XY projection. Catches the top-down case (hovering
            # over the top face of a wall) and sloped surfaces where Phase 2.5 is skipped.
            # Needs an explicit angular threshold because the foot position is fixed regardless
            # of cursor position — unlike Phase 2.5 which is self-gating.
            if best_3d is None and last_pt is not None:
                design_xy = Vector((location.x - last_pt.x, location.y - last_pt.y))
                design_xy_len = design_xy.length
                if design_xy_len > 1e-6:
                    design_xy_norm = design_xy / design_xy_len
                    best_perp_dist = 35
                    seam_lookup = None
                    for i in range(n):
                        v1, v2 = world_verts[i], world_verts[(i + 1) % n]
                        edge_xy = Vector((v2.x - v1.x, v2.y - v1.y))
                        edge_xy_len = edge_xy.length
                        if edge_xy_len < 1e-6:
                            continue
                        edge_xy_norm = edge_xy / edge_xy_len
                        if abs(design_xy_norm.dot(edge_xy_norm)) > 0.2:  # within ~12° of perpendicular
                            continue
                        # Skip tessellation seams: edges shared with a coplanar face are not
                        # real geometry edges. Only check adjacency after the angular gate
                        # so this scan runs rarely.
                        vi, vj = face_vert_indices[i], face_vert_indices[(i + 1) % n]
                        if seam_lookup is None:
                            seam_lookup = _CornerLookup(eval_mesh)
                        poly_i = seam_lookup.first_other_face_with_edge(vi, vj, face_index)
                        if poly_i is not None:
                            adj_normal = (matrix.to_3x3() @ eval_mesh.polygons[poly_i].normal).normalized()
                            if face_normal_world.dot(adj_normal) > 0.99:
                                continue
                        v1_2d = Vector((v1.x, v1.y))
                        last_pt_2d = Vector((last_pt.x, last_pt.y))
                        t_perp = (last_pt_2d - v1_2d).dot(edge_xy) / (edge_xy_len * edge_xy_len)
                        if not (0.0 <= t_perp <= 1.0):
                            continue
                        foot_xy = v1_2d + t_perp * edge_xy
                        snap_pt = Vector((foot_xy.x, foot_xy.y, last_pt.z))
                        snap_pt_screen = Vector((snap_pt.x, snap_pt.y, location.z))
                        p2d = bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, snap_pt_screen)
                        if p2d and (d := (p2d - cursor_2d).length) < best_perp_dist:
                            best_perp_dist = d
                            best_3d, best_type, best_dist = snap_pt, "Perpendicular", d
                            best_edge_verts = (v1.copy(), v2.copy())

        # Phase 3 — edge sliding: only if no vertex or midpoint found.
        if best_3d is None and targets.edge:
            best_e_dist = 15
            for i in range(n):
                v1, v2 = world_verts[i], world_verts[(i + 1) % n]
                p1 = bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, v1)
                p2 = bpy_extras.view3d_utils.location_3d_to_region_2d(region, rv3d, v2)
                if not p1 or not p2:
                    continue
                e2d = p2 - p1
                lensq = e2d.dot(e2d)
                if lensq < 1e-6:
                    continue
                t = max(0.0, min(1.0, (cursor_2d - p1).dot(e2d) / lensq))
                if (d := ((p1 + t * e2d) - cursor_2d).length) < best_e_dist:
                    best_e_dist, best_3d, best_type, best_dist = d, v1.lerp(v2, t), "Edge", d
                    best_edge_verts = (v1.copy(), v2.copy())

        # A wall centred on an axis has its corners a few pixels from where the axes cross: that close, the grid wins
        if grid and (
            best_3d is None
            or grid[2] == "Vertex"
            and (best_type != "Vertex" or grid[0] < max(best_dist, fork_grid_snap.SURE))
        ):
            self._snap_to_grid(context, event, grid)
            return
        if just_outside and best_3d is None:
            self._run_plane_snap(context, event)
            return

        self._finish_object_snap(
            context,
            event,
            obj,
            best_3d if best_3d is not None else location,
            best_type,
            best_dist,
            face_index,
            face_normal_world,
            best_edge_verts,
        )

    def _snap_to_grid(self, context: bpy.types.Context, event: bpy.types.Event, grid: tuple | None) -> None:
        if grid is None:
            self._run_plane_snap(context, event)
            return
        distance, point, snap_type, ends = grid
        self._finish_object_snap(context, event, None, point, snap_type, distance, None, Vector((0, 0, 1)), ends)

    def _finish_object_snap(
        self,
        context: bpy.types.Context,
        event: bpy.types.Event,
        obj: bpy.types.Object,
        point: Vector,
        snap_type: str,
        distance: float,
        face_index: int,
        normal: Vector,
        edge_verts: tuple[Vector, Vector] | None = None,
    ) -> None:
        object_snap = {
            "type": snap_type,
            "point": point,
            "object": obj,
            "group": "Object",
            "face_index": face_index,
            "distance": distance,
            "is_closest_to_camera": True,
            "normal": normal,
        }
        if snap_type == "Edge Center":
            object_snap["weight_as"] = "Vertex"
        if edge_verts is not None:
            object_snap["edge_verts"] = edge_verts

        detected_snaps = tool.Snap.detect_snapping_points(context, event, [], self.tool_state)
        detected_snaps = fork_cut_snaps.best(context, event, detected_snaps, object_snap)

        self.snapping_points = tool.Snap.select_snapping_points(context, event, self.tool_state, detected_snaps)
        self._onto_the_paper(context)
        self._update_distance_and_angle(context, event)
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()

    _choice = None  # fork_snap_choice.Choice: the point picked with W

    def _keeps_choice(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        if self._choice is None:
            return False
        if fork_snap_choice.holds(self._choice, self._aim(context, event)):
            return True
        self._choice = None
        return False

    def _next_point(self, context: bpy.types.Context, event: bpy.types.Event) -> bool:
        """W (or M): mark the next point near the pointer. False when there is none."""
        snap = fork_snap_choice.following(self, context, event)
        if snap is None:
            return False
        if self.tool_state.lock_axis or self.tool_state.axis_method in {"X", "Y", "Z"}:
            self._finish_object_snap(
                context,
                event,
                snap["object"],
                snap["point"].copy(),
                snap["type"],
                0,
                snap["face_index"],
                snap["normal"],
                snap.get("edge_verts"),
            )
            return True
        self.snapping_points = [dict(snap)]
        tool.Snap.update_snapping_point(snap["point"], snap["type"], snap["object"])
        self._onto_the_paper(context)
        self._update_distance_and_angle(context, event)
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        return True

    def _onto_the_paper(self, context: bpy.types.Context) -> None:
        """For a tool that measures (measures_on_paper), in a drawing: the point as deep as the first one, or how much
        deeper it lies would count in the length."""
        if not getattr(self, "measures_on_paper", False) or not self.snapping_points:
            return
        view, lines = context.region_data, tool.Model.get_polyline_props().insertion_polyline
        if view is None or view.view_perspective != "CAMERA" or not lines or not lines[0].polyline_points:
            return
        first, snap = lines[0].polyline_points[0], self.snapping_points[0]
        look = view.view_matrix.inverted().col[2].to_3d().normalized()
        deeper = (Vector((first.x, first.y, first.z)) - snap["point"]).dot(look)
        if abs(deeper) < 1e-6:
            return
        self.snapping_points = [{**snap, "point": snap["point"] + look * deeper}, *self.snapping_points[1:]]
        tool.Snap.update_snapping_point(self.snapping_points[0]["point"], snap["type"], snap.get("object"))

    @staticmethod
    def _aim(context: bpy.types.Context, event: bpy.types.Event) -> tuple:
        """What a snap depends on: the pointer's place and the view."""
        region_data = context.region_data
        view = tuple(value for row in region_data.perspective_matrix for value in row) if region_data else ()
        return event.mouse_region_x, event.mouse_region_y, view

    def _snap_at_click(self, context: bpy.types.Context, event: bpy.types.Event, should_round: bool) -> None:
        """Called for everything but mouse moves. A press of the left button, or of a key that starts a number (the
        length typed goes the way the pointer shows), snaps again when the pointer or the view has changed since the
        last snap (2026-12-22): the first three moves after a click or key are skipped
        (mousemove_count), and a busy Blender merges a quick move into one or two events, so the point used to land
        where the pointer was before. Nothing is done when the snap is up to date."""
        if event.value not in {"PRESS", "DOUBLE_CLICK"}:
            return
        if event.type == "M":  # the user picks another snap point: a small slip of the hand must not undo that
            self._snap_picked = True
        if event.type != "LEFTMOUSE" and event.type not in STARTS_TYPING:
            return
        if self._keeps_choice(context, event):
            return
        now, last = self._aim(context, event), getattr(self, "_snapped_at", None)
        picked = getattr(self, "_snap_picked", False)
        # Ctrl pressed just before the click, too quick for the timer: snap to the object after all
        ctrl_is_new = self._wants_snap(event) and not picked and not getattr(self, "_snapped_with_ctrl", False)
        if now == last and not ctrl_is_new:
            return
        if last and picked and now[2] == last[2]:
            if math.hypot(now[0] - last[0], now[1] - last[1]) <= RING_RADIUS:
                return
        self._requested_should_round = should_round
        self._is_navigating = False
        self._do_snap(context, event)

    # Snap on MOUSEMOVE: plane/axis always, object snap (CTRL) via scene.ray_cast.
    # MOUSEMOVE keeps it immediate and zero-cost when idle; the 100ms timer
    # (_handle_snap_timer) covers the stationary-mouse case.
    def _do_snap(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        """Snap where the pointer is now, unless the view is being turned."""
        if self._keeps_choice(context, event):
            return
        if self._is_navigating:
            current_vm = context.region_data.view_matrix.copy()
            if current_vm != self._last_navigating_vm:
                self._last_navigating_vm = current_vm
                return
            self._is_navigating = False

        self._snapped_at = self._aim(context, event)
        self._snapped_with_ctrl = self._wants_snap(event)
        self._snap_picked = False
        if self._use_gpu_snapping():
            self._run_gpu_snap(context, event)
            return

        if not self._wants_snap(event):
            self._run_plane_snap(context, event)
            return

        self._run_scene_ray_snap(context, event)

    # Fills the D/A/X/Y input fields from the snapped mouse point - the same steps as upstream's
    # handle_mouse_move. Mouse-drawn wall, slab and profile lengths (tools that pass should_round=True)
    # are rounded to the zoom-dependent increment and the angle to Blender's angle snap, but only when
    # the point is a free plane or axis point after the first click: a snap to real geometry (vertex,
    # edge, midpoint, intersection, perpendicular, face, polyline or measurement points, axis mixes) is
    # never moved, and typed values never get here (handle_mouse_move skips snapping while typing).
    # Shared by the plane, scene-ray and GPU snap paths (audit SNAP-4: the plane path used to skip it).
    def _update_distance_and_angle(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        self._keep_direction(context, event)
        snap_type = self.snapping_points[0]["type"]
        should_round = (
            getattr(self, "_requested_should_round", False)
            and snap_type in {"Plane", "Axis"}
            and self.has_polyline_points()
        )
        if should_round and snap_type == "Axis":
            # Review of SNAP-4: upstream also rounds the angle here, but that angle is measured from the
            # previous segment, so after a segment at e.g. 37 degrees a point locked to world X was turned
            # to a 5-degree step and left the axis (77 mm off over 2.2 m). On an axis only the length is
            # rounded and the direction is kept exactly.
            tool.Polyline.calculate_distance_and_angle(context, self.input_ui, self.tool_state)
            self._round_length_along_snap_direction(context)
            return
        tool.Polyline.calculate_distance_and_angle(context, self.input_ui, self.tool_state, should_round=should_round)
        if should_round:
            tool.Polyline.calculate_x_y_and_z(context, self.input_ui, self.tool_state)
            self._sync_rounded_snap_point()

    # Rounds only the distance from the last polyline point to the snapped point (never the absolute
    # coordinate, so projects far from the origin round the wall length, not the position), keeping the
    # direction. Expects calculate_distance_and_angle to have filled X/Y/Z with the unrounded point.
    def _round_length_along_snap_direction(self, context: bpy.types.Context) -> None:
        points = tool.Model.get_polyline_props().insertion_polyline[0].polyline_points
        if not points:
            return
        last = Vector((points[-1].x, points[-1].y, points[-1].z))
        z = self.input_ui.get_number_value("Z")
        if z is None or z == "":  # no Z field: the same height calculate_distance_and_angle measured with
            if not self.tool_state.use_default_container:
                z = tool.Model.get_polyline_props().snap_mouse_point[0].z
            else:
                z = tool.Root.get_default_container_elevation() if tool.Ifc.get() else 0.0
        delta = Vector((self.input_ui.get_number_value("X"), self.input_ui.get_number_value("Y"), z)) - last
        length = delta.length
        step = tool.Snap.get_increment_snap_value(context)
        if length == 0 or not step:
            return
        distance = step * round(length / step)
        point = last + delta * (distance / length)
        self.input_ui.set_value("X", point.x)
        self.input_ui.set_value("Y", point.y)
        if self.input_ui.get_number_value("Z") is not None:
            self.input_ui.set_value("Z", point.z)
        self.input_ui.set_value("D", distance)
        self._sync_rounded_snap_point()

    # Upstream ee81220aa: keep the clicked point equal to the rounded X/Y/Z shown in the input UI.
    def _sync_rounded_snap_point(self) -> None:
        snap_prop = tool.Model.get_polyline_props().snap_mouse_point[0]
        snap_prop.x = self.input_ui.get_number_value("X")
        snap_prop.y = self.input_ui.get_number_value("Y")
        z = self.input_ui.get_number_value("Z")
        if z is not None and z != "":
            snap_prop.z = z

    def _use_gpu_snapping(self) -> bool:
        # Upstream moved the toggle from BIMSnapProperties to BIMSnapGroups (2026-12 merge).
        return getattr(tool.Snap.get_snap_groups(), "use_gpu_snapping", False)

    # "Use GPU Snapping" in the snap menu switches to upstream's own snapping (GPU object detection)
    # instead of Snap Setup 2 - the same steps as upstream's PolylineOperator.handle_mouse_move. The
    # objects' screen bounding boxes are rebuilt when the view changes (upstream: after each click).
    def _run_gpu_snap(self, context: bpy.types.Context, event: bpy.types.Event) -> None:
        if not self.visible_objs:
            self.visible_objs = tool.Raycast.get_visible_objects(context)
        view_matrix = context.region_data.view_matrix.copy()
        if view_matrix != getattr(self, "_gpu_bbox_view_matrix", None):
            self._gpu_bbox_view_matrix = view_matrix
            self.objs_2d_bbox = []
            for obj in self.visible_objs:
                # Upstream's get_on_screen_2d_bounding_boxes crashes on a non-finite bounding box (seen
                # 2026-10-05: linked E-60 chunks with +/-inf vertex heights from broken source geometry).
                if not all(math.isfinite(c) for corner in obj.bound_box for c in corner):
                    continue
                if bbox_2d := tool.Raycast.get_on_screen_2d_bounding_boxes(context, obj):
                    self.objs_2d_bbox.append(bbox_2d)

        detected_snaps = tool.Snap.detect_snapping_points(context, event, self.objs_2d_bbox, self.tool_state)
        self.snapping_points = tool.Snap.select_snapping_points(context, event, self.tool_state, detected_snaps)
        self._update_distance_and_angle(context, event)
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()


class _CornerLookup:
    """Which faces use a given edge, without a Python loop over every polygon: the mesh's face corners
    read once as arrays. Linked models are big merged meshes (10k-75k faces), and the perpendicular seam
    check runs on every Ctrl mouse move (audit 2026-12-15: 8 ms on a 15k-face chunk, 500 ms on 160k).
    The arrays of the last mesh are kept (same evaluated mesh, same counts), so moving the mouse over
    one face reads them once."""

    _last: tuple = (None, None)  # (key, (corner_verts, loop_starts))

    def __init__(self, mesh: bpy.types.Mesh):
        key = (mesh.as_pointer(), len(mesh.vertices), len(mesh.polygons), len(mesh.loops))
        cached_key, arrays = _CornerLookup._last
        if cached_key != key:
            corner_verts = np.empty(len(mesh.loops), dtype=np.int32)
            if attribute := mesh.attributes.get(".corner_vert"):
                attribute.data.foreach_get("value", corner_verts)  # ~200x faster than mesh.loops
            else:
                mesh.loops.foreach_get("vertex_index", corner_verts)
            loop_starts = np.empty(len(mesh.polygons), dtype=np.int32)
            mesh.polygons.foreach_get("loop_start", loop_starts)
            arrays = (corner_verts, loop_starts)
            _CornerLookup._last = (key, arrays)
        self.corner_verts, self.loop_starts = arrays

    def _faces_with_vertex(self, vertex: int) -> set[int]:
        corners = np.flatnonzero(self.corner_verts == vertex)
        return set(np.searchsorted(self.loop_starts, corners, side="right") - 1)

    def first_other_face_with_edge(self, v1: int, v2: int, exclude: int) -> int | None:
        """Lowest-index face other than `exclude` that has both vertices (as the old full scan found)."""
        shared = (self._faces_with_vertex(v1) & self._faces_with_vertex(v2)) - {exclude}
        return int(min(shared)) if shared else None
