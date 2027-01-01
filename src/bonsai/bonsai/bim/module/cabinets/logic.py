"""Cabinets: which modules fit a run, and the boxes each cabinet is made of (fork, 2026-12-22).

Pure Python, millimetres. A cabinet's own frame: X along the wall (left to right seen from the room), Y towards the wall
with the back at 0 and the front at -depth, Z up from its underside. Sizes as in the office's kitchens and wardrobes."""

from __future__ import annotations

import dataclasses

MODULES = (600, 400)  # tried in this order; the rest of the run becomes a filler
WIDTHS = (200, 300, 400, 450, 500, 600, 800, 1000)  # those a kitchen is bought in; any other can be typed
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
    "SINK_BOWLS": ("BASE", "Sink with Two Bowls", "Diskbänkskåp två hoar", (0.0, 1.0)),
    "OVEN_HOB": ("BASE", "Oven and Hob", "Ugnsskåp med häll", (0.0, 0.15, 0.83, 1.0)),
    "DISHWASHER": ("BASE", "Dishwasher", "Diskmaskin integrerad", (0.0, 0.82, 1.0)),
    "WALL_DOUBLE": ("WALL", "Two Doors", "Väggskåp två luckor", (0.0, 1.0)),
    "MICROWAVE": ("WALL", "Microwave", "Väggskåp mikro", (0.0, 0.53, 1.0)),
    "HOOD": ("WALL", "Cooker Hood", "Fläktskåp", (0.0, 1.0)),
    "ABOVE_FRIDGE": ("WALL", "Above Fridge", "Överskåp kyl och frys", (0.0, 1.0)),
    "FRIDGE": ("TALL", "Fridge", "Kylskåp", (0.0, 1.0)),
    "FREEZER": ("TALL", "Freezer", "Frysskåp", (0.0, 1.0)),
    "FRIDGE_FREEZER": ("TALL", "Fridge and Freezer", "Kyl och frys", (0.0, 0.38, 1.0)),
    "LINEN": ("WARDROBE", "Linen Cupboard", "Linneskåp", (0.0, 1.0)),
    "CLEANING": ("WARDROBE", "Cleaning Cupboard", "Städskåp", (0.0, 1.0)),
}
OVEN_FRONT = {  # which fronts are the appliance
    "BASE_OVEN": (1,),
    "TALL_OVEN": (1,),
    "OVEN_HOB": (1, 2),
    "MICROWAVE": (0,),
}
COLD = ("FRIDGE", "FREEZER", "FRIDGE_FREEZER")  # an appliance as tall as a cupboard, not a cabinet with a front
# kind: underside, height, depth where they are not those of its run
USUAL = {
    "ABOVE_FRIDGE": (1850.0, 250.0, 600.0),
    "FRIDGE": (0.0, 1850.0, 640.0),
    "FREEZER": (0.0, 1850.0, 640.0),
    "FRIDGE_FREEZER": (0.0, 1850.0, 640.0),
}
APPLIANCE = "IfcElectricAppliance"
# kind: class, predefined type; the others are furniture
APPLIANCES = {
    "DISHWASHER": (APPLIANCE, "DISHWASHER"),
    "FRIDGE": (APPLIANCE, "REFRIGERATOR"),
    "FREEZER": (APPLIANCE, "FREEZER"),
    "FRIDGE_FREEZER": (APPLIANCE, "FRIDGE_FREEZER"),
}
LETTERS = {  # what a plan writes on them
    "DISHWASHER": "DM",
    "MICROWAVE": "M",
    "TALL_OVEN": "U",
    "FRIDGE": "K",
    "FREEZER": "F",
    "FRIDGE_FREEZER": "K/F",
    "WARDROBE": "G",
    "LINEN": "L",
    "CLEANING": "ST",
}
TWO_DOORS = 650.0  # a door is not made wider than this
SPLIT = (
    "DOOR",
    "SINK",
    "SINK_BOWLS",
    "WALL",
    "TALL",
    "WARDROBE",
    "ABOVE_FRIDGE",
    "LINEN",
    "CLEANING",
)  # those that get two
HOOD = 45.0  # height of the hood under its cabinet
# the pieces of a row that are no cabinets: whose height they have, name in the panel, name in the model
LOOSE = {
    "FILLER": ("BASE", "Filler", "Passbit"),
    "FILLER_TALL": ("TALL", "Filler, Tall", "Passbit"),
    "PANEL": ("BASE", "End Panel", "Täcksida"),
    "PANEL_TALL": ("TALL", "End Panel, Tall", "Täcksida"),
}
PANEL_WIDTH = 16.0


class CabinetError(ValueError):
    """What is wrong, in words for the user."""


