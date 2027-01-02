# This file was generated with the assistance of an AI coding tool.

"""The fixed things of a flat: shower, laundry, mirror cabinet, shelves and hooks, TV, electrical cabinet (fork, 2027-01-01).

Pure Python, millimetres, in the same frame as logic.py. Besides its solids a fitting has its symbol in plans: a list of
lines of its own, as an architect draws it, and not the outline that furniture gets. Sizes as on Swedish housing plans."""

from __future__ import annotations

import math

from bonsai.bim.module.furniture.side_shapes import FRONT, SIDE

FURNITURE, SANITARY, APPLIANCE = "IfcFurniture", "IfcSanitaryTerminal", "IfcElectricAppliance"
AUDIOVISUAL, VALVE, BOARD = "IfcAudioVisualAppliance", "IfcValve", "IfcElectricDistributionBoard"
TRANSPORT, SWITCH = "IfcTransportElement", "IfcSwitchingDevice"
STEEL, WHITE, BLACK = "Rostfritt stål", "Vitt stål", "Svart stål"

# as logic.KINDS: name in the panel, name in the model, type class, predefined type, (width, depth, height), {part: material}
KINDS = {
    "SHOWER_CORNER": (
        "Shower Corner",
        "Duschhörna",
        SANITARY,
        "SHOWER",
        (900, 800, 1900),
        {"main": STEEL, "glass": "Glas"},
    ),
    "SHOWER_MIXER": ("Shower Mixer and Head", "Duschblandare", VALVE, "MIXING", (365, 340, 1000), {"main": STEEL}),
    "WASHING_MACHINE": (
        "Washing Machine",
        "Tvättmaskin",
        APPLIANCE,
        "WASHINGMACHINE",
        (600, 620, 850),
        {"main": WHITE, "glass": "Svart glas"},
    ),
    "DRYER": (
        "Tumble Dryer",
        "Torktumlare",
        APPLIANCE,
        "TUMBLEDRYER",
        (600, 620, 850),
        {"main": WHITE, "glass": "Svart glas"},
    ),
    "MIRROR_CABINET": (
        "Mirror Cabinet",
        "Spegelskåp",
        FURNITURE,
        "CABINET",
        (600, 126, 640),
        {"main": "Vit lucka", "glass": "Spegel"},
    ),
    "TOWEL_RAIL": ("Towel Rail", "Handdukstork", FURNITURE, "TOWELRAIL", (32, 98, 1405), {"main": STEEL}),
    "PAPER_HOLDER": (
        "Toilet-Paper Holder",
        "Toalettpappershållare",
        FURNITURE,
        "PAPERHOLDER",
        (128, 100, 97),
        {"main": STEEL, "legs": "Vit textil"},
    ),
    "COAT_SHELF": (
        "Coat and Hat Shelf",
        "Kapphylla",
        FURNITURE,
        "SHELF",
        (1000, 300, 92),
        {"main": "Ek", "legs": STEEL},
    ),
    "HOOKS": ("Row of Hooks", "Kroklist", FURNITURE, "HOOKS", (255, 25, 45), {"main": STEEL}),
    "WALL_SHELF": ("Wall Shelf", "Vägghylla", FURNITURE, "SHELF", (1000, 250, 22), {"main": "Ek"}),
    "SLIDING_WARDROBE": (
        "Wardrobe with Sliding Doors",
        "Skjutdörrsgarderob",
        FURNITURE,
        "CABINET",
        (1800, 650, 2400),
        {"main": "Vit lucka", "legs": STEEL},
    ),
    "SLIDING_DOORS": (
        "Sliding Doors for a Niche",
        "Skjutdörrar",
        FURNITURE,
        "CABINET",
        (1800, 90, 2400),
        {"main": "Vit lucka", "legs": STEEL},
    ),
    "TV": ("TV on the Wall", "TV vägg", AUDIOVISUAL, "DISPLAY", (1262, 58, 725), {"main": "Svart glas", "legs": BLACK}),
    "TV_STAND": (
        "TV on Feet",
        "TV på fot",
        AUDIOVISUAL,
        "DISPLAY",
        (1262, 250, 790),
        {"main": "Svart glas", "legs": BLACK},
    ),
    "TV_BENCH": ("TV Bench", "TV-bänk", FURNITURE, "SIDEBOARD", (1500, 300, 475), {"main": "Björk", "legs": BLACK}),
    "COFFEE_TABLE": ("Coffee Table", "Soffbord", FURNITURE, "TABLE", (1400, 700, 400), {"main": "Ek", "legs": BLACK}),
    "WHEELCHAIR": (
        "Wheelchair",
        "Rullstol",
        FURNITURE,
        "WHEELCHAIR",
        (688, 1096, 909),
        {"main": "Grå textil", "legs": BLACK},
    ),
    "LIFT": (
        "Lift",
        "Hiss",
        TRANSPORT,
        "ELEVATOR",
        (1650, 2540, 2200),
        {"main": STEEL, "legs": "Vitt stål"},
    ),
    "LIFT_BUTTON": ("Lift Button", "Hissknapp", SWITCH, "MOMENTARYSWITCH", (100, 100, 250), {"main": STEEL}),
    "ELBOW_SWITCH": ("Elbow Switch", "Armbågskontakt", SWITCH, "MOMENTARYSWITCH", (95, 22, 250), {"main": STEEL}),
    "CONSUMER_UNIT": (
        "Electrical Cabinet",
        "Elcentral",
        BOARD,
        "CONSUMERUNIT",
        (445, 100, 755),
        {"main": WHITE},
    ),
}
# how high above the floor it usually hangs
ABOVE_FLOOR = {
    "LIFT_BUTTON": 825,
    "ELBOW_SWITCH": 675,
    "SHOWER_MIXER": 1013,
    "MIRROR_CABINET": 1258,
    "TOWEL_RAIL": 600,
    "PAPER_HOLDER": 686,
    "COAT_SHELF": 1508,
    "HOOKS": 1000,
    "WALL_SHELF": 1400,
    "TV": 735,
    "TV_STAND": 475,  # on a TV bench
    "CONSUMER_UNIT": 780,
}
LEAST = {  # width, depth, height; the others as furniture
    "LIFT": (1400, 1700, 2000),
    "LIFT_BUTTON": (50, 15, 50),
    "ELBOW_SWITCH": (50, 15, 50),
    "SHOWER_CORNER": (500, 500, 1000),
    "SHOWER_MIXER": (200, 150, 500),
    "MIRROR_CABINET": (200, 80, 200),
    "TOWEL_RAIL": (20, 40, 200),
    "PAPER_HOLDER": (80, 60, 60),
    "COAT_SHELF": (200, 150, 60),
    "HOOKS": (60, 15, 20),
    "WALL_SHELF": (100, 50, 10),
    "SLIDING_WARDROBE": (800, 350, 1200),
    "SLIDING_DOORS": (700, 70, 1200),
    "TV": (300, 20, 200),
    "TV_STAND": (300, 120, 250),
    "CONSUMER_UNIT": (150, 40, 150),
    "WHEELCHAIR": (400, 700, 600),
    "WASHING_MACHINE": (300, 300, 500),
    "DRYER": (300, 300, 500),
    "TV_BENCH": (400, 200, 250),
    "COFFEE_TABLE": (300, 300, 200),
}
LETTERS = {"WASHING_MACHINE": "TM", "DRYER": "TT", "CONSUMER_UNIT": "ELC", "LIFT_BUTTON": "HK", "ELBOW_SWITCH": "AK"}
SEE_THROUGH = ("SHOWER_CORNER", "SHOWER_MIXER")  # the tiles of the floor are seen under them
UNDER_A_TOP = ("WASHING_MACHINE", "DRYER")  # dashed where a worktop lies over them
SLIDING = ("SLIDING_WARDROBE", "SLIDING_DOORS")
# furniture that stays
BUILT_IN = ("MIRROR_CABINET", "TOWEL_RAIL", "PAPER_HOLDER", "COAT_SHELF", "HOOKS", "WALL_SHELF", *SLIDING)
GLASS = 8.0  # thickness of a shower screen
SIGN = 300.0  # width of the sign of a shower


