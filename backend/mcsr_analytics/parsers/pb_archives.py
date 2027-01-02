"""Scanner for PB archive directories (e.g. fsg_10m15s_2026-12-20, rsg-1.15.2_1h24m39s_2026-12-25)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

RE_PB_DIR = re.compile(
    r"^(?:[a-zA-Z0-9][a-zA-Z0-9_.-]*_)?(?:(\d+)h)?(\d+)m(\d+)s_(\d{4}-\d{2}-\d{2})$"
)
RE_WORLD_HASH = re.compile(r"#(\d+)")


def format_pb_time(total_sec: int) -> tuple[str, str]:
    """Format PB seconds as (time_str, time_label), e.g. ('1h24m39s', '1:24:39')."""
    clamped = max(0, int(total_sec))
    hours, rem = divmod(clamped, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h{mins:02d}m{secs:02d}s", f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}m{secs:02d}s", f"{mins}:{secs:02d}"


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
        hours = int(m.group(1)) if m.group(1) else 0
        mins = int(m.group(2))
        secs = int(m.group(3))
        date_str = m.group(4)
        time_sec = hours * 3600 + mins * 60 + secs
        time_str, time_label = format_pb_time(time_sec)

        world_num: int | None = None
        for _root, dirs, files in os.walk(entry):
            dirs[:] = [d for d in dirs if "choke" not in d.lower()]
            for fn in files:
                if fn.endswith(".zip") and "#" in fn:
                    rm = RE_WORLD_HASH.search(fn)
                    if rm:
                        world_num = int(rm.group(1))
                        break
            if world_num is None:
                for dn in dirs:
                    if "#" in dn:
                        rm = RE_WORLD_HASH.search(dn)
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
