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

# This file was generated with the assistance of an AI coding tool.
from __future__ import annotations

from typing import TYPE_CHECKING

import bpy
from bpy.props import BoolProperty, CollectionProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup


class BIMTypeToolsPset(PropertyGroup):
    name: StringProperty(name="Name")
    enabled: BoolProperty(name="Copy", default=False)

    if TYPE_CHECKING:
        name: str
        enabled: bool


class BIMTypeLinkFinding(PropertyGroup):
    name: StringProperty(name="Type")
    kind: StringProperty(name="Kind")
    note: StringProperty(name="Note")
    fixable: BoolProperty(name="Fixable")
    count: IntProperty(name="Copies")
    element_ids: StringProperty(name="Element IDs")  # space separated
    type_id: IntProperty(name="Type ID")

    if TYPE_CHECKING:
        name: str
        kind: str
        note: str
        fixable: bool
        count: int
        element_ids: str
        type_id: int


class BIMTypeToolsProperties(PropertyGroup):
    # Match Properties
    match_source: StringProperty(name="Source", description="The object whose properties are copied")
    match_type: BoolProperty(
        name="Type",
        default=True,
        description="Give the targets the source's type (its shape, material and type properties come with it)",
    )
    match_material: BoolProperty(
        name="Material",
        default=True,
        description=(
            "Give the targets the material the source has on itself. If the source has no material of its own "
            "(it uses its type's), a target's own material is removed so it uses its type's too"
        ),
    )
    match_status: BoolProperty(
        name="Status",
        default=False,
        description="Give the targets the source's renovation status (Existing / New / Demolished / Temporary)",
    )
    match_psets: CollectionProperty(type=BIMTypeToolsPset)

    auto_mark: BoolProperty(
        name="Give Type Marks Automatically",
        default=True,
        description=(
            "The first time a door or window is placed, its type gets a type mark if it has none: "
            "BIP code, module width and the next free number (YDS10-1). "
            "Every door and window gets a mark of its own after it: YDS10-1-1, YDS10-1-2"
        ),
    )

    # Type link check
    include_unshared: BoolProperty(
        name="Also share identical copies",
        default=False,
        description=(
            "Also look for types with no shape of their own whose copies all have identical shapes (common in "
            "imported files), and offer to make that shape the type's"
        ),
    )
    findings: CollectionProperty(type=BIMTypeLinkFinding)
    active_finding_index: IntProperty(name="Active Finding")
    has_checked: BoolProperty(default=False)
    check_summary: StringProperty(name="Summary")

    if TYPE_CHECKING:
        match_source: str
        match_type: bool
        match_material: bool
        match_status: bool
        auto_mark: bool
        match_psets: bpy.types.bpy_prop_collection_idprop[BIMTypeToolsPset]
        include_unshared: bool
        findings: bpy.types.bpy_prop_collection_idprop[BIMTypeLinkFinding]
        active_finding_index: int
        has_checked: bool
        check_summary: str
