"""Each draw tool remembers the type it drew with last (fork, 2026-12-22).

Blender stores the chosen type as its number in the list, and every tool has another list. After a change of tool that
number pointed at whatever type happened to have it there, or at none: then the name was empty and Add refused with
"No relating type selected". A new type could move the choice in the same way, by taking its place in the list.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.file_token import file_token
from bonsai.bim.module.model import value_live

_last: dict[tuple, int] = {}  # (file, IFC class of the types) -> id of the type
_waiting = False
_tool: str | None = None  # the class of types of the tool that was drawn last
_tool_changed = False
_drawing = False
_height: tuple[float, float] | None = None  # (length of the beam last selected, the height before it)
_slope: tuple[float, float] | None = None  # (slope of the wall or slab last selected, the slope before it)
STANDING = ("IfcWallType", "IfcColumnType", "IfcPileType")


def remember_height(length: float) -> None:
    """Called when a beam becomes active: its length goes into the same setting as the height of new walls."""
    global _height
    now = tool.Model.get_model_props().extrusion_depth
    before = _height[1] if _height and abs(now - _height[0]) < 1e-5 else now
    _height = (length, before)


def restore_height() -> None:
    """The height from before the beam, unless the user has typed another one since."""
    global _height
    props = tool.Model.get_model_props()
    if _height and abs(props.extrusion_depth - _height[0]) < 1e-5:
        with value_live.by_bonsai():
            props.extrusion_depth = _height[1]
    _height = None


def remember_slope(slope: float) -> None:
    """Called when a wall or a slab becomes active: its slope is shown in the same setting as that of new ones."""
    global _slope
    props = tool.Model.get_model_props()
    before = _slope[1] if _slope and abs(props.x_angle - _slope[0]) < 1e-5 else props.x_angle
    with value_live.by_bonsai():
        props.x_angle = slope
    _slope = (props.x_angle, before)


def restore_slope() -> None:
    """The slope from before the selection, unless the user has typed another one since. New walls and floors used to
    lean like the roof that was looked at last, and the wall tool does not even show the setting."""
    global _slope
    props = tool.Model.get_model_props()
    if _slope and abs(props.x_angle - _slope[0]) < 1e-5:
        with value_live.by_bonsai():
            props.x_angle = _slope[1]
    _slope = None


def slope_applied(slope: float) -> None:
    """Called when the selection got a slope. The typed one is theirs then, not that of new elements."""
    global _slope
    typed = tool.Model.get_model_props().x_angle
    if _slope and abs(typed - slope) < 1e-5:
        _slope = (typed, _slope[1])


def forget_slope() -> None:
    """Called when another file is opened."""
    global _slope
    _slope = None


def remember(type_id: str) -> None:
    """Called when a type is chosen, by the user or by an operator."""
    ifc_file = tool.Ifc.get()
    try:
        element = ifc_file.by_id(int(type_id))
    except (AttributeError, RuntimeError, ValueError):
        return
    _last[(file_token(ifc_file), element.is_a())] = element.id()


def _wanted() -> str | None:
    """The type that should be chosen but isn't, or None."""
    from bonsai.bim.module.model.data import AuthoringData

    ifc_file = tool.Ifc.get()
    if ifc_file is None or not AuthoringData.is_loaded:
        return None
    ids = [item[0] for item in AuthoringData.data.get("relating_type_id") or ()]
    if not ids:
        return None
    chosen = tool.Blender.get_enum_safe(tool.Model.get_model_props(), "relating_type_id")
    last = str(_last.get((file_token(ifc_file), AuthoringData.data["ifc_class_current"])))
    if last in ids:
        return last if chosen != last else None
    return ids[0] if chosen not in ids or _tool_changed else None


def _choose() -> None:
    global _waiting, _tool_changed
    _waiting = False
    if _drawing and _tool in STANDING:
        restore_height()
    if _drawing:
        restore_slope()
    if (wanted := _wanted()) is not None:
        tool.Model.get_model_props().relating_type_id = wanted
    _tool_changed = False


def check(ifc_element_type: str | None, drawing: bool = False) -> None:
    """Called when a tool header is drawn. Blender lets nobody change a setting there, so it is done right after.
    drawing: the header shows the settings of new elements, not those of a selected one."""
    global _waiting, _tool, _tool_changed, _drawing
    _drawing = drawing
    if ifc_element_type != _tool:
        _tool, _tool_changed = ifc_element_type, True
    height = drawing and _height is not None and ifc_element_type in STANDING
    slope = drawing and _slope is not None
    if not _waiting and (height or slope or _wanted() is not None):
        _waiting = True
        bpy.app.timers.register(_choose, first_interval=0.0)
