# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
#
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Bonsai is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

# This file was generated with the assistance of an AI coding tool.
"""Sheet SVG -> PDF for Publish Drawing Set.

Why a browser: the fork embeds the drawing font (OpenGost Type B TT) in every drawing as an @font-face data URL
(drawing/drawing_font.py). Browsers honour that; Inkscape and librsvg do not, so Bonsai's own route
(tool.Drawing.convert_svg_to_pdf -> Inkscape) prints in a fallback font unless the font is installed.
Microsoft Edge is part of Windows, so the browser route is there on every production machine.

Each sheet is printed through a small HTML page: one block per sheet, each its own CSS named @page of the sheet's
exact size, the sheet SVG shown in an iframe at 1:1. An iframe (not <img>) because an SVG in <img> may not load
its own images (titleblock logos). The page lives in a temporary folder; the iframe points at the sheet SVG by
absolute file URI, so the sheet's relative links (logos next to the sheet) still resolve. Several sheets in one
page = the merged PDF in one browser call, no PDF library needed.
"""

from __future__ import annotations

import html
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bonsai.bim.module.bcf2 import report as bcf_report

PRINT_TIMEOUT = 600  # seconds per browser call; a merged set of large sheets can take a while
TIMED_OUT = "the browser did not finish within"  # start of the error text of a timed-out call


def timeout_text() -> str:
    return f"{PRINT_TIMEOUT // 60} minutes" if PRINT_TIMEOUT >= 120 else f"{PRINT_TIMEOUT} seconds"


@dataclass
class SheetPage:
    svg: Path
    width_mm: float
    height_mm: float
    title: str = ""


def find_browser() -> str | None:
    """Edge (Windows) or Chrome/Chromium. Kept as a module function so tests can replace it."""
    return bcf_report.find_browser()


def sheets_html(pages: list[SheetPage], title: str) -> str:
    rules = []
    blocks = []
    for i, page in enumerate(pages):
        w, h = f"{page.width_mm:.3f}mm", f"{page.height_mm:.3f}mm"
        if i == 0:
            rules.append(f"@page {{ size: {w} {h}; margin: 0; }}")
        rules.append(f"@page s{i} {{ size: {w} {h}; margin: 0; }}")
        # The block is 0.1 mm shorter than the page: a block exactly as tall as the page can spill a blank
        # page after it through rounding. The 0.1 mm cut is at the paper edge, outside any titleblock frame.
        blocks.append(
            f'<div class="sheet" style="page: s{i}; width: {w}; height: {page.height_mm - 0.1:.3f}mm">'
            f'<iframe src="{html.escape(page.svg.resolve().as_uri())}" title="{html.escape(page.title)}" '
            f'style="width: {w}; height: {h}" scrolling="no"></iframe></div>'
        )
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>"
        "html, body { margin: 0; padding: 0; background: #fff; "
        "-webkit-print-color-adjust: exact; print-color-adjust: exact; }\n"
        + "\n".join(rules)
        + "\n.sheet { overflow: hidden; break-inside: avoid; }"
        "\n.sheet + .sheet { break-before: page; }"
        "\n.sheet iframe { border: 0; display: block; }"
        "</style></head><body>" + "".join(blocks) + "</body></html>"
    )


def print_html(browser: str, html_text: str, pdf_path: Path) -> str | None:
    """Prints an HTML page to pdf_path with a headless browser. Returns an error text, or None when it worked."""
    # ignore_cleanup_errors: on Windows Edge's child processes (crashpad) keep files in the profile folder locked
    # for a moment after it exits; failing to delete a temp folder must not fail the publish (fork review).
    with tempfile.TemporaryDirectory(prefix="bonsai_publish_", ignore_cleanup_errors=True) as tmp:
        source = Path(tmp, "print.html")
        source.write_text(html_text, encoding="utf-8")
        target = Path(tmp, "print.pdf")
        cmd = [
            browser,
            "--headless",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            # Own profile, so a browser the user already has open doesn't swallow the job and exit early
            f"--user-data-dir={Path(tmp, 'profile')}",
            "--allow-file-access-from-files",
            # Time for the embedded fonts and the sheet frames to load before printing
            "--virtual-time-budget=10000",
            "--no-pdf-header-footer",
            "--print-to-pdf-no-header",  # older Chromium spelling of the flag above
            f"--print-to-pdf={target}",
            source.as_uri(),
        ]
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=PRINT_TIMEOUT, creationflags=flags)
        except subprocess.TimeoutExpired:
            return f"{TIMED_OUT} {timeout_text()}"
        except OSError as e:
            return str(e)
        if not target.exists() or not target.stat().st_size:
            lines = (run.stderr or run.stdout or "").strip().splitlines()
            return lines[-1][:200] if lines else f"the browser wrote no PDF (exit code {run.returncode})"
        try:
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(target.read_bytes())
        except OSError as e:
            return str(e)
    return None


def print_sheets(browser: str, pages: list[SheetPage], pdf_path: Path, title: str) -> str | None:
    return print_html(browser, sheets_html(pages, title), pdf_path)
