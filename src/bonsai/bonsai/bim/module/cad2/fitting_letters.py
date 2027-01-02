# This file was generated with the assistance of an AI coding tool.

"""The letters of fittings in CAD2 plans: K, F, DM, TM, G (fork, 2027-01-01).

They are text and not lines, so that they can be searched, read aloud and changed in CAD, and they stand upright however
the piece is turned or mirrored. Only whole words, as "TV - 1000-1500 mm", follow the long side of the piece. What they are is in furniture/symbols.py (letters_of); here they are written on the
paper. A letter under a worktop is written, as the machine under it is drawn dashed; one under a floor is not."""

from __future__ import annotations

import numpy as np
from lxml import etree

SVG_NS = "http://www.w3.org/2000/svg"
SMALLEST_SCALE = 1 / 100  # smaller than that a letter is wider than the piece it stands on
UPRIGHT = 0.5  # degrees: a wall is never drawn so exactly that the texts at two sides of it lean the same way
CLASSES = {1.8: "small", 2.5: "regular", 3.5: "large"}  # of the stylesheet, which the DXF takes the heights from too


def readable_angle(along) -> float:
    """Degrees for SVG, where y goes down: read from below, or from the right when it is upright on the paper."""
    angle = float(np.degrees(np.arctan2(along[1], along[0])))
    return round((angle + 90.0 + UPRIGHT) % 180.0 - 90.0 - UPRIGHT, 3) + 0.0


def write(root, letters: list, is_seen, to_paper, scale: float | None) -> int:
    """letters: [(text, place in the model, height in mm on paper, way it is written or None, is it above the cut)].
    is_seen: mask of points that nothing but a worktop hides. Returns how many were written."""
    if not letters or (scale and scale < SMALLEST_SCALE * 0.999):
        return 0
    places = np.array([place for _, place, *_ in letters], np.float64)
    seen = is_seen(places) | np.array([above for *_, above in letters])
    g = etree.Element(f"{{{SVG_NS}}}g")
    g.set("class", "annotation PredefinedType-TEXT")
    ahead = to_paper(places + np.array([(0.0, 0.0, 0.0) if way is None else way for *_, way, _ in letters]))
    for (text, _, height, way, _), (x, y), end, shown in zip(letters, to_paper(places), ahead, seen):
        if not shown:
            continue
        el = etree.SubElement(g, f"{{{SVG_NS}}}text")
        el.set("x", f"{x:.3f}")
        el.set("y", f"{y:.3f}")
        el.set("class", f"PredefinedType-TEXT {CLASSES[min(CLASSES, key=lambda h: abs(h - height))]}")
        el.set("style", "text-anchor: middle; dominant-baseline: central")
        if way is not None and (angle := readable_angle((end[0] - x, end[1] - y))):
            el.set("transform", f"rotate({angle} {x:.3f} {y:.3f})")
        el.text = text
    if len(g):
        root.append(g)  # with the annotations, so the DXF writes them as text
    return len(g)
