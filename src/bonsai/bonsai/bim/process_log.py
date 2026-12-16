# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin (fork)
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
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

"""Fork (perf batch 2026-12-16, rank 7): Bonsai's process.log without turning on DEBUG for everything.

Upstream calls ``logging.basicConfig(filename=process.log, level=DEBUG)`` when a project is loaded, imported
or exported. That puts Python's *root* logger at DEBUG with a file handler for the rest of the session, so
every library's debug output went to the file too (ezdxf: about 280,000 lines per DXF export of Plan 11) plus
one line per imported element. The file had grown past 2.5 GB.

``setup(path)`` instead gives only Bonsai's own ``ImportIFC`` and ``ExportIFC`` loggers a file handler at
INFO level (start/finish lines, warnings and errors), once per session, and leaves the root logger alone.
The per-element "Creating object" line is logged at DEBUG now, so it is skipped.
"""

from __future__ import annotations

import logging
import os

LOGGER_NAMES = ("ImportIFC", "ExportIFC")
_FORMAT = "%(levelname)s:%(name)s:%(message)s"  # same line format basicConfig used, so the file reads the same
_handler: logging.Handler | None = None


def setup(path_log: str | os.PathLike) -> None:
    """Attach the process.log file handler to Bonsai's import/export loggers (first call wins, like basicConfig)."""
    global _handler
    if _handler is None:
        _handler = logging.FileHandler(path_log, mode="a", delay=True)
        _handler.setFormatter(logging.Formatter(_FORMAT))
    for name in LOGGER_NAMES:
        logger = logging.getLogger(name)
        if _handler not in logger.handlers:
            logger.addHandler(_handler)
        logger.setLevel(logging.INFO)
        # The file is where these go, as before (root had the only handler). Not propagating keeps them out of
        # the console, as before, now that root has no handler and would print warnings to stderr.
        logger.propagate = False