def lift(w: float, d: float) -> dict[str, tuple]:
    """The parts of a lift seen from above, {name: (x0, y0, x1, y1)}. The box is the shaft from its back wall to the
    face of the frame on the landing. The doors slide to the left of somebody who looks at them from the landing; the
    counterweight runs on that side too, and a mirrored lift has both on the other."""
    x = w / 2
    car = (x - 125 - min(1100.0, w - 300), -d + 345, x - 125, -95.0)
    opening = min(900.0, car[2] - car[0] - 200)
    b = car[2] - 100  # the right side of the opening
    a, half = b - opening, opening / 2 + 10
    out = {"car": car, "mouth": (a, -d + 260, b, car[1])}
    for name, y in (("landing", -d + 85), ("inner", -d + 260)):
        slow, fast = y, y + 50 if name == "landing" else y - 50
        out[name + " slow"] = (a - 5, slow, a - 5 + half, slow + 45)
        out[name + " fast"] = (b + 5 - half, fast, b + 5, fast + 45)
    out["post"] = (b, -d, x - 45, -d + 125)
    out["panel"] = (-x + 45, -d, a, -d + 75)
    if car[0] + x >= 325 and car[3] - car[1] >= 1000:  # room for it beside the car
        out["counterweight"] = (-x + 100, -750 - min(1000.0, d - 1200), -x + 300, -750.0)
    return out


