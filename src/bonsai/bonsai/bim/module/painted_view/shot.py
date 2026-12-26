# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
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
"""How a picture was taken, kept in the picture file itself: from where, in which light, and what was hidden. So it can
be taken again when the model has changed, on any computer, and nothing about pictures has to go into the IFC
(fork, 2026-12-26)."""

from __future__ import annotations

import json
import os

import bpy
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.cad2 import presentation
from bonsai.bim.module.painted_view import exploded, painter, parts

KEY = "BonsaiPicture"  # the text in the PNG
VERSION = 1


def model_objects(context) -> list:
    """All that could be in a picture, also what is hidden now or lies outside the local view."""
    found = []
    for obj in context.view_layer.objects:
        if obj.type != "MESH" or obj.name.startswith(painter.NEVER):
            continue
        entity = tool.Ifc.get_entity(obj)
        if entity.is_a("IfcObject") if entity is not None else "guids" in obj:  # never the types themselves
            found.append(obj)
    return found


def _id(obj) -> str:
    entity = tool.Ifc.get_entity(obj)
    return getattr(entity, "GlobalId", None) or obj.name


def left_out(context) -> list[str]:
    seen = {o.name for o in context.visible_objects}
    return sorted(_id(o) for o in model_objects(context) if o.name not in seen)


def _origin() -> list[float]:
    """Metres that Bonsai moved the model by when it was opened. It can differ from one time to the next."""
    import ifcopenshell.util.unit

    props = tool.Georeference.get_georeference_props()
    if not getattr(props, "has_blender_offset", False):
        return [0.0, 0.0, 0.0]
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return [float(getattr(props, f"blender_offset_{axis}") or 0) * unit for axis in "xyz"]


def new(context, to_eye, projection, width: int, height: int, indoors: bool, hidden: list[str], **more) -> dict:
    props = context.window_manager.fork_painted_view
    return {
        "version": VERSION,
        "to_eye": np.asarray(to_eye, float).round(7).tolist(),
        "projection": np.asarray(projection, float).round(9).tolist(),
        "width": width,
        "height": height,
        "indoors": bool(indoors),
        "look": props.look,
        "sun": props.sun,
        "faded": bool(props.faded),
        "origin": _origin(),
        "left_out": hidden,
        **more,
    }


def to_eye_now(shot: dict) -> np.ndarray:
    to_eye = np.array(shot["to_eye"], float)
    moved = np.array(shot["origin"], float) - np.array(_origin())  # a point then + moved = the same point now
    back = np.eye(4)
    back[:3, 3] = -moved
    return to_eye @ back


def paint(context, shot: dict):
    """The picture as the model is now, as a PIL image. None when nothing is left to see."""
    hidden, only = set(shot["left_out"]), shot.get("parts")
    objects = [o for o in model_objects(context) if _id(o) not in hidden]
    if only is not None:
        objects = [o for o in objects if parts.part_of(o) in only]
    look, size = presentation.LOOKS[shot["look"]], (shot["width"], shot["height"])
    if apart := shot.get("exploded"):
        found = exploded.gather(context, apart["gap"], apart["around"], apart["by"], objects)
        if found is None:
            return None
        to_eye, projection, shape = exploded.camera(found[1], np.array(apart["ahead"]))
        size = fitted(max(size), shape)
        return painter.paint(context, to_eye, projection, *size, False, False, shot["sun"], look, found[0])
    return painter.paint(
        context, to_eye_now(shot), np.array(shot["projection"], float), *size, shot["indoors"], shot["faded"],
        shot["sun"], look, objects=objects,
    )  # fmt: skip


def fitted(longest: int, shape: float) -> tuple[int, int]:
    return (longest, max(2, round(longest / shape))) if shape >= 1 else (max(2, round(longest * shape)), longest)


def save(image, path: str, shot: dict) -> None:
    """Whole or not at all: a picture on a sheet is never left half written."""
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text(KEY, json.dumps(shot, separators=(",", ":")), zip=True)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    beside = f"{path}.new"
    try:
        image.save(beside, format="PNG", dpi=(300, 300), pnginfo=info)
        os.replace(beside, path)
    finally:
        if os.path.exists(beside):
            os.remove(beside)


_read: dict[str, tuple] = {}  # path: (when it was written, what was read)


def read(path: str) -> dict | None:
    """How the picture was taken. None for photos and pictures from elsewhere."""
    from PIL import Image

    try:
        written = os.stat(path).st_mtime_ns
    except OSError:
        return None
    if path not in _read or _read[path][0] != written:
        shot = None
        try:
            with Image.open(path) as image:
                if image.format == "PNG" and KEY in image.info:
                    shot = _checked(json.loads(image.info[KEY]))
        except Exception:  # a broken file is not one of ours
            shot = None
        _read[path] = written, shot
    return _read[path][1]


def _checked(shot) -> dict | None:
    whole = isinstance(shot, dict) and shot.get("version") == VERSION and shot.get("look") in presentation.LOOKS
    if not whole or np.shape(shot["to_eye"]) != (4, 4) or np.shape(shot["projection"]) != (4, 4):
        return None
    if not all(isinstance(shot[k], int) and 2 <= shot[k] <= 8192 for k in ("width", "height")):
        return None
    shot["left_out"] = [str(i) for i in shot["left_out"]]
    shot.setdefault("origin", [0.0, 0.0, 0.0])
    return shot


def folder() -> str:
    return os.path.join(os.path.dirname(tool.Ifc.get_path() or bpy.data.filepath), "Views")


def new_path(name: str) -> str:
    name, number = bpy.path.clean_name(name), 1
    while os.path.exists(path := os.path.join(folder(), f"{name} {number:02d}.png")):
        number += 1
    return path
