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
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import PropertyGroup


class BIMPublishSetProperties(PropertyGroup):
    scope: EnumProperty(
        name="Sheets",
        items=(
            ("ALL", "All Sheets", "Publish every sheet of the project, in sheet-number order"),
            ("SELECTED", "Ticked Sheets", "Publish only the sheets ticked in the Sheets list"),
        ),
        default="ALL",
    )
    rebuild: EnumProperty(
        name="Drawings",
        items=(
            (
                "ALL",
                "Rebuild All Drawings",
                "Create every drawing on the chosen sheets again first, so the set shows the model as it is now. "
                "Slowest, and the safe choice for a set that goes out",
            ),
            (
                "MISSING",
                "Only Drawings Never Made",
                "Use the drawings as they were last created; create only those that have never been made",
            ),
            (
                "NONE",
                "Use Drawings As They Are",
                "Do not create drawings. The run stops if a drawing on a sheet has never been made",
            ),
        ),
        default="ALL",
    )
    pdf_per_sheet: BoolProperty(name="PDF per Sheet", description="One PDF for each sheet", default=True)
    merged_pdf: BoolProperty(
        name="Merged PDF",
        description="All chosen sheets in one PDF, in sheet-number order (Ritningsuppsättning.pdf)",
        default=True,
    )
    dxf: BoolProperty(
        name="DXF per Drawing",
        description="A DXF of every drawing on the chosen sheets, in real millimetres (DXF folder)",
        default=False,
    )
    dxf_sheets: BoolProperty(
        name="DXF per Sheet",
        description="A DXF of every sheet: a layout with frame, title block, pictures and a viewport per view, and the "
        "drawings in real millimetres in model space (DXF ark folder)",
        default=False,
    )
    file_list: BoolProperty(
        name="Drawing List",
        description="Sheet number, title, scale, format, revision, date and file, as CSV, HTML and PDF "
        "(Ritningsförteckning)",
        default=True,
    )
    folder: StringProperty(
        name="Folder",
        description="Where to publish. Each run makes a new subfolder named by date and time, so nothing earlier "
        "is overwritten. Empty: a 'publish' folder next to the IFC file",
        subtype="DIR_PATH",
        default="",
    )
    last_folder: StringProperty(name="Last Published", description="Folder of the last publish", default="")
    last_message: StringProperty(name="Last Result", default="")