def _rect(x0, y0, x1, y1) -> list:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _round(a, b, r, sides=20) -> list:
    return [
        (a + r * math.cos(2 * math.pi * i / sides), b + r * math.sin(2 * math.pi * i / sides)) for i in range(sides)
    ]


def _box(part, x0, y0, z0, x1, y1, z1) -> tuple:
    return part, _rect(x0, y0, x1, y1), z0, z1, None


def sliding_doors(kind: str, w: float, d: float) -> list[tuple[float, float, float]]:
    """(from, to, front face) of the doors, seen from above: about 700 each, every other one in the track behind."""
    n, lap = max(2, round(w / 700)), 30.0
    a, b = (-w / 2 + 18, w / 2 - 18) if kind == "SLIDING_WARDROBE" else (-w / 2, w / 2)
    wide = (b - a + (n - 1) * lap) / n
    return [(a + i * (wide - lap), a + i * (wide - lap) + wide, -d + 5 + (i % 2) * 35) for i in range(n)]


def solids(kind: str, w: float, d: float, h: float) -> list[tuple]:
    x, m = w / 2, "main"
    if kind in SLIDING:
        t, rail, deep = 18.0, 40.0, -d + 70  # side, height of the upper rail, how far back the tracks reach
        doors = [_box(m, a, y, 14, b, y + 20, h - rail + 10) for a, b, y in sliding_doors(kind, w, d)]
        if kind == "SLIDING_DOORS":  # only the rails and the doors
            return [_box("legs", -x, -d, 0, x, 0, 10), _box("legs", -x, -d, h - rail + 14, x, 0, h), *doors]
        out = [_box(m, a, -d, 0, a + t, 0, h) for a in (-x, x - t)]
        out += [_box("legs", -x + t, -d, 0, x - t, deep, 10), _box("legs", -x + t, -d, h - rail + 14, x - t, deep, h)]
        top = min(h - rail - 300, 2000.0)  # the hat shelf, and the rail under it
        out.append(_box(m, -x + t, deep + 20, top, x - t, 0, top + t))
        bar = (deep + 20) / 2
        out.append(("legs", [(bar + a, top - 50 + b) for a, b in _round(0, 0, 12.5, 12)], -x + t, x - t, SIDE))
        return [*out, *doors]
    if kind == "SHOWER_CORNER":  # walls at the back and to the left; the right half of the front is the door
        g, post = GLASS, 20.0
        out = [
            _box("glass", x - g, -d + g, 15, x, -post, h),
            _box("glass", -x + post, -d, 15, -6, -d + g, h),
            _box("glass", 6, -d, 15, x - g, -d + g, h - 20),
        ]
        out += [_box(m, x - post, -post, 0, x, 0, h), _box(m, -x, -d, 0, -x + post, -d + post, h)]  # along the walls
        out += [_box(m, -12, -d, z, 12, -d + 14, z + 60) for z in (200, h - 300)]  # hinges
        knob = min(940.0, h / 2)
        return [*out, _box(m, x - 70, -d, knob, x - 45, -d + 45, knob + 25)]
    if kind == "SHOWER_MIXER":  # the mixer, a rail up, an arm out and the head
        arm, head = h - 25, min(110.0, w * 0.3, d * 0.3)
        return [
            _box(m, -x, -75, 0, x, 0, 60),
            _box(m, -10, -40, 60, 10, -20, h),
            _box(m, -10, -d + head, arm, 10, -40, h),
            (m, _round(0, -d + head, head), arm - 15, arm, None),
        ]
    if kind in ("WASHING_MACHINE", "DRYER"):
        panel, front = h - min(130.0, h * 0.2), -d + 25
        out = [_box(m, -x, front, 0, x, 0, h), _box(m, -x + 2, -d + 10, panel + 2, x - 2, front, h - 2)]
        if kind == "DRYER":
            a, low = x - min(15.0, x * 0.1), h * 0.1
            return [
                *out,
                _box(m, -a, -d + 5, low, a, front, panel - 10),
                _box("glass", -a * 0.55, -d, low + 90, a * 0.55, -d + 5, panel - 90),
            ]
        r, up = min(220.0, x * 0.75, panel * 0.4), panel * 0.52
        return [
            *out,
            (m, _round(0, up, r), -d + 5, front, FRONT),
            ("glass", _round(0, up, r * 0.75), -d, -d + 5, FRONT),
        ]
    if kind == "MIRROR_CABINET":
        n = 2 if w >= 450 else 1
        c = w / n
        out = [_box(m, -x, -d + 20, 0, x, 0, h)]
        for i in range(n):
            a, b = -x + i * c + 1, -x + (i + 1) * c - 1
            out += [_box(m, a, -d + 4, 1, b, -d + 20, h - 1), _box("glass", a, -d, 1, b, -d + 4, h - 1)]
        return out
    if kind == "TOWEL_RAIL":
        t = min(32.0, d / 2, w if w < 150 else w / 4)
        if w < 150:  # one upright bar, with two pegs to hang on and two that hold it to the wall
            out = [_box(m, -x, -d, 0, x, -d + t, h)]
            return out + [_box(m, -x * 0.5, -d + t, h * f, x * 0.5, 0, h * f + 20) for f in (0.1, 0.5, 0.88)]
        out = [_box(m, a, -d, 0, a + t, -d + t, h) for a in (-x, x - t)]
        out += [
            _box(m, a + t / 4, -d + t, h * f, a + t * 3 / 4, 0, h * f + 20) for a in (-x, x - t) for f in (0.1, 0.85)
        ]
        n = max(2, round(h / 150))
        return out + [
            _box(m, -x + t, -d + t / 4, h * (i + 0.5) / n, x - t, -d + t * 3 / 4, h * (i + 0.5) / n + 15)
            for i in range(n)
        ]
    if kind == "PAPER_HOLDER":
        r, t = min(d, h) / 2 - 4, 8.0
        middle = -d / 2
        out = [_box(m, -x, -d, h - t, x, 0, h)]  # the lid
        out += [_box(m, -x, -t, 0, x, 0, h - t), _box(m, -x, middle - 8, h / 2 - 8, -x + t, -t, h - t)]
        return [*out, ("legs", [(middle + a, h / 2 - 4 + b) for a, b in _round(0, 0, r)], -x + t + 4, x - 8, SIDE)]
    if kind == "COAT_SHELF":  # a shelf, the rail under it, and what carries both
        t = min(22.0, h / 3)
        n = max(2, math.ceil(w / 1000) + 1)
        out = [_box(m, -x, -d, h - t, x, 0, h)]
        rail = -d * 0.72
        out.append(("legs", [(rail + a, 12.5 + b) for a, b in _round(0, 0, 12.5, 12)], -x + 30, x - 30, SIDE))
        starts = [-x + 30 + i * (w - 60 - 8) / (n - 1) for i in range(n)]
        return out + [_box("legs", a, -d * 0.85, 25, a + 8, 0, h - t) for a in starts]
    if kind == "HOOKS":
        n, t = max(2, round(w / 65)), min(6.0, d / 3)
        peg = min(12.0, w / n / 3)
        out = [_box(m, -x, -t, h * 0.3, x, 0, h)]
        for i in range(n):
            a = -x + w * (i + 0.5) / n
            out += [
                _box(m, a - peg / 2, -d + t, 0, a + peg / 2, -t, h * 0.3),
                _box(m, a - peg / 2, -d, 0, a + peg / 2, -d + t, h * 0.6),
            ]
        return out
    if kind == "WALL_SHELF":
        return [_box(m, -x, -d, 0, x, 0, h)]
    if kind == "TV":
        t = min(30.0, d * 0.6)
        return [_box(m, -x, -d, 0, x, -d + t, h), _box("legs", -x * 0.35, -d + t, h * 0.3, x * 0.35, 0, h * 0.7)]
    if kind == "TV_STAND":
        t, foot = 30.0, min(65.0, h * 0.15)
        out = [_box(m, -x, -d / 2 - t / 2, foot, x, -d / 2 + t / 2, h)]
        return out + [_box("legs", a, -d, 0, a + 30, 0, foot if foot < 20 else 20) for a in (-x * 0.7, x * 0.7 - 30)] + [
            _box("legs", a, -d / 2 - 10, min(20.0, foot - 1), a + 30, -d / 2 + 10, foot) for a in (-x * 0.7, x * 0.7 - 30)]  # fmt: skip
    if kind == "TV_BENCH":  # open in the middle, a door on each side
        leg, t = min(120.0, h * 0.3), 20.0
        door = w * 0.3
        out = [
            _box(m, -x, -d, h - t, x, 0, h),
            _box(m, -x, -d, leg, x, 0, leg + t),
            _box(m, -x + door, -t, leg + t, x - door, 0, h - t),
        ]
        out += [_box(m, a, -d + 18, leg + t, a + door, 0, h - t) for a in (-x, x - door)]
        out += [_box(m, a + 2, -d, leg + t + 2, a + door - 2, -d + 18, h - t - 2) for a in (-x, x - door)]
        return out + [_box("legs", a, b, 0, a + 30, b + 30, leg) for a in (-x + 60, x - 90) for b in (-d + 30, -60)]
    if kind == "COFFEE_TABLE":
        t, leg = min(30.0, h / 3), 40.0
        out = [_box(m, -x, -d, h - t, x, 0, h)]
        return out + [_box("legs", a, b, 0, a + leg, b + leg, h - t) for a in (-x + 50, x - 90) for b in (-d + 50, -90)]
    if kind in ("LIFT_BUTTON", "ELBOW_SWITCH"):
        return [_box(m, -x, -d, 0, x, 0, h)]
    if kind == "LIFT":
        return _lift_solids(w, d, h)
    if kind == "CONSUMER_UNIT":  # a box in the wall's face with a door a little larger
        return [_box(m, -x + 15, -d + 18, 15, x - 15, 0, h - 15), _box(m, -x, -d, 0, x, -d + 18, h)]
    # WHEELCHAIR: two large wheels, two small ones, a seat of cloth between them and handles at the back
    large, small, tyre = min(300.0, d * 0.27, h * 0.36), min(95.0, h * 0.12), min(28.0, w / 12)
    seat, side = h * 0.55, x - tyre - 30
    axle, front = -d * 0.30, -d * 0.80
    out = []
    for a, b in ((-x, -x + tyre), (x - tyre, x)):
        out.append(("legs", [(axle + p, large + q) for p, q in _round(0, 0, large, 24)], a, b, SIDE))
    for a in (-side, side - tyre):
        out.append(("legs", [(front + p, small + q) for p, q in _round(0, 0, small, 16)], a, a + tyre, SIDE))
        out += [
            _box("legs", a, front - 12, small * 2, a + tyre, front + 12, seat),
            _box("legs", a, front, seat - 25, a + tyre, -60, seat),
        ]
        out += [_box("legs", a, -85, seat, a + tyre, -60, h), _box("legs", a, -60, h - 25, a + tyre, 0, h)]
        out += [
            _box(m, a, front * 0.9, seat + 190, a + tyre, -85, seat + 215),
            _box("legs", a, front * 0.9, seat, a + tyre, front * 0.9 + 25, seat + 190),
        ]
        out.append(_box("legs", a, -d, 40, a + tyre, front - 12, 65))
    inner = side - tyre
    return [*out, _box(m, -inner, front, seat - 20, inner, -85, seat + 10), _box(m, -inner, -85, seat + 40, inner, -62, h - 60),
            _box(m, -side, -d, 65, side, -d + 130, 80)]  # fmt: skip


