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

"""At the end of the row of types: the height, level or sill of what is drawn next. Click, type, Enter."""

from typing import NamedTuple

import bpy

import bonsai.tool as tool
from bonsai.bim.module.model import value_live

from . import card


class Next(NamedTuple):
    label: str
    prop: str  # of the model properties
    least: float = -1000.0
    about: str = ""
    choices: tuple = ()  # (value, how it is shown): a click takes the next one instead of typing
    of: str = ""  # a group of the window manager instead, which counts in mm

    def holder(self):
        return getattr(bpy.context.window_manager, self.of) if self.of else tool.Model.get_model_props()

    def read(self) -> float:
        return getattr(self.holder(), self.prop) * (1 if self.of else 1000)

    def write(self, metres: float) -> None:
        with value_live.by_bonsai():  # only for the next one: what is selected stays as it is
            setattr(self.holder(), self.prop, metres * (1000 if self.of else 1))


HEIGHT = Next("Height", "extrusion_depth", 0.001, "Height of the next one")
LINE = Next(
    "Drawn Along",
    "offset_type_vertical",
    about="Which line of the wall the points are on (O while drawing)",
    choices=(("EXTERIOR", "Outside"), ("CENTER", "Centre"), ("INTERIOR", "Inside")),
)
VALUES = {
    "WALL": (HEIGHT, Next("Base", "rl1", about="How high above the storey the next one starts"), LINE),
    "FLOOR": (Next("Level", "rl_slab", about="Height of the next floor's top above the storey"),),
    "ROOF": (Next("Level", "rl_slab", about="Height of the next one's top above the storey"),),
    "DOOR": (Next("Level", "rl1", about="Height of the next door's threshold above the storey"),),
    "WINDOW": (Next("Sill", "rl2", about="Height of the next window's sill above the storey"),),
    "POOL": (
        Next("Depth", "depth", 0.05, "From the floor to the bottom of the next pool", of="fork_pool"),
        Next("Water", "water", 0.0, "How far below the floor the water lies", of="fork_pool"),
        Next("Level", "rl_slab", about="Height of the floor round the next pool, above the storey"),
    ),
    "COLUMN": (HEIGHT, Next("Base", "rl_column", about="How high above the storey the next one starts")),
    "PILE": (HEIGHT, Next("Base", "rl_column", about="How high above the storey the next one starts")),
    "BEAM": (Next("Length", "extrusion_depth", 0.001, "Length of the next one"),),
    "MEMBER": (Next("Length", "extrusion_depth", 0.001, "Length of the next one"),),
}

typing: str = ""  # the prop that is open for typing
text: str = ""
wrong: bool = False


def forget() -> None:
    global typing, text, wrong
    typing, text, wrong = "", "", False


def shown(value: Next) -> str:
    if value.choices:
        return dict(value.choices).get(getattr(value.holder(), value.prop), "")
    if typing == value.prop:
        return f"{text}|"
    return f"{value.read():.0f}"


class TypeNext(bpy.types.Operator):
    bl_idname = "bim.fork_simple_next"
    bl_label = "Of the Next One"
    bl_options = {"INTERNAL"}

    thing: bpy.props.StringProperty()
    prop: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        global typing, text, wrong
        value = next((v for v in VALUES.get(self.thing, ()) if v.prop == self.prop), None)
        if value is None:
            return {"CANCELLED"}
        if value.choices:
            keys = [key for key, _name in value.choices]
            now = getattr(value.holder(), value.prop)
            setattr(value.holder(), value.prop, keys[(keys.index(now) + 1) % len(keys) if now in keys else 0])
            context.area.tag_redraw()
            return {"FINISHED"}
        self.area = context.area
        typing, text, wrong = self.prop, "", False
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        forget()

    def end(self):
        forget()
        self.area.tag_redraw()
        return {"FINISHED"}

    def apply(self) -> bool:
        global wrong
        if text:
            value = next(v for v in VALUES[self.thing] if v.prop == typing)
            typed = card.metres(text, value.least)
            if typed is None:
                wrong = True
                return False
            value.write(typed)
        return True

    def modal(self, context, event):
        global typing, text, wrong
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return self.end()
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"}:
            return self.end() if self.apply() else {"RUNNING_MODAL"}
        if event.type == "TAB":
            if self.apply():
                props = [v.prop for v in VALUES[self.thing] if not v.choices]
                typing, text = props[(props.index(typing) + 1) % len(props)], ""
        elif event.type == "BACK_SPACE":
            text, wrong = text[:-1], False
        elif event.ascii and event.ascii in "0123456789.,+-*/() m":
            text, wrong = text + event.ascii, False
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}
