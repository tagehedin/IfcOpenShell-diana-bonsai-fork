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

"""Model, Spaces, Drawings, Sheets, Links, Clashes, Analysis and Cost Estimation as one switch. Each is an ordinary Blender workspace, so everything that is
set up in one stays as it was. A missing one is made. One that was there already, with Bonsai's panels, is cleared the
first time it is reached through the switch: only the view and the floating parts are left. Panels brings them back."""

import itertools
import time

import bpy

import bonsai.tool as tool
from bonsai.bim.module import parallax

from . import log, storeys

MODES = {
    "MODEL": "Model",
    "SPACES": "Spaces",
    "DRAWINGS": "Drawings",
    "SHEETS": "Sheets",
    "LINKS": "Links",
    "CLASHES": "Clashes",
    "ANALYSIS": "Analysis",
    "COSTS": "Cost Estimation",
}
NAMES = {**MODES, "MODEL": "Simple"}  # of the workspaces
TABS = {
    "SPACES": "PROJECT",
    "DRAWINGS": "DRAWINGS",
    "SHEETS": "DRAWINGS",
    "CLASHES": "QUALITY",
    "ANALYSIS": "PROJECT",
    "COSTS": "SCHEDULING",
}  # Bonsai's tab in the properties
MARK = "fork_simple_mode"
CLEAN = "fork_simple_clean"
_making = None
_drawing = ""  # GlobalId of the drawing that was open when the drawings were left
_look: dict | None = None  # where one looked when the last mode was left
_free: dict | None = None  # the last view that was turned freely: what a picture from here shows
_hidden: list[str] = []  # GlobalIds of the storeys that were hidden when the model was left


def mode_of(workspace) -> str:
    """The mode this workspace belongs to; empty in a workspace that was not reached through the switch."""
    mode = workspace.get(MARK, "") if workspace else ""
    return mode if mode in MODES else ""


def workspace_of(mode: str):
    found = next((w for w in bpy.data.workspaces if mode_of(w) == mode), None)
    return found or bpy.data.workspaces.get(NAMES[mode])


def _biggest(screen):
    views = [a for a in screen.areas if a.type == "VIEW_3D"] or list(screen.areas)
    return max(views, key=lambda a: a.width * a.height)


def _add_panels(window, mode: str):
    screen = window.screen
    view = _biggest(screen)
    before = {a.as_pointer() for a in screen.areas}
    region = next(r for r in view.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window, screen=screen, area=view, region=region):
        bpy.ops.screen.area_split(direction="VERTICAL", factor=0.26)
    new = [a for a in screen.areas if a.as_pointer() not in before] or list(screen.areas)
    side = min(screen.areas, key=lambda a: a.x) if len(new) != 1 else min(screen.areas, key=lambda a: a.width)
    side.type = "PROPERTIES"  # in the same step, or a second model is seen for a moment
    yield  # its tabs are there when it has been drawn once
    side.spaces.active.context = "SCENE"
    tool.Blender.setup_tabs()
    screen.BIMAreaProperties[list(screen.areas).index(side)].tab = TABS.get(mode, "PROJECT")


def _make(window, mode: str):
    """Steps with a pause after each: Blender changes workspaces and areas between two events."""
    old, before = window.workspace, {w.as_pointer() for w in bpy.data.workspaces}
    with bpy.context.temp_override(window=window):
        bpy.ops.workspace.duplicate()
    made = next((w for w in bpy.data.workspaces if w.as_pointer() not in before), None)
    if made is not None and window.workspace == old:  # before it is on the screen: nothing in it can be moving yet
        _clean(window, made, mode)
    for _ in range(20):
        yield
        if window.workspace != old:
            break
    else:
        # some Blender versions switch at once, before the first look
        if mode_of(old) or old.name in NAMES.values() or old.name == "BIM":
            print("Simple: the workspace could not be made")
            return
    workspace = window.workspace
    workspace.name = NAMES[mode]
    workspace[MARK] = mode
    if not workspace.get(CLEAN):
        yield from _settle()
        _clean(window, workspace, mode)


def _settle():
    """Blender crashes when an area is closed while a panel inside another panel slides open or shut in it: at the next
    movement of the mouse it asks a panel that is gone (seen in 5.2.1 and 5.2.5, without any add-on). That takes 0.3 s."""
    for _ in range(10):
        yield


def _clean(window, workspace, mode: str) -> None:
    """Only the 3D view, without Blender's own bars and tools in it. All at once, and before the workspace is on the
    screen when it can be: panels that go away one by one look like a fault."""
    workspace[CLEAN] = True
    screen = workspace.screens[0]
    view = _biggest(screen)
    if view.type != "VIEW_3D":
        view.type = "VIEW_3D"
    # the bars first: Blender crashes when they change in the same step after an area was closed
    space = view.spaces.active
    space.show_region_toolbar = False  # the bar has what is needed, and a button for the panels
    space.show_region_ui = False
    space.show_region_header = space.show_region_tool_header = mode == "MODEL"
    space.show_gizmo = True
    for _ in range(12):
        keep = _biggest(screen)
        others = [a for a in screen.areas if a != keep]
        if not others:
            break
        with bpy.context.temp_override(
            window=window, screen=screen, area=min(others, key=lambda a: a.width * a.height)
        ):
            if bpy.ops.screen.area_close() != {"FINISHED"}:
                break


