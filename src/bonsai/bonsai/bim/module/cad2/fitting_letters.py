# This file was generated with the assistance of an AI coding tool.

"""The letters of fittings in CAD2 plans: K, F, DM, TM, G (fork, 2027-01-01).

They are text and not lines, so that they can be searched, read aloud and changed in CAD, and they stand upright however
the piece is turned or mirrored. What they are is in furniture/symbols.py (letters_of); here they are written on the
paper. A letter under a worktop is written, as the machine under it is drawn dashed; one under a floor is not."""

from __future__ import annotations

import numpy as np
from lxml import etree

SVG_NS = "http://www.w3.org/2000/svg"
SMALLEST_SCALE = 1 / 100  # smaller than that a letter is wider than the piece it stands on
CLASSES = {1.8: "small", 2.5: "regular", 3.5: "large"}  # of the stylesheet, which the DXF takes the heights from too


def write(root, letters: list, is_seen, to_paper, scale: float | None) -> int:
    """letters: [(text, place in the model, height in mm on paper, is it above the cut)]. is_seen: mask of points that
    nothing but a worktop hides. Returns how many were written."""
    if not letters or (scale and scale < SMALLEST_SCALE * 0.999):
        return 0
    places = np.array([place for _, place, _, _ in letters], np.float64)
    seen = is_seen(places) | np.array([above for *_, above in letters])
    g = etree.Element(f"{{{SVG_NS}}}g")
    g.set("class", "annotation PredefinedType-TEXT")
    for (text, _, height, _), (x, y), shown in zip(letters, to_paper(places), seen):
        if not shown:
            continue
        el = etree.SubElement(g, f"{{{SVG_NS}}}text")
        el.set("x", f"{x:.3f}")
        el.set("y", f"{y:.3f}")
        el.set("class", f"PredefinedType-TEXT {CLASSES[min(CLASSES, key=lambda h: abs(h - height))]}")
        el.set("style", "text-anchor: middle; dominant-baseline: central")
        el.text = text
    if len(g):
        root.append(g)  # with the annotations, so the DXF writes them as text
    return len(g)
