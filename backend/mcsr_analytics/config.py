"""Configuration models, TOML loading/saving, and category CRUD helpers."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

import tomli_w
from pydantic import BaseModel, Field, field_validator, model_validator

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]


DEFAULT_CONFIG_PATH = Path("config.toml")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,31}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def clean_path_str(value: str) -> str:
    """Trim whitespace and strip matching surrounding quotes from a path string."""
    cleaned = value.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


class AppSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=3052, ge=1, le=65535)
    player_name: str = ""
    global_records_dir: str = ""
    db_path: str = "data/cache.db"

    @field_validator("global_records_dir", "db_path")
    @classmethod
    def normalize_app_paths(cls, value: str) -> str:
        return clean_path_str(value)


class CategoryConfig(BaseModel):
    id: str
    label: str
    instance_dir: str
    pb_archive_dir: str | None = None
    world_prefix: str = "Random Speedrun"
    uses_seedqueue: bool = True
    run_type: Literal["random_seed", "set_seed", "any"] = "random_seed"
    mc_version: str | None = "1.16.1"
    hardcore_filter: Literal["exclude", "only", "any"] = "exclude"
    records_filter_mode: Literal[
        "log_matched", "log_matched_with_legacy", "prefix_only"
    ] = "log_matched"
    legacy_before_date: str | None = None
    keep_overworld_runs: bool = False

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not SLUG_RE.match(cleaned) or ".." in cleaned or cleaned.endswith("."):
            raise ValueError(
                "Category id must match ^[a-z0-9][a-z0-9_.-]{0,31}$ "
                "(lowercase alphanumeric, '-', '_', '.'; no '..' or trailing '.')"
            )
        return cleaned

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Category label must not be empty")
        return cleaned

    @field_validator("instance_dir")
    @classmethod
    def validate_instance_dir(cls, value: str) -> str:
        cleaned = clean_path_str(value)
        if not cleaned:
            raise ValueError("Category instance_dir must not be empty")
        return cleaned

    @field_validator("pb_archive_dir", mode="before")
    @classmethod
    def normalize_pb_archive_dir(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = clean_path_str(value)
            return cleaned or None
        return value

    @field_validator("mc_version", "legacy_before_date", mode="before")
    @classmethod
    def empty_str_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("legacy_before_date")
    @classmethod
    def validate_legacy_date(cls, value: str | None) -> str | None:
        if value is not None and not DATE_RE.match(value):
            raise ValueError("legacy_before_date must be YYYY-MM-DD")
        return value

    @model_validator(mode="after")
    def validate_legacy_mode(self) -> CategoryConfig:
        if (
            self.records_filter_mode == "log_matched_with_legacy"
            and not self.legacy_before_date
        ):
            raise ValueError(
                "legacy_before_date is required when records_filter_mode is 'log_matched_with_legacy'"
            )
        return self

    @property
    def instance_path(self) -> Path:
        return Path(self.instance_dir)

    @property
    def logs_dir(self) -> Path:
        return self.instance_path / "logs"

    @property
    def saves_dir(self) -> Path:
        return self.instance_path / "saves"

    @property
    def hermes_dir(self) -> Path:
        return self.instance_path / "hermes" / "world_logs"

    @property
    def atum_dir(self) -> Path:
        return self.instance_path / "config" / "mcsr" / "atum"

    @property
    def pb_archive_path(self) -> Path | None:
        return Path(self.pb_archive_dir) if self.pb_archive_dir else None


class McsrConfig(BaseModel):
    app: AppSettings = Field(default_factory=AppSettings)
    categories: list[CategoryConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_category_ids(self) -> McsrConfig:
        seen: set[str] = set()
        for cat in self.categories:
            if cat.id in seen:
                raise ValueError(f"Duplicate category id: {cat.id}")
            seen.add(cat.id)
        return self

    def get_category(self, category_id: str) -> CategoryConfig | None:
        for cat in self.categories:
            if cat.id == category_id:
                return cat
        return None


def resolve_config_path(path: Path | str | None = None) -> Path:
    if path is not None:
        return Path(path)
    env_path = os.environ.get("MCSR_CONFIG")
    if env_path:
        return Path(env_path)
    return DEFAULT_CONFIG_PATH


def load_config(path: Path | str | None = None) -> McsrConfig:
    cfg_path = resolve_config_path(path)
    if not cfg_path.is_file():
        raise FileNotFoundError(
            f"Config file not found: {cfg_path.resolve()}. "
            "Copy config.example.toml to config.toml and edit your local paths."
        )
    with cfg_path.open("rb") as f:
        raw = tomllib.load(f)
    return McsrConfig.model_validate(raw)


def _strip_none_fields(data: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not None}


def save_config(config: McsrConfig, path: Path | str | None = None) -> Path:
    cfg_path = resolve_config_path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    payload: dict[str, Any] = {
        "app": _strip_none_fields(config.app.model_dump()),
        "categories": [_strip_none_fields(c.model_dump()) for c in config.categories],
    }
    toml_text = tomli_w.dumps(payload)

    fd, tmp_name = tempfile.mkstemp(
        dir=str(cfg_path.parent),
        prefix=f".{cfg_path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(toml_text)
        os.replace(tmp_path, cfg_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return cfg_path


def add_category(config: McsrConfig, category: CategoryConfig) -> McsrConfig:
    if config.get_category(category.id) is not None:
        raise ValueError(f"Category '{category.id}' already exists")
    return McsrConfig(app=config.app, categories=[*config.categories, category])


def update_category(
    config: McsrConfig, category_id: str, updated: CategoryConfig
) -> McsrConfig:
    idx = next(
        (i for i, c in enumerate(config.categories) if c.id == category_id),
        None,
    )
    if idx is None:
        raise KeyError(f"Category '{category_id}' not found")
    if updated.id != category_id and config.get_category(updated.id) is not None:
        raise ValueError(f"Category '{updated.id}' already exists")
    new_cats = list(config.categories)
    new_cats[idx] = updated
    return McsrConfig(app=config.app, categories=new_cats)


def delete_category(config: McsrConfig, category_id: str) -> McsrConfig:
    new_cats = [c for c in config.categories if c.id != category_id]
    if len(new_cats) == len(config.categories):
        raise KeyError(f"Category '{category_id}' not found")
    return McsrConfig(app=config.app, categories=new_cats)


def _count_files(directory: Path, suffix: str | None = None) -> int:
    if not directory.is_dir():
        return 0
    try:
        count = 0
        with os.scandir(directory) as it:
            for entry in it:
                if not entry.is_file():
                    continue
                if suffix is None or entry.name.endswith(suffix):
                    count += 1
        return count
    except OSError:
        return 0


def inspect_category_paths(cat: CategoryConfig) -> dict[str, Any]:
    """Inspect whether configured directories for a category exist on disk."""
    pb_path = cat.pb_archive_path
    return {
        "instance_dir": {
            "path": str(cat.instance_path),
            "exists": cat.instance_path.is_dir(),
        },
        "logs_dir": {
            "path": str(cat.logs_dir),
            "exists": cat.logs_dir.is_dir(),
            "file_count": _count_files(cat.logs_dir),
        },
        "saves_dir": {
            "path": str(cat.saves_dir),
            "exists": cat.saves_dir.is_dir(),
        },
        "hermes_dir": {
            "path": str(cat.hermes_dir),
            "exists": cat.hermes_dir.is_dir(),
            "file_count": _count_files(cat.hermes_dir, ".log"),
        },
        "pb_archive_dir": {
            "path": str(pb_path) if pb_path else None,
            "exists": pb_path.is_dir() if pb_path else False,
        },
    }
