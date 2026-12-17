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
"""Renovation status (diana-bonsai-fork, batch 2, proposal 4): Befintligt / Nytt / Rivs / Tillfälligt on elements
(status.py), a default status for new elements (defaults.py), a renovation phase per drawing (phase.py), viewport
colour/visibility by status and a check of doors and windows against their walls (operator.py), Rivs left out of quantity totals and cost
schedules unless "Ta med Rivs" is on (quantities.py)."""

import bpy

from . import defaults, operator, prop, quantities, ui

classes = (
    prop.BIMRenovationStatusProperties,
    operator.SetRenovationStatus,
    operator.SetDefaultRenovationStatus,
    operator.ColourByRenovationStatus,
    operator.ToggleRenovationStatusVisibility,
    operator.SelectByRenovationStatus,
    operator.CheckRenovationStatuses,
    operator.SetDrawingPhase,
    operator.SetIncludeDemolishedQuantities,
    operator.SyncDemolishedCostQuantities,
    ui.BIM_PT_renovation_status,
    ui.BIM_PT_drawing_phase,
    ui.BIM_PT_cost_demolished,
)


def register():
    bpy.types.Scene.BIMRenovationStatusProperties = bpy.props.PointerProperty(type=prop.BIMRenovationStatusProperties)
    defaults.install()
    quantities.install()  # batch 6: Rivs left out of cost quantities
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if operator.forget_defaults not in handlers:
            handlers.append(operator.forget_defaults)


def unregister():
    for handlers in (bpy.app.handlers.load_post, bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if operator.forget_defaults in handlers:
            handlers.remove(operator.forget_defaults)
    quantities.uninstall()
    defaults.uninstall()
    del bpy.types.Scene.BIMRenovationStatusProperties
