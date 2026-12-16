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
"""Save Guard and Modellkontroll (diana-bonsai-fork, batch 2, proposal 5).

checks.py     the rules (pure ifcopenshell): quick structural rules for every save, deep rules on demand
save_guard.py runs the quick rules after Save IFC (hook in project/operator.py ExportIFC._execute), keeps results
fixes.py      the Fix buttons (IFC operator, undoable); nothing is ever fixed without the user pressing Fix
ids_jobs.py   links checked against an IDS in a background process (ids_worker.py)
ui.py         the Modellkontroll panel (3D view sidebar, Bonsai tab) and the pop-up after a save
"""

import bpy

from . import ids_jobs, operator, prop, save_guard, ui

classes = (
    prop.BIMHealthProperties,
    operator.BIM_OT_health_check_model,
    operator.BIM_OT_health_show_report,
    operator.BIM_OT_health_open_panel,
    operator.BIM_OT_health_select,
    operator.BIM_OT_health_select_rule,
    operator.BIM_OT_health_fix,
    operator.BIM_OT_health_ignore,
    operator.BIM_OT_health_toggle,
    operator.BIM_OT_health_check_links,
    operator.BIM_OT_health_cancel_links,
    operator.BIM_OT_health_show_link_failures,
    ui.BIM_PT_modellkontroll,
)


def register():
    bpy.types.Scene.BIMHealthProperties = bpy.props.PointerProperty(type=prop.BIMHealthProperties)
    if save_guard.on_file_loaded not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(save_guard.on_file_loaded)
    if ids_jobs.stop_on_exit not in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.append(ids_jobs.stop_on_exit)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if save_guard.on_undo_redo not in handlers:
            handlers.append(save_guard.on_undo_redo)


def unregister():
    if ids_jobs.stop_on_exit in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(ids_jobs.stop_on_exit)
    ids_jobs.IdsJobs.reset()
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if save_guard.on_undo_redo in handlers:
            handlers.remove(save_guard.on_undo_redo)
    if save_guard.on_file_loaded in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(save_guard.on_file_loaded)
    del bpy.types.Scene.BIMHealthProperties
