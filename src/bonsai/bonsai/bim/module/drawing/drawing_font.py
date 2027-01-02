# diana-bonsai-fork: the letters of drawings and sheets.
#
# Liberation Sans (2027-01-02, Martin): an open font (SIL Open Font License, see data/fonts) that Bonsai ships, for
# drawings, dimensions, tags, title blocks and everything written on sheets. Its letters are exactly as wide as those
# of Arial, so a browser or a CAD program without it shows Arial and every line keeps its length. That is why it does
# not travel inside the SVG files, and why a DXF names Arial: every computer has that.
#
# Before that the drawings had OpenGost Type B, a narrow drafting font, and since 2026-12-23 Drafting B, the same one
# with the Swedish letters it lacked. Hardly any computer has it, so the SVG carries the font itself as an @font-face
# data URL. A project that already has drawings keeps it, with its sizes and distances, until somebody chooses "Standard
# Look" in a drawing's look menu.
import base64
import functools
import re
import time
from pathlib import Path
from typing import Optional

import bonsai.tool as tool

FAMILY, BOLD = "Liberation Sans", "Liberation Sans Bold"
CSS = "'Liberation Sans', Arial, Helvetica, sans-serif"
CSS_BOLD = f"'{BOLD}', {CSS}"  # together with font-weight: bold
CAPITAL = 1409 / 2048  # height of a capital to the size of the letters
CAD = "arial.ttf"
LINE = 1.652  # from line to line of a text, to the height of its capitals

OLD = "OpenGost Type B TT"
DRAWING_FONT = "Drafting B.ttf"  # its license reserves the old name; older stylesheets ask for that and get this file
OLD_CAPITAL = 0.605

FONTS = {  # what Bonsai ships, by the name a stylesheet uses
    OLD: DRAWING_FONT,
    "Drafting B": DRAWING_FONT,
    FAMILY: "LiberationSans-Regular.ttf",
    BOLD: "LiberationSans-Bold.ttf",
}
CARRIED = (OLD, "Drafting B")  # inside the SVG
_cache: dict[str, Optional[str]] = {}
_read: tuple = (0.0, None, False)  # when, which file, what: asked for every text in the view
_styles: dict[tuple, bool] = {}  # the stylesheet of which project -> it has other letters


def path_of(family: str) -> Path:
    return Path(tool.Blender.get_data_dir_path(Path("fonts") / FONTS[family]))


def font_face_css(css: str) -> str:
    """@font-face rules for the shipped fonts the stylesheet uses and does not already define."""
    rules = []
    for family in CARRIED:
        if family not in css or f"font-family: '{family}'; src:" in css:
            continue
        filename = FONTS[family]
        if filename not in _cache:
            path = path_of(family)
            _cache[filename] = base64.b64encode(path.read_bytes()).decode() if path.is_file() else None
        if data := _cache[filename]:
            rules.append(
                f"@font-face {{ font-family: '{family}'; src: url(data:font/ttf;base64,{data}) format('truetype'); }}"
            )
    return "\n".join(rules)


# --- which one this project has -------------------------------------------------------------------------------


def _stylesheet_has_another(ifc_path: str) -> bool:
    key = (ifc_path, id(tool.Ifc.get()))
    if key not in _styles:
        try:
            path = tool.Ifc.resolve_uri(tool.Drawing.get_default_drawing_resource_path("Stylesheet") or "")
            _styles[key] = _first_family(Path(path).read_text(encoding="utf-8", errors="replace")) != FAMILY
        except OSError:
            _styles[key] = False  # no drawing yet: it gets the stylesheet of today
    return _styles[key]


def is_old() -> bool:
    """The open project's drawings still have the narrow letters."""
    global _read
    file = tool.Ifc.get()
    if file is None:
        return False
    if _read[1] is not file or time.monotonic() - _read[0] > 1.0:
        from bonsai.bim.module.cad2 import drawing_standard

        old = not drawing_standard.is_on(file) and _stylesheet_has_another(tool.Ifc.get_path() or "")
        _read = (time.monotonic(), file, old)
    return _read[2]


def forget() -> None:
    """The stylesheet may have been changed."""
    global _read
    _read = (0.0, None, False)
    _styles.clear()


# --- sizes ----------------------------------------------------------------------------------------------------


def capital() -> float:
    return OLD_CAPITAL if is_old() else CAPITAL


def line_em() -> float:
    """From line to line, to the size of the letters."""
    return 1.0 if is_old() else LINE * CAPITAL


def size(mm: float) -> float:
    """The font size that makes capitals of this height."""
    return mm / CAPITAL


def look(mm: float) -> str:
    """For a text that says its own look, whatever the stylesheet has."""
    return f"font-size: {size(mm):.3f}px; font-family: {CSS}"


def up_to_date(css: str) -> str:
    """A stylesheet from before with the font of today: the family, and the sizes Bonsai shipped. Sizes somebody has
    chosen stay. Only when the project follows the standard look."""
    if is_old() or _first_family(css) not in CARRIED:
        return css
    return sizes(re.sub(rf"font-family:\s*'(?:{'|'.join(CARRIED)})'[^;}}]*", f"font-family: {CSS}", css))


def sizes(css: str) -> str:
    """The sizes that made capitals of so and so many mm in the old font, for the one the project has."""
    if is_old():
        return css

    def newer(found) -> str:
        mm, px = float(found[2]), float(found[4])
        return f"{found[1]}{found[3]}{size(mm):.3f}px" if abs(px - mm * LINE) < 0.06 else found[0]

    return re.sub(r"(/\*\s*([\d.]+)\s*mm\s*\*/)([^{}]*?font-size:\s*)([\d.]+)px", newer, css)


def _first_family(css: str) -> str:
    """What the stylesheet says texts are written with."""
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if "text" in (s.strip() for s in selectors.split(",")):
            if found := re.search(r"font-family:\s*['\"]?([^'\",;]+)", body):
                return found[1].strip()
    return ""


# --- widths ---------------------------------------------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def _advances() -> dict[int, float]:
    try:
        from fontTools.ttLib import TTFont

        font = TTFont(str(path_of(FAMILY)), lazy=True)
        em, widths = font["head"].unitsPerEm, font["hmtx"]
        return {code: widths[name][0] / em for code, name in font.getBestCmap().items()}
    except Exception as e:  # a guess is better than no drawing
        print(f"The width of texts is guessed: {e}")
        return {}


@functools.lru_cache(maxsize=4000)
def _width(line: str) -> float:
    known = _advances()
    return sum(known.get(ord(c), 0.6) for c in line)


def text_width(text: str, mm: float = 2.5) -> float:
    """Of its longest line, on paper, with capitals of this height."""
    lines = text.replace("\\n", "\n").split("\n")
    if is_old():
        return max(len(line) for line in lines) * mm * 0.7
    return max(_width(line) for line in lines) * size(mm)
