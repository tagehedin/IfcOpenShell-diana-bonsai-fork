"""Finds the IFC of a .blend that has been moved or copied together with it (fork).

A .blend remembers the full path of its IFC. After copying both to another folder or computer that path is wrong,
and Blender showed the old meshes without any IFC data behind them.
"""

import os
from pathlib import Path, PureWindowsPath

import bpy

import bonsai.tool as tool


def _parts(stored: str) -> list[str]:
    """Folders and file name, whichever system the path was written on."""
    path = PureWindowsPath(stored)  # understands both / and \\
    return [p for p in path.parts if p != path.anchor and p not in ("..", ".")]


def _is_relative(stored: str) -> bool:
    return not PureWindowsPath(stored).anchor


def stored_path() -> str:
    """The full path the .blend points at, or an empty string."""
    stored = tool.Blender.get_bim_props().ifc_file
    if not stored or os.path.isabs(stored):
        return stored
    return os.path.abspath(os.path.join(bpy.path.abspath("//"), stored))


def is_missing() -> bool:
    path = stored_path()
    return bool(path) and not os.path.isfile(path)


def find_beside_blend() -> str:
    """The IFC with the same name next to the .blend, or in the same subfolder as before (IFC/model.ifc)."""
    if not bpy.data.filepath:
        return ""
    folder, parts = Path(bpy.data.filepath).parent, _parts(tool.Blender.get_bim_props().ifc_file)
    for count in (1, 2, 3):
        if count <= len(parts) and (path := folder.joinpath(*parts[-count:])).is_file():
            return str(path)
    return ""


def on_blend_opened() -> None:
    """Called before anything asks for the IFC. The stored path always wins when its file exists."""
    if not is_missing():
        return
    props = tool.Blender.get_bim_props()
    old = props.ifc_file
    if found := find_beside_blend():
        if _is_relative(old):
            found = os.path.relpath(found, os.path.dirname(bpy.data.filepath))
        props.ifc_file = found
        print(f"The IFC is no longer at {old}. Using the one saved with this .blend file: {stored_path()}")
    else:
        print(f"The IFC of this .blend file was not found: {old}. Choose it in Project Info > Locate IFC File.")
