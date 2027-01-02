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

"""What the small drawing tools that work on an open drawing have in common (fork, 2027-01-02)."""

from __future__ import annotations

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import references
from .operator import _label
from .snap import Paper, Place


class OnPaper:
    """A modal tool on the open drawing. The tool gives words() and act(), and draw() what the pointer carries."""

    snaps = True  # False: the pointer does not look for corners and faces
    writes = False  # while words are typed: Backspace belongs to them

    def invoke(self, context, event):
        self.area, self.region = context.area, context.region
        context.region_data.view_perspective = "CAMERA"
        self.paper = Paper(context, references.active_camera())
        self.paper.slow = True  # first what is cut: the walls
        self.hover: Place | None = None
        self.typed = ""
        self.mouse = (event.mouse_region_x, event.mouse_region_y)
        self.ready(context)
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.show, (), "WINDOW", "POST_PIXEL")
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        self.tell(context)
        return {"RUNNING_MODAL"}

    def end(self, context) -> None:
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
            self.handle = None
            if context.window:
                context.window.cursor_modal_restore()
            context.workspace.status_text_set(None)
            self.area.tag_redraw()

    def cancel(self, context):
        self.end(context)

    def tell(self, context) -> None:
        context.workspace.status_text_set("   |   ".join(self.words()))

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception:
            self.end(context)
            raise

    def _modal(self, context, event):
        if references.active_camera() is not self.paper.camera or context.area != self.area:
            self.end(context)
            return {"CANCELLED"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"}:
            return {"PASS_THROUGH"}
        if event.type in {"INBETWEEN_MOUSEMOVE", "TIMER"}:
            return {"RUNNING_MODAL"}
        self.mouse = (event.mouse_region_x, event.mouse_region_y)
        inside = 0 <= self.mouse[0] < self.region.width and 0 <= self.mouse[1] < self.region.height
        if not self.paper.look():
            return {"PASS_THROUGH"}
        self.hover = self.paper.place(context, self.mouse) if inside and self.snaps else None
        pressed = event.value in {"PRESS", "DOUBLE_CLICK"}
        if pressed and event.type == "LEFTMOUSE" and not inside or pressed and event.type == "Z" and event.ctrl:
            self.end(context)
            return {"FINISHED", "PASS_THROUGH"}
        if pressed and event.type == "BACK_SPACE" and not self.writes:
            self.typed = self.typed[:-1]
        elif pressed and event.unicode.isdigit() and len(self.typed) < 6 and self.takes_figures():
            self.typed += event.unicode
        elif pressed and self.act(context, event) == "DONE":
            self.end(context)
            return {"FINISHED"}
        if inside:
            self.moved(context)
        self.tell(context)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def ready(self, context) -> None:
        pass

    def takes_figures(self) -> bool:
        return True

    def moved(self, context) -> None:
        pass

    def show(self) -> None:
        try:
            if bpy.context.area != self.area or bpy.context.region != self.region or not self.paper.look():
                return
            self._show()
        except ReferenceError:
            return

    def _show(self) -> None:
        """draw() gives pairs of places on the screen, their colour, a label (place, text) and what stands by the
        pointer."""
        u = bpy.context.preferences.system.ui_scale
        lines, colour, label, words = self.draw(u)
        if self.hover and self.hover.found:
            x, y = self.paper.on_screen(self.hover.at)
            lines += [(x - 6 * u, y), (x + 6 * u, y), (x, y - 6 * u), (x, y + 6 * u)]
        gpu.state.blend_set("ALPHA")
        if lines:
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            shader.uniform_float("viewportSize", (self.region.width, self.region.height))
            shader.uniform_float("lineWidth", 2 * u)
            shader.uniform_float("color", colour)
            batch_for_shader(shader, "LINES", {"pos": [(float(x), float(y), 0.0) for x, y in lines]}).draw(shader)
        if label:
            _label(*label[0], label[1], u)
        _label(self.mouse[0], self.mouse[1] - 34 * u, words, u)
        gpu.state.blend_set("NONE")
