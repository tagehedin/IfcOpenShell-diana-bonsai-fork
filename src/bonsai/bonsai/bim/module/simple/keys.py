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

"""1 to 9 start the nine things on the bar (or what is on the row Explore opened, see explore_menu.py), in the Simple workspace only (Build.poll): elsewhere the press goes on to
whatever else listens. Blender has no use for the plain digits in Object Mode. A key that another add-on or the user has
given a meaning is left alone, and the bar does not show it."""

import bpy

from . import build

DIGITS = ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE")
# what listens while objects are worked with in the 3D view; Sculpt and the other modes have keys of their own
HEARD = ("Window", "Screen", "Screen Editing", "User Interface", "Frames", "Object Mode", "Object Non-modal")
OURS = "bim.fork_simple_key"
_items: list = []
_free: dict[str, str] = {}
_looked_at = 0.0


def _taken(digit: str) -> bool:
    if bpy.context.preferences.inputs.use_emulate_numpad:  # the digits then turn the view
        return True
    for keymap in bpy.context.window_manager.keyconfigs.user.keymaps:
        if keymap.is_modal or not (keymap.name in HEARD or keymap.name.startswith("3D View")):
            continue
        for item in keymap.keymap_items:
            if item.type != digit or not item.active or item.idname == OURS or item.map_type != "KEYBOARD":
                continue
            if item.any or not (item.alt or item.shift or item.ctrl or item.oskey):
                return True
    return False


def label(thing: str) -> str:
    return _free.get(thing, "")


def look() -> None:
    """Which keys are ours; others may have been given a meaning since Bonsai started."""
    for (_keymap, item), thing, digit in zip(_items, build.THINGS, DIGITS):
        free = not _taken(digit)
        if item.active != free:
            item.active = free
        _free[thing] = str(DIGITS.index(digit) + 1) if free else ""


def _look_later():
    look()
    return None


def _pick(keymap, value: str) -> None:
    for shift in (False, True):
        item = keymap.keymap_items.new("bim.fork_simple_pick_in_plan", "LEFTMOUSE", value, shift=shift)
        item.properties.add = shift
        _items.append((keymap, item))


def register() -> None:
    config = bpy.context.window_manager.keyconfigs.addon
    if not config:  # background
        return
    keymap = config.keymaps.new(name="3D View", space_type="VIEW_3D")
    for number, digit in enumerate(DIGITS, 1):
        item = keymap.keymap_items.new(OURS, digit, "PRESS")
        item.properties.number = number
        _items.append((keymap, item))
    item = keymap.keymap_items.new("bim.fork_simple_back", "ESC", "PRESS")
    _items.append((keymap, item))
    _items.append((keymap, keymap.keymap_items.new("bim.fork_simple_choose_more", "LEFT_SHIFT", "PRESS", any=True)))
    _items.append((keymap, keymap.keymap_items.new("bim.fork_simple_find", "F", "PRESS", ctrl=True)))
    # Space draws with the tool in hand; its other use, editing an outline, stands back then (DirectProfileEdit.poll).
    # In the keymap of Object Mode, because Blender's own Space, playing an animation, is asked before "3D View"
    objects = config.keymaps.new(name="Object Mode", space_type="EMPTY")
    _items.append((objects, objects.keymap_items.new("bim.fork_simple_draw", "SPACE", "PRESS")))
    # before Blender's own: the menu of Proportional Editing, and Select All, which takes everything there is
    item = objects.keymap_items.new("bim.fork_simple_opening", "O", "PRESS", shift=True, head=True)
    _items.append((objects, item))
    _items.append((objects, objects.keymap_items.new("bim.fork_simple_all_rooms", "A", "PRESS", head=True)))
    _pick(objects, "CLICK")
    always = config.keymaps.new(name="Object Non-modal", space_type="EMPTY")
    # Tab itself is Bonsai's (OverrideModeSetEdit), which hands it on where Simple is
    item = always.keymap_items.new("bim.fork_simple_tab_through", "TAB", "PRESS", shift=True, head=True)
    item.properties.back = True
    _items.append((always, item))
    for name in (
        "Tweak",
        "Tweak (fallback)",
        "Select Box",
        "Select Box (fallback)",
    ):  # these select already at the press
        chosen = config.keymaps.new(name=f"3D View Tool: {name}", space_type="VIEW_3D", tool=True)
        _pick(chosen, "PRESS")
    for orbits in ("MIDDLEMOUSE", "TRACKPADPAN"):  # before Blender's own, which would do nothing in a locked view
        value = "PRESS" if orbits == "MIDDLEMOUSE" else "ANY"
        item = keymap.keymap_items.new("bim.fork_simple_pan_when_locked", orbits, value, head=True)
        _items.append((keymap, item))
    for wheel, step in (("WHEELUPMOUSE", -1), ("WHEELDOWNMOUSE", 1)):  # Ctrl: the types of the tool in hand
        item = keymap.keymap_items.new("bim.fork_simple_step_type", wheel, "PRESS", ctrl=True)
        item.properties.step = step
        _items.append((keymap, item))
    for wheel, step in (("WHEELUPMOUSE", -1), ("WHEELDOWNMOUSE", 1)):  # only over the window with the issues
        item = keymap.keymap_items.new("bim.fork_simple_issue_wheel", wheel, "PRESS")
        item.properties.step = step
        _items.append((keymap, item))
    bpy.app.timers.register(_look_later, first_interval=1.0, persistent=True)


def unregister() -> None:
    if bpy.app.timers.is_registered(_look_later):
        bpy.app.timers.unregister(_look_later)
    for keymap, item in _items:
        keymap.keymap_items.remove(item)
    _items.clear()
    _free.clear()
