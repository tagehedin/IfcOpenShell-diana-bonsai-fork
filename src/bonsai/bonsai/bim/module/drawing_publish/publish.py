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
"""Publish Drawing Set: rebuild drawings, build sheets, then PDF per sheet, merged PDF, DXF per drawing and a
drawing list (ritningsförteckning), all into one timestamped folder.

It wraps what Bonsai already has (bim.activate_drawing + bim.create_drawing per drawing, sheeter.SheetBuilder as
bim.create_sheets uses it, tool.Drawing.convert_svg_to_dxf) and replaces only the PDF step (see pdf.py). It does
NOT run the svg2pdf/svg2dxf commands from the Bonsai preferences, so nothing is converted twice.

Two phases. Build: every drawing and sheet of the set is made first; if one fails the run stops there and
nothing is published, so a set never goes out with one drawing silently old. Export: PDF, DXF and list; a failure
there is reported per file and the rest is still written, because the files that did work are correct.
"""

from __future__ import annotations

import csv
import datetime
import html
import re
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.api.document

import bonsai.tool as tool
from bonsai.bim.module.drawing import sheeter, titleblock_data
from bonsai.bim.module.drawing_publish import pdf, pdf_writer
from bonsai.bim.module.sheet_view import placement

LIST_NAME = "Ritningsförteckning"
MERGED_NAME = "Ritningsuppsättning"


@dataclass
class Settings:
    scope: str = "ALL"  # ALL | SELECTED (ticked in the Sheets list)
    rebuild: str = "ALL"  # ALL | MISSING | NONE
    pdf_per_sheet: bool = True
    merged_pdf: bool = True
    dxf: bool = False
    dxf_sheets: bool = False
    file_list: bool = True
    folder: str = ""  # base folder; "" = "publish" next to the IFC file


@dataclass
class SheetInfo:
    sheet: ifcopenshell.entity_instance
    identification: str
    name: str
    drawings: list = field(default_factory=list)
    svg: Optional[Path] = None
    pdf: Optional[Path] = None
    stamp: dict = field(default_factory=dict)


@dataclass
class Result:
    folder: Optional[Path] = None
    stopped: str = ""  # why the build phase stopped; empty when it didn't
    files: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    sheets: int = 0
    drawings_rebuilt: int = 0
    seconds: float = 0.0

    def message(self) -> str:
        if self.stopped:
            return self.stopped
        made = (
            f"Published {self.sheets} sheet{'s' if self.sheets != 1 else ''}: {len(self.files)} files in {self.folder}."
        )
        if self.errors:
            made += f" {len(self.errors)} problem{'s' if len(self.errors) != 1 else ''}: " + " ".join(self.errors[:3])
            if len(self.errors) > 3:
                made += " See 'Publish report.txt' in the folder for the rest."
        return made


Progress = Callable[[str], None]


# ---------------------------------------------------------------- what to publish


