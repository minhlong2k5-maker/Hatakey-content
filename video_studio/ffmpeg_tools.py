"""Tiện ích định vị FFmpeg/FFprobe và chạy subprocess an toàn trên Windows."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Sequence


def configure_stdio() -> None:
    """Đảm bảo stdout/stderr luôn xuất UTF-8 trên Windows."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")


def _search_winget_binary(exe_name: str) -> str | None:
    """Tìm binary vừa cài qua WinGet trong trường hợp PATH phiên hiện tại chưa cập nhật."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    if not local_app:
        return None
    winget_root = Path(local_app) / "Microsoft" / "WinGet"
    link_candidate = winget_root / "Links" / exe_name
    if link_candidate.is_file():
        return str(link_candidate)
    packages_dir = winget_root / "Packages"
    if packages_dir.is_dir():
        for pkg in packages_dir.glob("Gyan.FFmpeg*"):
            for found in pkg.rglob(exe_name):
                if found.is_file():
                    return str(found)
    return None


def find_ffmpeg(allow_imageio_fallback: bool = True) -> str:
    """Tìm đường dẫn ffmpeg.exe (ưu tiên PATH, sau đó WinGet, cuối cùng imageio-ffmpeg)."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    winget_path = _search_winget_binary("ffmpeg.exe")
    if winget_path:
        return winget_path
    if allow_imageio_fallback:
        try:
            import imageio_ffmpeg  # type: ignore

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                return exe
        except Exception:
            pass
    raise FileNotFoundError(
        "Không tìm thấy ffmpeg trong PATH. Vui lòng cài đặt bằng lệnh: winget install Gyan.FFmpeg"
    )


def find_ffprobe() -> str:
    """Tìm đường dẫn ffprobe.exe (ưu tiên PATH, sau đó WinGet)."""
    path = shutil.which("ffprobe")
    if path:
        return path
    winget_path = _search_winget_binary("ffprobe.exe")
    if winget_path:
        return winget_path
    raise FileNotFoundError(
        "Không tìm thấy ffprobe trong PATH. Vui lòng cài đặt bằng lệnh: winget install Gyan.FFmpeg"
    )


def run_subprocess(
    args: Sequence[str],
    cwd: Path | str | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Chạy lệnh subprocess bằng list args (không dùng shell=True), decode UTF-8."""
    cmd = [str(a) for a in args]
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
