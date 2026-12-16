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

"""Checks one linked IFC against an IDS file, in a separate Python process (diana-bonsai-fork).

Started by ids_jobs.py with Blender's own Python (no Blender, no add-ons, nothing installed):
    python -I ids_worker.py job.json
job.json: {"paths": [folders that hold ifcopenshell and ifctester], "ifc": ..., "ids": ..., "out": ...}
It writes out (JSON): {"ok": true, "seconds": .., "specs": [{"name", "description", "applicable", "failed":
[{"guid", "class", "name", "reason"}]}]} or {"ok": false, "error": "..."}. Only standard library + ifcopenshell
+ ifctester, all already shipped with Bonsai.
"""

import json
import sys
import time


def main(job_path: str) -> None:
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    paths = job.get("paths", [])
    # ifcopenshell and ifctester first; the other folders after this Python's own library, so a folder such as
    # site-packages/odf (which has a math.py) cannot hide the standard library
    for path in reversed(paths[:2]):
        if path not in sys.path:
            sys.path.insert(0, path)
    for path in paths[2:]:
        if path not in sys.path:
            sys.path.append(path)
    out = job["out"]
    start = time.time()
    try:
        import ifcopenshell
        import ifctester.ids

        model = ifcopenshell.open(job["ifc"])
        specs = ifctester.ids.open(job["ids"])
        specs.validate(model)
        result = {"ok": True, "specs": [], "schema": model.schema}
        limit = int(job.get("limit", 5000))
        for spec in specs.specifications:
            failed = []
            for facet in spec.requirements:
                for failure in getattr(facet, "failures", ()):
                    element = failure.get("element") if isinstance(failure, dict) else getattr(failure, "element", None)
                    reason = failure.get("reason") if isinstance(failure, dict) else getattr(failure, "reason", "")
                    if len(failed) >= limit:
                        break
                    failed.append(
                        {
                            "guid": getattr(element, "GlobalId", "") or "",
                            "class": element.is_a() if element is not None else "",
                            "name": getattr(element, "Name", "") or "",
                            "reason": str(reason),
                        }
                    )
            if spec.status is False and not failed:
                if spec.maxOccurs == 0:  # prohibited: the elements it applies to are the failures
                    failed = [
                        {
                            "guid": getattr(element, "GlobalId", "") or "",
                            "class": element.is_a(),
                            "name": getattr(element, "Name", "") or "",
                            "reason": "Not allowed by the IDS.",
                        }
                        for element in list(spec.applicable_entities)[:limit]
                    ]
                else:  # required, but nothing it applies to is in the file
                    failed = [
                        {
                            "guid": "",
                            "class": "",
                            "name": "",
                            "reason": "The file has no element this requirement applies to; the IDS requires at "
                            "least one.",
                        }
                    ]
            result["specs"].append(
                {
                    "name": spec.name,
                    "description": getattr(spec, "description", "") or getattr(spec, "instructions", "") or "",
                    "status": bool(spec.status),
                    "applicable": len(spec.applicable_entities),
                    "failed": failed,
                }
            )
    except Exception as error:  # reported in the panel
        result = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    result["seconds"] = round(time.time() - start, 1)
    with open(out + ".part", "w", encoding="utf-8") as f:
        json.dump(result, f)
    import os

    os.replace(out + ".part", out)


if __name__ == "__main__":
    main(sys.argv[1])