def chosen_sheets(scope: str) -> list[ifcopenshell.entity_instance]:
    """The sheets to publish, in sheet-number order (the order of the Sheets list)."""
    ifc_file = tool.Ifc.get()
    sheets = [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"]
    sheets.sort(key=lambda s: natural_key(tool.Drawing.get_sheet_identification(s) or ""))
    if scope == "SELECTED":
        props = tool.Drawing.get_document_props()
        ticked = {s.ifc_definition_id for s in props.sheets if s.is_sheet and s.is_selected}
        sheets = [s for s in sheets if s.id() in ticked]
    return sheets


def natural_key(text: str):
    """A-40-2 before A-40-10."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]


def drawings_by_location() -> dict[str, ifcopenshell.entity_instance]:
    out = {}
    for annotation in tool.Ifc.get().by_type("IfcAnnotation"):
        if annotation.ObjectType != "DRAWING":
            continue
        document = tool.Drawing.get_drawing_document(annotation)
        if document is not None and document.Location:
            out[document.Location] = annotation
    return out


def sheet_drawings(sheet, by_location) -> list[ifcopenshell.entity_instance]:
    """Drawings placed on a sheet, matched as titleblock_data does: the sheet's DRAWING reference has the same
    Location as the drawing's own document."""
    out = []
    for reference in tool.Drawing.get_document_references(sheet):
        if tool.Drawing.get_reference_description(reference) == "DRAWING":
            drawing = by_location.get(reference.Location)
            if drawing is not None and drawing not in out:
                out.append(drawing)
    return out


def drawing_svg(drawing) -> Optional[Path]:
    document = tool.Drawing.get_drawing_document(drawing)
    uri = tool.Drawing.get_document_uri(document) if document else None
    return Path(uri) if uri else None


def default_base_folder() -> Path:
    return Path(tool.Ifc.get_path()).parent / "publish"


def resolve_base_folder(folder: str) -> Path:
    """The publish folder setting as an absolute path. Empty: 'publish' next to the IFC. A Blender-relative '//'
    path is relative to the saved .blend; if the .blend was never saved (or the path is plain relative), it is
    taken relative to the IFC file, never Blender's working folder (review N3, fixes-nits 2026-12-16)."""
    text = folder.strip()
    if not text:
        return default_base_folder()
    ifc_dir = Path(tool.Ifc.get_path()).parent
    if text.startswith("//") and not bpy.data.filepath:
        return ifc_dir / text[2:]
    path = Path(bpy.path.abspath(text))
    return path if path.is_absolute() else ifc_dir / path


def new_output_folder(base: Path) -> Path:
    """'<base>/2026-12-15 1930', or '... 1930 (2)' when published twice in one minute. No ':' (Windows)."""
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H%M")
    folder = base / stamp
    n = 2
    while folder.exists():
        folder = base / f"{stamp} ({n})"
        n += 1
    folder.mkdir(parents=True)
    return folder


# ---------------------------------------------------------------- build phase


def rebuild_drawing(context, drawing) -> Optional[str]:
    """Activates the drawing and runs Bonsai's own Create Drawing. Returns an error text or None."""
    svg = drawing_svg(drawing)
    before = svg.stat().st_mtime_ns if svg and svg.exists() else None
    try:
        bpy.ops.bim.activate_drawing(drawing=drawing.id(), should_view_from_camera=False)
        camera = context.scene.camera
        if camera is None or tool.Ifc.get_entity(camera) != drawing:
            return "Bonsai could not activate it."
        bpy.ops.bim.create_drawing(print_all=False, open_viewer=False)
    except Exception as e:  # bpy.ops raises RuntimeError with the poll message or the operator's error
        traceback.print_exc()
        text = str(e).strip().splitlines()
        if not text:
            return type(e).__name__
        # "Operator bpy.ops.bim.create_drawing.poll() <message>" / "Error: <message>": keep the message
        return re.sub(r"^(Operator bpy\.ops\.[\w.]+\.poll\(\)\s*|Error:\s*)", "", text[-1]) or text[-1]
    svg = drawing_svg(drawing)  # the operator may have created the document
    if svg is None or not svg.exists():
        return "no SVG was written. See the system console for Bonsai's message."
    if before is not None and svg.stat().st_mtime_ns == before:
        return "the SVG was not updated. See the system console for Bonsai's message."
    from bonsai.bim.module.cad2 import surface_colours

    if drawing.GlobalId in surface_colours.failed:
        return "the lines were drawn, but not the colours. See the system console."
    return None


def build_sheet(sheet) -> tuple[Optional[Path], Optional[str]]:
    """Same steps as bim.create_sheets, without its preference commands. Returns (sheet svg, error)."""
    warnings = tool.Drawing.validate_sheet_files(sheet)
    if warnings:
        return None, " ".join(w.message for w in warnings)
    try:
        builder = sheeter.SheetBuilder()
        builder.update_sheet_drawing_sizes(sheet)
        svg = sheeter.SheetBuilder().build(sheet)["SHEET"]
    except Exception as e:
        traceback.print_exc()
        return None, f"{type(e).__name__}: {e}"
    if not any(
        tool.Drawing.get_reference_description(r) == "SHEET" for r in tool.Drawing.get_document_references(sheet)
    ):
        ifc_file = tool.Ifc.get()
        reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
        ifcopenshell.api.document.edit_reference(
            ifc_file,
            reference=reference,
            attributes=tool.Drawing.generate_reference_attributes(
                reference, Location=tool.Ifc.get_uri(svg, use_relative_path=True), Description="SHEET"
            ),
        )
    return Path(svg), None


def sheet_size_mm(svg: Path) -> tuple[float, float]:
    import xml.etree.ElementTree as ET

    root = None
    for _, element in ET.iterparse(svg, events=("start",)):
        root = element
        break
    builder = sheeter.SheetBuilder()
    return builder.convert_to_mm(root.attrib["width"]), builder.convert_to_mm(root.attrib["height"])


# ---------------------------------------------------------------- drawing list


def _date(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value[:10] if re.match(r"\d{4}-\d\d-\d\d", value) else value
    return str(value)


def list_rows(infos: list[SheetInfo]) -> list[dict]:
    # fork 7a-7: one column per issue (Utgåvor), the cell = the sheet's letter in that issue
    from bonsai.bim.module.revision import core as revision

    ifc_file = tool.Ifc.get()
    issues = revision.issues(ifc_file) if revision.supported(ifc_file) else []
    issues = [issue for issue in issues if not revision.is_open(issue)]
    rows = []
    for info in infos:
        stamp = info.stamp
        rows.append(
            {
                "Ritningsnummer": info.identification,
                "Benämning": info.name,
                "Skala": str(stamp.get("Skala", "")),
                "Format": str(stamp.get("Format", "")),
                "Revision": str(info.sheet.Revision or stamp.get("Revision", "") or ""),
                "Datum": _date(stamp.get("Datum") or stamp.get("LastRevisionTime") or stamp.get("CreationTime")),
                "Status": str(stamp.get("Status") or stamp.get("Handling") or ""),
                "Fil": info.pdf.name if info.pdf else "",
            }
        )
        for issue in issues:
            rows[-1][revision.issue_label(issue)] = revision.sheet_letter_for_issue(info.sheet, issue) or ""
    return rows


def write_list_csv(rows: list[dict], path: Path) -> None:
    # Semicolon and a BOM: Swedish Excel opens it straight into columns, with å, ä and ö intact.
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["Ritningsnummer"], delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def list_html(rows: list[dict], project_name: str, published: str) -> str:
    head = list(rows[0].keys()) if rows else []
    cells = "".join("<tr>" + "".join(f"<td>{html.escape(r[k])}</td>" for k in head) + "</tr>" for r in rows)
    return (
        "<!DOCTYPE html><html lang='sv'><head><meta charset='utf-8'>"
        f"<title>{LIST_NAME} {html.escape(project_name)}</title><style>"
        "@page { size: A4; margin: 15mm; }"
        "body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #111; }"
        "h1 { font-size: 16pt; margin: 0 0 2mm; } p { margin: 0 0 6mm; color: #444; }"
        "table { border-collapse: collapse; width: 100%; }"
        "th, td { border-bottom: 0.3mm solid #bbb; padding: 1.5mm 2mm; text-align: left; vertical-align: top; }"
        "th { border-bottom: 0.5mm solid #111; } tr { break-inside: avoid; }"
        "</style></head><body>"
        f"<h1>{LIST_NAME}</h1><p>{html.escape(project_name)} &middot; {html.escape(published)}</p>"
        "<table><thead><tr>" + "".join(f"<th>{html.escape(k)}</th>" for k in head) + "</tr></thead>"
        f"<tbody>{cells}</tbody></table></body></html>"
    )


# ---------------------------------------------------------------- the run


def run(context, settings: Settings, progress: Progress = print) -> Result:
    started = time.time()
    result = Result()
    ifc_file = tool.Ifc.get()

    sheets = chosen_sheets(settings.scope)
    if not sheets:
        result.stopped = (
            "No sheets to publish. Tick sheets in the Sheets list, or choose All Sheets."
            if settings.scope == "SELECTED"
            else "This project has no sheets. Add a sheet in the Sheets panel first."
        )
        return result

    by_location = drawings_by_location()
    infos = [
        SheetInfo(
            sheet=s,
            identification=tool.Drawing.get_sheet_identification(s) or "",
            name=s.Name or "",
            drawings=sheet_drawings(s, by_location),
        )
        for s in sheets
    ]
    drawings = []
    for info in infos:
        drawings += [d for d in info.drawings if d not in drawings]

    # ---- build: drawings
    camera = context.scene.camera
    original = tool.Ifc.get_entity(camera) if camera and tool.Drawing.is_drawing_active() else None
    if original is not None and not tool.Drawing.get_document_props().active_drawing_id:
        original = None  # the scene keeps the camera of the last drawing after going back to the model
    to_rebuild = []
    if settings.rebuild == "ALL":
        to_rebuild = list(drawings)
    elif settings.rebuild == "MISSING":
        to_rebuild = [d for d in drawings if not ((svg := drawing_svg(d)) and svg.exists())]
    hidden = {obj.name for obj in context.view_layer.objects if obj.hide_get()}
    try:
        for i, drawing in enumerate(to_rebuild, 1):
            progress(f"Drawing {i} of {len(to_rebuild)}: {drawing.Name}")
            if error := rebuild_drawing(context, drawing):
                result.stopped = (
                    f"Stopped: drawing '{drawing.Name}' could not be made: {error.rstrip('.')}. Nothing was published. "
                    "Fix that drawing (activate it and press Create Drawing to see the problem), then publish again."
                )
                return result
            result.drawings_rebuilt += 1
    finally:
        if to_rebuild:
            try:
                if original is not None:
                    bpy.ops.bim.activate_drawing(drawing=original.id(), should_view_from_camera=False)
                else:  # back to the model, else everything outside the last drawing stays hidden
                    bpy.ops.bim.activate_model()
                    for obj in context.view_layer.objects:
                        if obj.name in hidden:
                            obj.hide_set(True)
            except Exception:
                traceback.print_exc()

    missing = [d.Name for d in drawings if not ((svg := drawing_svg(d)) and svg.exists())]
    if missing:
        result.stopped = (
            f"Stopped: {len(missing)} drawing{'s have' if len(missing) != 1 else ' has'} never been made: "
            f"{', '.join(missing)}. Nothing was published. Choose 'Rebuild: All Drawings' or create them first."
        )
        return result

    # ---- build: sheets
    for i, info in enumerate(infos, 1):
        label = f"{info.identification} {info.name}".strip()
        progress(f"Sheet {i} of {len(infos)}: {label}")
        svg, error = build_sheet(info.sheet)
        if error:
            result.stopped = f"Stopped: sheet '{label}' could not be built: {error.rstrip('.')}. Nothing was published."
            return result
        info.svg = svg
        info.stamp = titleblock_data.collect(info.sheet)
    result.sheets = len(infos)

    # ---- export
    base = resolve_base_folder(settings.folder)
    try:
        folder = new_output_folder(base)
    except OSError as e:
        result.stopped = f"Stopped: could not create the output folder in '{base}' ({e}). Choose another folder."
        return result
    result.folder = folder
    project = ifc_file.by_type("IfcProject")[0]
    project_name = project.LongName or project.Name or ""
    published = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    browser = pdf.find_browser() if (settings.pdf_per_sheet or settings.merged_pdf or settings.file_list) else None
    hung = []  # fork review: a browser that timed out once is not called again (Blender is frozen while it waits)

    def browser_print(fn, *args) -> Optional[str]:
        if hung:
            return "skipped, because the browser hung on an earlier file"
        error = fn(browser, *args)
        if error and error.startswith(pdf.TIMED_OUT):
            hung.append(error)
            result.errors.append(
                f"PDFs stopped: {error} ({browser}), so the remaining PDFs were skipped. Close every Edge and Chrome "
                "window (or restart the computer) and publish again."
            )
        return error

    pages = {}
    for info in infos:
        w, h = sheet_size_mm(info.svg)
        pages[info.sheet.id()] = pdf.SheetPage(info.svg, w, h, f"{info.identification} {info.name}".strip())

    if settings.pdf_per_sheet:
        for i, info in enumerate(infos, 1):
            target = folder / f"{info.svg.stem}.pdf"
            progress(f"PDF {i} of {len(infos)}: {target.name}")
            no_converter = False
            if _write_pdf([info.svg], target, f"{info.identification} {info.name}".strip(), result):
                error = None
            elif browser:
                error = browser_print(pdf.print_sheets, [pages[info.sheet.id()]], target, target.stem)
            else:
                error, no_converter = _pdf_without_browser(info.svg, target, result)
            if no_converter:
                result.errors.append(
                    "No PDFs: they need Microsoft Edge, Google Chrome or Inkscape, and none was found on this "
                    "computer. The sheets were built; install Chrome or Inkscape and publish again."
                )
                break  # saying it once is enough
            if hung:
                break  # said once above
            if error:
                result.errors.append(f"No PDF for sheet '{info.identification}': {error}.")
            else:
                info.pdf = target
                result.files.append(target)

    if settings.merged_pdf:
        target = folder / f"{MERGED_NAME}.pdf"
        progress(f"Merged PDF of {len(infos)} sheets")
        if _write_pdf([i.svg for i in infos], target, project_name or MERGED_NAME, result):
            result.files.append(target)
        elif not browser:
            result.errors.append("No merged PDF: it needs Microsoft Edge or Google Chrome, and neither was found.")
        elif hung:
            pass  # said once above
        elif error := browser_print(pdf.print_sheets, [pages[i.sheet.id()] for i in infos], target, MERGED_NAME):
            if not hung:
                result.errors.append(f"No merged PDF: {error}.")
        else:
            result.files.append(target)

    if settings.dxf:
        from bonsai.bim.module.revision import clouds

        clouds.failed.clear()
        dxf_folder = folder / "DXF"
        for i, drawing in enumerate(drawings, 1):
            svg = drawing_svg(drawing)
            target = dxf_folder / f"{svg.stem}.dxf"  # same name as the drawing's SVG, as bim.convert_svg_to_dxf
            progress(f"DXF {i} of {len(drawings)}: {target.name}")
            try:
                dxf_folder.mkdir(exist_ok=True)
                tool.Drawing.convert_svg_to_dxf(svg, target)
                result.files.append(target)
            except Exception as e:
                traceback.print_exc()
                result.errors.append(f"No DXF for drawing '{drawing.Name}': {type(e).__name__}: {e}.")
        result.errors.extend(clouds.failed)

    if settings.dxf_sheets:
        from . import dxf_sheet

        for i, info in enumerate(infos, 1):
            target = folder / "DXF ark" / f"{info.svg.stem}.dxf"
            progress(f"Sheet DXF {i} of {len(infos)}: {target.name}")
            try:
                layout = placement.layout_path(info.sheet)
                notes = dxf_sheet.write(info.svg, layout, target, info.identification, info.sheet)
                result.files.append(target)
                if notes:
                    what = ", ".join(f"{n} {note}" for note, n in notes.items())
                    result.errors.append(f"DXF of sheet '{info.identification}': {what}.")
            except Exception as e:
                traceback.print_exc()
                result.errors.append(f"No DXF for sheet '{info.identification}': {type(e).__name__}: {e}.")

    if settings.file_list:
        progress(LIST_NAME)
        rows = list_rows(infos)
        try:
            write_list_csv(rows, folder / f"{LIST_NAME}.csv")
            result.files.append(folder / f"{LIST_NAME}.csv")
            page = list_html(rows, project_name, f"Publicerad {published}")
            (folder / f"{LIST_NAME}.html").write_text(page, encoding="utf-8")
            result.files.append(folder / f"{LIST_NAME}.html")
            if browser and not hung:
                if error := browser_print(pdf.print_html, page, folder / f"{LIST_NAME}.pdf"):
                    if not hung:
                        result.errors.append(f"No PDF of the drawing list: {error}. The HTML and CSV are there.")
                else:
                    result.files.append(folder / f"{LIST_NAME}.pdf")
        except OSError as e:
            result.errors.append(f"No drawing list: {e}.")

    result.seconds = time.time() - started
    write_report(result, infos, settings, published, browser)
    return result


_INKSCAPE_FONT_WARNING = (
    "PDFs were made with Inkscape, because neither Microsoft Edge nor Google Chrome was found. Inkscape uses the "
    "drawing font only if it is installed on this computer; otherwise the text is in another font. Install "
    "'{font}' (double-click it, Install), or install Chrome, and publish again."
)


def _write_pdf(svgs: list[Path], target: Path, title: str, result: Result) -> bool:
    """Bonsai's own PDF writer. False when it failed: then a browser is tried, as before."""
    try:
        notes = pdf_writer.write_pdf(svgs, target, title)
    except Exception as e:
        traceback.print_exc()
        text = (
            f"Bonsai's own PDF writer failed on {target.name} ({type(e).__name__}: {e}), a browser was tried instead."
        )
        result.warnings.append(text)
        return False
    for note, count in notes.items():
        result.warnings.append(f"{target.name}: {note} ({count})")
    return True


def _pdf_without_browser(svg: Path, target: Path, result: Result) -> tuple[Optional[str], bool]:
    """Bonsai's own route (Inkscape, else cairosvg). Returns (error, no converter at all)."""
    try:
        tool.Drawing.convert_svg_to_pdf(svg, target)
    except (RuntimeError, OSError) as e:
        text = str(e).strip().splitlines()
        if text and text[0].startswith("PDF export requires"):
            return None, True
        return (text[0] if text else type(e).__name__), False
    if not result.warnings:
        font = tool.Blender.get_data_dir_path(Path("fonts") / "OpenGost Type B TT.ttf")
        result.warnings.append(_INKSCAPE_FONT_WARNING.format(font=font))
    return None, False


def write_report(result: Result, infos: list[SheetInfo], settings: Settings, published: str, browser) -> None:
    lines = [
        f"Publish Drawing Set, {published}",
        f"IFC: {tool.Ifc.get_path()}",
        f"Sheets: {len(infos)}   Drawings rebuilt: {result.drawings_rebuilt}   Time: {result.seconds:.1f} s",
        f"PDF: Bonsai's own writer (browser in reserve: {browser or 'none found'})",
        "",
        "Sheets in order:",
    ]
    lines += [f"  {i.identification}  {i.name}  ->  {i.pdf.name if i.pdf else 'no PDF'}" for i in infos]
    lines += ["", "Files:"] + [f"  {Path(f).relative_to(result.folder)}" for f in result.files]
    if result.warnings:
        lines += ["", "Warnings:"] + [f"  {w}" for w in result.warnings]
    lines += ["", "Problems:"] + ([f"  {e}" for e in result.errors] or ["  none"])
    try:
        (result.folder / "Publish report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        traceback.print_exc()
