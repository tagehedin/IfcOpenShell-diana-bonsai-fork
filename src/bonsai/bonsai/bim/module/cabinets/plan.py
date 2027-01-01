# This file was generated with the assistance of an AI coding tool.

"""Cabinets as an architect draws them in a plan (fork, 2027-01-01).

Pure Python, millimetres, in a cabinet's own frame (logic.py). What lies in the worktop - bowls, tap, hob - is seen; the
cabinet under it is not, so its sides are dashed there. A door of a cupboard is a thin line, a little open."""

from __future__ import annotations

import math

from bonsai.bim.module.cabinets import logic

AJAR = math.radians(12)  # how far a cupboard's door stands open
HINGE_LEFT = ("FRIDGE",)  # so that a fridge and a freezer beside it open away from each other
DOORS = (*logic.COLD, "WARDROBE", "LINEN", "CLEANING")
MACHINE = 20.0  # from the sides of a dishwasher's place to its dashed box
DRAIN = 40.0

Line = list  # of (x, y), the first one repeated when it is closed


def _rect(x0, y0, x1, y1) -> Line:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def _rounded(x0, y0, x1, y1, radius, steps=3) -> Line:
    out = []
    for cx, cy, start in ((x1 - radius, y0 + radius, -90), (x1 - radius, y1 - radius, 0), (x0 + radius, y1 - radius, 90),
                          (x0 + radius, y0 + radius, 180)):  # fmt: skip
        angles = [math.radians(start + 90 * i / steps) for i in range(steps + 1)]
        out += [(cx + radius * math.cos(a), cy + radius * math.sin(a)) for a in angles]
    return [*out, out[0]]


def _circle(x, y, r, sides=16) -> Line:
    out = [(x + r * math.cos(2 * math.pi * i / sides), y + r * math.sin(2 * math.pi * i / sides)) for i in range(sides)]
    return [*out, out[0]]


def flash(x0, y0, x1, y1) -> list[Line]:
    """The sign of a hob: a box with a flash from corner to corner."""
    w, d = x1 - x0, y1 - y0
    return [_rect(x0, y0, x1, y1), [(x0, y1), (x0 + 0.53 * w, y1 - 0.76 * d), (x0 + 0.47 * w, y1 - 0.24 * d), (x1, y0)]]


def in_worktop(kind: str, w: float, d: float) -> list[Line]:
    """What is seen in the worktop over the cabinet."""
    if kind == "OVEN_HOB":
        return flash(*logic.hob(w, d))
    if kind != "SINK_BOWLS":
        return []
    found = logic.bowls(w, d)
    out = [_rounded(*b, min(50.0, (b[2] - b[0]) / 4)) for b in found]
    out += [_circle((b[0] + b[2]) / 2, b[3] - (b[3] - b[1]) * 0.3, min(DRAIN, (b[2] - b[0]) / 6)) for b in found]
    return [*out, _circle(*logic.tap(w, d), 25.0)]


def more(kind: str, w: float, d: float) -> list[tuple[str, Line]]:
    """[(how it is drawn, line)], as furniture.fittings.more"""
    if kind in DOORS:
        n = 2 if kind not in logic.COLD and w > logic.TWO_DOORS else 1
        leaf = w / n
        out, y = leaf * math.cos(AJAR), -d - leaf * math.sin(AJAR)
        left, right = [(0.0, -d), (out, y)], [(w, -d), (w - out, y)]
        return [("PLAIN", line) for line in ([left, right] if n == 2 else [left if kind in HINGE_LEFT else right])]
    if logic.KINDS[kind][0] != "BASE":
        return []
    sides = [[(x, 0.0), (x, -d)] for x in (0.0, w)]
    m = MACHINE
    machine = [_rect(m, -d + 2 * m, w - m, -m)] if kind == "DISHWASHER" else []
    return [("HIDDEN", line) for line in (*sides, *machine)]