def _lift_solids(w: float, d: float, h: float) -> list[tuple]:
    """The car with its floor, walls and ceiling, two pairs of doors and the frame on the landing."""
    parts, door, skin = lift(w, d), h - 100, 30.0
    top = h - skin
    x0, y0, x1, y1 = parts.pop("car")
    a, c, b, _ = parts.pop("mouth")
    out = [
        _box("legs", x0, y0, 0, x1, y1, 20),
        _box("legs", x0, y0, h - skin, x1, y1, h),
        _box("main", x0, y1 - skin, 20, x1, y1, top),
        _box("main", x0, y0, 20, x0 + skin, y1 - skin, top),
        _box("main", x1 - skin, y0, 20, x1, y1 - skin, top),
        _box("main", x0 + skin, y0, 20, a, y0 + skin, top),
        _box("main", b, y0, 20, x1 - skin, y0 + skin, top),
        _box("main", a, y0, door, b, y0 + skin, top),
        _box("legs", a, c, 0, b, y0, 20),
    ]
    if weight := parts.pop("counterweight", None):
        out.append(_box("legs", *weight[:2], 0, *weight[2:], h))
    out += [_box("main", *part[:2], 0, *part[2:], door) for part in parts.values()]
    left, right, front = parts["panel"][0], parts["post"][2], parts["panel"][1]
    return [*out, _box("main", left, front, door, right, front + 75, h)]