def _toggle_panels(window, mode: str):
    """Bonsai's own panels beside the view: away when they are there, else on the left."""
    screen = window.screen
    found = [a for a in screen.areas if a.type == "PROPERTIES"]
    _show_bars(_biggest(screen).spaces.active, not found, mode)  # before an area comes or goes, see _clean
    if not found:
        yield from _add_panels(window, mode)
    if found:
        yield from _settle()
        found = [a for a in screen.areas if a.type == "PROPERTIES"]
    while found:  # looked up again: Blender may have moved the others
        with bpy.context.temp_override(window=window, screen=screen, area=found[0]):
            if bpy.ops.screen.area_close() != {"FINISHED"}:
                return
        found = [a for a in screen.areas if a.type == "PROPERTIES"]


def _show_bars(space, on: bool, mode: str) -> None:
    space.show_region_toolbar = space.show_region_header = space.show_region_tool_header = on
    space.show_region_ui = on and mode in ("SHEETS", "SPACES")  # what is on the sheet, in numbers; the Rooms panel


def toggle_panels(window, mode: str) -> None:
    if _making is None:
        _start(_toggle_panels(window, mode))


def _looking(window) -> dict | None:
    """Where the view is and what it looks at; None through a camera."""
    area = _biggest(window.screen)
    if area.type != "VIEW_3D" or area.spaces.active.region_3d.view_perspective == "CAMERA":
        return None
    space, region = area.spaces.active, area.spaces.active.region_3d
    look = {k: getattr(region, k) for k in ("view_distance", "view_perspective")}
    look |= {k: getattr(region, k).copy() for k in ("view_location", "view_rotation")}
    return look | {"space": {k: getattr(space, k) for k in ("lens", "clip_start", "clip_end")}}


def _look_at_nothing(space) -> None:
    """Before a sheet is open there is nothing to see here. Some corner of the model would only be puzzling."""
    from . import sheet_menu

    region = space.region_3d
    if tool.Ifc.get() is None or sheet_menu.is_open() or region.view_perspective == "CAMERA":
        return
    region.view_perspective, region.view_rotation = "ORTHO", (1.0, 0.0, 0.0, 0.0)
    region.view_distance, region.view_location = 1.0, (-1e6, -1e6, -1e6)


def _look_there(window, mode: str) -> None:
    """It is the same model: what one looked at is still in front, to be drawn, measured or checked."""
    area = _biggest(window.screen)
    if area.type != "VIEW_3D":
        return
    if mode == "SHEETS":
        _look_at_nothing(area.spaces.active)
        return
    if _look is None:
        return
    if mode == "DRAWINGS" and tool.Ifc.get() is not None and tool.Drawing.get_document_props().active_drawing_id:
        return
    _look_as(area.spaces.active, _look)


def _look_as(space, look: dict) -> None:
    for key, value in look["space"].items():
        setattr(space, key, value)
    for key in ("view_perspective", "view_rotation", "view_location", "view_distance"):
        setattr(space.region_3d, key, look[key])
    space.region_3d.update()


def look_freely(context) -> None:
    """A flat drawing is open, but the view that was set up in the model is the one that is meant."""
    space, camera = context.space_data, context.scene.camera
    if _free is None or space is None or space.type != "VIEW_3D" or space.region_3d.view_perspective != "CAMERA":
        return
    if camera is None or camera.data.type == "ORTHO":
        if tool.Ifc.get() is not None and tool.Drawing.get_document_props().active_drawing_id:
            bpy.ops.bim.activate_model()  # it shows flat symbols, and not what is above the cut
        _look_as(space, _free)


def _arrive(window, mode: str):
    from . import spaces_menu

    first = mode == "SPACES" and not window.workspace.get(spaces_menu.SEEN)
    with log.timed(f"to {MODES[mode]}: the model as it is needed there"):
        yield from _prepare(window, mode)
    if not (first and window.workspace.get(spaces_menu.SEEN)):  # it has just been turned to the plan
        _look_there(window, mode)
    if mode == "SHEETS" and tool.Ifc.get() is not None:
        from . import sheet_menu

        sheet_menu.open_made(window)
    if tool.Ifc.get() is not None and mode != "SHEETS":  # a town is larger than the 1 km that Blender shows
        from bonsai.bim.module.simple import site_view
        from bonsai.bim.module.town import reach

        if (found := site_view.extent()) is not None:
            reach.see(float((found[1] - found[0])[:2].max()))


