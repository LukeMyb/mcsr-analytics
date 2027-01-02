"""System clipboard PNG writer (Windows fallback for non-secure HTTP origins)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def is_png_bytes(data: bytes) -> bool:
    """Return True if data begins with the 8-byte PNG signature."""
    return len(data) >= len(PNG_MAGIC) and data[: len(PNG_MAGIC)] == PNG_MAGIC


def copy_png_to_system_clipboard(png_bytes: bytes) -> None:
    """Copy a PNG image buffer to the OS system clipboard (Windows PowerShell)."""
    if not is_png_bytes(png_bytes):
        raise ValueError("有効な PNG データではありません")

    if sys.platform != "win32":
        raise RuntimeError(
            f"このOS ({sys.platform}) ではサーバー経由のクリップボードコピーに対応していません"
        )

    tmp_path = Path(tempfile.gettempdir()) / f"mcsr-clipboard-{uuid.uuid4().hex}.png"
    tmp_path.write_bytes(png_bytes)

    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
        "$path = $env:MCSR_CLIPBOARD_PNG; "
        "$img = [System.Drawing.Image]::FromFile($path); "
        "try { [System.Windows.Forms.Clipboard]::SetImage($img) } finally { $img.Dispose() }"
    )

    env = os.environ.copy()
    env["MCSR_CLIPBOARD_PNG"] = str(tmp_path)

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Sta",
                "-Command",
                ps_script,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=creationflags,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
            raise RuntimeError(detail)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
