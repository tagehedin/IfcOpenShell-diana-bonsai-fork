# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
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
"""An answer (answer.py) as a PDF on A4: the headline, every line, what it rests on and what was not counted.

By the fork's own PDF pages (bcf2/pdf_report.py), so no browser is needed."""

from __future__ import annotations

import datetime
from pathlib import Path

from bonsai.bim.module.analysis.answer import Answer
from bonsai.bim.module.bcf2 import pdf_report as pdf

WORDS = {"OK": "Holds", "CLOSE": "Close", "BAD": "Does not hold", "MISSING": "Missing", "FACT": ""}
FILLS = {"OK": pdf.STATUS_FILL["done"], "CLOSE": pdf.STATUS_FILL["progress"], "BAD": pdf.STATUS_FILL["open"], "MISSING": pdf.STATUS_FILL[""]}  # fmt: skip
WIDTHS = (170.0, 85.0, 62.0, pdf.WIDTH - 317.0)


def build(answer: Answer, name: str, project: str, is_old: bool = False) -> bytes:
    lay = pdf.Layout()
    lay.paragraph(f"{name}, {project}, {datetime.date.today().isoformat()}", size=9, color=pdf.MUTED)
    lay.y -= 4
    lay.paragraph(answer.headline, font="F2", size=16)
    lay.y -= 4
    if is_old:
        lay.paragraph("The model has been changed since this was worked out.", font="F2")
    lay.paragraph("An early estimate made from the model. It does not replace a specialist's calculation.", size=9)
    lay.y -= 8
    group = None
    batch: list = []

    def out() -> None:
        if batch:
            # a column that says nothing in this table gives its room to the note
            kept = [i for i in range(4) if i in (0, 3) or any(row[i][0] for row in batch)]
            widths = [WIDTHS[i] for i in kept]
            widths[-1] += sum(WIDTHS) - sum(widths)
            heads = [(t, "F2", pdf.HEAD) for t in ("What", "Result", "Verdict", "Note")]
            lay.table(widths, [[row[i] for i in kept] for row in batch], [heads[i] for i in kept])
            lay.y -= 10
            batch.clear()

    for row in answer.rows:
        if row.group != group:
            out()
            group = row.group
            if group:
                lay.ensure(70)  # a heading does not stand alone at the foot of a page
                lay.paragraph(group, font="F2", size=11)
                lay.y -= 3
        batch.append(_cells(row))
    out()
    if answer.rests_on:
        lay.ensure(60)
        lay.paragraph("What it rests on", font="F2", size=11)
        for text in answer.rests_on:
            lay.paragraph(f"- {text}")
        lay.y -= 8
    if answer.left_out:
        lay.ensure(70)
        lay.paragraph("Not counted", font="F2", size=11)
        lay.y -= 3
        batch.extend(_cells(row) for row in answer.left_out)
        out()
    if answer.files:
        lay.ensure(40)
        lay.paragraph("Files that were counted", font="F2", size=11)
        for text in answer.files:
            lay.paragraph(f"- {text}")
    for number, page in enumerate(lay.pages, 1):
        lay.page = page
        lay.text(pdf.MARGIN, pdf.MARGIN - 6, f"{name}, {project}", size=8, color=pdf.MUTED)
        lay.text(pdf.PAGE_W - pdf.MARGIN - 30, pdf.MARGIN - 6, f"{number} / {len(lay.pages)}", size=8, color=pdf.MUTED)
    return pdf.write_pdf(lay, f"{project} - {name}", "")


def _cells(row) -> list[tuple]:
    return [(row.name, "F1", None), (row.value, "F1", None), (WORDS[row.state], "F1", FILLS.get(row.state)), (row.note, "F1", None)]  # fmt: skip


def write(answer: Answer, name: str, ifc_path: str, is_old: bool = False) -> Path:
    path = Path(ifc_path)
    target = path.with_name(f"{path.stem} - {name}.pdf")
    target.write_bytes(build(answer, name, path.stem, is_old))
    return target
