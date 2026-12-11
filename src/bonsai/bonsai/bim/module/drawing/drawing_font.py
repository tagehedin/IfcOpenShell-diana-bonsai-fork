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

FONTS = {"OpenGost Type B TT": "OpenGost Type B TT.ttf"}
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
