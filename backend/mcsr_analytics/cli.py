"""Command-line entrypoint for MCSR Analytics."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from mcsr_analytics.config import (
    inspect_category_paths,
    load_config,
    resolve_config_path,
)
from mcsr_analytics.db import get_schema_version, init_db, list_tables


def _status_mark(ok: bool) -> str:
    return "OK" if ok else "MISSING"


def cmd_check_config(config_path: Path | None, skip_db_init: bool) -> int:
    cfg_file = resolve_config_path(config_path)
    try:
        cfg = load_config(cfg_file)
    except (OSError, ValueError) as exc:
        print(f"[ERROR] Failed to load config ({cfg_file}): {exc}", file=sys.stderr)
        return 1

    print(f"Config file : {cfg_file.resolve()}")
    print(f"Server      : http://{cfg.app.host}:{cfg.app.port}")
    print(f"Player name : {cfg.app.player_name or '(not set)'}")

    records_path = Path(cfg.app.global_records_dir) if cfg.app.global_records_dir else None
    if records_path:
        rec_ok = records_path.is_dir()
        print(f"Records dir : [{_status_mark(rec_ok)}] {records_path}")
    else:
        print("Records dir : (not set)")

    db_path = Path(cfg.app.db_path)
    if not skip_db_init:
        init_db(db_path)
        ver = get_schema_version(db_path)
        tables = list_tables(db_path)
        print(
            f"SQLite DB   : [OK] {db_path.resolve()} "
            f"(schema v{ver}, {len(tables)} tables)"
        )
    else:
        print(f"SQLite DB   : {db_path} (init skipped)")

    print(f"\nCategories ({len(cfg.categories)}):")
    if not cfg.categories:
        print("  (none configured)")
    for cat in cfg.categories:
        info = inspect_category_paths(cat)
        print(
            f"  - {cat.id} ({cat.label}) "
            f"[prefix='{cat.world_prefix}', seedqueue={cat.uses_seedqueue}, "
            f"hardcore={cat.hardcore_filter}, records={cat.records_filter_mode}]"
        )
        print(
            f"      instance : [{_status_mark(info['instance_dir']['exists'])}] "
            f"{info['instance_dir']['path']}"
        )
        print(
            f"      logs     : [{_status_mark(info['logs_dir']['exists'])}] "
            f"{info['logs_dir']['path']} ({info['logs_dir']['file_count']} files)"
        )
        print(
            f"      saves    : [{_status_mark(info['saves_dir']['exists'])}] "
            f"{info['saves_dir']['path']}"
        )
        print(
            f"      hermes   : [{_status_mark(info['hermes_dir']['exists'])}] "
            f"{info['hermes_dir']['path']} ({info['hermes_dir']['file_count']} .log files)"
        )
        if info["pb_archive_dir"]["path"]:
            print(
                f"      pb_dir   : [{_status_mark(info['pb_archive_dir']['exists'])}] "
                f"{info['pb_archive_dir']['path']}"
            )
        else:
            print("      pb_dir   : (not set)")

    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcsr-analytics",
        description="MCSR Analytics CLI (config check, incremental sync, local web server)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to config.toml (default: ./config.toml or MCSR_CONFIG env var)",
    )
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser(
        "check-config",
        help="Validate config.toml, inspect local paths, and initialize SQLite cache DB",
    )
    p_check.add_argument(
        "--no-init-db",
        action="store_true",
        help="Skip initializing the SQLite cache database",
    )

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "check-config":
        raise SystemExit(cmd_check_config(args.config, args.no_init_db))

    parser.print_help()


if __name__ == "__main__":
    main()
