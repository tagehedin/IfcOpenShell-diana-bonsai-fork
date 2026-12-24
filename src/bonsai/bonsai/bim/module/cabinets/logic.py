"""Cabinets: which modules fit a run, and the boxes each cabinet is made of (fork, 2026-12-22).

Pure Python, millimetres. A cabinet's own frame: X along the wall (left to right seen from the room), Y towards the wall
with the back at 0 and the front at -depth, Z up from its underside. Sizes as in the office's kitchens and wardrobes."""

from __future__ import annotations

MODULES = (600, 400)  # tried in this order; the rest of the run becomes a filler
SMALLEST_FILLER = 5.0
PLINTH, PLINTH_RECESS = 150.0, 70.0
FRONT, GAP, BOARD = 18.0, 3.0, 18.0
WORKTOP, WORKTOP_OVERHANG = 30.0, 10.0

# run: name in the panel, underside, height, depth, the kind a new run gets
RUNS = {
    "BASE": ("Base", 0.0, 870.0, 600.0, "DRAWERS"),
    "WALL": ("Wall", 1414.0, 704.0, 350.0, "WALL"),
    "TALL": ("Tall", 0.0, 2118.0, 600.0, "TALL"),
    "WARDROBE": ("Wardrobe", 0.0, 2118.0, 600.0, "WARDROBE"),
}
# kind: run, name in the panel, name in the model, front edges as parts of the height above the plinth
KINDS = {
    "DRAWERS": ("BASE", "Drawers", "Bänkskåp", (0.0, 1 / 3, 2 / 3, 1.0)),
    "DOOR": ("BASE", "Door", "Bänkskåp lucka", (0.0, 1.0)),
    "SINK": ("BASE", "Sink", "Diskbänkskåp", (0.0, 1.0)),
    "BASE_OVEN": ("BASE", "Oven", "Ugnsskåp låg", (0.0, 0.17, 1.0)),
    "BASE_OPEN": ("BASE", "Open Shelves", "Öppet bänkskåp", ()),
    "WALL": ("WALL", "Door", "Väggskåp", (0.0, 1.0)),
    "WALL_OPEN": ("WALL", "Open Shelves", "Öppet väggskåp", ()),
    "TALL": ("TALL", "Doors", "Högskåp", (0.0, 0.64, 1.0)),
    "TALL_OVEN": ("TALL", "Oven", "Ugnsskåp", (0.0, 0.32, 0.62, 1.0)),
    "WARDROBE": ("WARDROBE", "Door", "Garderob", (0.0, 1.0)),
}
OVEN_FRONT = {"BASE_OVEN": 1, "TALL_OVEN": 1}  # which front is the appliance


class CabinetError(ValueError):
    """What is wrong, in words for the user."""


def split(length: float) -> tuple[list[int], float]:
    """(module widths, filler) for a run of this length."""
    rest, widths = length + 0.5, []  # half a millimetre of slack: a snapped 2400 may be 2399.9999
    for module in MODULES:
        while rest >= module:
            widths.append(module)
            rest -= module
    if not widths:
        raise CabinetError(f"The run is {length:.0f} mm. The smallest cabinet is {min(MODULES)} mm wide.")
    filler = rest - 0.5
    return widths, round(filler, 1) if filler >= SMALLEST_FILLER else 0.0


def place(widths: list[int], filler: float, filler_first: bool) -> tuple[list[tuple[float, int]], float | None]:
    """([(x, width) of each cabinet], x of the filler)"""
    x = filler if filler_first else 0.0
    out = []
    for width in widths:
        out.append((x, width))
        x += width
    return out, (0.0 if filler_first else x) if filler else None


def joints(length: float, filler_at_start: bool, on_right: bool) -> list[float]:
    """Where one cabinet meets the next, measured from where the user began to draw. Empty for a run that is too short.
    Same order as builder.make_run, which begins at the other end when the room is on the left."""
    try:
        widths, filler = split(length)
    except CabinetError:
        return []
    cabinets, filler_x = place(widths, filler, filler_at_start == on_right)
    edges = {x for x, _ in cabinets} | {x + width for x, width in cabinets}
    out = sorted(x if on_right else length - x for x in edges)
    return [x for x in out if 1.0 < x < length - 1.0]


def text(length: float) -> str:
    widths, filler = split(length)
    parts = [f"{widths.count(m)} x {m}" for m in MODULES if m in widths]
    return ", ".join(parts + ([f"filler {filler:.0f}"] if filler else []))


def boxes(kind: str, width: float, depth: float, height: float) -> list[tuple[str, tuple]]:
    """[(part, (x0, y0, z0, x1, y1, z1))]; parts: plinth, carcass, front, oven"""
    if min(width, depth - PLINTH_RECESS - FRONT, height - PLINTH) < 100:
        raise CabinetError("The cabinet is too small.")
    run, _, _, edges = KINDS[kind]
    bottom = 0.0 if run == "WALL" else PLINTH
    out = [("plinth", (0.0, -depth + PLINTH_RECESS, 0.0, width, 0.0, PLINTH))] if bottom else []
    if not edges:
        back, inside = -BOARD, width - 2 * BOARD
        out.append(("carcass", (0.0, -depth, bottom, BOARD, 0.0, height)))
        out.append(("carcass", (width - BOARD, -depth, bottom, width, 0.0, height)))
        out.append(("carcass", (BOARD, back, bottom, BOARD + inside, 0.0, height)))
        for z in (bottom, (bottom + height - BOARD) / 2, height - BOARD):
            out.append(("carcass", (BOARD, -depth, z, BOARD + inside, back, z + BOARD)))
        return out
    out.append(("carcass", (0.0, -depth + FRONT, bottom, width, 0.0, height)))
    half = GAP / 2
    for i, (a, b) in enumerate(zip(edges, edges[1:])):
        z0, z1 = (bottom + e * (height - bottom) for e in (a, b))
        part = "oven" if OVEN_FRONT.get(kind) == i else "front"
        out.append((part, (half, -depth, z0 + half, width - half, -depth + FRONT, z1 - half)))
    return out
