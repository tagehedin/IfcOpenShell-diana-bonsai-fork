# diana-bonsai-fork (2026-12-11): the drawing font travels inside the SVG.
#
# default.css asks for 'OpenGost Type B TT', the narrow drafting font Bonsai ships in bim/data/fonts. Almost no
# machine has it installed, so every viewer fell back to a wider font (DejaVu, Arial) and the text no longer
# fitted the drawing as designed. The stylesheet now carries the font itself as an @font-face data URL, so a
# browser shows the same letters on any machine. (Inkscape and librsvg ignore @font-face; they still need the
# font installed.)
import base64
from pathlib import Path
from typing import Optional

import bonsai.tool as tool

# 2026-12-23: Drafting B is OpenGost Type B with the Swedish letters and the signs it lacked, drawn from its own parts.
# It has its own name because the font's license reserves the old one. The stylesheets of existing projects ask for the
# old name: they get the new file, which has the same letters otherwise.
DRAWING_FONT = "Drafting B.ttf"
FONTS = {"OpenGost Type B TT": DRAWING_FONT, "Drafting B": DRAWING_FONT}
_cache: dict[str, Optional[str]] = {}


def font_face_css(css: str) -> str:
    """@font-face rules for the shipped fonts the stylesheet uses and does not already define."""
    rules = []
    for family, filename in FONTS.items():
        if family not in css or f"font-family: '{family}'; src:" in css:
            continue
        if filename not in _cache:
            path = tool.Blender.get_data_dir_path(Path("fonts") / filename)
            _cache[filename] = base64.b64encode(path.read_bytes()).decode() if path.is_file() else None
        if data := _cache[filename]:
            rules.append(
                f"@font-face {{ font-family: '{family}'; src: url(data:font/ttf;base64,{data}) format('truetype'); }}"
            )
    return "\n".join(rules)
