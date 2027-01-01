# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""A new door or window gets materials to begin with, so it isn't grey in the model and in coloured drawings.

The frame's follows the type's name ("Ståldörr" -> steel). A name that says nothing gives a neutral paint: the mark of
the type is made from its material, and wood must not be claimed for a door nobody has said that about.
"""

from __future__ import annotations

import ifcopenshell.util.element
import ifcopenshell.util.representation

import bonsai.tool as tool

FRAMES = {"S": "Vitt stål", "A": "Aluminium", "T": "Vitmålat trä"}
NEUTRAL = "Vitmålat"
GLASS = "Glas"


def start_with(element, props) -> None:
    """Choose lining, framing and glazing for an element that has no material. props: its door or window settings."""
    from bonsai.bim.module.curtain_wall import builder
    from bonsai.bim.module.littera import auto
    from bonsai.bim.module.model.data import AuthoringData

    if ifcopenshell.util.element.get_material(element) is not None:
        return
    ifc_file = tool.Ifc.get()
    if ifc_file.schema == "IFC2X3":  # has no materials per part, and the whole window in one would hide the glass
        return
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if body is None:
        return
    materials = builder.Materials(ifc_file, body)
    frame, _ = materials.get(FRAMES.get(auto.kind_of_name(element.Name or ""), NEUTRAL))
    glass, _ = materials.get(GLASS)
    AuthoringData.load_again()  # the lists of materials to choose from
    props.lining_material = props.framing_material = str(frame.id())
    props.glazing_material = str(glass.id())


def add_glass(props) -> None:
    """A door that gets glass in its leaf after it was made has no material for it yet."""
    from bonsai.bim.module.curtain_wall import builder
    from bonsai.bim.module.model.data import AuthoringData

    ifc_file = tool.Ifc.get()
    if int(props.glazing_material or 0) or ifc_file.schema == "IFC2X3":
        return
    if body := ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW"):
        glass, _ = builder.Materials(ifc_file, body).get(GLASS)
        chosen = props.lining_material, props.framing_material
        AuthoringData.load_again()
        props.lining_material, props.framing_material = chosen  # the list may have another order now
        props.glazing_material = str(glass.id())
