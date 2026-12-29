# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2022 Cyril Waechter <cyril@biminsight.ch>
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
"""Fork additions to Bonsai's tool.Raycast, kept out of upstream's tool/raycast.py so merges never
conflict. bim/module/fork_overrides installs them onto tool.Raycast at startup, so callers use
tool.Raycast.visible_ray_cast etc. as if they were defined there.

- ADDITIONS: methods upstream doesn't have. Never overwrite an upstream method of the same name.
- OVERRIDES: our versions of upstream methods, each with the fingerprint of the upstream version it
  was written against. If a merge changes that upstream method, ours is NOT installed and a warning
  is printed - review the override against upstream's new code, then update the fingerprint.
"""

import math
import time
from typing import Union

import bpy
import ifcopenshell.util.unit
import mathutils
import numpy as np
from mathutils import Vector

import bonsai.tool as tool

# Module-level (not class attributes): fork_overrides installs only the listed methods onto tool.Raycast.
_LINK_OFFSET_CACHE: dict = {}  # .ifc.cache.json path -> (mtime, has_offset, rotation 3x3)
_SHOWN_BOXES: dict = {}  # "boxes" -> (when, view, names, lowest corners, highest corners), see _shown_face_at
_VERTEX_MEAN_CACHE: dict = {}  # (mesh name, guid) -> local vertex mean

# diana-bonsai-fork audit 2026-12-15: the viewport draws a Project clipping plane's cut 0.01 m further toward
# the hidden side than the plane object itself (RefreshClippingPlanes.refresh_clipping_planes:
# `center += normal * -0.01`; clipping_plane_fill._CLIP_PLANE_OFFSET matches it). The clip-aware raycast must
# use the same boundary, or a surface lying on the plane (CreateClippingPlane places the plane exactly on the
# clicked surface) is shown but can never be hit, and snapping lands on hidden geometry behind it.
_PROJECT_CLIP_GPU_OFFSET = 0.01
# Ray / visibility tolerance (0.1 mm): the scene ray starts this far BEFORE the entry into the visible region,
# and a hit this far outside the boundary still counts as visible, so faces exactly on a boundary are hit.
_CLIP_RAY_EPS = 1e-4


