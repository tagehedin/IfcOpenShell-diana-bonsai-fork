# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2027 diana-bonsai-fork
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

"""What the panels show of the change memos: worked out once, and again when the project has changed."""

import bonsai.tool as tool


def refresh():
    from . import clouds

    MemoData.is_loaded = False
    clouds.forget()


class MemoData:
    data: dict = {}
    is_loaded = False
    seen = None

    @classmethod
    def load(cls) -> None:
        from . import clouds, core, pages

        ifc_file = tool.Ifc.get()
        made = len(pages.made(pages.LIST))
        cls.data = {
            "supported": core.supported(ifc_file),
            "memos": [],
            "next": 0,
            "list_rows": len(pages.listed()),
            "list_pages": made,
            "list_missing": pages.missing_pages(),
        }
        cls.is_loaded = True
        if not cls.data["supported"]:
            return
        cls.data["next"] = core.next_number(ifc_file)
        index = clouds.index()
        for memo in reversed(core.issues(ifc_file)):
            number = core.number_of(memo)
            cls.data["memos"].append(
                {
                    "id": memo.id(),
                    "number": number,
                    "label": core.label(memo),
                    "title": "" if memo.Name == core.label(memo) else memo.Name or "",
                    "date": core.date_of(memo),
                    "status": memo.IntendedUse or "",
                    "approved": core.approved_by(memo),
                    "open": core.is_open(memo),
                    "clouds": index.count(number),
                    "sheets": len(core.sheets_of(ifc_file, memo)),
                    "made": bool(pages.made(pages.MEMO, number)),
                    "last": memo == core.last(ifc_file),
                }
            )

    @classmethod
    def get(cls) -> dict:
        from . import clouds, core

        ifc_file = tool.Ifc.get()
        now = clouds.index() if core.supported(ifc_file) else ifc_file  # also new when a cloud on the sheet is deleted
        if not cls.is_loaded or cls.seen is not now:
            cls.load()
            cls.seen = now
        return cls.data
