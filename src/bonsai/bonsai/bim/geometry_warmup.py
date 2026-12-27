"""Loads the parts of the geometry library in the background after Blender has started (fork, Windows only).

The library is some eighty files that are loaded when first needed. On Martin's Windows machine (2026-12-22) the
first import after every start of Blender took 31-61 s and the next one 0.75 s: about 5 s per file, probably
because security software checks each of them. Loading them here moves that wait to a time when nobody is waiting.
A file that is already loaded costs nothing, and an import started meanwhile waits no longer than it did before.

Every file is loaded by a call of its own, after the files it needs. Windows loads one library at a time, so while a
call runs, closing Blender or importing another module has to wait for it, and a call cannot be broken off. Asking for
the OpenCASCADE kernel alone brought sixteen files in one call: 98 s on 2026-12-27, and Blender was very slow to close.
"""

import ctypes
import os
import sys
import threading
import time

import bpy

# In the order an import needs them, the common case first, and each file after the ones it depends on.
PARTS = (
    "ifcopenshell_parse_schema_ifc4",
    "ifcopenshell_geometry_mapping_ifc4",
    "ifcopenshell_geometry_kernel_cgalsimple",
    "ifcopenshell_geometry_kernel_cgal",
    "TKernel",
    "TKMath",
    "TKG2d",
    "TKG3d",
    "TKGeomBase",
    "TKBRep",
    "TKGeomAlgo",
    "TKTopAlgo",
    "TKPrim",
    "TKShHealing",
    "TKBO",
    "TKBool",
    "TKFillet",
    "TKOffset",
    "TKMesh",
    "ifcopenshell_geometry_kernel_opencascade",
    "ifcopenshell_geometry_tree_opencascade_brep",
    "ifcopenshell_geometry_tree_opencascade_trianglebvh",
    "ifcopenshell_parse_schema_ifc2x3",
    "ifcopenshell_geometry_mapping_ifc2x3",
    "manifold",
    "ifcopenshell_geometry_kernel_manifold",
    "ifcopenshell_parse_schema_ifc4x3_add2",
    "ifcopenshell_geometry_mapping_ifc4x3_add2",
)
SLOW = 0.5  # s, worth a line in the console

_thread: threading.Thread | None = None
_stop = threading.Event()


def load_parts(folder: str) -> dict[str, float]:
    """Runs in its own thread, so nothing of Blender may be touched here. ctypes lets Blender run on meanwhile."""
    suffix = ".dll" if sys.platform == "win32" else ".so"
    times: dict[str, float] = {}
    for name in PARTS:
        if _stop.is_set():
            break
        path = os.path.join(folder, name + suffix)
        if not os.path.isfile(path):
            continue
        started = time.perf_counter()
        try:
            ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)
        except OSError as error:
            print(f"Geometry library: {name} could not be loaded in advance: {error}")
            continue
        times[name] = time.perf_counter() - started
    if slow := {name: seconds for name, seconds in times.items() if seconds > SLOW}:
        parts = ", ".join(f"{name.removeprefix('ifcopenshell_')} {seconds:.1f} s" for name, seconds in slow.items())
        how = "stopped after" if _stop.is_set() else "loaded in the background in"
        print(f"Geometry library {how} {sum(times.values()):.1f} s, {len(times)} files ({parts})")
    return times


def _start() -> None:
    global _thread
    import ifcopenshell

    folder = os.path.dirname(os.path.abspath(ifcopenshell.__file__))
    _thread = threading.Thread(target=load_parts, args=(folder,), name="bonsai-geometry-warmup", daemon=True)
    _thread.start()


def register() -> None:
    _stop.clear()
    if sys.platform == "win32" and not bpy.app.background:
        bpy.app.timers.register(_start, first_interval=0.5)


def unregister() -> None:
    _stop.set()
    if bpy.app.timers.is_registered(_start):
        bpy.app.timers.unregister(_start)
