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


_own = ""  # the IFC of the open .blend, when that is a copy of a project


def on_blend_saved(path) -> None:
    path = path if isinstance(path, str) and path else bpy.data.filepath
    if path:
        tool.Blender.get_bim_props().blend_saved_as = os.path.abspath(bpy.path.abspath(path))


def forget() -> None:
    global _own
    _own = ""


def is_a_copy() -> bool:
    return bool(_own) and stored_path() == _own


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _own_ifc_of_a_copy() -> str:
    """A project folder was copied and the original is still there: the copy's .blend points at the original's IFC, and
    saving the copy would write over it. Returns the copy's own IFC, or an empty string when this is no copy."""
    props = tool.Blender.get_bim_props()
    here = bpy.data.filepath
    if not here or not props.ifc_file or _is_relative(props.ifc_file):
        return ""
    stored, folder = stored_path(), os.path.dirname(os.path.abspath(here))
    if before := props.blend_saved_as:
        if _same(os.path.dirname(before), folder):
            return ""  # it is where it was saved
        try:
            own = os.path.join(folder, os.path.relpath(stored, os.path.dirname(before)))
        except ValueError:  # the IFC is on another drive (Windows)
            return ""
        if ".." in Path(os.path.relpath(stored, os.path.dirname(before))).parts:
            return ""  # the IFC did not lie with the .blend
    else:  # saved before Bonsai noted where: a copy when the .blend also lies with the original IFC
        own = find_beside_blend()
        above = Path(stored).parent
        if not own or not any((p / os.path.basename(here)).is_file() for p in (above, above.parent)):
            return ""
    return os.path.normpath(own) if os.path.isfile(own) and not _same(own, stored) else ""


def on_blend_opened() -> None:
    """Called before anything asks for the IFC. The stored path wins when its file exists, unless this .blend is a
    copy that has its own IFC beside it."""
    global _own
    if not is_missing():
        if own := _own_ifc_of_a_copy():
            print(f"This .blend file is a copy. Using the IFC copied with it, {own}, and not {stored_path()}")
            tool.Blender.get_bim_props().ifc_file = _own = own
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
