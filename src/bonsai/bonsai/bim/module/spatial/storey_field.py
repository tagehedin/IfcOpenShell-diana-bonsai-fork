"""The name and height typed in the spatial panel (fork): shown exactly, and undone in the IFC too.

Both are written straight into the IFC when the field changes, not by an operator, so Ctrl+Z brought back the panel
and the object while the IFC silently kept the new name or height.
"""

from __future__ import annotations

import bpy
import ifcopenshell.util.placement
import ifcopenshell.util.unit

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim import rename_undo

_moved: set[int] = set()  # storeys (or other spatial elements) given a height in the panel
_file_key: int | None = None


def format_height(meters: float) -> str:
    """As elsewhere, but never rounded without saying so: 3512.5 mm was shown as 3512 mm."""
    text = tool.Unit.format_distance(meters)
    number, _, unit = text.partition(" ")
    try:
        shown = float(number)
    except ValueError:
        return text  # feet and inches
    exact = meters / ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    if unit != "mm" or abs(shown - exact) < 1e-3:
        return text
    return f"{round(exact, 3):g} {unit}" if abs(exact) < 1e5 else f"{round(exact, 3)} {unit}"


def renamed(element, obj: bpy.types.Object, old_object_name: str, old_name: str | None) -> None:
    rename_undo.record(element, "Name", old_object_name, old_name, obj.name, element.Name)


def height_typed(element) -> None:
    global _file_key
    if _file_key != id(tool.Ifc.get()):
        _moved.clear()
        _file_key = id(tool.Ifc.get())
    _moved.add(element.id())


def sync_after_undo() -> None:
    """Called after every undo and redo. Blender works out where the objects are only after that, hence the timer."""
    if _moved and not bpy.app.timers.is_registered(_sync_heights):
        bpy.app.timers.register(_sync_heights, first_interval=0.0)


def _sync_heights() -> None:
    ifc = tool.Ifc.get()
    if ifc is None or _file_key != id(ifc):
        return
    bpy.context.view_layer.update()
    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc)
    changed = False
    for element_id in _moved:
        try:
            element = ifc.by_id(element_id)
        except RuntimeError:
            continue  # not there at this point in the history
        obj = tool.Ifc.get_object(element)
        if not obj or not element.ObjectPlacement:
            continue
        height = ifcopenshell.util.placement.get_storey_elevation(element) * scale
        if abs(obj.matrix_world[2][3] - height) > 1e-5:
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj)
            changed = True
    if changed:
        from bonsai.bim.handler import refresh_ui_data

        refresh_ui_data()
