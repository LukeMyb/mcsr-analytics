"""Incremental parser for SpeedRunIGT global records and live instance saves."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from mcsr_analytics.config import CategoryConfig
from mcsr_analytics.parsers.common import compute_furthest

RE_GENERIC_WORLD = re.compile(r"^(.+?) #(\d+)$")


def parse_record_json_raw(d: dict[str, Any]) -> dict[str, Any] | None:
    """Extract category-agnostic normalized fields from a SpeedRunIGT record JSON."""
    wn = d.get("world_name") or ""
    m = RE_GENERIC_WORLD.match(wn)
    if not m:
        return None
    world_prefix = m.group(1)
    wnum = int(m.group(2))

    is_completed = bool(d.get("is_completed", False))
    final_igt = int(d.get("final_igt", 0) or 0)
    retimed_igt = int(d.get("retimed_igt", 0) or 0)
    open_lan = d.get("open_lan")
    date_ms = int(d.get("date", 0) or 0)

    if is_completed:
        run_end_ms = retimed_igt or final_igt
    else:
        run_end_ms = final_igt
        if open_lan is not None and 0 < int(open_lan) < run_end_ms:
            run_end_ms = int(open_lan)

    if run_end_ms <= 0:
        return None

    tl_ms: dict[str, int] = {}
    for tl in d.get("timelines", []):
        nm = tl.get("name")
        igt = tl.get("igt")
        if nm and igt is not None and nm not in tl_ms:
            tl_ms[nm] = int(igt)

    advs = d.get("advancements") or {}

    def adv_igt(aid: str) -> int | None:
        a = advs.get(aid)
        if isinstance(a, dict) and a.get("complete") and a.get("igt"):
            return int(a["igt"])
        return None

    def pick_min(*vals: int | None) -> int | None:
        valid = [v for v in vals if v is not None and 0 <= v <= run_end_ms]
        return min(valid) if valid else None

    splits_ms: dict[str, int] = {}

    nether_ms = pick_min(
        tl_ms.get("enter_nether"), adv_igt("minecraft:story/enter_the_nether")
    )
    if nether_ms is not None:
        splits_ms["nether_in"] = nether_ms

    bastion_ms = pick_min(
        tl_ms.get("enter_bastion"), adv_igt("minecraft:nether/find_bastion")
    )
    if bastion_ms is not None:
        splits_ms["bastion_in"] = bastion_ms

    fort_ms = pick_min(
        tl_ms.get("enter_fortress"), adv_igt("minecraft:nether/find_fortress")
    )
    if fort_ms is not None:
        splits_ms["fort_in"] = fort_ms

    rod_ms = pick_min(adv_igt("minecraft:nether/obtain_blaze_rod"))
    if rod_ms is not None:
        splits_ms["first_rod"] = rod_ms

    blind_ms = pick_min(tl_ms.get("nether_travel_blind"), tl_ms.get("nether_travel"))
    if blind_ms is not None:
        splits_ms["blind"] = blind_ms

    sh_ms = pick_min(
        tl_ms.get("enter_stronghold"), adv_igt("minecraft:story/follow_ender_eye")
    )
    if sh_ms is not None:
        splits_ms["sh_in"] = sh_ms

    end_ms = pick_min(tl_ms.get("enter_end"), adv_igt("minecraft:story/enter_the_end"))
    if end_ms is not None:
        splits_ms["end_in"] = end_ms

    if is_completed:
        splits_ms["clear"] = run_end_ms

    rods_collected = 0
    deaths = 0
    stats_root = d.get("stats") or {}
    for uobj in stats_root.values():
        if not isinstance(uobj, dict):
            continue
        st = uobj.get("stats") or {}
        picked = st.get("minecraft:picked_up") or {}
        rods_collected = max(
            rods_collected, int(picked.get("minecraft:blaze_rod", 0) or 0)
        )
        custom = st.get("minecraft:custom") or {}
        deaths = max(deaths, int(custom.get("minecraft:deaths", 0) or 0))

    splits_sec = {k: round(v / 1000.0, 2) for k, v in splits_ms.items()}
    furthest = compute_furthest(splits_sec)

    dt_str = (
        datetime.fromtimestamp(date_ms / 1000.0).strftime("%Y-%m-%d %H:%M")
        if date_ms
        else ""
    )
    date_only = dt_str[:10]

    return {
        "world_name": wn,
        "world_prefix": world_prefix,
        "world_num": wnum,
        "mc_version": str(d.get("mc_version") or ""),
        "is_hardcore": 1 if d.get("is_hardcore") else 0,
        "run_type": str(d.get("run_type") or ""),
        "date_ms": date_ms,
        "date": dt_str,
        "date_only": date_only,
        "is_completed": 1 if is_completed else 0,
        "duration_sec": round(run_end_ms / 1000.0, 2),
        "furthest": furthest,
        "splits": splits_sec,
        "deaths": deaths,
        "rods_collected": rods_collected,
    }


def sync_global_records(
    conn: sqlite3.Connection,
    records_dir: Path | None,
    full_rescan: bool = False,
) -> dict[str, int]:
    """Incrementally index global speedrunigt/records/*.json once for all categories."""
    if full_rescan:
        conn.execute("DELETE FROM global_records")

    if records_dir is None or not records_dir.is_dir():
        return {"total_files": 0, "parsed_files": 0, "skipped_files": 0, "error_files": 0}

    cached_rows = conn.execute(
        "SELECT filename, mtime, size FROM global_records"
    ).fetchall()
    cached_sig = {str(r["filename"]): (int(r["mtime"]), int(r["size"])) for r in cached_rows}

    seen_names: set[str] = set()
    to_upsert: list[tuple[Any, ...]] = []
    parsed_count = 0
    skipped_count = 0
    error_count = 0

    with os.scandir(records_dir) as it:
        for entry in it:
            if not entry.name.endswith(".json"):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size < 1500:
                continue

            seen_names.add(entry.name)
            sig = (int(st.st_mtime), st.st_size)
            if cached_sig.get(entry.name) == sig:
                skipped_count += 1
                continue

            try:
                with open(entry.path, "rb") as f:
                    raw = f.read()
            except OSError:
                error_count += 1
                continue

            parsed_count += 1
            parsed: dict[str, Any] | None = None
            try:
                if b'"world_name"' in raw and b"#" in raw:
                    d = json.loads(raw.decode("utf-8", errors="ignore"))
                    if isinstance(d, dict):
                        parsed = parse_record_json_raw(d)
            except ValueError:
                parsed = None

            if parsed is None:
                to_upsert.append(
                    (
                        entry.name,
                        sig[0],
                        sig[1],
                        0,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                        None,
                    )
                )
            else:
                to_upsert.append(
                    (
                        entry.name,
                        sig[0],
                        sig[1],
                        1,
                        parsed["world_name"],
                        parsed["world_prefix"],
                        parsed["world_num"],
                        parsed["mc_version"],
                        parsed["is_hardcore"],
                        parsed["run_type"],
                        parsed["date_ms"],
                        parsed["date_only"],
                        parsed["is_completed"],
                        parsed["duration_sec"],
                        parsed["furthest"],
                        json.dumps(parsed["splits"], ensure_ascii=False),
                        parsed["deaths"],
                        parsed["rods_collected"],
                    )
                )

    deleted_names = set(cached_sig.keys()) - seen_names
    if deleted_names:
        conn.executemany(
            "DELETE FROM global_records WHERE filename = ?",
            [(name,) for name in deleted_names],
        )

    if to_upsert:
        conn.executemany(
            "INSERT INTO global_records "
            "(filename, mtime, size, valid, world_name, world_prefix, world_num, "
            "mc_version, is_hardcore, run_type, date_ms, date_only, is_completed, "
            "duration_sec, furthest, splits_json, deaths, rods_collected) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(filename) DO UPDATE SET "
            "mtime=excluded.mtime, size=excluded.size, valid=excluded.valid, "
            "world_name=excluded.world_name, world_prefix=excluded.world_prefix, "
            "world_num=excluded.world_num, mc_version=excluded.mc_version, "
            "is_hardcore=excluded.is_hardcore, run_type=excluded.run_type, "
            "date_ms=excluded.date_ms, date_only=excluded.date_only, "
            "is_completed=excluded.is_completed, duration_sec=excluded.duration_sec, "
            "furthest=excluded.furthest, splits_json=excluded.splits_json, "
            "deaths=excluded.deaths, rods_collected=excluded.rods_collected",
            to_upsert,
        )

    return {
        "total_files": len(seen_names),
        "parsed_files": parsed_count,
        "skipped_files": skipped_count,
        "error_files": error_count,
    }


def matches_category_record_filters(
    rec: dict[str, Any], category: CategoryConfig
) -> bool:
    """Check mc_version, hardcore_filter, run_type, and OW retention rules."""
    if category.mc_version and rec.get("mc_version") != category.mc_version:
        return False

    is_hc = bool(rec.get("is_hardcore"))
    if category.hardcore_filter == "exclude" and is_hc:
        return False
    if category.hardcore_filter == "only" and not is_hc:
        return False

    rt = rec.get("run_type") or ""
    if category.run_type != "any" and rt and rt != category.run_type:
        return False

    splits = rec.get("splits") or {}
    is_completed = bool(rec.get("is_completed"))
    return bool(category.keep_overworld_runs or "nether_in" in splits or is_completed)


def scan_live_saves(category: CategoryConfig) -> tuple[dict[int, dict[str, Any]], int]:
    """Scan live saves/<world_prefix> #N/ for latest record.json + hermes/play.log."""
    saves_dir = category.saves_dir
    if not saves_dir.is_dir():
        return {}, 0

    re_world = re.compile(r"^" + re.escape(category.world_prefix) + r" #(\d+)$")
    min_size = 1500 if category.keep_overworld_runs else 2500
    save_runs: dict[int, dict[str, Any]] = {}
    max_save_w = 0

    for entry in saves_dir.iterdir():
        if not entry.is_dir():
            continue
        m = re_world.match(entry.name)
        if not m:
            continue
        wnum = int(m.group(1))
        max_save_w = max(max_save_w, wnum)

        rj_path = entry / "speedrunigt" / "record.json"
        if not rj_path.is_file():
            continue
        try:
            if rj_path.stat().st_size < min_size:
                continue
            d = json.loads(rj_path.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        if not d.get("world_name"):
            d["world_name"] = entry.name

        parsed = parse_record_json_raw(d)
        if parsed is None:
            continue

        # Enrich from hermes/play.log if FastReset skipped final record.json flush
        pl_path = entry / "hermes" / "play.log"
        if pl_path.is_file():
            try:
                pl_max_igt = 0
                for line in pl_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line.strip():
                        continue
                    obj = json.loads(line)
                    t = obj.get("type")
                    if t in ("initialize", "game_info", "speedrunigt_options"):
                        continue
                    igt = int((obj.get("speedrunigt") or {}).get("igt", 0) or 0)
                    pl_max_igt = max(pl_max_igt, igt)
                    dd = obj.get("data") or {}
                    if t == "advancement":
                        aid = dd.get("id", "")
                        if (
                            aid == "minecraft:story/enter_the_nether"
                            and "nether_in" not in parsed["splits"]
                        ):
                            parsed["splits"]["nether_in"] = round(igt / 1000.0, 2)
                        elif (
                            aid == "minecraft:nether/find_bastion"
                            and "bastion_in" not in parsed["splits"]
                        ):
                            parsed["splits"]["bastion_in"] = round(igt / 1000.0, 2)
                        elif (
                            aid == "minecraft:nether/find_fortress"
                            and "fort_in" not in parsed["splits"]
                        ):
                            parsed["splits"]["fort_in"] = round(igt / 1000.0, 2)
                        elif (
                            aid == "minecraft:nether/obtain_blaze_rod"
                            and "first_rod" not in parsed["splits"]
                        ):
                            parsed["splits"]["first_rod"] = round(igt / 1000.0, 2)
                        elif (
                            aid == "minecraft:story/follow_ender_eye"
                            and "sh_in" not in parsed["splits"]
                        ):
                            parsed["splits"]["sh_in"] = round(igt / 1000.0, 2)
                        elif (
                            aid == "minecraft:story/enter_the_end"
                            and "end_in" not in parsed["splits"]
                        ):
                            parsed["splits"]["end_in"] = round(igt / 1000.0, 2)
                if not parsed["is_completed"] and pl_max_igt / 1000.0 > parsed["duration_sec"]:
                    parsed["duration_sec"] = round(pl_max_igt / 1000.0, 2)
            except (OSError, ValueError):
                pass

        parsed["furthest"] = compute_furthest(parsed["splits"])
        if not matches_category_record_filters(parsed, category):
            continue

        save_runs[wnum] = parsed

    return save_runs, max_save_w


def read_atum_attempts(category: CategoryConfig) -> int:
    """Read Atum attempts counter file if present."""
    atum_dir = category.atum_dir
    if not atum_dir.is_dir():
        return 0
    candidates = (
        ["ssg-attempts.txt", "rsg-attempts.txt"]
        if category.run_type == "set_seed"
        else ["rsg-attempts.txt", "ssg-attempts.txt"]
    )
    for name in candidates:
        fp = atum_dir / name
        if fp.is_file():
            try:
                return int(fp.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                continue
    return 0