def usual(kind: str) -> tuple[float, float, float]:
    """(underside, height, depth) of a kind"""
    _, underside, height, depth, _ = RUNS[KINDS[kind][0]]
    return USUAL.get(kind, (underside, height, depth))


def letter_of(data: dict) -> str:
    """What a plan writes on a cabinet: what was typed on its card, else what its kind has."""
    letter = data.get("letter")
    return LETTERS.get(data["kind"], "") if letter is None else letter


def modules(first: float = MODULES[0]) -> tuple:
    """The widths a run is filled with: the wanted one as often as it fits, then the smaller usual ones."""
    return (first, *(m for m in MODULES if m < first))


def split(length: float, first: float = MODULES[0]) -> tuple[list[int], float]:
    """(module widths, filler) for a run of this length."""
    rest, widths = length + 0.5, []  # half a millimetre of slack: a snapped 2400 may be 2399.9999
    for module in modules(first):
        while rest >= module:
            widths.append(module)
            rest -= module
    if not widths:
        raise CabinetError(f"The run is {length:.0f} mm. The smallest cabinet is {min(modules(first)):.0f} mm wide.")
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


def joints(length: float, filler_at_start: bool, on_right: bool, first: float = MODULES[0]) -> list[float]:
    """Where one cabinet meets the next, measured from where the user began to draw. Empty for a run that is too short.
    Same order as builder.make_run, which begins at the other end when the room is on the left."""
    try:
        widths, filler = split(length, first)
    except CabinetError:
        return []
    cabinets, filler_x = place(widths, filler, filler_at_start == on_right)
    edges = {x for x, _ in cabinets} | {x + width for x, width in cabinets}
    out = sorted(x if on_right else length - x for x in edges)
    return [x for x in out if 1.0 < x < length - 1.0]


def text(length: float, first: float = MODULES[0]) -> str:
    widths, filler = split(length, first)
    parts = [f"{widths.count(m)} x {m:g}" for m in modules(first) if m in widths]
    return ", ".join(parts + ([f"filler {filler:.0f}"] if filler else []))


def boxes(kind: str, width: float, depth: float, height: float, plinth: float = PLINTH) -> list[tuple[str, tuple]]:
    """[(part, (x0, y0, z0, x1, y1, z1))]; parts: plinth, carcass, front, oven, appliance, steel. What stands in the
    worktop over the cabinet is not among them, see in_worktop."""
    run, _, _, edges = KINDS[kind]
    bottom = 0.0 if run == "WALL" or kind in COLD else plinth
    if min(width, depth - PLINTH_RECESS - FRONT, height - bottom) < 100:
        raise CabinetError("The cabinet is too small.")
    if kind in COLD:
        return _appliance(edges, width, depth, height)
    out = [("plinth", (0.0, -depth + PLINTH_RECESS, 0.0, width, 0.0, bottom))] if bottom else []
    if not edges:
        back, inside = -BOARD, width - 2 * BOARD
        out.append(("carcass", (0.0, -depth, bottom, BOARD, 0.0, height)))
        out.append(("carcass", (width - BOARD, -depth, bottom, width, 0.0, height)))
        out.append(("carcass", (BOARD, back, bottom, BOARD + inside, 0.0, height)))
        for z in (bottom, (bottom + height - BOARD) / 2, height - BOARD):
            out.append(("carcass", (BOARD, -depth, z, BOARD + inside, back, z + BOARD)))
        return out
    if kind == "HOOD":
        out.append(("steel", (0.0, -depth, 0.0, width, 0.0, HOOD)))
        bottom = HOOD
    if kind == "SINK_BOWLS":  # open at the top, or the bowls would be full of cabinet
        b, face = BOARD, -depth + FRONT
        out += [("carcass", (x, face, bottom, x + b, 0.0, height)) for x in (0.0, width - b)]
        out += [("carcass", (b, face, bottom, width - b, 0.0, bottom + b))]
        out += [("carcass", (b, y, bottom + b, width - b, y + b, height)) for y in (face, -b)]
    else:
        out.append(("carcass", (0.0, -depth + FRONT, bottom, width, 0.0, height)))
    half = GAP / 2
    doors = 2 if kind == "WALL_DOUBLE" or (kind in SPLIT and width > TWO_DOORS) else 1
    for i, (a, b) in enumerate(zip(edges, edges[1:])):
        z0, z1 = (bottom + e * (height - bottom) for e in (a, b))
        part = "oven" if i in OVEN_FRONT.get(kind, ()) else "front"
        for j in range(doors):
            x0, x1 = width * j / doors, width * (j + 1) / doors
            out.append((part, (x0 + half, -depth, z0 + half, x1 - half, -depth + FRONT, z1 - half)))
    return out


