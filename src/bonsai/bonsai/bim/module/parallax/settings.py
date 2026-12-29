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

"""The settings belong to the person and the screen, not to the project: they are kept in a small file of their own and
come back in every project."""

import json
from pathlib import Path

import bpy
from bpy.app.handlers import persistent

NAMES = ("mode", "points", "strength", "zoom", "smoothness", "threshold", "rate", "camera")
_reading = False


def _file() -> Path:
    return Path(bpy.utils.user_resource("DATAFILES", path="bonsai_parallax", create=True)) / "settings.json"


def keep(_props=None, _context=None) -> None:
    """Written once, when a slider has come to rest."""
    if _reading:
        return
    if bpy.app.timers.is_registered(_write):
        bpy.app.timers.unregister(_write)
    bpy.app.timers.register(_write, first_interval=0.5)


def _write() -> None:
    props = bpy.context.window_manager.fork_parallax
    try:
        _file().write_text(json.dumps({n: getattr(props, n) for n in NAMES if props.is_property_set(n)}))
    except OSError as error:
        print("Parallax: the settings could not be kept:", error)


@persistent
def _write_now(*_) -> None:
    """Another file is opened, or Blender closes, before the slider has come to rest."""
    if bpy.app.timers.is_registered(_write):
        bpy.app.timers.unregister(_write)
        _write()


@persistent
def read(*_) -> None:
    """Blender starts with the first values again in every file."""
    global _reading
    _reading = True
    try:
        for name, value in json.loads(_file().read_text()).items():
            if name in NAMES:
                setattr(bpy.context.window_manager.fork_parallax, name, value)
    except FileNotFoundError:
        pass
    except Exception as error:  # a broken file: the first values are used
        print("Parallax: the settings could not be read:", error)
    finally:
        _reading = False


def register() -> None:
    bpy.app.handlers.load_pre.append(_write_now)
    bpy.app.handlers.load_post.append(read)
    bpy.app.timers.register(read, first_interval=0.1)


def unregister() -> None:
    _write_now()
    bpy.app.handlers.load_pre.remove(_write_now)
    bpy.app.handlers.load_post.remove(read)