class ForkRaycast:
    view_planes: list[tuple[float, float, float, float]] = []  # what a view cuts away by itself: Spaces in Simple

    @classmethod
    def _get_combined_clip_planes(cls) -> list[tuple[float, float, float, float]]:
        """All currently active clip constraints as ``(a, b, c, d)`` half-space equations.

        A point is on the visible/kept side iff ``a*x + b*y + c*z + d >= 0``
        for every returned plane — combines the "Project" clipping-plane
        objects (converted from point+normal form) and the active Clip Box.
        Empty when neither feature is active.
        """
        planes: list[tuple[float, float, float, float]] = []
        for point, normal in tool.Project.get_clipping_planes_normals():
            d = -normal.dot(point) + _PROJECT_CLIP_GPU_OFFSET  # same boundary as the viewport cut
            planes.append((normal.x, normal.y, normal.z, d))
        box_planes = tool.ClipBox.get_active_planes()
        if box_planes:
            planes.extend(box_planes)
        planes.extend(ForkRaycast.view_planes)
        return planes

    @classmethod
    def _ray_clip_entry_t(
        cls, origin: Vector, direction: Vector, planes: list[tuple[float, float, float, float]]
    ) -> Union[float, None]:
        """Smallest ``t >= 0`` where ``origin + t*direction`` enters the region kept by every plane.

        Since each plane is a half-space and the kept region is their
        intersection (all must pass), this is a ray/convex-region "slab"
        test — the same technique used for ray/AABB intersection. Returns
        ``None`` if the ray can never satisfy every plane simultaneously
        (parallel to a plane and stuck on its hidden side, or it would exit
        one plane's half-space before entering another's).
        """
        t_enter = 0.0
        t_exit = math.inf
        for a, b, c, d in planes:
            n_dot_dir = a * direction.x + b * direction.y + c * direction.z
            val0 = a * origin.x + b * origin.y + c * origin.z + d
            if abs(n_dot_dir) < 1e-9:
                if val0 < 0:
                    return None
                continue
            t_cross = -val0 / n_dot_dir
            if n_dot_dir > 0:
                t_enter = max(t_enter, t_cross)
            else:
                t_exit = min(t_exit, t_cross)
        if t_enter > t_exit:
            return None
        return t_enter

    @classmethod
    def _shown_boxes(cls, context):
        """Names and world boxes of the meshes this viewport shows, kept for half a second."""
        view, now = context.space_data.as_pointer(), time.monotonic()
        when, of_view, names, low, high = _SHOWN_BOXES.get("boxes", (0.0, None, [], None, None))
        if of_view != view or not 0 <= now - when < 0.5:  # the boxes are the slow part, and used by every mouse move
            objects = [o for o in context.visible_objects if o.type == "MESH"]
            corners = np.array([[o.matrix_world @ Vector(c) for c in o.bound_box] for o in objects]).reshape(-1, 8, 3)
            names, low, high = [o.name for o in objects], corners.min(axis=1), corners.max(axis=1)
            _SHOWN_BOXES["boxes"] = (now, view, names, low, high)
        return names, low, high

    @classmethod
    def _nearest_shown(cls, context, depsgraph, origin: Vector, direction: Vector):
        """The first shown mesh along the ray, as a scene.ray_cast result, asking only the shown objects."""
        nothing = (False, Vector(), Vector(), -1, None, mathutils.Matrix.Identity(4))
        names, low, high = cls._shown_boxes(context)
        if not names:
            return nothing
        ray = direction.normalized()
        start, along = np.array(origin), np.array(ray)
        along = np.where(np.abs(along) < 1e-12, 1e-12, along)
        one, two = (low - 0.001 - start) / along, (high + 0.001 - start) / along
        enter, leave = np.minimum(one, two).max(axis=1), np.maximum(one, two).min(axis=1)
        reached = np.flatnonzero((leave >= 0) & (enter <= leave))
        best, best_at = nothing, math.inf
        for i in reached[np.argsort(enter[reached])]:
            if enter[i] > best_at:
                break
            obj = context.view_layer.objects.get(names[i])
            if obj is None or obj.type != "MESH":
                continue
            inverse = obj.matrix_world.inverted_safe()
            hit, place, normal, index = obj.ray_cast(
                inverse @ origin, (inverse.to_3x3() @ ray).normalized(), depsgraph=depsgraph
            )
            if hit and (at := (obj.matrix_world @ place - origin).dot(ray)) < best_at:
                normal = (inverse.to_3x3().transposed() @ normal).normalized()
                best = (True, obj.matrix_world @ place, normal, index, obj, obj.matrix_world.copy())
                best_at = at
        return best

    @classmethod
    def _shown_face_at(cls, context, depsgraph, point: Vector, direction: Vector, reach: float = 0.0005):
        """A face of a shown object exactly where the ray meets a hidden one, as a scene.ray_cast result, or None.
        A hidden slab lies on the tops of the walls below it: the scene ray only reports one of the two faces, and
        going on from there would start inside the wall."""
        names, low, high = cls._shown_boxes(context)
        if not names:
            return None
        at = np.array(point)
        for i in np.flatnonzero(((low <= at + 0.001) & (high >= at - 0.001)).all(axis=1)):
            obj = context.view_layer.objects.get(names[i])
            if obj is None or obj.type != "MESH":
                continue
            inverse = obj.matrix_world.inverted_safe()
            local = inverse.to_3x3() @ direction
            hit, place, normal, index = obj.ray_cast(
                inverse @ (point - direction * reach),
                local.normalized(),
                distance=2 * reach * local.length,
                depsgraph=depsgraph,
            )
            if hit:
                normal = (inverse.to_3x3().transposed() @ normal).normalized()
                return True, obj.matrix_world @ place, normal, index, obj, obj.matrix_world.copy()
        return None

    @classmethod
    def _cast_in_view(cls, context, depsgraph, origin: Vector, direction: Vector):
        """``scene.ray_cast`` that also passes through objects this viewport doesn't show. The scene ray only
        knows what is hidden everywhere: in local view it hit the walls that were isolated away."""
        scene, space = context.scene, context.space_data
        hit = scene.ray_cast(depsgraph, origin, direction)
        if not hit[0] or not isinstance(space, bpy.types.SpaceView3D):
            return hit
        if not (space.local_view or space.use_local_collections):
            return hit
        shown: dict[str, bool] = {}
        step = Vector(direction).normalized() * 0.0005
        for tries in range(500):  # each object in the way costs about two hits
            # In a large model every hit costs milliseconds: after a few, ask the shown objects instead. Not with
            # linked models in view, whose objects only the scene ray can hit.
            if tries == 6 and all(o.type != "EMPTY" or not o.instance_collection for o in context.visible_objects):
                return cls._nearest_shown(context, depsgraph, origin, Vector(direction))
            obj = hit[4].original
            if (visible := shown.get(obj.name_full)) is None:
                # An object inside a linked collection isn't in the view layer itself: keep hitting it as before.
                in_layer = context.view_layer.objects.get(obj.name) == obj
                visible = shown[obj.name_full] = not in_layer or obj.visible_in_viewport_get(space)
            if visible:
                return hit
            if touching := cls._shown_face_at(context, depsgraph, hit[1], Vector(direction).normalized()):
                return touching
            hit = scene.ray_cast(depsgraph, hit[1] + step, direction)
            if not hit[0]:
                return hit
        return False, Vector(), Vector(), -1, None, mathutils.Matrix.Identity(4)

    @classmethod
    def from_camera(cls, view: bpy.types.RegionView3D, origin: Vector, direction: Vector) -> Vector:
        """Where the ray under the pointer begins in a drawing: at its camera. Blender's region_2d_to_origin_3d begins
        half way into what the camera reaches, often behind the building, and the ray met nothing."""
        if view.view_perspective != "CAMERA":
            return origin
        camera = bpy.context.scene.camera
        for area in view.id_data.areas:  # the view belongs to one of the screen's areas, which can have its own camera
            space = area.spaces.active
            if area.type == "VIEW_3D" and space.region_3d == view and space.use_local_camera:
                camera = space.camera
        if camera is None or camera.type != "CAMERA" or camera.data.type != "ORTHO":
            return origin
        way = direction.normalized()
        return origin + way * (camera.matrix_world.translation.dot(way) + camera.data.clip_start - origin.dot(way))

    @classmethod
    def visible_ray_cast(
        cls,
        context: bpy.types.Context,
        depsgraph: bpy.types.Depsgraph,
        origin: Vector,
        direction: Vector,
    ):
        """Like ``scene.ray_cast`` but skips hits hidden behind an active clip plane / clip box.

        A raw ``scene.ray_cast`` hits the first surface along the ray
        regardless of viewport clipping, so tools that snap off it (Laser,
        BMeasure, clipping-plane placement, the material/style/type
        eyedroppers) would snap to geometry the clip plane has sliced away
        and isn't actually visible on screen.

        Rather than bouncing the ray past each hidden surface one BVH hit at
        a time — which degenerates badly when a lot of geometry sits between
        the camera and the clip cut (e.g. clipping near the bottom of a tall
        building means every floor above it is a separate hidden hit, and on
        a fast-firing handler like mouse-move snapping that can stall the
        whole viewport) — the entry point into the clip-defined visible
        region is solved for analytically with plane equations only (no
        raycasting at all), and the actual scene is only hit once, from
        there onward.
        """
        planes = cls._get_combined_clip_planes()
        if not planes:
            return cls._cast_in_view(context, depsgraph, origin, direction)

        t_enter = cls._ray_clip_entry_t(origin, direction, planes)
        if t_enter is None:
            return False, Vector(), Vector(), -1, None, mathutils.Matrix.Identity(4)

        # Start just BEFORE the entry point (not after it), so a face lying exactly on the boundary is hit.
        dir_n = direction.normalized()
        start = t_enter * direction.length - _CLIP_RAY_EPS
        cast_origin = origin if start <= 0 else origin + dir_n * start
        hit, location, normal, face_index, obj, matrix = cls._cast_in_view(context, depsgraph, cast_origin, direction)
        if hit and not cls.point_is_visible_in_clipping_plane(location):
            return False, Vector(), Vector(), -1, None, mathutils.Matrix.Identity(4)
        return hit, location, normal, face_index, obj, matrix

    @classmethod
    def get_pipe_center_radius(
        cls,
        obj: bpy.types.Object,
        location: Vector,
        normal: Vector,
        face_index: int,
        matrix: "mathutils.Matrix | None" = None,
    ) -> tuple[Vector, float, Vector] | None:
        """Circular-profile center/radius/world-axis for a raycast hit, hosted or linked.

        Returns ``None`` if the hit element doesn't have a single circular profile (not
        a pipe/duct-like element), or — for a linked element — if its link's cache
        predates the ``circular_profiles`` table (needs a reload to pick it up).

        When a centerline point is available (mesh-fit-derived rows only — see
        ``tool.Project.Link.get_circular_profile_info``), the center is the raycast hit
        projected onto the axis line through that point — robust even if the source
        mesh's face normals aren't consistently outward-facing, which real
        ``IfcShellBasedSurfaceModel`` duct exports aren't guaranteed to be (confirmed
        2026-07-08: a normal-offset computation put the center outside the duct on one).

        Otherwise (parametric-profile rows, and all hosted elements — proven reliable
        without this, so left as-is): v1 limitation, accepted — the center is derived
        from ``location - radius * normal``, exact only when the hit lands on the
        profile's curved side. A flat end-cap hit has a normal along the axis, not
        radial, so this would return a meaningless center — handling that properly needs
        the actual extrusion axis intersected with the hit point, not just radius+normal.

        ``matrix`` is the hit's world matrix from ``scene.ray_cast``; for a linked element the cached
        axis and centerline point (raw IFC coordinates of the link) are moved into this scene with it.
        """
        centroid = None
        if tool.Project.Link.is_linked_element(obj):
            guid = tool.Project.Link.get_guid_by_face_index(obj, face_index)
            if guid is None:
                return None
            info = tool.Project.Link.get_circular_profile_info(obj, guid)
            if info is None:
                return None
            radius, axis, centroid = info
            if axis is None or axis.length < 1e-9:
                return None
            axis, centroid = cls._link_profile_to_scene(obj, guid, matrix, axis, centroid)
            if axis is None:
                return None
        else:
            element = tool.Ifc.get_entity(obj)
            if element is None:
                return None
            profile = tool.Model.get_flow_segment_profile(element)
            if profile is not None and profile.is_a("IfcCircleProfileDef") and profile.Radius:
                raw_radius = profile.Radius
            else:
                # Fallback for elements with no IfcMaterialProfileSet association at all —
                # confirmed 2026-07-07 on a real MagiCAD-authored pipe model, where the
                # circular profile only exists on the swept solid itself, not via material.
                raw_radius = cls._get_circular_profile_radius_from_representation(element)
            if raw_radius is None:
                return None
            unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
            radius = raw_radius * unit_scale
            start, end = tool.Model.get_flow_segment_axis(obj)
            axis = (end - start).normalized()

        if radius is None or axis is None or axis.length < 1e-9:
            return None
        if centroid is not None:
            center = centroid + (location - centroid).dot(axis) * axis
        else:
            center = location - normal.normalized() * radius
        return center, radius, axis

    @classmethod
    def get_duct_center_dims(
        cls,
        obj: bpy.types.Object,
        location: Vector,
        normal: Vector,
        face_index: int,
        matrix: "mathutils.Matrix | None" = None,
    ) -> tuple[Vector, float, float, Vector, Vector] | None:
        """Center/width/height/axis/ortho for a rectangular-duct raycast hit.

        v1 scope: linked elements only, matching where this actually shows up — bare
        ``IfcShellBasedSurfaceModel`` duct exports with no parametric profile at all
        (confirmed 2026-07-08 on a real ventilation model), always encountered as a
        loaded consultant link, never a hosted element the user modelled themselves. See
        ``tool.Project.Link.get_rectangular_profile_info`` and
        ``ifcpatch.recipes.ExtractPropertiesToSQLite`` for how the underlying
        ``rectangular_profiles`` cache table is built.

        The center is the raycast hit projected onto the axis line through the stored
        centerline point — NOT a normal-based offset. ``normal`` is unused (kept only for
        signature parity with ``get_pipe_center_radius``): raw no-profile duct meshes
        aren't guaranteed to have consistently outward-facing normals, and trusting the
        hit normal's sign here previously put the computed center outside the duct
        entirely on a real file (confirmed 2026-07-08). Same flat-hit caveat as
        ``get_pipe_center_radius`` still applies for off-plane clicks on an end cap.
        """
        if not tool.Project.Link.is_linked_element(obj):
            return None
        guid = tool.Project.Link.get_guid_by_face_index(obj, face_index)
        if guid is None:
            return None
        info = tool.Project.Link.get_rectangular_profile_info(obj, guid)
        if info is None:
            return None
        width, height, axis, ortho, centroid = info
        if axis.length < 1e-9 or ortho.length < 1e-9:
            return None
        axis, centroid, ortho = cls._link_profile_to_scene(obj, guid, matrix, axis, centroid, ortho)
        if axis is None or centroid is None:
            return None
        center = centroid + (location - centroid).dot(axis) * axis
        return center, width, height, axis, ortho

    # diana-bonsai-fork audit 2026-12-15: the circular/rectangular_profiles rows (ExtractPropertiesToSQLite)
    # are in the link's raw IFC world coordinates (metres). The link's geometry in Blender is not: the link
    # cache may apply a false origin (blender offset + rotation, see the .ifc.cache.json), and the link empty
    # places the whole link (project north, link transformation, a moved link). These helpers bring the
    # stored axis and centerline point into the scene, so the snapped centre lands on the pipe/duct.
    @classmethod
    def _link_blender_offset(cls, obj):
        """(has_offset, rotation 3x3) of the link cache's false origin, read from its .ifc.cache.json.
        No sidecar (old or synthetic cache): no offset, like the cache build without one."""
        import json
        import os

        import ifcopenshell.util.geolocation
        import numpy as np

        path = tool.Project.Link.get_link_cache_sidecar(obj, ".cache.json")
        if path is None:
            return False, mathutils.Matrix.Identity(3)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return False, mathutils.Matrix.Identity(3)
        cached = _LINK_OFFSET_CACHE.get(path)
        if cached and cached[0] == mtime:
            return cached[1], cached[2]
        try:
            with open(path, "r") as f:
                data = json.load(f)
            has_offset = bool(data.get("has_blender_offset"))
            m = ifcopenshell.util.geolocation.global2local(
                np.eye(4),
                0.0,
                0.0,
                0.0,
                float(data.get("blender_x_axis_abscissa") or 1.0),
                float(data.get("blender_x_axis_ordinate") or 0.0),
            )
            rot = mathutils.Matrix([list(row[:3]) for row in m[:3]])
        except (OSError, ValueError, TypeError):
            has_offset, rot = False, mathutils.Matrix.Identity(3)
        _LINK_OFFSET_CACHE[path] = (mtime, has_offset, rot)
        return has_offset, rot

    @classmethod
    def _element_vertex_mean(cls, obj, guid: str) -> Vector | None:
        """Mean of the element's mesh vertices in the object's local space (cached per mesh + guid)."""
        obj = getattr(obj, "original", obj)
        mesh = obj.data
        if mesh is None:
            return None
        key = (mesh.name_full, len(mesh.vertices), guid)
        if key in _VERTEX_MEAN_CACHE:
            return _VERTEX_MEAN_CACHE[key]
        try:
            faces = mesh.polygons[tool.Project.Link.get_linked_element_geom_slice(obj, guid)]
        except (AssertionError, ValueError, KeyError, IndexError):
            return None
        indices = {i for face in faces for i in face.vertices}
        if not indices:
            return None
        mean = sum((mesh.vertices[i].co for i in indices), Vector()) / len(indices)
        if len(_VERTEX_MEAN_CACHE) > 2000:
            _VERTEX_MEAN_CACHE.clear()
        _VERTEX_MEAN_CACHE[key] = mean
        return mean

    @classmethod
    def _link_profile_to_scene(cls, obj, guid, matrix, axis, centroid, ortho=None):
        """Axis (+ centerline point, + ortho) of a linked element's cached profile, from the link's raw IFC
        coordinates into scene space. Returns ``(axis, centroid)`` or ``(axis, centroid, ortho)``;
        axis is None if it can't be transformed. ``matrix`` is the hit's world matrix (from ray_cast);
        without it the link is assumed to sit at the identity, as before."""
        obj_orig = getattr(obj, "original", obj)
        hit_matrix = matrix if matrix is not None else obj_orig.matrix_world
        # Link-cache space -> scene: the hit matrix without the object's own matrix inside the library.
        link_to_scene = hit_matrix @ obj_orig.matrix_world.inverted_safe()
        has_offset, offset_rot = cls._link_blender_offset(obj_orig)
        rot = link_to_scene.to_3x3() @ offset_rot
        new_axis = rot @ Vector(axis)
        new_ortho = rot @ Vector(ortho) if ortho is not None else None
        if new_axis.length < 1e-9 or (new_ortho is not None and new_ortho.length < 1e-9):
            return (None, None) if ortho is None else (None, None, None)
        new_axis.normalize()
        if new_ortho is not None:
            new_ortho.normalize()
        new_centroid = None
        if centroid is not None:
            if has_offset:
                # The false origin's translation is in the link's own project units, which the cache
                # doesn't record; the element's own vertices are already offset, so use their mean.
                mean = cls._element_vertex_mean(obj_orig, guid)
                new_centroid = hit_matrix @ mean if mean is not None else None
            else:
                new_centroid = link_to_scene @ Vector(centroid)
        if ortho is None:
            return new_axis, new_centroid
        return new_axis, new_centroid, new_ortho

    @classmethod
    def _get_circular_profile_radius_from_representation(cls, element) -> float | None:
        """Radius (project units) read straight off a swept circular profile's geometry.

        Fallback for elements with no ``IfcMaterialProfileSet`` association at all — many
        real-world MEP exports (confirmed on an actual MagiCAD-authored pipe model,
        2026-07-07) never populate one; the circular profile only exists on the swept
        solid, sometimes behind an ``IfcMappedItem`` (shared type-level geometry).
        """

        def radius_from_solid(item) -> float | None:
            if item.is_a("IfcExtrudedAreaSolid") or item.is_a("IfcExtrudedAreaSolidTapered"):
                profile = item.SweptArea
                if profile is not None and profile.is_a("IfcCircleProfileDef") and profile.Radius:
                    return profile.Radius
            elif item.is_a("IfcSweptDiskSolid") and item.Radius:
                return item.Radius
            return None

        representation = getattr(element, "Representation", None)
        if not representation:
            return None
        for rep in representation.Representations:
            if rep.RepresentationIdentifier != "Body":
                continue
            for item in rep.Items:
                if item.is_a("IfcMappedItem"):
                    mapped_rep = item.MappingSource.MappedRepresentation
                    for sub_item in mapped_rep.Items:
                        if (radius := radius_from_solid(sub_item)) is not None:
                            return radius
                    continue
                if (radius := radius_from_solid(item)) is not None:
                    return radius
        return None


