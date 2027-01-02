from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mcsr_analytics.api import create_app
from mcsr_analytics.config import AppSettings, McsrConfig, save_config
from mcsr_analytics.services.clipboard import PNG_MAGIC, is_png_bytes
from mcsr_analytics.services.export_storage import (
    is_valid_date_dir,
    validate_export_filename,
)


def _setup_minimal_config(tmp_path: Path) -> Path:
    cfg_path = tmp_path / "config.toml"
    db_path = tmp_path / "data" / "cache.db"
    cfg = McsrConfig(
        app=AppSettings(
            player_name="TestRunner",
            global_records_dir="",
            db_path=str(db_path),
        ),
        categories=[],
    )
    save_config(cfg, cfg_path)
    return cfg_path


def test_export_filename_and_date_validation() -> None:
    assert validate_export_filename("mcsr_rsg_activity_20261216_0915.png", "png") == (
        "mcsr_rsg_activity_20261216_0915.png"
    )
    assert validate_export_filename("mcsr_rsg_テスト_20261216_0915.html", "html") == (
        "mcsr_rsg_テスト_20261216_0915.html"
    )
    assert validate_export_filename("../evil.png", "png") is None
    assert validate_export_filename("sub/file.png", "png") is None
    assert validate_export_filename("sub\\file.png", "png") is None
    assert validate_export_filename("CON.png", "png") is None
    assert validate_export_filename("report.html", "png") is None
    assert validate_export_filename("bad\x00name.png", "png") is None
    assert validate_export_filename("   .png", "png") is None

    assert is_valid_date_dir("2026-12-16") is True
    assert is_valid_date_dir("2024-02-29") is True
    assert is_valid_date_dir("2026-02-29") is False
    assert is_valid_date_dir("2026-02-30") is False
    assert is_valid_date_dir("2026/12/16") is False
    assert is_valid_date_dir("../2026-12-16") is False


def test_is_png_bytes() -> None:
    assert is_png_bytes(PNG_MAGIC + b"\x00\x01") is True
    assert is_png_bytes(b"not-a-png") is False
    assert is_png_bytes(b"") is False


def test_api_clipboard_image_endpoint(tmp_path: Path) -> None:
    cfg_path = _setup_minimal_config(tmp_path)
    copied_payloads: list[bytes] = []

    app = create_app(
        config_path=cfg_path,
        frontend_dist=tmp_path / "no-dist",
        copy_image_to_clipboard=lambda data: copied_payloads.append(data),
    )
    client = TestClient(app)

    # Wrong Content-Type -> 415
    res_wrong_type = client.post(
        "/api/clipboard/image",
        content=b"not-a-png",
        headers={"content-type": "text/plain"},
    )
    assert res_wrong_type.status_code == 415

    # Empty body -> 400
    res_empty = client.post(
        "/api/clipboard/image",
        content=b"",
        headers={"content-type": "image/png"},
    )
    assert res_empty.status_code == 400

    # Invalid PNG signature -> 400
    res_bad_png = client.post(
        "/api/clipboard/image",
        content=b"\x01\x02\x03\x04",
        headers={"content-type": "image/png"},
    )
    assert res_bad_png.status_code == 400

    # Valid PNG -> 200 and writer invoked
    valid_png = PNG_MAGIC + b"\x00\x01\x02\x03"
    res_ok = client.post(
        "/api/clipboard/image",
        content=valid_png,
        headers={"content-type": "image/png"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json() == {"copied": True}
    assert copied_payloads == [valid_png]


def test_api_exports_save_png_html_and_validation(tmp_path: Path) -> None:
    cfg_path = _setup_minimal_config(tmp_path)
    app = create_app(
        config_path=cfg_path,
        frontend_dist=tmp_path / "no-dist",
    )
    client = TestClient(app)

    png_bytes = PNG_MAGIC + b"\x00\x01\x02\x03"
    html_bytes = b"<!DOCTYPE html><html><body>MCSR Export</body></html>"

    # 1. Save PNG -> 201 under data/downloads/2026-12-16/
    res1 = client.post(
        "/api/exports?filename=mcsr_rsg_activity_20261216_0915.png&date=2026-12-16",
        content=png_bytes,
        headers={"content-type": "image/png"},
    )
    assert res1.status_code == 201
    body1 = res1.json()
    assert body1["filename"] == "mcsr_rsg_activity_20261216_0915.png"
    assert body1["date_dir"] == "2026-12-16"
    assert body1["relative_path"] == "data/downloads/2026-12-16/mcsr_rsg_activity_20261216_0915.png"
    assert body1["size_bytes"] == len(png_bytes)
    assert Path(body1["saved_path"]).read_bytes() == png_bytes

    # 2. Duplicate filename automatically gets _2 suffix
    res2 = client.post(
        "/api/exports?filename=mcsr_rsg_activity_20261216_0915.png&date=2026-12-16",
        content=png_bytes,
        headers={"content-type": "image/png"},
    )
    assert res2.status_code == 201
    body2 = res2.json()
    assert body2["filename"] == "mcsr_rsg_activity_20261216_0915_2.png"
    assert (
        body2["relative_path"]
        == "data/downloads/2026-12-16/mcsr_rsg_activity_20261216_0915_2.png"
    )
    assert Path(body2["saved_path"]).read_bytes() == png_bytes

    # 3. Save HTML with Japanese filename
    res_html = client.post(
        "/api/exports",
        params={"filename": "mcsr_rsg_テスト_20261216_0915.html", "date": "2026-12-16"},
        content=html_bytes,
        headers={"content-type": "text/html; charset=utf-8"},
    )
    assert res_html.status_code == 201
    body_html = res_html.json()
    assert (
        body_html["relative_path"]
        == "data/downloads/2026-12-16/mcsr_rsg_テスト_20261216_0915.html"
    )
    assert Path(body_html["saved_path"]).read_bytes() == html_bytes

    # 4. Validation errors
    assert (
        client.post(
            "/api/exports?filename=a.txt",
            content=b"hello",
            headers={"content-type": "text/plain"},
        ).status_code
        == 415
    )
    assert (
        client.post(
            "/api/exports?filename=../evil.png",
            content=png_bytes,
            headers={"content-type": "image/png"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/exports?filename=report.html",
            content=png_bytes,
            headers={"content-type": "image/png"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/exports?filename=report.html&date=2026-02-30",
            content=html_bytes,
            headers={"content-type": "text/html"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/exports?filename=fake.png",
            content=b"not-a-png",
            headers={"content-type": "image/png"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/exports?filename=empty.html",
            content=b"",
            headers={"content-type": "text/html"},
        ).status_code
        == 400
    )