def _appliance(edges, width: float, depth: float, height: float) -> list[tuple[str, tuple]]:
    """A fridge that stands on the floor: a body, a door for each part of it, and upright handles."""
    handle, door = 30.0, 50.0
    out = [("appliance", (0.0, -depth + handle + door, 0.0, width, 0.0, height))]
    for a, b in zip(edges, edges[1:]):
        z0, z1 = max(a * height, 8.0) + 2, b * height - 2
        out.append(("appliance", (2.0, -depth + handle, z0, width - 2, -depth + handle + door, z1)))
        long = min(600.0, (z1 - z0) * 0.5)
        low = z1 - long - 60 if a == 0.0 and b < 1.0 else z0 + 60 if b < 1.0 or a > 0.0 else (z0 + z1 - long) / 2
        out.append(("steel", (width - 60, -depth, low, width - 40, -depth + handle, low + long)))
    return out


# --- what stands in the worktop over a cabinet ---

BOWLS = (385.0, 320.0)  # widths of the two bowls in a cabinet of 800, and how deep they are in plan
BOWL_DEPTH, BOWL_BACK, BOWL_GAP = 470.0, 70.0, 20.0
TAP_BACK, TAP_HEIGHT, TAP = 40.0, 340.0, 20.0  # from the wall to its middle, over the worktop, its width
HOB, HOB_BACK, HOB_HEIGHT = (590.0, 520.0), 40.0, 6.0


def bowls(width: float, depth: float) -> list[tuple[float, float, float, float]]:
    """(x0, y0, x1, y1) of the two bowls of a sink, the larger one to the left."""
    f = min(1.0, (width - 2 * BOARD - 14) / (sum(BOWLS) + BOWL_GAP))
    first, second, gap = BOWLS[0] * f, BOWLS[1] * f, BOWL_GAP * f
    deep = min(BOWL_DEPTH, depth - BOWL_BACK - 60)
    x = (width - first - second - gap) / 2
    y0, y1 = -BOWL_BACK - deep, -BOWL_BACK
    return [(x, y0, x + first, y1), (x + first + gap, y0, x + first + gap + second, y1)]


def tap(width: float, depth: float) -> tuple[float, float]:
    """The middle of the tap, behind the gap between the bowls."""
    a, b = bowls(width, depth)
    return (a[2] + b[0]) / 2, -TAP_BACK


def hob(width: float, depth: float) -> tuple[float, float, float, float]:
    w, d = min(HOB[0], width - 10), min(HOB[1], depth - HOB_BACK - 30)
    return (width - w) / 2, -HOB_BACK - d, (width + w) / 2, -HOB_BACK


def holes(kind: str, width: float, depth: float) -> list[tuple[float, float, float, float]]:
    """What is cut out of the worktop over a cabinet."""
    return bowls(width, depth) if kind == "SINK_BOWLS" else []


def in_worktop(kind: str, width: float, depth: float, height: float) -> list[tuple[str, tuple]]:
    """The sink with its tap, or the hob, as boxes like those of the cabinet they belong to. They lie in and on a
    worktop of the usual thickness, so they reach above the cabinet's own height."""
    top = height + WORKTOP
    if kind == "OVEN_HOB":
        x0, y0, x1, y1 = hob(width, depth)
        return [("oven", (x0, y0, top, x1, y1, top + HOB_HEIGHT))]
    if kind != "SINK_BOWLS":
        return []
    (a0, y0, a1, y1), (b0, _, b1, _) = bowls(width, depth)
    t, rim, deep = 3.0, 12.0, 180.0
    flat = (top, top + 2.0)
    out = [(x0, y0 - rim, flat[0], x1, y1 + rim, flat[1]) for x0, x1 in ((a0 - rim, a0), (a1, b0), (b1, b1 + rim))]
    for x0, x1 in ((a0, a1), (b0, b1)):
        out += [(x0, y0 - rim, flat[0], x1, y0, flat[1]), (x0, y1, flat[0], x1, y1 + rim, flat[1])]
        low = top - deep
        out += [(x0, y0, low, x1, y1, low + t)]
        out += [(x, y0, low + t, x + t, y1, top) for x in (x0, x1 - t)]
        out += [(x0 + t, y, low + t, x1 - t, y + t, top) for y in (y0, y1 - t)]
    x, y = tap(width, depth)
    half = TAP / 2
    base = top + 2.0 if y - half < y1 + rim else top
    out.append((x - half, y - half, base, x + half, y + half, top + TAP_HEIGHT))
    out.append((x - half, y - half - 170, top + TAP_HEIGHT - TAP, x + half, y - half, top + TAP_HEIGHT))
    return [("steel", box) for box in out]


