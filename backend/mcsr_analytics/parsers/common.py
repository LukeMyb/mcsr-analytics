"""Shared constants and utility helpers for MCSR run/log parsing."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

STAGE_ORDER_1_16: tuple[str, ...] = (
    "overworld",
    "nether_in",
    "bastion_in",
    "fort_in",
    "blind",
    "sh_in",
    "end_in",
    "clear",
)

STAGE_ORDER_PRE_1_16: tuple[str, ...] = (
    "overworld",
    "found_villager",
    "nether_in",
    "fort_in",
    "nether_travel",
    "crafted_ender_eye",
    "sh_in",
    "end_in",
    "clear",
)

STAGE_ORDER: tuple[str, ...] = STAGE_ORDER_1_16

STAGE_META: dict[str, dict[str, str]] = {
    "overworld": {"label": "Start / OW", "short": "OW", "color": "#94A3B8"},
    "found_villager": {"label": "village", "short": "Vill", "color": "#84CC16"},
    "nether_in": {"label": "nether in", "short": "Nether", "color": "#F87171"},
    "bastion_in": {"label": "bastion in", "short": "Bast", "color": "#F59E0B"},
    "fort_in": {"label": "fort in", "short": "Fort", "color": "#C2410C"},
    "blind": {"label": "left fort / blind", "short": "Blind", "color": "#06B6D4"},
    "nether_travel": {"label": "nether travel", "short": "Travel", "color": "#06B6D4"},
    "crafted_ender_eye": {"label": "ender eye", "short": "Eye", "color": "#2DD4BF"},
    "sh_in": {"label": "sh in", "short": "SH", "color": "#3B82F6"},
    "end_in": {"label": "end in", "short": "END", "color": "#A855F7"},
    "clear": {"label": "clear", "short": "CLEAR", "color": "#10B981"},
}

LINE_SPLITS: tuple[str, ...] = STAGE_ORDER_1_16[1:]

LOG_ADV_MAP: dict[str, str] = {
    "We Need to Go Deeper": "nether_in",
    "Those Were the Days": "bastion_in",
    "A Terrible Fortress": "fort_in",
    "Eye Spy": "sh_in",
    "The End?": "end_in",
    "Free the End": "clear",
}

RE_MC_VERSION = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?")


def parse_mc_version(mc_version: str | None) -> tuple[int, int, int] | None:
    if not mc_version:
        return None
    m = RE_MC_VERSION.match(mc_version.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_pre_1_16(mc_version: str | None) -> bool:
    ver = parse_mc_version(mc_version)
    return ver is not None and ver < (1, 16, 0)


def get_stage_order(mc_version: str | None = None) -> tuple[str, ...]:
    if is_pre_1_16(mc_version):
        return STAGE_ORDER_PRE_1_16
    return STAGE_ORDER_1_16


def get_split_keys(mc_version: str | None = None) -> tuple[str, ...]:
    return get_stage_order(mc_version)[1:]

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


def compute_furthest(
    splits: dict[str, float],
    stage_order: Sequence[str] = STAGE_ORDER,
) -> str:
    furthest = "overworld"
    for stage in stage_order:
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