class ForkRaycastOverrides:
    # Also hide points cut away by the active Clip Box, not only by clipping planes.
    @classmethod
    # diana-bonsai-fork audit 2026-12-15: a signed distance with the viewport's 0.01 m band (+ a 0.1 mm
    # tolerance), not the sign of a normalized dot: points on the plane, or in the band the viewport still
    # shows, are visible, like on screen.
    def point_is_visible_in_clipping_plane(cls, vertex):
        for point, normal in tool.Project.get_clipping_planes_normals():
            if normal.dot(vertex - point) < -(_PROJECT_CLIP_GPU_OFFSET + _CLIP_RAY_EPS):
                return False
        clip_box_planes = tool.ClipBox.get_active_planes()
        if clip_box_planes and not tool.Cad.point_is_inside_clip_planes(clip_box_planes, vertex, eps=_CLIP_RAY_EPS):
            return False
        return True


ADDITIONS = {
    name: ForkRaycast.__dict__[name]
    for name in [
        "_get_combined_clip_planes",
        "_ray_clip_entry_t",
        "_shown_boxes",
        "from_camera",
        "_nearest_shown",
        "_shown_face_at",
        "_cast_in_view",
        "visible_ray_cast",
        "get_pipe_center_radius",
        "get_duct_center_dims",
        "_link_blender_offset",
        "_element_vertex_mean",
        "_link_profile_to_scene",
        "_get_circular_profile_radius_from_representation",
    ]
}
OVERRIDES = {
    "point_is_visible_in_clipping_plane": (
        ForkRaycastOverrides.__dict__["point_is_visible_in_clipping_plane"],
        "f6d35c426799",
    ),
}
