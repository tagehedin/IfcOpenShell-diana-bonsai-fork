# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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
"""Grids in the project: IfcGrid with its axes, and their lines in the view."""

import math
import re

import bpy
import ifcopenshell.api.grid
import ifcopenshell.api.root
import ifcopenshell.util.unit
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.core.root
import bonsai.tool as tool
from bonsai.bim.module.axis_grid import logic


def grid_of(axis):
    return next(iter((axis.PartOfU or ()) + (axis.PartOfV or ()) + (axis.PartOfW or ())), None)


def list_of(axis) -> tuple[str, list]:
    """(which of the grid's lists it is in, that list)"""
    name = "UAxes" if axis.PartOfU else "VAxes" if axis.PartOfV else "WAxes"
    return name, list(getattr(grid_of(axis), name) or ())


def all_of(grid) -> list:
    return [axis for name in ("UAxes", "VAxes", "WAxes") for axis in getattr(grid, name) or ()]


def is_straight(axis) -> bool:
    obj = tool.Ifc.get_object(axis)
    return isinstance(getattr(obj, "data", None), bpy.types.Mesh) and len(obj.data.vertices) == 2


def frame_of(grid) -> Matrix:
    obj = tool.Ifc.get_object(grid)
    return obj.matrix_world.copy() if obj else Matrix()


def line_of(axis, frame: Matrix) -> tuple:
    obj = tool.Ifc.get_object(axis)
    to_grid = Matrix() if obj.matrix_world == frame else frame.inverted() @ obj.matrix_world
    ends = [to_grid @ v.co for v in obj.data.vertices]
    return tuple((round(p.x, 6), round(p.y, 6)) for p in ends)


def world_line(axis) -> tuple[Vector, Vector]:
    obj = tool.Ifc.get_object(axis)
    start, end = (obj.matrix_world @ v.co for v in obj.data.vertices)
    return start, end


def _curve(axis, obj, line) -> None:
    """11400, not 11399.99994: a turned grid gets that from Blender's 32-bit numbers on the way to the project."""
    tool.Model.create_axis_curve(obj, axis)
    scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    for point, exact in zip(axis.AxisCurve.Points, line):
        exact = tuple(round(c / scale, 6) for c in exact)
        if max(abs(a - b) for a, b in zip(point.Coordinates, exact)) * scale < 1e-5:
            point.Coordinates = exact


def _write(axis, line, frame: Matrix) -> None:
    obj = tool.Ifc.get_object(axis)
    obj.matrix_world = frame
    for vertex, point in zip(obj.data.vertices, line):
        vertex.co = (*point, 0.0)
    obj.data.update()
    bpy.context.view_layer.update()
    _curve(axis, obj, line)
    tool.Geometry.record_object_position(obj)


def _add(grid, which: str, tag: str, line, frame: Matrix):
    mesh = bpy.data.meshes.new("Grid Axis")
    mesh.from_pydata([(*p, 0.0) for p in line], [(0, 1)], [])
    obj = bpy.data.objects.new(f"IfcGridAxis/{tag}", mesh)
    obj.matrix_world = frame
    axis = ifcopenshell.api.grid.create_grid_axis(tool.Ifc.get(), axis_tag=tag, uvw_axes=which, grid=grid)
    tool.Ifc.link(axis, obj)
    tool.Collector.assign(obj)
    bpy.context.view_layer.update()
    _curve(axis, obj, line)
    tool.Geometry.record_object_position(obj)
    if tool.Geometry.is_locked(axis):
        tool.Geometry.lock_object(obj)
    return axis


def create(origin, angle: float, along: list[float], across: list[float], first: tuple[str, str] = ("01", "A")):
    """The numbered axes stand along the direction of the angle, the lettered ones to the left of it."""
    numbered, lettered = logic.layout(along, across, first)
    frame = Matrix.Translation(Vector(origin)) @ Matrix.Rotation(angle, 4, "Z")
    obj = bpy.data.objects.new("Grid", None)
    obj.matrix_world = frame
    bonsai.core.root.assign_class(
        tool.Ifc, tool.Collector, tool.Root, obj=obj, ifc_class="IfcGrid", should_add_representation=False
    )
    grid = tool.Ifc.get_entity(obj)
    bpy.context.view_layer.update()
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj)
    obj.empty_display_size = 0.2
    for which, axes in (("UAxes", lettered), ("VAxes", numbered)):
        for tag, start, end in axes:
            _add(grid, which, tag, (start, end), frame)
    tool.Root.reload_grid_decorator()
    return grid


