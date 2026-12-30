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
"""Fork changes to Bonsai's tool.Snap, kept out of upstream's tool/snap.py so merges never conflict.
Installed by bim/module/fork_overrides - see tool/fork_raycast.py for how ADDITIONS and OVERRIDES
work.

- get_increment_snap_value: cached per view distance / ortho scale (it runs on every mouse move).
- select_snapping_points: our distance weighting - vertices win clearly, and the Perpendicular
  snap type from Snap Setup 2 (bim/module/model/fork_polyline_snap.py).
- mix_snap_and_axis: uses the Face snap's world normal from Snap Setup 2 (upstream looks the face up
  on the original mesh, which crashes or picks the wrong face on meshes with modifiers).
"""

import math
from typing import Union

import bpy
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.file_token import file_token


class ForkSnapOverrides:
    @classmethod
    def get_increment_snap_value(cls, context: bpy.types.Context) -> Union[float, None]:
        rv3d = context.region_data
        assert rv3d

        perspective = rv3d.view_perspective
        if perspective == "PERSP":
            view_key = round(rv3d.view_distance, 1)
        elif perspective == "ORTHO":
            window_scale = rv3d.window_matrix.to_scale()
            view_key = round(window_scale[1], 3)
        else:
            # diana-bonsai-fork audit 2026-12-15: camera views (drawings) zoom too - key on the camera's
            # window scale and type, or the first value computed was returned at every zoom level.
            camera = context.scene.camera
            camera_type = camera.data.type if camera and camera.type == "CAMERA" else None
            view_key = (camera_type, round(rv3d.window_matrix.to_scale()[1], 3))
        # The unit system and the project (its unit scale) change the increment too.
        ifc_file = tool.Ifc.get()
        cache_key = (
            view_key,
            tool.Drawing.get_unit_system(),
            file_token(ifc_file) if ifc_file else context.scene.unit_settings.scale_length,
        )

        cache = cls._increment_cache
        if cache["perspective"] == perspective and cache["key"] == cache_key:
            return cache["result"]

        factor = 1
        fractions = [100, 20, 10, 2]
        ortho_threshold = [-0.5, -0.25, -0.15, -0.05]
        distances = [3, 5, 15, 30]

        unit_system = tool.Drawing.get_unit_system()
        if ifc_file:
            unit_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        else:
            unit_scale = tool.Blender.get_unit_scale()
        if unit_system == "IMPERIAL":
            factor = unit_scale
            fractions = [24, 12, 6, 2]
            ortho_threshold = [-10.0, -4.75, -2.2, -0.75]
            distances = [3, 6, 10, 20]

        increment = 1
        if perspective == "PERSP":
            if rv3d.view_distance < distances[0]:
                increment = (1 / fractions[0]) * factor
            elif distances[0] < rv3d.view_distance < distances[1]:
                increment = (1 / fractions[1]) * factor
            elif distances[1] < rv3d.view_distance < distances[2]:
                increment = (1 / fractions[2]) * factor
            elif distances[2] < rv3d.view_distance < distances[3]:
                increment = (1 / fractions[3]) * factor
            else:
                increment = 1 * factor
        if perspective == "ORTHO" or (perspective == "CAMERA" and context.scene.camera.data.type == "ORTHO"):
            window_scale = rv3d.window_matrix.to_scale()
            if window_scale[1] < ortho_threshold[0]:
                increment = (1 / fractions[0]) * factor
            elif ortho_threshold[0] < window_scale[1] < ortho_threshold[1]:
                increment = (1 / fractions[1]) * factor
            elif ortho_threshold[1] < window_scale[1] < ortho_threshold[2]:
                increment = (1 / fractions[2]) * factor
            elif ortho_threshold[2] < window_scale[1] < ortho_threshold[3]:
                increment = (1 / fractions[3]) * factor
            else:
                increment = 1 * factor

        cache["perspective"] = perspective
        cache["key"] = cache_key
        cache["result"] = increment
        return increment

    @classmethod
    def select_snapping_points(cls, context, event, tool_state, detected_snaps):
        def filter_snapping_points_by_type(snapping_points):
            options = ["Plane", "Axis"]
            props = tool.Snap.get_snap_props()
            try:
                annotations = props.__annotations__
            except AttributeError:
                annotations = type(props).__annotations__
            for prop in annotations.keys():
                if getattr(props, prop):
                    options.append(props.rna_type.properties[prop].name)

            filtered_points = [point for point in snapping_points if point["type"] in options]
            return filtered_points

        def filter_snapping_points_by_group(detected_snaps):
            options = ["Wireframe", "Axis", "Plane"]
            props = tool.Snap.get_snap_groups()
            try:
                annotations = props.__annotations__
            except AttributeError:
                annotations = type(props).__annotations__
            for prop in annotations.keys():
                if getattr(props, prop):
                    options.append(props.rna_type.properties[prop].name)
            filtered_groups = [group for group in detected_snaps if group["group"] in options]
            return filtered_groups

        def sort_points_by_weighted_distance(snapping_points):
            for snap in snapping_points:
                rv3d = bpy.context.region_data
                zoom_factor = rv3d.view_distance
                # Snap Setup 2 labels its edge midpoints "Edge Center" (so the Snap Target toggle and the
                # midpoint marker work) but weights them like vertices ("weight_as"), as it always has.
                kind = snap.get("weight_as", snap["type"])
                if kind == "Vertex":
                    snap["distance"] /= 1000
                if kind == "Edge Center":
                    snap["distance"] *= zoom_factor / 8
                if kind == "Edge Intersection":
                    snap["distance"] *= zoom_factor / 5
                if kind == "Perpendicular":
                    snap["distance"] *= zoom_factor / 6
                if kind == "Edge":
                    snap["distance"] *= zoom_factor
                if kind in ["Plane", "Axis", "Face"]:
                    snap["distance"] *= zoom_factor
            return sorted(snapping_points, key=lambda x: x["distance"])

        snaps_by_group = filter_snapping_points_by_group(detected_snaps)
        edges = []  # Get edges to create edge-intersection snap
        axis_start, axis_end = ..., ...
        for snapping_point in snaps_by_group:
            if snapping_point["group"] in {"Polyline", "Measure", "Wireframe", "Object"}:
                if snapping_point["type"] == "Edge":
                    edges.append(snapping_point)
            if snapping_point["group"] == "Axis":
                axis_start = snapping_point["axis_start"]
                axis_end = snapping_point["axis_end"]

        # Edges intersection snap
        if edges:
            snap_point = tool.Raycast.ray_cast_to_edge_intersection(context, event, edges)
            if snap_point:
                snaps_by_group.insert(0, snap_point)

        snaps_by_type = filter_snapping_points_by_type(snaps_by_group)
        ordered_snaps = sort_points_by_weighted_distance(snaps_by_type)

        # Make Axis first priority
        if tool_state.lock_axis or tool_state.axis_method in {"X", "Y", "Z"}:
            cls.update_snapping_ref(ordered_snaps[0]["point"], ordered_snaps[0]["type"])
            for point in ordered_snaps:
                if point["type"] == "Axis":
                    if ordered_snaps[0]["type"] not in {"Axis", "Plane"}:
                        obj = ordered_snaps[0]["object"]
                        assert axis_start is not ... and axis_end is not ...
                        mixed_snap = cls.mix_snap_and_axis(ordered_snaps[0], axis_start, axis_end)
                        for mixed_point in mixed_snap:
                            snap_point = {
                                "point": mixed_point,
                                "type": "Mix",
                                "object": obj,
                            }
                            ordered_snaps.insert(0, snap_point)
                            cls.update_snapping_point(snap_point["point"], snap_point["type"], obj)
                        return ordered_snaps
                    cls.update_snapping_point(point["point"], point["type"])
                    return ordered_snaps

        from bonsai.bim.module.model import fork_outer_first  # a wall's corner before its layers'

        ordered_snaps = fork_outer_first.prefer(context, ordered_snaps)
        cls.update_snapping_point(ordered_snaps[0]["point"], ordered_snaps[0]["type"], ordered_snaps[0]["object"])
        return ordered_snaps

    @classmethod
    def mix_snap_and_axis(cls, snap_point, axis_start, axis_end):
        # Creates a mixed snap point between the locked axis and the object snap
        # Then it sorts them to get the shortest first
        intersections = []
        if snap_point["type"] == "Face":
            # diana-bonsai-fork audit 2026-12-15: Snap Setup 2's face_index belongs to the EVALUATED mesh
            # (modifiers applied); upstream indexed the original mesh with it (IndexError on Array/Mirror/
            # Boolean objects, or the wrong face) and rotated by rotation_euler only. Use the world normal
            # Snap Setup 2 stores; otherwise look the face up with a bounds check and the world matrix.
            face_normal = snap_point.get("normal")
            if face_normal is None:
                obj = snap_point.get("object")
                face_index = snap_point.get("face_index")
                data = getattr(obj, "data", None)
                if isinstance(data, bpy.types.Mesh) and face_index is not None and 0 <= face_index < len(data.polygons):
                    normal_matrix = obj.matrix_world.to_3x3().inverted_safe().transposed()
                    face_normal = normal_matrix @ data.polygons[face_index].normal
            if face_normal is not None and face_normal.length > 1e-9 and math.isclose(face_normal.z, 0.0, abs_tol=1e-6):
                intersections.append(
                    tool.Cad.intersect_edge_plane(axis_start, axis_end, snap_point["point"], face_normal.normalized())
                )
        if not intersections:
            x_axis = tool.Polyline.use_transform_orientations(Vector((1, 0, 0)))
            y_axis = tool.Polyline.use_transform_orientations(Vector((0, 1, 0)))
            z_axis = tool.Polyline.use_transform_orientations(Vector((0, 0, 1)))
            intersections.append(tool.Cad.intersect_edge_plane(axis_start, axis_end, snap_point["point"], x_axis))
            intersections.append(tool.Cad.intersect_edge_plane(axis_start, axis_end, snap_point["point"], y_axis))
            intersections.append(tool.Cad.intersect_edge_plane(axis_start, axis_end, snap_point["point"], z_axis))

        polyline_props = tool.Model.get_polyline_props()
        polyline_data = polyline_props.insertion_polyline
        polyline_points = polyline_data[0].polyline_points if polyline_data else []
        if polyline_points:
            last_point_data = polyline_points[-1]
            last_point = Vector((last_point_data.x, last_point_data.y, last_point_data.z))
        else:
            last_point = Vector()

        valid_intersections = []
        for i in intersections:
            if i is not None:
                distance = (i - last_point).length
                if not math.isclose(distance, 0.0, abs_tol=1e-4):
                    valid_intersections.append(i)

        sorted_intersections = sorted(valid_intersections, key=lambda x: (x - last_point).length, reverse=True)
        return sorted_intersections


ADDITIONS = {"_increment_cache": {"perspective": None, "key": None, "result": None}}
OVERRIDES = {
    "get_increment_snap_value": (ForkSnapOverrides.__dict__["get_increment_snap_value"], "d4d391826fd6"),
    "select_snapping_points": (ForkSnapOverrides.__dict__["select_snapping_points"], "a077c361ae32"),
    "mix_snap_and_axis": (ForkSnapOverrides.__dict__["mix_snap_and_axis"], "df0dc1ee50f2"),
}
