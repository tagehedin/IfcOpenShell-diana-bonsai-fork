"""Each draw tool remembers the type it drew with last (fork, 2026-12-22).

Blender stores the chosen type as its number in the list, and every tool has another list. After a change of tool that
number pointed at whatever type happened to have it there, or at none: then the name was empty and Add refused with
"No relating type selected". A new type could move the choice in the same way, by taking its place in the list.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.file_token import file_token

_last: dict[tuple, int] = {}  # (file, IFC class of the types) -> id of the type
_waiting = False
_tool: str | None = None  # the class of types of the tool that was drawn last
_tool_changed = False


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
    if (wanted := _wanted()) is not None:
        tool.Model.get_model_props().relating_type_id = wanted
    _tool_changed = False


def check(ifc_element_type: str | None) -> None:
    """Called when a tool header is drawn. Blender lets nobody change a setting there, so it is done right after."""
    global _waiting, _tool, _tool_changed
    if ifc_element_type != _tool:
        _tool, _tool_changed = ifc_element_type, True
    if not _waiting and _wanted() is not None:
        _waiting = True
        bpy.app.timers.register(_choose, first_interval=0.0)