def distance(axis) -> tuple[float, int] | None:
    """(metres, 1) to the next axis, or (metres, -1) to the one before when it is the last."""
    if not is_straight(axis):
        return None
    axes = [a for a in list_of(axis)[1] if is_straight(a)]
    frame = frame_of(grid_of(axis))
    at = axes.index(axis)
    found, _across = logic.places([line_of(a, frame) for a in axes], at)
    for way in (1, -1):
        if (other := logic.neighbour(found, at, way)) is not None:
            return abs(found[other] - found[at]), way
    return None


def _rearranged(axis, change) -> None:
    """change(places, at) gives new places; the axes go there, and those that cross them reach as far past them."""
    grid = grid_of(axis)
    axes, frame = [a for a in list_of(axis)[1] if is_straight(a)], frame_of(grid)
    lines, at = [line_of(a, frame) for a in axes], axes.index(axis)
    found, across = logic.places(lines, at)
    new = change(dict(found), at)
    for i, place in new.items():
        if abs(place - found[i]) > 1e-7:
            _write(axes[i], logic.move(lines[i], across, place - found[i]), frame)
    _reach(grid, axes, frame, across, found, new)


def _reach(grid, axes: list, frame: Matrix, across, before: dict, after: dict) -> None:
    ends = [(min(p.values()), max(p.values())) for p in (before, after)]
    if max(abs(a - b) for a, b in zip(*ends)) < 1e-7:
        return
    for other in all_of(grid):
        if other not in axes and is_straight(other):
            line = line_of(other, frame)
            if (new := logic.stretch(line, across, *ends)) != line:
                _write(other, new, frame)


def set_distance(axis, metres: float) -> None:
    """All the axes after the next one keep their distances. The last one: only it moves."""
    now = distance(axis)
    if now is None:
        raise logic.GridError("There is no other axis beside it")
    by, way = metres - now[0], now[1]

    def change(places: dict, at: int) -> dict:
        if way < 0:
            return {**places, at: places[at] + by}
        return {i: p + by if p > places[at] + logic.SAME else p for i, p in places.items()}

    _rearranged(axis, change)


def past(axis) -> list[tuple[str, float] | None]:
    """[(name, metres)] for its start and its end: how far it goes on past the last axis that crosses it there."""
    if not is_straight(axis):
        return [None, None]
    grid = grid_of(axis)
    mine, frame = list_of(axis)[1], frame_of(grid)
    others = [a for a in all_of(grid) if a not in mine and is_straight(a)]
    found = logic.past(line_of(axis, frame), [line_of(a, frame) for a in others])
    return [(others[f[0]].AxisTag or "-", f[1]) if f else None for f in found]


def set_past(axis, at_end: bool, metres: float, others: tuple = ()) -> int:
    """How far it goes on past the last one it crosses; below zero: it stops before that one.
    others: those of them that are parallel end in line with it."""
    now = past(axis)[at_end]
    if now is None:
        raise logic.GridError("No axis crosses it")
    frame = frame_of(grid_of(axis))
    line = line_of(axis, frame)
    dx, dy = logic.direction(line)
    place = lambda p: p[0] * dx + p[1] * dy
    outwards = 1 if at_end else -1
    target = place(line[at_end]) + outwards * (metres - now[1])
    new = []
    for other in [axis, *others]:
        if (other == axis and new) or not is_straight(other):
            continue
        frame = frame_of(grid_of(axis))  # where it lies in its own grid does not matter: both are seen from this one
        its = line_of(other, frame)
        ex, ey = logic.direction(its)
        if abs(dx * ey - dy * ex) > 1e-3:
            continue
        end = at_end if dx * ex + dy * ey > 0 else not at_end
        by = outwards * (target - place(its[end]))
        if math.dist(*its) + by < 0.5:
            raise logic.GridError(f"Axis {other.AxisTag} would be gone")
        new.append((other, logic.longer(its, end, by), frame))
    for other, its, frame in new:
        _write(other, its, frame)
    return len(new)