# --- a row as a list of pieces, from left to right ---


@dataclasses.dataclass
class Piece:
    kind: str  # of KINDS or LOOSE
    width: float
    depth: float = 0.0  # 0, and the same for the height: as the others in the row
    height: float = 0.0
    plinth: float = PLINTH
    letter: str | None = None
    materials: dict | None = None
    mirrored: bool = False  # it has the mirror image of its type
    element: object = None  # the one that stands there
    x: float = 0.0  # where it begins


def run_of(kind: str) -> str:
    return LOOSE[kind][0] if kind in LOOSE else KINDS[kind][0]


# names that tell them apart where low, tall and hung ones are in one list
APART = {"TALL": "Tall Cabinet", "TALL_OVEN": "Oven, Tall", "WARDROBE": "Wardrobe", "WALL_OPEN": "Open Shelves, Wall"}


def name_of(kind: str) -> str:
    return LOOSE[kind][1] if kind in LOOSE else APART.get(kind) or KINDS[kind][1]


def can_stand_in(on_wall: bool, above_fridge: bool = False) -> list[str]:
    """The kinds of a row that hangs on the wall, or of one that stands on the floor: there low and tall ones mix.
    above_fridge: the row hangs higher up than wall cabinets do, over a fridge; that kind is for such a row only."""
    found = [k for k in KINDS if (KINDS[k][0] == "WALL") == on_wall and (k != "ABOVE_FRIDGE" or above_fridge)]
    return found + [k for k in LOOSE if not (on_wall and k.endswith("TALL"))]


def fill(pieces: list[Piece], length: float, to_the_left: bool) -> list[Piece]:
    """The pieces with the rest of the length as a filler at one end: the one that is there already grows. Raises when
    they are too long together."""
    left = length - sum(p.width for p in pieces)
    if left < -0.5:
        raise CabinetError(f"The pieces are {-left:.0f} mm longer than the run.")
    if left < SMALLEST_FILLER or not pieces:
        return list(pieces)
    end = 0 if to_the_left else len(pieces) - 1
    last = pieces[end]
    if last.kind.startswith("FILLER"):
        return [dataclasses.replace(p, width=round(p.width + left, 1)) if p is last else p for p in pieces]
    kind = "FILLER_TALL" if run_of(last.kind) in ("TALL", "WARDROBE") else "FILLER"
    new = Piece(kind, round(left, 1))
    return [new, *pieces] if to_the_left else [*pieces, new]


def holes_over(piece: Piece) -> list[tuple[float, float, float, float]]:
    """What is cut out of the worktop for a piece, from the left end of the row."""
    if piece.kind not in KINDS:
        return []
    found = holes(piece.kind, piece.width, piece.depth)
    if piece.mirrored:
        found = [(piece.width - c, b, piece.width - a, d) for a, b, c, d in found]
    return [(piece.x + a, b, piece.x + c, d) for a, b, c, d in found]


def set_out(pieces: list[Piece]) -> None:
    """Write where each of them begins."""
    x = 0.0
    for piece in pieces:
        piece.x = round(x, 3)
        x += piece.width


def write_list(pieces: list) -> str:
    """The row as text: Filler 150, Drawers 800. It can be copied to another row (read_list)."""
    return ", ".join(f"{name_of(kind).replace(',', '')} {width:g}" for kind, width in pieces)


def _kind_called(name: str, among: list[str] | None) -> str:
    """A kind by its key, by what the list calls it, or by the beginning of that when only one begins so."""
    kinds = among or [*KINDS, *LOOSE]
    if name in kinds:
        return name
    names = {kind: name_of(kind).replace(",", "").lower() for kind in kinds}
    name = name.lower()
    same = [k for k, n in names.items() if n == name] or [k for k, n in names.items() if name and n.startswith(name)]
    if not same and name.upper() in (*KINDS, *LOOSE):
        return name.upper()  # one of another row: whoever asked says so
    if len(same) > 1:
        raise CabinetError(f"{name} can be {' or '.join(name_of(k) for k in same[:4])}.")
    if not same:
        raise CabinetError(f"There is no piece called {name}.")
    return same[0]


def read_list(text: str, among: list[str] | None = None) -> list[tuple[str, float]]:
    """ "Filler 150, Drawers 800" or "FILLER 150, DRAWERS 800" -> [(kind, width)]. among: the kinds there can be."""
    out = []
    for word in filter(None, (w.strip() for w in text.split(","))):
        kind, _, width = word.rpartition(" ")
        try:
            width = float(width)
        except ValueError:
            raise CabinetError(f"{word}: write a kind and a width, such as Drawers 800.") from None
        out.append((_kind_called(kind.strip(), among), width))
    return out
