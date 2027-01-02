"""Export file validation and auto-organized storage under data/downloads/YYYY-MM-DD/."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from mcsr_analytics.config import McsrConfig

ExportFormat = Literal["png", "html"]

JST = timezone(timedelta(hours=9))
DATE_DIR_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*]')
WINDOWS_RESERVED_NAME_RE = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])$", re.IGNORECASE)
MAX_STEM_LENGTH = 180
MAX_DUPLICATE_ATTEMPTS = 999


def today_jst() -> str:
    """Return today's date in JST as YYYY-MM-DD."""
    return datetime.now(JST).strftime("%Y-%m-%d")


def resolve_downloads_dir(
    cfg: McsrConfig,
    workspace_root: Path | None = None,
    override_dir: Path | str | None = None,
) -> Path:
    """Resolve the root directory where exported files are saved."""
    if override_dir is not None:
        return Path(override_dir).resolve()
    if cfg.app.db_path and cfg.app.db_path != ":memory:":
        db_path = Path(cfg.app.db_path)
        if not db_path.is_absolute() and workspace_root is not None:
            db_path = workspace_root / db_path
        return (db_path.resolve().parent / "downloads").resolve()
    base = workspace_root.resolve() if workspace_root is not None else Path.cwd().resolve()
    return (base / "data" / "downloads").resolve()


def is_valid_date_dir(value: str) -> bool:
    """Return True if value is a valid YYYY-MM-DD calendar date."""
    match = DATE_DIR_RE.match(value)
    if not match:
        return False
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def validate_export_filename(
    raw_filename: str,
    expected_format: ExportFormat,
) -> str | None:
    """Validate and normalize an export filename, returning None if unsafe or invalid."""
    trimmed = raw_filename.strip()
    if not trimmed or _has_control_chars(trimmed):
        return None
    if ".." in trimmed or INVALID_FILENAME_CHARS_RE.search(trimmed):
        return None
    if Path(trimmed).name != trimmed:
        return None

    ext_suffix = f".{expected_format}"
    if not trimmed.lower().endswith(ext_suffix):
        return None

    raw_stem = trimmed[: -len(ext_suffix)].rstrip(". ")
    if not raw_stem or WINDOWS_RESERVED_NAME_RE.match(raw_stem):
        return None

    safe_stem = raw_stem[:MAX_STEM_LENGTH]
    return f"{safe_stem}{ext_suffix}"


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return child != parent
    except ValueError:
        return False


def save_export_file(
    *,
    downloads_dir: Path,
    workspace_root: Path,
    filename: str,
    fmt: ExportFormat,
    data: bytes,
    date_dir: str | None = None,
) -> dict[str, Any]:
    """Save exported bytes under <downloads_dir>/<YYYY-MM-DD>/<filename> safely."""
    resolved_date_dir = date_dir if date_dir is not None else today_jst()
    if not is_valid_date_dir(resolved_date_dir):
        raise ValueError(
            f'不正な日付ディレクトリです: "{resolved_date_dir}" (YYYY-MM-DD 形式で指定してください)'
        )

    safe_filename = validate_export_filename(filename, fmt)
    if safe_filename is None:
        raise ValueError(f'不正なファイル名です: "{filename}"')

    root_dir = downloads_dir.resolve()
    target_dir = (root_dir / resolved_date_dir).resolve()
    if not _is_within(target_dir, root_dir):
        raise ValueError("保存先パスが許可されたディレクトリ外を指しています")

    target_dir.mkdir(parents=True, exist_ok=True)

    ext_suffix = f".{fmt}"
    stem = safe_filename[: -len(ext_suffix)]

    final_filename: str | None = None
    saved_path: Path | None = None

    for attempt in range(1, MAX_DUPLICATE_ATTEMPTS + 1):
        candidate_name = safe_filename if attempt == 1 else f"{stem}_{attempt}{ext_suffix}"
        candidate_path = (target_dir / candidate_name).resolve()
        if not _is_within(candidate_path, target_dir):
            raise ValueError("保存先パスが許可されたディレクトリ外を指しています")

        try:
            with candidate_path.open("xb") as f:
                f.write(data)
            final_filename = candidate_name
            saved_path = candidate_path
            break
        except FileExistsError:
            continue

    if final_filename is None or saved_path is None:
        raise OSError("同名ファイルが多すぎるため保存できませんでした")

    abs_workspace = workspace_root.resolve()
    try:
        rel_path = saved_path.relative_to(abs_workspace).as_posix()
    except ValueError:
        rel_path = f"downloads/{resolved_date_dir}/{final_filename}"

    return {
        "filename": final_filename,
        "date_dir": resolved_date_dir,
        "relative_path": rel_path,
        "saved_path": str(saved_path),
        "size_bytes": len(data),
    }
