"""Quản lý kho nguồn hình ảnh V4 theo 4 tầng ưu tiên & xuất assets/<slug>/visuals_manifest.json.

Thứ tự ưu tiên:
1. Tư liệu thật của Hatakey (screenshot, quay màn hình, ảnh 3D dự án + gợi ý cảnh cần quay thêm).
2. Đồ họa tự vẽ bằng code (HTML/SVG/GSAP: diagram_build, kinetic_text, counter_card).
3. Stock có giấy phép thương mại (Pexels API, Pixabay API — key trong .env, ghi LICENSES.md).
4. Ảnh AI (Gemini Image / Nano Banana — MẶC ĐỊNH TẮT, chỉ bật khi có GEMINI_API_KEY & chỉ cho ẩn dụ/nền;
   CẤM vẽ linh kiện, sơ đồ, PCB, giao diện phần mềm hay chữ/số; bắt buộc đánh dấu ai_generated=true).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

try:
    from video_studio.ffmpeg_tools import configure_stdio
except ImportError:
    from ffmpeg_tools import configure_stdio

configure_stdio()

REPO_ROOT = Path(__file__).resolve().parent.parent
VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
BROLL_DIR = VIDEO_STUDIO_DIR / "assets" / "broll"
PEXELS_CACHE_DIR = BROLL_DIR / "pexels_cache"
PIXABAY_CACHE_DIR = BROLL_DIR / "pixabay_cache"
BROLL_LICENSES_MD = BROLL_DIR / "LICENSES.md"

load_dotenv(REPO_ROOT / ".env", encoding="utf-8")

# Từ khóa bị cấm khi gọi sinh ảnh AI (tầng 4) vì AI vẽ sai chi tiết kỹ thuật & chữ
_FORBIDDEN_AI_TECH_PATTERNS = (
    r"\bpcb\b",
    r"\bschematic\b",
    r"\bchip\b",
    r"\bpinout\b",
    r"\bic\b",
    r"\bmcu\b",
    r"\baltium\b",
    r"\bkicad\b",
    r"\bscreenshot\b",
    r"\bdiagram\b",
    r"\bcircuit\s+diagram\b",
    r"\btext\b",
    r"\blabel\b",
    r"\bui\b",
    r"\binterface\b",
    r"sơ\s*đồ",
    r"linh\s*kiện",
    r"bo\s*mạch",
    r"giao\s*diện",
)


def append_broll_license(filename: str, author: str, url: str, license_name: str) -> None:
    """Ghi nhận nguồn stock vào video_studio/assets/broll/LICENSES.md (chống trùng lặp)."""
    BROLL_LICENSES_MD.parent.mkdir(parents=True, exist_ok=True)
    if not BROLL_LICENSES_MD.is_file():
        BROLL_LICENSES_MD.write_text(
            "# Bản quyền Video B-Roll — Hatakey Video Studio\n\n"
            "| ID / Tên file | Tác giả / Nguồn | URL gốc | Giấy phép |\n"
            "| :--- | :--- | :--- | :--- |\n",
            encoding="utf-8",
        )
    existing = BROLL_LICENSES_MD.read_text(encoding="utf-8")
    if filename in existing:
        return
    with open(BROLL_LICENSES_MD, "a", encoding="utf-8") as f:
        f.write(f"| `{filename}` | {author} | {url} | {license_name} |\n")


def fetch_stock_video(
    query: str,
    seed_key: str,
    rate_limit_delay: float = 0.5,
) -> dict[str, Any] | None:
    """Tìm và cache video dọc thương mại từ Pexels API hoặc Pixabay API (không bao giờ in API key)."""
    seed_int = int(hashlib.sha256(seed_key.encode("utf-8")).hexdigest(), 16)
    clean_query = query.strip() or "electronics laboratory soldering"

    pexels_key = os.environ.get("PEXELS_API_KEY", "").strip()
    if pexels_key:
        try:
            import requests

            time.sleep(rate_limit_delay)
            resp = requests.get(
                "https://api.pexels.com/videos/search",
                headers={"Authorization": pexels_key},
                params={
                    "query": clean_query,
                    "orientation": "portrait",
                    "per_page": 10,
                },
                timeout=15,
            )
            resp.raise_for_status()
            videos = resp.json().get("videos") or []
            if videos:
                chosen = videos[seed_int % len(videos)]
                vid_id = str(chosen.get("id") or "unknown")
                author = str((chosen.get("user") or {}).get("name") or "Pexels Creator")
                page_url = str(chosen.get("url") or f"https://www.pexels.com/video/{vid_id}/")
                PEXELS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                fname = f"pexels_{vid_id}.mp4"
                cached = PEXELS_CACHE_DIR / fname
                if not cached.is_file() or cached.stat().st_size < 10_000:
                    vfiles = [
                        vf
                        for vf in (chosen.get("video_files") or [])
                        if str(vf.get("file_type", "")).lower() == "video/mp4" and vf.get("link")
                    ]
                    if vfiles:
                        hi = [vf for vf in vfiles if int(vf.get("height") or 0) >= 1920]
                        best = sorted(
                            hi or vfiles,
                            key=lambda vf: (int(vf.get("height") or 0), int(vf.get("width") or 0)),
                            reverse=True,
                        )[0]
                        dl = requests.get(str(best["link"]), timeout=15)
                        dl.raise_for_status()
                        cached.write_bytes(dl.content)
                if cached.is_file():
                    append_broll_license(fname, f"{author} (Pexels)", page_url, "Pexels License (Commercial Free)")
                    return {
                        "path": str(cached),
                        "source_tier": 3,
                        "provider": "pexels",
                        "id": vid_id,
                        "author": author,
                        "url": page_url,
                        "license": "Pexels License",
                        "ai_generated": False,
                    }
        except Exception as exc:
            print(
                f"[CẢNH BÁO] Pexels API không khả dụng ({type(exc).__name__}).",
                file=sys.stderr,
            )

    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if pixabay_key:
        try:
            import requests

            time.sleep(rate_limit_delay)
            resp = requests.get(
                "https://pixabay.com/api/videos/",
                params={
                    "key": pixabay_key,
                    "q": clean_query,
                    "per_page": 10,
                    "safesearch": "true",
                },
                timeout=15,
            )
            resp.raise_for_status()
            hits = resp.json().get("hits") or []
            if hits:
                chosen = hits[seed_int % len(hits)]
                vid_id = str(chosen.get("id") or "unknown")
                author = str(chosen.get("user") or "Pixabay Creator")
                page_url = str(chosen.get("pageURL") or f"https://pixabay.com/videos/id-{vid_id}/")
                videos_map = chosen.get("videos") or {}
                vid_obj = videos_map.get("large") or videos_map.get("medium") or {}
                dl_url = str(vid_obj.get("url") or "")
                if dl_url:
                    PIXABAY_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    fname = f"pixabay_{vid_id}.mp4"
                    cached = PIXABAY_CACHE_DIR / fname
                    if not cached.is_file() or cached.stat().st_size < 10_000:
                        dl = requests.get(dl_url, timeout=15)
                        dl.raise_for_status()
                        cached.write_bytes(dl.content)
                    if cached.is_file():
                        append_broll_license(fname, f"{author} (Pixabay)", page_url, "Pixabay Content License")
                        return {
                            "path": str(cached),
                            "source_tier": 3,
                            "provider": "pixabay",
                            "id": vid_id,
                            "author": author,
                            "url": page_url,
                            "license": "Pixabay Content License",
                            "ai_generated": False,
                        }
        except Exception as exc:
            print(
                f"[CẢNH BÁO] Pixabay API không khả dụng ({type(exc).__name__}).",
                file=sys.stderr,
            )

    return None


def validate_ai_image_request(prompt: str, category: str) -> None:
    """Kiểm tra luật tầng 4: chỉ cho phép ảnh AI khi là ẩn dụ/nền trừu tượng, CẤM chi tiết kỹ thuật."""
    if category not in ("metaphor", "background"):
        raise ValueError(
            f"Ảnh AI chỉ được phép dùng cho category='metaphor' hoặc 'background', nhận '{category}'."
        )
    low = prompt.lower()
    for pat in _FORBIDDEN_AI_TECH_PATTERNS:
        if re.search(pat, low):
            raise ValueError(
                f"Từ chối sinh ảnh AI vì prompt chứa yếu tố kỹ thuật/chữ bị cấm ('{pat}'). "
                f"Hãy dùng tư liệu thật (Tầng 1) hoặc đồ họa vẽ bằng code (Tầng 2)."
            )


def generate_ai_metaphor_image(
    prompt: str,
    out_path: Path,
    category: str = "background",
    enable_ai: bool = False,
) -> dict[str, Any] | None:
    """Sinh ảnh AI tầng 4 qua Gemini Image API (MẶC ĐỊNH TẮT, chỉ chạy khi enable_ai=True + có GEMINI_API_KEY)."""
    if not enable_ai:
        return None
    validate_ai_image_request(prompt=prompt, category=category)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print(
            "[THÔNG TIN] Bỏ qua tầng 4 (ảnh AI): không có GEMINI_API_KEY trong .env.",
            file=sys.stderr,
        )
        return None

    import base64
    import requests

    model = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": (
                            f"{prompt}. Abstract editorial atmosphere only, strictly NO text, "
                            f"NO letters, NO numbers, NO circuit schematics, vertical 9:16 composition."
                        )
                    }
                ]
            }
        ],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }
    try:
        resp = requests.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        for cand in data.get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(base64.b64decode(inline["data"]))
                    return {
                        "path": str(out_path),
                        "source_tier": 4,
                        "provider": f"gemini:{model}",
                        "category": category,
                        "prompt": prompt,
                        "license": "AI Generated (Gemini API)",
                        "ai_generated": True,
                    }
    except Exception as exc:
        print(
            f"[CẢNH BÁO] Gemini Image API lỗi ({type(exc).__name__}) -> bỏ qua tầng 4.",
            file=sys.stderr,
        )
    return None


def write_visuals_manifest(
    folder_slug: str,
    shot_list: list[dict[str, Any]],
    recommended_recordings: list[str] | None = None,
    ai_enabled: bool = False,
) -> Path:
    """Ghi assets/<slug>/visuals_manifest.json đầy đủ nguồn hình, focus_box, license và ghi chú quay thêm."""
    out_path = REPO_ROOT / "assets" / folder_slug / "visuals_manifest.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "4.0",
        "folder_slug": folder_slug,
        "priority_order": [
            "1_hatakey_real_assets",
            "2_code_generated_graphics",
            "3_commercial_stock_pexels_pixabay",
            "4_ai_image_metaphor_only_off_by_default",
        ],
        "ai_image_enabled": bool(ai_enabled),
        "recommended_recordings": list(recommended_recordings or []),
        "shots": shot_list,
    }
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_path
