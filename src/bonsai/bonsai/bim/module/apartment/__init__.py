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
"""Lägenheter: apartments as IfcZone with Lantmäteriet numbers (fork, batch 7b-13)."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMApartmentProperties,
    operator.NewApartment,
    operator.FindApartments,
    operator.WriteApartmentNumber,
    operator.CloseGaps,
    operator.DissolveApartment,
    operator.SelectApartment,
    operator.SetArrival,
    operator.SetEntryStorey,
    operator.NumberApartments,
    operator.CheckApartments,
    operator.ExportRegister,
    ui.BIM_PT_apartments,
)


def register():
    bpy.types.Scene.BIMApartmentProperties = bpy.props.PointerProperty(type=prop.BIMApartmentProperties)


def unregister():
    del bpy.types.Scene.BIMApartmentProperties