# --- as they are drawn in a plan ---

Line = list  # of (x, y), the first one repeated when it is closed


def _closed(points) -> Line:
    return [*points, points[0]]


def sign(x: float, w: float, d: float) -> tuple[Line, list[Line]]:
    """The sign of a shower at the wall: a triangle, and the water."""
    foot = -d * 0.74
    water = [[(x + w * a, foot - d * 0.07), (x + w * a * 1.35, -d)] for a in (-0.28, 0.0, 0.28)]
    return _closed([(x, 0.0), (x - w / 2, foot), (x + w / 2, foot)]), water


def plan(kind: str, w: float, d: float, h: float) -> list[Line]:
    """The lines that belong to the thing itself; they are stored with its type."""
    x = w / 2
    if kind == "SHOWER_CORNER":
        g = GLASS
        return [_closed(_rect(-x, -d, x, -d + g)), _closed(_rect(x - g, -d + g, x, 0))]
    if kind == "SHOWER_MIXER":
        return [sign(0.0, w, d)[0]]
    if kind == "LIFT":
        parts = lift(w, d)
        (x0, y0, x1, y1), (a, c, b, _) = parts.pop("car"), parts.pop("mouth")
        car = [(a, c + 50), (a, y0), (x0, y0), (x0, y1), (x1, y1), (x1, y0), (b, y0), (b, c)]
        return [car, *(_closed(_rect(*part)) for part in parts.values())]
    if kind in SLIDING:
        sides = [_closed(_rect(a, -d, a + 18, 0)) for a in (-x, x - 18)] if kind == "SLIDING_WARDROBE" else []
        return [*sides, *([(a, y), (b, y)] for a, b, y in sliding_doors(kind, w, d))]
    box = _closed(_rect(-x, -d, x, 0))
    if kind == "MIRROR_CABINET":
        return [box, *([[(0.0, -d), (0.0, -d + 20)]] if w >= 450 else [])]
    if kind == "COAT_SHELF":
        return [box, [(-x, -d * 0.72), (x, -d * 0.72)]]
    if kind == "TV":
        t = min(30.0, d * 0.6)
        return [_closed(_rect(-x, -d, x, -d + t)), _closed(_rect(-x * 0.35, -d + t, x * 0.35, 0))]
    if kind == "TV_STAND":
        feet = [_closed(_rect(a, -d, a + 30, 0)) for a in (-x * 0.7, x * 0.7 - 30)]
        return [_closed(_rect(-x, -d / 2 - 15, x, -d / 2 + 15)), *feet]
    if kind == "WHEELCHAIR":
        tyre, front = min(28.0, w / 12), -d * 0.80
        large, axle, side = min(300.0, d * 0.27, h * 0.36), -d * 0.30, x - tyre - 30
        wheels = [_closed(_rect(a, axle - large, a + tyre, axle + large)) for a in (-x, x - tyre)]
        seat = _closed(_rect(-side, front, side, -62))
        return [*wheels, seat, [(-side, -85), (side, -85)], _closed(_rect(-side, -d, side, -d + 130))] + [
            [(a, front), (a, -d + 130)] for a in (-side, side)] + [[(a, -62), (a, 0)] for a in (-side, side)]  # fmt: skip
    return [box]


