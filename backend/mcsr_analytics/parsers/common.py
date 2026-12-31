"""Shared constants and utility helpers for MCSR run/log parsing."""

from __future__ import annotations

import math
import re

STAGE_ORDER: tuple[str, ...] = (
    "overworld",
    "nether_in",
    "bastion_in",
    "fort_in",
    "first_rod",
    "blind",
    "sh_in",
    "end_in",
    "clear",
)

STAGE_META: dict[str, dict[str, str]] = {
    "overworld": {"label": "Start / OW", "short": "OW", "color": "#94A3B8"},
    "nether_in": {"label": "nether in", "short": "Nether", "color": "#F87171"},
    "bastion_in": {"label": "bastion in", "short": "Bast", "color": "#F59E0B"},
    "fort_in": {"label": "fort in", "short": "Fort", "color": "#C2410C"},
    "first_rod": {"label": "blaze rod", "short": "Rod", "color": "#FDE047"},
    "blind": {"label": "left fort / blind", "short": "Blind", "color": "#06B6D4"},
    "sh_in": {"label": "sh in", "short": "SH", "color": "#3B82F6"},
    "end_in": {"label": "end in", "short": "END", "color": "#A855F7"},
    "clear": {"label": "clear", "short": "CLEAR", "color": "#10B981"},
}

LINE_SPLITS: tuple[str, ...] = (
    "nether_in",
    "bastion_in",
    "fort_in",
    "first_rod",
    "blind",
    "sh_in",
    "end_in",
    "clear",
)

LOG_ADV_MAP: dict[str, str] = {
    "We Need to Go Deeper": "nether_in",
    "Those Were the Days": "bastion_in",
    "A Terrible Fortress": "fort_in",
    "Into Fire": "first_rod",
    "Eye Spy": "sh_in",
    "The End?": "end_in",
    "Free the End": "clear",
}

DEATH_VERBS_PATTERN = (
    r"(was |fell |burned |tried |drowned |blew |hit |died|went |withered|"
    r"starved|suffocated|discovered|walked|experienced|froze|stung)"
)


def build_death_regex(player_name: str) -> re.Pattern[str] | None:
    cleaned = player_name.strip()
    if not cleaned:
        return None
    return re.compile(re.escape(cleaned) + r" " + DEATH_VERBS_PATTERN)


def hms_to_sec(h: str | int, m: str | int, s: str | int) -> int:
    return int(h) * 3600 + int(m) * 60 + int(s)


def diff_sec(t1: int, t2: int) -> int:
    d = t2 - t1
    return d + 86400 if d < 0 else d


def fmt_mmss(sec: float | None) -> str:
    if sec is None:
        return "-"
    total = math.floor(max(0.0, sec))
    m, s = divmod(total, 60)
    return f"{m}:{s:02d}"


def compute_furthest(splits: dict[str, float]) -> str:
    furthest = "overworld"
    for stage in STAGE_ORDER:
        if stage in splits:
            furthest = stage
    return furthest


def shorten_death_cause(msg: str | None) -> str:
    if not msg:
        return "Death"
    low = msg.lower()
    if "ender dragon" in low:
        return "Dragon"
    if "piglin brute" in low:
        return "Brute"
    if "piglin" in low:
        return "Piglin"
    if "hoglin" in low:
        return "Hoglin"
    if "blaze" in low:
        return "Blaze"
    if "wither skeleton" in low:
        return "W.Skel"
    if "skeleton" in low:
        return "Skeleton"
    if "ghast" in low:
        return "Ghast"
    if "magma cube" in low:
        return "Magma"
    if "silverfish" in low:
        return "Silverfish"
    if "iron golem" in low:
        return "Golem"
    if "enderman" in low:
        return "Enderman"
    if "creeper" in low:
        return "Creeper"
    if "zombie" in low:
        return "Zombie"
    if "lava" in low:
        return "Lava"
    if "flames" in low or "burned" in low or "fire" in low:
        return "Fire"
    if "hit the ground" in low or "fell" in low:
        return "Fall"
    if "drowned" in low:
        return "Drown"
    if "suffocated" in low:
        return "Suffoc"
    if "blew up" in low or "intentional game design" in low:
        return "Explode"
    words = msg.strip().split()
    return words[-1][:10] if words else "Death"
