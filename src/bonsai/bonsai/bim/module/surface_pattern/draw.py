# This file was generated with the assistance of an AI coding tool.

"""The joints of material patterns among a drawing's projection lines (cad2/drawing_view.py): plans, elevations and
sections alike. They are hidden behind what stands in front, like every other line."""

from __future__ import annotations

import ifcopenshell.util.element
import numpy as np

from bonsai.bim.module.surface_pattern import core, linked

STEM = "SurfacePattern"
KEY = f"{STEM}-projection"
LAYER = ("A-SURFACEPATTERN", 8)  # ACI 8: thin and grey in the office's CTB, like furniture
SMALLEST = 0.7  # mm on paper: closer lines only make a grey area, so the pattern is left out
FACING = 0.9  # a surface seen more aslant than this is left without


class View:
    """What one drawing shows of the patterns."""

    def __init__(self, drawing, point: np.ndarray, normal: np.ndarray):
        self.point, self.normal = point, normal
        self.shown, self.hidden = core.is_shown(drawing), core.hidden_materials(drawing)
        scale = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Scale") if drawing else None
        self.scale = _number(scale)

    def lines(self, element, co: np.ndarray, tris: np.ndarray, matrix: np.ndarray) -> np.ndarray:
        """World segments (N,2,3). co, tris: the element's mesh in its own axes."""
        import shapely

        empty = np.empty((0, 2, 3))
        if not self.shown or element is None:
            return empty
        towards = -self.normal @ matrix[:3, :3]
        out = []
        for face in core.faces(element, co, tris):
            pitch = min(p for p in face.pattern.pitch if p)
            if face.normal @ towards < FACING or pitch * 1000 * self.scale < SMALLEST:
                continue
            if face.pattern.material in self.hidden:
                continue
            for offset, flat in face.planes():
                shape = shapely.union_all(shapely.polygons(flat), grid_size=1e-5)
                line = face.joints(shape)
                out.append(line[..., :1] * face.x + line[..., 1:] * face.y + face.normal * offset)
        if not out:
            return empty
        return (np.concatenate(out) @ matrix[:3, :3].T) + matrix[:3, 3]

    def linked(self, obj, co: np.ndarray, tris: np.ndarray, elem: np.ndarray, matrix: np.ndarray):
        """The same for each patterned element in a linked model's object, which holds many of them."""
        if not self.shown:
            return
        for element, mine, turn in linked.pieces(obj, elem, tris):
            into = matrix.copy()
            into[:3, :3] = matrix[:3, :3] @ turn
            used, mine = np.unique(mine, return_inverse=True)
            yield self.lines(element, co[used] @ turn, mine.reshape(-1, 3), into)


def _number(scale) -> float:
    """ "1/50" -> 0.02"""
    try:
        top, _, bottom = str(scale).partition("/")
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return 0.02
