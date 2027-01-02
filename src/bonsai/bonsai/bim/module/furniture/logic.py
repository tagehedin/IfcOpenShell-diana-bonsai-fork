"""Furniture: the pieces and the simple solids they are made of (fork, 2026-12-22).

Pure Python, millimetres. A piece's own frame: X along its back, 0 in the middle; Y 0 at the back, front at -depth;
Z up from the floor. Every solid is (part, outline seen from above, underside, top, hole or None)."""

from __future__ import annotations

import math

from bonsai.bim.module.furniture import fittings, foliage, side_shapes

# kind: name in the panel, name in the model, type class, class of each one, predefined type,
#       (width, depth, height), {part: material}
FURNITURE, SANITARY, LIGHT = "IfcFurniture", "IfcSanitaryTerminal", "IfcLightFixture"
SOLAR = "IfcSolarDevice"  # neither of these two is in IFC2X3, see builder.type_class
LANDSCAPE = "IfcGeographicElement"  # not in IFC2X3, see builder.type_class
KINDS = {
    "SOFA": ("Sofa", "Soffa", FURNITURE, "SOFA", (2200, 850, 780), {"main": "Grå textil", "legs": "Svart stål"}),
    "L_SOFA": (
        "Corner Sofa",
        "Hörnsoffa",
        FURNITURE,
        "SOFA",
        (2600, 1600, 780),
        {"main": "Grå textil", "legs": "Svart stål"},
    ),
    "ARMCHAIR": ("Armchair", "Fåtölj", FURNITURE, "CHAIR", (780, 800, 780), {"main": "Grå textil", "legs": "Ek"}),
    "CHAIR": ("Chair", "Stol", FURNITURE, "CHAIR", (460, 520, 820), {"main": "Ek", "legs": "Svart stål"}),
    "STOOL": ("Bar Stool", "Barstol", FURNITURE, "CHAIR", (380, 380, 650), {"main": "Ek", "legs": "Svart stål"}),
    "LOUNGE_CHAIR": (
        "Lounge Chair",
        "Loungefåtölj",
        FURNITURE,
        "CHAIR",
        (750, 770, 770),
        {"main": "Vitt läder", "legs": "Krom"},
    ),
    "OTTOMAN": ("Ottoman", "Pall", FURNITURE, "OTTOMAN", (600, 580, 430), {"main": "Vitt läder", "legs": "Krom"}),
    "BENCH": ("Bench", "Bänk", FURNITURE, "BENCH", (3000, 700, 450), {"main": "Travertin", "legs": "Travertin"}),
    "CURTAIN": ("Curtain", "Gardin", FURNITURE, "CURTAIN", (2000, 120, 2600), {"main": "Vit textil"}),
    "TABLE": ("Table", "Bord", FURNITURE, "TABLE", (2400, 900, 740), {"main": "Ek", "legs": "Ek"}),
    "FIVE_TABLE": (
        "Five-Sided Table",
        "Femsidigt bord",
        FURNITURE,
        "TABLE",
        (1900, 1700, 720),
        {"main": "Ek", "legs": "Svart stål"},
    ),
    "HOB": ("Hob", "Häll", "IfcElectricAppliance", "ELECTRICCOOKER", (560, 510, 6), {"main": "Svart glas"}),
    "SOLAR_PANEL": ("Solar Panel", "Solpanel", SOLAR, "SOLARPANEL", (1050, 2030, 487), {"main": "Solcell"}),
    "MAILBOX": ("Mailbox", "Brevlåda", FURNITURE, "MAILBOX", (420, 250, 1200), {"main": "Rostfritt stål"}),
    "MARKET_STALL": (
        "Market Stall",
        "Saluhallsstånd",
        FURNITURE,
        "USERDEFINED",
        (9000, 4200, 3000),
        {"main": "Rostfritt stål", "legs": "Ek", "glass": "Glas"},
    ),
    "LADDER": ("Ladder", "Stege", FURNITURE, "LADDER", (400, 40, 2000), {"main": "Vitt stål"}),
    "ROUND_TABLE": (
        "Round Table",
        "Runt bord",
        FURNITURE,
        "TABLE",
        (900, 900, 740),
        {"main": "Björk", "legs": "Svart stål"},
    ),
    "DESK": ("Desk", "Skrivbord", FURNITURE, "DESK", (1400, 700, 740), {"main": "Björk", "legs": "Svart stål"}),
    "BED": ("Bed", "Säng", FURNITURE, "BED", (1600, 2050, 900), {"main": "Vit textil", "legs": "Ek"}),
    "SHELF": ("Bookshelf", "Bokhylla", FURNITURE, "SHELF", (2000, 350, 2000), {"main": "Ek"}),
    "SIDEBOARD": ("Sideboard", "Skänk", FURNITURE, "SIDEBOARD", (1600, 450, 700), {"main": "Ek", "legs": "Svart stål"}),
    "RUG": ("Rug", "Matta", FURNITURE, "RUG", (2000, 1400, 10), {"main": "Röd matta"}),
    "TREE": (
        "Tree",
        "Träd",
        LANDSCAPE,
        "TREE",
        (3000, 3000, 3500),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "SLIM_TREE": (
        "Slim Tree",
        "Träd smalt",
        LANDSCAPE,
        "TREE",
        (1500, 1500, 5000),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "FOREST_TREE": (
        "Forest Tree",
        "Skogsträd",
        LANDSCAPE,
        "TREE",
        (7000, 7000, 16000),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "BUSH": (
        "Bush",
        "Buske",
        LANDSCAPE,
        "PLANT",
        (2200, 2200, 1700),
        {"main": "Bladverk mörkgrön", "legs": "Bark", "pot": "Betong"},
    ),
    "CONIFER": (
        "Conifer",
        "Barrträd",
        LANDSCAPE,
        "TREE",
        (6000, 6000, 17000),
        {"main": "Barr", "legs": "Bark", "pot": "Betong"},
    ),
    "UNDERGROWTH": (
        "Undergrowth",
        "Undervegetation",
        LANDSCAPE,
        "PLANT",
        (1400, 1400, 450),
        {"main": "Bladverk ljusgrön", "legs": "Bark", "pot": "Betong"},
    ),
    "ROCK_LEDGE": (
        "Rock Ledge",
        "Klipphäll",
        LANDSCAPE,
        "ROCK",
        (3000, 2200, 1200),
        {"main": "Berg", "legs": "Bark", "pot": "Betong"},
    ),
    "BOULDER": (
        "Boulder",
        "Stenblock",
        LANDSCAPE,
        "ROCK",
        (1800, 1500, 1000),
        {"main": "Berg", "legs": "Bark", "pot": "Betong"},
    ),
    "PERSON": (
        "Person",
        "Person",
        LANDSCAPE,
        "USERDEFINED",
        (560, 420, 1750),
        {"main": "Person", "legs": "Person", "pot": "Betong"},
    ),
    "PLANT": (
        "Broad-Leaf Plant",
        "Växt",
        FURNITURE,
        "PLANT",
        (700, 700, 1100),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "LONG_LEAF": (
        "Long-Leaf Plant",
        "Växt långa blad",
        FURNITURE,
        "PLANT",
        (900, 900, 1200),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "BANANA": (
        "Banana Plant",
        "Bananplanta",
        FURNITURE,
        "PLANT",
        (1600, 1600, 2200),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "FAN_PALM": (
        "Fan Palm",
        "Solfjäderspalm",
        FURNITURE,
        "PLANT",
        (1100, 1100, 1400),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "FERN": (
        "Fern",
        "Ormbunke",
        FURNITURE,
        "PLANT",
        (900, 900, 700),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "UPRIGHT": (
        "Upright Plant",
        "Växt upprätt",
        FURNITURE,
        "PLANT",
        (600, 600, 1000),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "LOW_PLANT": (
        "Low Round-Leaf Plant",
        "Växt låg",
        FURNITURE,
        "PLANT",
        (700, 700, 450),
        {"main": "Bladverk", "legs": "Bark", "pot": "Betong"},
    ),
    "WC": ("WC", "WC-stol", SANITARY, "WCSEAT", (375, 687, 820), {"main": "Vitt porslin"}),
    "BASIN": (
        "Wash Basin",
        "Tvättställ",
        SANITARY,
        "WASHHANDBASIN",
        (560, 430, 850),
        {"main": "Vitt porslin", "legs": "Rostfritt stål"},
    ),
    "BATH": ("Bathtub", "Badkar", SANITARY, "BATH", (1700, 750, 560), {"main": "Vitt porslin"}),
    "PENDANT": (
        "Pendant Lamp",
        "Pendellampa",
        LIGHT,
        "POINTSOURCE",
        (400, 400, 350),
        {"main": "Björk", "legs": "Svart stål"},
    ),
    "PAPER_LAMP": (
        "Paper Lamp, Stacked",
        "Papperslampa",
        LIGHT,
        "POINTSOURCE",
        (450, 450, 2000),
        {"main": "Rispapper", "legs": "Svart stål"},
    ),
    "FLOOR_LAMP": (
        "Floor Lamp",
        "Golvlampa",
        LIGHT,
        "POINTSOURCE",
        (350, 350, 1500),
        {"main": "Vit textil", "legs": "Svart stål"},
    ),
    **fittings.KINDS,
}
SMALLEST = 5.0
THINNEST = 10.0  # mm2, the least a part can measure in plan; the cord of a lamp is 71


class FurnitureError(ValueError):
    """What is wrong, in words for the user."""


def rect(x0, y0, x1, y1, radius=0.0):
    radius = min(radius, (x1 - x0) / 2 - 1, (y1 - y0) / 2 - 1)
    if radius <= 1:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out = []
    for cx, cy, a in ((x1 - radius, y0 + radius, -90), (x1 - radius, y1 - radius, 0), (x0 + radius, y1 - radius, 90),
                      (x0 + radius, y0 + radius, 180)):  # fmt: skip
        out += [(cx + radius * math.cos(math.radians(a + t)), cy + radius * math.sin(math.radians(a + t)))
                for t in (0, 30, 60, 90)]  # fmt: skip
    return out


def circle(cx, cy, r, sides=20):
    return [
        (cx + r * math.cos(2 * math.pi * i / sides), cy + r * math.sin(2 * math.pi * i / sides)) for i in range(sides)
    ]


def _legs(w, d, top, inset=40.0, size=40.0):
    a, b = w / 2 - inset, w / 2 - inset - size
    return [
        ("legs", rect(x0, y0, x0 + size, y0 + size), 0.0, top, None)
        for x0 in (-a, b)
        for y0 in (-d + inset, -inset - size)
    ]


HANGING = ("PENDANT", "PAPER_LAMP")  # from the ceiling by a cord
ABOVE_FLOOR = {  # usual height; the hob lies on a worktop
    "PENDANT": 1500,
    "PAPER_LAMP": 1500,
    "HOB": 900,
    **fittings.ABOVE_FLOOR,
}
CENTRED = (*HANGING, *foliage.KINDS)  # placed by their middle


def usually_potted(kind: str) -> bool:
    return kind in foliage.PLANTS


def letter_of(data: dict) -> str:
    """What a plan writes on a piece: what was typed on its card, else what its kind has."""
    letter = data.get("letter")
    return fittings.LETTERS.get(data["kind"], "") if letter is None else letter


def class_of(kind: str, pot: bool) -> str:
    """A plant in a pot is furniture, one that grows in the ground is landscape."""
    return KINDS[kind][2] if kind not in foliage.KINDS else FURNITURE if pot else LANDSCAPE


def solids(kind: str, w: float, d: float, h: float, cord: float = 0.0, pot: bool = True) -> list[tuple]:
    """The solids of a piece (trees and plants are meshes: foliage.py). Raises when it is too small for its parts."""
    out = _solids(kind, w, d, h, cord, pot)
    if kind not in foliage.KINDS:
        for _, outline, z0, z1, hole in map(side_shapes.flat, out):
            if z1 - z0 < 1 or _area(outline) < THINNEST or (hole and not THINNEST < _area(hole) < _area(outline)):
                raise FurnitureError(f"{KINDS[kind][0]}: {w:.0f} x {d:.0f} x {h:.0f} mm is too small for its parts.")
    return out


def _area(points) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1])) / 2


def _solids(kind: str, w: float, d: float, h: float, cord: float = 0.0, pot: bool = True) -> list[tuple]:
    """The solids of a piece (trees and plants are meshes: foliage.py). cord: how far a pendant hangs below the ceiling."""
    if kind not in KINDS:
        raise FurnitureError(f"There is no piece called {kind}.")
    least = {
        "RUG": (100, 100, SMALLEST),
        "LADDER": (200, 20, 250),
        "CURTAIN": (300, 40, 250),
        "HOB": (250, 250, 3),
        "SOLAR_PANEL": (250, 250, 20),
        **fittings.LEAST,
    }.get(kind, (250, 250, 250))
    if w < least[0] or d < least[1] or h < least[2]:
        raise FurnitureError(f"Too small: at least {least[0]} x {least[1]} x {least[2]:.0f} mm.")
    if kind in foliage.KINDS:
        return foliage.meshes(kind, w, d, h, pot)
    if kind in side_shapes.KINDS:
        return side_shapes.solids(kind, w, d, h)
    if kind in fittings.KINDS:
        return fittings.solids(kind, w, d, h)
    x, m = w / 2, "main"
    if kind in ("SOFA", "ARMCHAIR"):
        arm, back, seat = min(140.0, w / 6), min(200.0, d / 4), h * 0.54
        n = max(1, round((w - 2 * arm) / 750))
        cushion = (w - 2 * arm) / n
        out = [(m, rect(-x, -d, x, 0), 100, seat - 130, None)]
        out += [(m, rect(-x, -back, x, 0, 40), seat - 130, h, None)]
        out += [(m, rect(a, -d, a + arm, -back, 30), seat - 130, h * 0.75, None) for a in (-x, x - arm)]
        for i in range(n):
            a = -x + arm + i * cushion
            out.append((m, rect(a + 4, -d - 10, a + cushion - 4, -back, 30), seat - 130, seat, None))
        return out + _legs(w, d, 100)
    if kind == "L_SOFA":
        back, seat, deep = 200.0, h * 0.54, min(850.0, d * 0.6)
        split = x - deep  # the long part ends here, the short part runs forward on the right
        outline = [(-x, -deep), (split, -deep), (split, -d), (x, -d), (x, 0), (-x, 0)]
        out = [(m, outline, 100, seat - 130, None)]
        out += [(m, rect(-x, -back, x - back, 0, 40), seat - 130, h, None)]
        out += [(m, rect(x - back, -d, x, 0, 40), seat - 130, h, None)]
        n = max(1, round((split + x) / 800))
        c = (split + x) / n
        out += [
            (m, rect(-x + i * c + 4, -deep, -x + (i + 1) * c - 4, -back, 30), seat - 130, seat, None) for i in range(n)
        ]
        out.append((m, rect(split + 4, -d, x - back, -back, 30), seat - 130, seat, None))
        spots = ((-x + 40, -80), (-x + 40, -deep + 40), (x - 80, -80), (x - 80, -d + 40), (split + 40, -d + 40))
        return out + [("legs", rect(a, b, a + 40, b + 40), 0, 100, None) for a, b in spots]
    if kind == "CHAIR":
        seat = min(450.0, h * 0.6)
        out = [(m, rect(-x, -d, x, -30, 40), seat - 25, seat, None)]
        out += [(m, rect(-x + 10, -30, x - 10, 0), seat + 0.45 * (h - seat), h, None)]
        out += [
            ("legs", rect(a, -25, a + 20, -5), seat - 25, seat + 0.45 * (h - seat), None) for a in (-x + 30, x - 50)
        ]
        return out + _legs(w, d, seat - 25, 20, 25)
    if kind == "STOOL":
        ring = circle(0, -d / 2, w / 2 - 15), circle(0, -d / 2, w / 2 - 35)
        return [(m, circle(0, -d / 2, w / 2), h - 40, h, None)] + _legs(w, d, h - 40, w * 0.16, 20) + [
            ("legs", ring[0], h * 0.35, h * 0.35 + 15, ring[1])]  # fmt: skip
    if kind in ("TABLE", "DESK"):
        return [(m, rect(-x, -d, x, 0), h - 30, h, None)] + _legs(w, d, h - 30, 30 if kind == "DESK" else 60, 55)
    if kind == "ROUND_TABLE":
        c = -d / 2
        return [(m, circle(0, c, w / 2, 32), h - 25, h, None), ("legs", circle(0, c, 35), 15, h - 25, None),
                ("legs", circle(0, c, w * 0.27), 0, 15, None)]  # fmt: skip
    if kind == "BED":
        base = min(300.0, h * 0.55)
        top = min(520.0, h - 60)
        out = [("legs", rect(-x, -40, x, 0), 0, h, None), ("legs", rect(-x, -d, x, -40), 80, base, None)]
        out += [(m, rect(-x + 15, -d + 15, x - 15, -40, 50), base, top, None)]
        n = 2 if w >= 1300 else 1
        c = (w - 60) / n
        out += [(m, rect(-x + 30 + i * c + 30, -560, -x + 30 + (i + 1) * c - 30, -80, 60), top, top + 110, None)
                for i in range(n)]  # fmt: skip
        return out + _legs(w, d, 80, 60, 60)
    if kind == "SHELF":
        t = 25.0
        bays, rows = max(1, math.ceil((w - t) / 900)), max(1, round((h - t) / 370))
        bay, row = (w - t) / bays, (h - t) / rows
        out = [(m, rect(-x + i * bay, -d, -x + i * bay + t, 0), 0, h, None) for i in range(bays + 1)]
        for i in range(bays):
            a, b = -x + i * bay + t, -x + (i + 1) * bay
            out += [(m, rect(a, -d, b, -10), j * row, j * row + t, None) for j in range(rows + 1)]
            out.append((m, rect(a, -10, b, 0), 0, h, None))
        return out
    if kind == "SIDEBOARD":
        n = max(1, round(w / 550))
        c = w / n
        out = [(m, rect(-x, -d + 20, x, 0), 120, h, None)]
        out += [(m, rect(-x + i * c + 2, -d, -x + (i + 1) * c - 2, -d + 20), 122, h - 2, None) for i in range(n)]
        return out + _legs(w, d, 120)
    if kind == "RUG":
        return [(m, rect(-x, -d, x, 0), 0, h, None)]
    if kind == "WC":
        rim = 420.0
        out = [
            (m, rect(-x, -170, x, 0, 30), rim - 40, h, None),
            (m, rect(-x * 0.62, -d + 130, x * 0.62, 0, 60), 0, rim - 40, None),
        ]
        return out + [(m, rect(-x, -d, x, -175, 170), rim - 40, rim + 30, None)]
    if kind == "BASIN":
        low, deep = h - 150, h - 110
        hole = rect(-x + 50, -d + 45, x - 50, -110, 70)
        out = [(m, rect(-x, -d, x, 0, 40), deep, h, hole), (m, rect(-x, -d, x, 0, 40), low, deep, None)]
        return out + [
            ("legs", circle(0, -55, 16), h, h + 130, None),
            ("legs", rect(-10, -170, 10, -55), h + 110, h + 125, None),
        ]
    if kind == "BATH":
        hole = rect(-x + 60, -d + 60, x - 60, -60, d / 2 - 60)
        outer = rect(-x, -d, x, 0, d / 2)
        return [(m, outer, 0, 130, None), (m, outer, 130, h, hole)]
    c, r = -d / 2, w / 2
    if kind == "PAPER_LAMP":  # paper boxes, every other one smaller and pushed aside; origin as the pendant's
        n = max(3, round(h / 285))
        out = []
        for i in range(n):
            a, push = (w / 2, 0.0) if i % 2 == 0 else (w * 0.36, w * 0.08 * (1 if i % 4 == 1 else -1))
            b = a * d / w
            out.append((m, rect(push - a, c - b, push + a, c + b), h * i / n, h * (i + 1) / n, None))
        return out + ([("legs", circle(0, c, 5, 8), h, h + cord, None)] if cord > 1 else [])
    if kind == "FIVE_TABLE":  # a straight back and a point in front, on five legs
        top = [(-w * 0.31, 0), (-w / 2, -d * 0.62), (0, -d), (w / 2, -d * 0.62), (w * 0.31, 0)]
        feet = [(px * 0.86, c + (py - c) * 0.86) for px, py in top]
        return [(m, top, h - 40, h, None)] + [("legs", circle(*p, 16, 12), 0, h - 40, None) for p in feet]
    if kind == "HOB":  # a glass plate, and where the pans stand
        r = min(w * 0.18, d * 0.2)
        zones = [
            (-w * 0.24, -d * 0.27, 0.8),
            (w * 0.24, -d * 0.27, 1),
            (-w * 0.24, -d * 0.73, 1),
            (w * 0.24, -d * 0.73, 0.8),
        ]
        return [(m, rect(-x, -d, x, 0), 0, h - 1, None)] + [
            (m, circle(a, b, r * f), h - 1, h, None) for a, b, f in zones
        ]
    if kind == "MAILBOX":  # a box on two posts, the lid a little larger
        box, y, side = h - min(300.0, h / 3), -d / 2, x * 0.55
        out = [(m, circle(px, y, 12, 12), 0, box, None) for px in (-side, side)]
        return [*out, (m, rect(-x + 5, -d + 5, x - 5, 0), box, h - 12, None), (m, rect(-x, -d, x, 0), h - 12, h, None)]
    if kind == "LADDER":  # leaning is done by turning it; rungs about 300 apart
        tube, n = min(d, 40.0), max(1, round(h / 300) - 1)
        out = [(m, circle(s * (x - tube / 2), -d / 2, tube / 2, 12), 0, h, None) for s in (-1, 1)]
        rung = rect(-x + tube / 2, -d / 2 - tube * 0.3, x - tube / 2, -d / 2 + tube * 0.3)
        return out + [(m, rung, h * i / (n + 1) - 12, h * i / (n + 1) + 12, None) for i in range(1, n + 1)]
    if kind == "PENDANT":  # its origin is the underside of the shade, see placed_height
        rings = [(m, circle(0, c, r * f), h * a, h * b, circle(0, c, r * f - 12))
                 for f, a, b in ((1.0, 0.0, 0.45), (0.8, 0.45, 0.72), (0.5, 0.72, 0.94))]  # fmt: skip
        cap = [(m, circle(0, c, r * 0.5), h * 0.94, h, None)]
        return rings + cap + ([("legs", circle(0, c, 5, 8), h, h + cord, None)] if cord > 1 else [])
    # FLOOR_LAMP
    shade = min(300.0, h / 4)
    return [("legs", circle(0, c, r * 0.75), 0, 20, None), ("legs", circle(0, c, 12, 8), 20, h - 20, None),
            (m, circle(0, c, r), h - shade, h - 20, circle(0, c, r - 8)), (m, circle(0, c, r), h - 20, h, None)]  # fmt: skip


def row(count: int, spacing: float) -> list[float]:
    """Where the middles of a row of pieces are, along their backs."""
    return [(i - (count - 1) / 2) * spacing for i in range(count)]


def facing(direction: tuple[float, float], walls: list[tuple[float, float]]) -> tuple[float, float]:
    """The drawn direction, straightened: square to a wall close by within 10 degrees, else to the nearest 45 degrees
    when it is less than 2 degrees off."""
    angle = math.degrees(math.atan2(direction[1], direction[0]))

    def off(target):
        return (target - angle + 180) % 360 - 180

    normals = [math.degrees(math.atan2(n[1], n[0])) for n in walls]
    near = [a for a in normals if abs(off(a)) <= 10]
    if near:
        angle = min(near, key=lambda a: abs(off(a)))
    elif abs(off(round(angle / 45) * 45)) < 2:
        angle = round(angle / 45) * 45
    return math.cos(math.radians(angle)), math.sin(math.radians(angle))