def add_after(axis):
    """The last one: as far away as the one before it. Otherwise: half way to the next."""
    grid, (which, axes) = grid_of(axis), list_of(axis)
    if not is_straight(axis):
        raise logic.GridError("The axis is not straight")
    straight, frame = [a for a in axes if is_straight(a)], frame_of(grid)
    lines, at = [line_of(a, frame) for a in straight], straight.index(axis)
    found, across = logic.places(lines, at)
    step = distance(axis)
    metres, way = step or (6.0, -1)
    by = metres / 2 if way > 0 else metres
    tag = logic.next_name(axis.AxisTag or "1", {a.AxisTag for a in all_of(grid)}, way > 0)
    new = _add(grid, which, tag, logic.move(lines[at], across, by), frame)
    if way > 0:  # beside its neighbours in the list too, which is the order they are read in
        rest = [a for a in getattr(grid, which) if a != new]
        rest.insert(rest.index(axis) + 1, new)
        setattr(grid, which, rest)
    _reach(grid, [*axes, new], frame, across, found, {**found, -1: found[at] + by})
    tool.Root.reload_grid_decorator()
    return new


def _marks(axis) -> list:
    """[(assignment, annotation)] of its bubbles in drawings, which are tied to it by its name."""
    found = []
    for rel in getattr(grid_of(axis), "ReferencedBy", None) or ():
        if rel.is_a("IfcRelAssignsToProduct") and rel.Name == axis.AxisTag:
            found += [(rel, e) for e in rel.RelatedObjects if e.is_a("IfcAnnotation")]
    return found


def rename(axis, tag: str) -> None:
    tag = tag.strip()
    if not tag or "/" in tag:
        raise logic.GridError("Write a name, without /")
    if any(a.AxisTag == tag for a in all_of(grid_of(axis)) if a != axis):
        raise logic.GridError(f"The grid has an axis {tag} already")
    marks = _marks(axis)
    axis.AxisTag = tag
    tool.Root.set_object_name(tool.Ifc.get_object(axis), axis)
    for rel, annotation in marks:
        rel.Name = annotation.Name = tag
        if obj := tool.Ifc.get_object(annotation):
            tool.Root.set_object_name(obj, annotation)


def remove_axis(axis) -> None:
    which, axes = list_of(axis)
    if len(axes) < 2 and which != "WAxes":
        raise logic.GridError("It is the last one in its direction. Take the whole grid away instead")
    _forget_marks(axis)
    if is_straight(axis) and len(axes) > 1:
        straight, frame, grid = [a for a in axes if is_straight(a)], frame_of(grid_of(axis)), grid_of(axis)
        found, across = logic.places([line_of(a, frame) for a in straight], straight.index(axis))
        left = {i: p for i, p in found.items() if straight[i] != axis}
        if left:
            _reach(grid, axes, frame, across, found, left)
    tool.Geometry.delete_ifc_object(tool.Ifc.get_object(axis))
    tool.Root.reload_grid_decorator()


def _forget_marks(axis) -> None:
    for _rel, annotation in _marks(axis):
        if obj := tool.Ifc.get_object(annotation):
            tool.Drawing.delete_object(obj)
        ifcopenshell.api.root.remove_product(tool.Ifc.get(), product=annotation)


def remove_grid(grid) -> None:
    for axis in all_of(grid):
        _forget_marks(axis)
    tool.Geometry.delete_ifc_object(tool.Ifc.get_object(grid))
    tool.Root.reload_grid_decorator()


def crossings(grids: list) -> list[tuple[Vector, float]]:
    """[(point, how the grid is turned)] where the numbered and the lettered axes that are shown cross."""
    out = []
    for grid in grids:
        lines = [
            [
                world_line(a)
                for a in getattr(grid, which) or ()
                if is_straight(a) and tool.Ifc.get_object(a).visible_get()
            ]
            for which in ("VAxes", "UAxes")
        ]
        for start, end in lines[1]:
            for a, b in lines[0]:
                point = logic.crossing((start.to_2d(), end.to_2d()), (a.to_2d(), b.to_2d()))
                if point and not any((Vector(point) - p.to_2d()).length < 0.01 for p, _t in out):
                    turn = math.atan2(end.y - start.y, end.x - start.x) % (math.pi / 2)
                    out.append((Vector((*point, 0.0)), 0.0 if min(turn, math.pi / 2 - turn) < 1e-5 else turn))
    return out


def shown_tag(name: str) -> str:
    """Of an object: without the class, and without the .001 Blender adds. A name such as 2.1 stays whole."""
    return re.sub(r"\.\d{3}$", "", name.split("/", 1)[-1])
