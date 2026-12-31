"""Scanner for PB archive directories (e.g. fsg_10m15s_2026-12-20)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

RE_PB_DIR = re.compile(r"^(?:[a-z]+_)?(\d+)m(\d+)s_(\d{4}-\d{2}-\d{2})$")
RE_WORLD_HASH = re.compile(r"#(\d+)")


def scan_pb_archives(pb_dir: Path | None) -> list[dict[str, Any]]:
    """Scan PB archive folders and extract date, time, and world number."""
    if pb_dir is None or not pb_dir.is_dir():
        return []

    pbs: list[dict[str, Any]] = []
    for entry in sorted(pb_dir.iterdir()):
        if not entry.is_dir():
            continue
        m = RE_PB_DIR.match(entry.name)
        if not m:
            continue
        mins = int(m.group(1))
        secs = int(m.group(2))
        date_str = m.group(3)
        time_str = f"{mins}m{secs:02d}s"
        time_label = f"{mins}:{secs:02d}"
        time_sec = mins * 60 + secs

        world_num: int | None = None
        for _root, dirs, files in os.walk(entry):
            dirs[:] = [d for d in dirs if "choke" not in d.lower()]
            for fn in files:
                if fn.endswith(".zip") and "#" in fn:
                    rm = RE_WORLD_HASH.search(fn)
                    if rm:
                        world_num = int(rm.group(1))
                        break
            if world_num is not None:
                break

        pbs.append(
            {
                "dir_name": entry.name,
                "date": date_str,
                "time_str": time_str,
                "time_label": time_label,
                "time_sec": time_sec,
                "world_num": world_num,
            }
        )

    pbs.sort(key=lambda x: (x["date"], -x["time_sec"]))
    return pbs