def more(kind: str, w: float, d: float, h: float) -> list[tuple[str, Line]]:
    """[(how it is drawn, line)] of what only belongs to the drawing; the words are those of symbols.Extra."""
    x = w / 2
    if kind == "SHOWER_CORNER":  # the door swings out; the sign is left out where a mixer hangs (symbols.in_plan)
        swing = [(x * math.cos(a), -d - x * math.sin(a)) for a in (math.pi / 24 * i for i in range(13))]
        triangle, water = sign(0.0, min(SIGN, w / 2), min(SIGN, d / 2))
        return [("DASHED", [*swing, (0.0, -d)]), *(("SHOWER", line) for line in (triangle, *water))]
    if kind == "SHOWER_MIXER":
        return [("PLAIN", line) for line in sign(0.0, w, d)[1]]
    if kind in UNDER_A_TOP:
        return [("HIDDEN", _closed(_rect(-x, -d, x, 0)))]
    if kind == "COAT_SHELF":  # clothes on hangers
        out, n = [], max(1, round(w / 600))
        for i in range(n):
            a, c = -x + w * (i + 0.5) / n, w / n
            for at, lean in ((-0.30, 0.0), (-0.12, 0.04), (0.18, -0.14)):
                out.append(("PLAIN", [(a + c * at, -d * 0.25), (a + c * (at + lean), -d)]))
        return out
    if kind == "HOOKS":
        n = max(2, round(w / 65))
        return [("PLAIN", [(-x + w * (i + 0.5) / n, 0.0), (-x + w * (i + 0.5) / n, -d)]) for i in range(n)]
    return []


def letter_place(kind: str, w: float, d: float) -> tuple[float, float]:
    """The middle of its letter. That of a cabinet too thin to write in stands in front of it."""
    if kind == "LIFT_BUTTON":
        return 0.0, -d - 290
    return (0.0, -d / 2) if d >= 250 else (0.0, -d - 200)
