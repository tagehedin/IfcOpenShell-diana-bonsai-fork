# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""Simple (diana-bonsai-fork): a calm workspace where the model fills the window.

palette.py  all tools at once above the bar, and rows of one's own
overlay.py  the ladder of storeys, the bar of things to build and the switch between modes, drawn over the 3D view
build.py    the things on the bar: first press takes the tool, the next draws
explore_menu.py  the rows that Explore opens: groups, and the tools in a group
card.py     the card beside the selected object; CARDS lists what it offers for each class
menus.py    the bar with tiles in the other modes; spaces_menu.py, drawing_menu.py, sheet_menu.py and clash_menu.py say what is on it
next_values.py  height, level and sill of what is drawn next, at the end of that row
new_profile.py  the same window for columns and beams: shape, size and material
new_opening.py  the part of that window for doors and windows: kind, size and frame
new_type.py  Edit and the plus on the row of types: a type in one window
more.py     More and All IFC Data on that card
welcome.py  New Project and Open IFC, while there is none
links.py    Links: the list of linked models; links_menu.py what can be done with them, on the bar
change_menu.py  Changes in Sheets: the change memos (PM) and the drawing list
notes.py    the window with dimensions, texts and lines in Drawings; tags.py asks which tags a drawing has
answers.py  Analysis and Cost Estimation: the window with what a calculation says; analysis_menu.py and costs_menu.py their bars
issues.py   the window with the BCF issues in Clashes: the list, and everything in the chosen one
find.py     Do Anything (Ctrl F): a search over all of the above
look.py     the light view: white, with the grid; every file gets it once
storeys.py  one click: draw on this storey, and hide what is above it
to_storey.py  Storey on the card: move what is selected to another storey
storey_edit.py  the plus, the padlock and typing in the ladder
modes.py    Model, Spaces, Drawings, Sheets, Links, Clashes, Analysis, Cost Estimation: each a workspace, made when it is missing
log.py      what is done and how long it takes, in the console
keys.py     1 to 9 in Simple only; left alone where another add-on or the user has them
"""

import bpy

from bonsai.bim.module.project import visibility_why

from . import (
    answers,
    build,
    cabinet_card,
    card,
    change_menu,
    clash_menu,
    drawing_menu,
    explore_menu,
    find,
    flat_view,
    issues,
    keys,
    links,
    log,
    look,
    menus,
    modes,
    new_opening,
    new_profile,
    new_type,
    new_view,
    next_values,
    overlay,
    palette,
    pick_in_plan,
    picture_menu,
    pieces,
    sheet_menu,
    sheet_set,
    site_view,
    spaces_menu,
    storey_edit,
    storeys,
    tab_through,
    tags,
    to_storey,
    view_card,
    welcome,
)

classes = (
    flat_view.PanWhenLocked,
    welcome.NewProject,
    welcome.ProjectName,
    build.Build,
    pieces.Piece,
    pieces.PieceMenu,
    build.Draw,
    next_values.TypeNext,
    build.StepType,
    explore_menu.Key,
    explore_menu.Pick,
    build.ChooseType,
    build.DeleteType,
    build.AddOpening,
    build.Settings,
    card.Number,
    card.GlassHeight,
    card.PieceSize,
    card.ChangeType,
    card.Hide,
    to_storey.ToStorey,
    card.ClipHere,
    menus.Back,
    find.Arrived,
    find.DoAnything,
    clash_menu.ClashSetSettings,
    clash_menu.Issue,
    links.RemoveLinks,
    issues.WriteIssue,
    issues.TypeInIssue,
    issues.ScrollIssues,
    issues.WheelOverIssues,
    palette.DragTool,
    palette.PullRows,
    sheet_menu.Caption,
    sheet_menu.TextSize,
    sheet_menu.DeleteSheet,
    sheet_menu.SheetName,
    sheet_menu.LargestPicture,
    drawing_menu.NewView,
    new_view.MakeViews,
    new_view.DrawSection,
    site_view.SitePlan,
    site_view.PartOfPlan,
    *picture_menu.CLASSES,
    *view_card.CLASSES,
    *spaces_menu.CLASSES,
    *answers.CLASSES,
    sheet_set.ViewsOnSheets,
    drawing_menu.UpdateDrawings,
    tags.WallMark,
    tags.LinkedMark,
    tags.Tags,
    tags.KeepTags,
    drawing_menu.DrawingRow,
    drawing_menu.DrawingDetailsProps,
    drawing_menu.DrawingDetails,
    new_opening.ForkNewOpeningProps,
    new_type.Layer,
    new_type.Value,
    new_type.NewTypeProps,
    new_type.EditLayers,
    new_type.LayerMaterial,
    new_type.NewType,
    new_profile.ForkNewProfileProps,
    new_profile.NewProfileType,
    storeys.GoToStorey,
    cabinet_card.CabinetMenu,
    cabinet_card.Letter,
    pick_in_plan.PickInPlan,
    tab_through.TabThrough,
    storey_edit.AddStorey,
    storey_edit.RemoveStorey,
    storey_edit.EditStorey,
    storey_edit.StoreyText,
    storey_edit.LockStoreys,
    modes.SwitchMode,
    look.LightView,
    overlay.Press,
    overlay.ChooseMore,
    overlay.SimpleOverlay,
    overlay.SimpleOverlayGroup,
)

for cls in classes:
    log.watch(cls)


def register():
    bpy.types.VIEW3D_MT_editor_menus.append(modes.draw_header)
    storey_edit.register()
    new_opening.register()
    new_type.register()
    new_profile.register()
    drawing_menu.register()
    palette.read()
    keys.register()
    log.register()
    look.register()
    bpy.app.handlers.load_post.append(modes.opened)
    bpy.app.handlers.undo_post.append(spaces_menu.undone)
    bpy.app.handlers.redo_post.append(spaces_menu.undone)
    visibility_why.register_checker("spaces", spaces_menu.why_not_seen)
    visibility_why.register_checker("clouds", change_menu.why_not_seen)


def unregister():
    look.unregister()
    log.unregister()
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if spaces_menu.undone in handlers:
            handlers.remove(spaces_menu.undone)
    if modes.opened in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(modes.opened)
    keys.unregister()
    find.stop()
    palette.close()
    modes.stop()
    spaces_menu.stop()
    overlay.forget()
    flat_view.forget()
    next_values.forget()
    drawing_menu.unregister()
    new_profile.unregister()
    new_type.unregister()
    new_opening.unregister()
    storey_edit.unregister()
    bpy.types.VIEW3D_MT_editor_menus.remove(modes.draw_header)
