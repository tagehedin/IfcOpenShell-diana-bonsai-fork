# Bonsai fork: one millimetre convention for building geometry.
#
# Martin 2026-12-11: architects draw in millimetres, so millimetres are the standard. The upstream IfcOpenShell
# geometry API mixes units: walls, slabs, axes, profiles and meshes take METRES (Blender's SI), doors and windows
# take PROJECT UNITS. Changing those upstream signatures would break every Bonsai caller and every upstream merge,
# so the fork keeps them and adds this layer instead: every function here takes millimetres and converts at the one
# boundary where it calls the upstream API. Fork tools and scripts build geometry through this module.
#
# Angles stay in radians as upstream; only lengths are converted.
from __future__ import annotations

from typing import Any

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.util.unit

MM = 0.001  # metres per millimetre


def m(mm: float | None) -> float | None:
    """Millimetres to metres (the SI the upstream API calls "meters")."""
    return None if mm is None else mm * MM


def project_units(file: ifcopenshell.file, mm: float) -> float:
    """Millimetres to the file's project length unit (mm in a millimetre project, m in a metre project)."""
    return mm * MM / ifcopenshell.util.unit.calculate_unit_scale(file)


def _pts(points, dims: int | None = None) -> list[tuple[float, ...]]:
    return [tuple(c * MM for c in (p if dims is None else p[:dims])) for p in points]


def wall(
    file: ifcopenshell.file,
    context: ifcopenshell.entity_instance,
    length: float,
    height: float,
    thickness: float,
    offset: float = 0.0,
    **kwargs: Any,
) -> ifcopenshell.entity_instance:
    """Wall body; length, height, thickness, offset in mm."""
    return ifcopenshell.api.geometry.add_wall_representation(
        file, context=context, length=m(length), height=m(height), thickness=m(thickness), offset=m(offset), **kwargs
    )


def axis(
    file: ifcopenshell.file, context: ifcopenshell.entity_instance, start: tuple, end: tuple
) -> ifcopenshell.entity_instance:
    """Axis line from start to end, points in mm (2D or 3D)."""
    a, b = _pts([start, end])
    return ifcopenshell.api.geometry.add_axis_representation(file, context=context, axis=[a, b])


def slab(
    file: ifcopenshell.file,
    context: ifcopenshell.entity_instance,
    depth: float,
    polyline: list[tuple[float, float]] | None = None,
    offset: float = 0.0,
    **kwargs: Any,
) -> ifcopenshell.entity_instance:
    """Slab body; depth, offset and the outline points in mm."""
    return ifcopenshell.api.geometry.add_slab_representation(
        file,
        context=context,
        depth=m(depth),
        offset=m(offset),
        polyline=_pts(polyline, 2) if polyline else None,
        **kwargs,
    )


def profile(
    file: ifcopenshell.file,
    context: ifcopenshell.entity_instance,
    profile: ifcopenshell.entity_instance,
    depth: float,
    **kwargs: Any,
) -> ifcopenshell.entity_instance:
    """Extruded profile (columns, beams, members); depth in mm. The profile itself is in project units."""
    return ifcopenshell.api.geometry.add_profile_representation(
        file, context=context, profile=profile, depth=m(depth), **kwargs
    )


def mesh(
    file: ifcopenshell.file,
    context: ifcopenshell.entity_instance,
    vertices: list,
    faces: list | None = None,
    edges: list | None = None,
    **kwargs: Any,
) -> ifcopenshell.entity_instance:
    """Mesh body; vertices in mm. A list of vertex lists, one per item, as upstream."""
    return ifcopenshell.api.geometry.add_mesh_representation(
        file,
        context=context,
        vertices=vertices,
        faces=faces,
        edges=edges,
        # upstream divides the vertices by unit_scale to get project units: mm / (scale / 0.001) = project units
        unit_scale=ifcopenshell.util.unit.calculate_unit_scale(file) / MM,
        **kwargs,
    )


def door(file: ifcopenshell.file, context: ifcopenshell.entity_instance, **kwargs: Any) -> ifcopenshell.entity_instance:
    """Door body/plan; every length in mm. Upstream takes project units: converted when the project is not mm."""
    scale = project_units(file, 1.0)
    if abs(scale - 1.0) > 1e-12:
        kwargs = _scaled(kwargs, scale)
    return ifcopenshell.api.geometry.add_door_representation(file, context=context, **kwargs)


def window(
    file: ifcopenshell.file, context: ifcopenshell.entity_instance, **kwargs: Any
) -> ifcopenshell.entity_instance:
    """Window body/plan; every length in mm. Upstream takes project units: converted when the project is not mm."""
    scale = project_units(file, 1.0)
    if abs(scale - 1.0) > 1e-12:
        kwargs = _scaled(kwargs, scale)
    return ifcopenshell.api.geometry.add_window_representation(file, context=context, **kwargs)


# Keys of door/window arguments that are not lengths (ratios, counts, names).
_NOT_LENGTH = {"PanelWidth", "panel_width_ratio", "OperationType", "operation_type", "partition_type", "unit_scale"}


def _scaled(value: Any, scale: float, key: str = "") -> Any:
    if key in _NOT_LENGTH or isinstance(value, (str, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {k: _scaled(v, scale, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_scaled(v, scale, key) for v in value)
    if isinstance(value, (int, float)):
        return value * scale
    return value