def _prepare(window, mode: str):
    """A drawing hides half the model and shows flat symbols, and a hidden storey is missing in a section. So each
    mode gets the model as it needs it, and finds its own things as they were."""
    global _drawing
    from . import spaces_menu

    yield  # the workspace has to be on the screen first
    if tool.Ifc.get() is None:
        return
    spaces_menu.leave()  # the roof is put back before anything else looks at the model
    props, view = tool.Drawing.get_document_props(), _biggest(window.screen)
    region = next((r for r in view.regions if r.type == "WINDOW"), None)
    if view.type != "VIEW_3D" or region is None:
        return
    with bpy.context.temp_override(window=window, screen=window.screen, area=view, region=region):
        if mode not in ("DRAWINGS", "SHEETS"):
            if props.active_drawing_id:
                _drawing = tool.Ifc.get().by_id(props.active_drawing_id).GlobalId
                with log.timed("the drawing is left"):
                    bpy.ops.bim.activate_model()
            if _hidden:
                with log.timed("the hidden storeys are hidden again"):
                    storeys.hide(_hidden)
                _hidden.clear()
            if mode == "SPACES":
                with log.timed("one storey, its rooms, and no roof"):
                    spaces_menu.enter(bpy.context)
            return
        if hidden := storeys.hidden():
            _hidden[:] = hidden
            storeys.hide([])
        if mode == "DRAWINGS" and _drawing and not props.active_drawing_id:
            drawing, _drawing = storeys.by_guid(_drawing), ""
            if drawing is not None:
                with log.timed(f"the drawing {drawing.Name} is opened again"):
                    bpy.ops.bim.activate_drawing(drawing=drawing.id())


def _start(steps) -> None:
    global _making
    _making = steps
    bpy.app.timers.register(_step, first_interval=0.05)


def _step():
    global _making
    if _making is None:
        return None
    start = time.perf_counter()
    try:
        next(_making)
        if (took := time.perf_counter() - start) > 0.05:
            log.say(f"a step towards the mode took {took * 1000:.0f} ms")
        return 0.05
    except StopIteration:
        pass
    except Exception as e:  # never leave a timer that fails for ever
        print(f"Simple: {e!r}")
    _making = None
    return None


@bpy.app.handlers.persistent
def opened(*args) -> None:
    """After opening a file."""
    if not bpy.app.background and not bpy.app.timers.is_registered(_leave_drawing):
        bpy.app.timers.register(_leave_drawing, first_interval=1.0)


def _leave_drawing() -> None:
    """Saved with a drawing open, the file came back in Model with flat symbols and without what is above the cut."""
    window = bpy.context.window_manager.windows[0]
    if (
        _making is None
        and tool.Ifc.get() is not None
        and mode_of(window.workspace) in ("MODEL", "LINKS", "CLASHES", "ANALYSIS", "COSTS")
    ):
        from . import spaces_menu

        if mode_of(window.workspace) == "ANALYSIS":  # the answer that the storey was shown for is not kept in the file
            spaces_menu.leave()
        if tool.Drawing.get_document_props().active_drawing_id:
            _start(_prepare(window, mode_of(window.workspace)))


def stop() -> None:
    global _making
    _making = None
    if bpy.app.timers.is_registered(_step):
        bpy.app.timers.unregister(_step)


class SwitchMode(bpy.types.Operator):
    bl_idname = "bim.fork_simple_mode"
    bl_label = "Switch Mode"
    bl_description = (
        "Go to the model, its rooms, the drawings, the sheets, the links, the clashes, or what is worked out about the "
        "building and its cost. Nothing in the project changes"
    )
    bl_options = {"INTERNAL"}

    mode: bpy.props.EnumProperty(items=[(k, v, "") for k, v in MODES.items()])

    def execute(self, context):
        if _making is not None:
            return {"CANCELLED"}
        from . import palette

        palette.close()
        window, now = context.window, mode_of(context.window.workspace)
        global _look, _free
        _look = _looking(window) if now not in ("", "SHEETS", self.mode) else None
        _free = _look or _free
        if (found := workspace_of(self.mode)) is not None:
            found[MARK] = self.mode
            if window.workspace != found:
                if self.mode != "MODEL" and not found.get(CLEAN):
                    _clean(window, found, self.mode)
                with log.timed(f"to {MODES[self.mode]}: Blender changes the tab"):
                    window.workspace = found
                _start(_arrive(window, self.mode))
            return {"FINISHED"}
        _start(itertools.chain(_make(window, self.mode), _arrive(window, self.mode)))
        return {"FINISHED"}


def draw_header(self, context) -> None:
    if not mode_of(context.workspace):
        self.layout.operator("bim.fork_simple_mode", text="Simple", icon="HOME").mode = "MODEL"
    parallax.draw_button(self.layout)
