"""Bộ tải & cache tư liệu hợp pháp miễn phí thương mại cho Hatakey Video Studio (V5.3).

Hỗ trợ 3 nguồn chính (kiểm tra cache trước khi gọi API, timeout 15s, retry tối đa 2 lần):
1. Iconify API + Simple Icons / Lucide / Tabler (không cần API key):
   python video_studio/asset_fetcher.py icon --query "kicad" --out kicad [--set simple-icons|lucide|tabler]
2. Pixabay API (đọc PIXABAY_API_KEY từ .env, bắt buộc tải cục bộ & cache >= 24h, lọc >= 720px):
   python video_studio/asset_fetcher.py graphic --query "microchip" --type vector --limit 5
   python video_studio/asset_fetcher.py broll --source pixabay --query "circuit board" --limit 3
3. Pexels API (đọc PEXELS_API_KEY từ .env, tải clip MP4 dọc HD/FullHD vào broll/cache/):
   python video_studio/asset_fetcher.py broll --source pexels --query "soldering pcb" --orientation portrait --limit 3
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

try:
    from video_studio.ffmpeg_tools import configure_stdio
except ImportError:
    from ffmpeg_tools import configure_stdio

configure_stdio()

REPO_ROOT = Path(__file__).resolve().parent.parent
VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
ASSETS_DIR = VIDEO_STUDIO_DIR / "assets"
ICONS_DIR = ASSETS_DIR / "icons"
ICON_CATALOG_PATH = ICONS_DIR / "catalog.json"
PIXABAY_CACHE_DIR = ASSETS_DIR / "cache" / "pixabay"
BROLL_CACHE_DIR = ASSETS_DIR / "broll" / "cache"

HTTP_TIMEOUT_SEC = 15.0
MAX_RETRIES = 2
CACHE_TTL_SEC = 24 * 3600
USER_AGENT = "HatakeyVideoStudio/5.3 (+https://hatakey.com.vn)"

ICONIFY_SET_PRIORITY = ("simple-icons", "lucide", "tabler", "mdi", "logos")
ICONIFY_SET_LICENSES = {
    "simple-icons": "CC0-1.0 (Simple Icons via Iconify)",
    "lucide": "ISC (Lucide Icons via Iconify)",
    "tabler": "MIT (Tabler Icons via Iconify)",
    "mdi": "Apache-2.0 (Material Design Icons via Iconify)",
    "logos": "CC0-1.0 (SVG Logos via Iconify)",
}


def load_env_file(env_path: Path | None = None) -> dict[str, str]:
    """Đọc biến môi trường từ file .env cục bộ (không ghi đè os.environ hiện có)."""
    target = env_path or (REPO_ROOT / ".env")
    loaded: dict[str, str] = {}
    if not target.is_file():
        return loaded
    for raw_line in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            loaded[key] = val
            if key not in os.environ:
                os.environ[key] = val
    return loaded


def get_api_key(var_name: str) -> str:
    """Lấy API key từ biến môi trường hoặc file .env."""
    load_env_file()
    return os.environ.get(var_name, "").strip()


def slugify(text: str) -> str:
    """Chuẩn hóa chuỗi thành slug an toàn cho tên file/thư mục."""
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(text or "").strip().lower())
    s = re.sub(r"_+", "_", s).strip("_-")
    return s or "asset"


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def is_cache_fresh(meta_path: Path, ttl_sec: int = CACHE_TTL_SEC) -> tuple[bool, dict[str, Any] | None]:
    """Kiểm tra meta.json còn hạn (>= 24h TTL) và toàn bộ file cục bộ còn tồn tại."""
    if not meta_path.is_file():
        return False, None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return False, None
    fetched_raw = str(meta.get("fetched_at") or "").strip()
    if not fetched_raw:
        return False, None
    try:
        fetched_dt = dt.datetime.fromisoformat(fetched_raw.replace("Z", "+00:00"))
        if fetched_dt.tzinfo is None:
            fetched_dt = fetched_dt.replace(tzinfo=dt.timezone.utc)
        age = (dt.datetime.now(dt.timezone.utc) - fetched_dt).total_seconds()
    except Exception:
        return False, None
    if age > ttl_sec:
        return False, None
    items = meta.get("items") or []
    if not isinstance(items, list) or not items:
        return False, None
    for it in items:
        lp = Path(str(it.get("local_path") or ""))
        if not lp.is_absolute():
            lp = REPO_ROOT / lp
        if not lp.is_file() or lp.stat().st_size == 0:
            return False, None
    return True, meta


def http_get_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT_SEC,
    max_retries: int = MAX_RETRIES,
) -> bytes:
    """Tải bytes qua HTTP với timeout 15s và retry tối đa 2 lần."""
    req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (400, 401, 403, 404):
                raise
        except Exception as exc:
            last_exc = exc
        if attempt < max_retries:
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Gọi HTTP thất bại sau {max_retries + 1} lần ({url}): {last_exc}")


def http_get_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT_SEC,
    max_retries: int = MAX_RETRIES,
) -> dict[str, Any]:
    raw = http_get_bytes(url, headers=headers, timeout=timeout, max_retries=max_retries)
    return json.loads(raw.decode("utf-8"))


# ==============================================================================
# NGUỒN 1: ICONIFY API + SIMPLE ICONS / LUCIDE / TABLER (KHÔNG CẦN API KEY)
# ==============================================================================


def _load_icon_catalog_doc() -> dict[str, Any]:
    if ICON_CATALOG_PATH.is_file():
        doc = json.loads(ICON_CATALOG_PATH.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("icons"), dict):
            return doc
    return {
        "schema_version": "5.3",
        "description": (
            "Kho logo thương hiệu và biểu tượng kỹ thuật dùng chung cho Hatakey Video Studio (V5.3). "
            "Director tra cứu tên icon hợp lệ tại đây hoặc tải thêm bằng asset_fetcher.py icon."
        ),
        "icons": {},
    }


def _save_icon_catalog_doc(doc: dict[str, Any]) -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    ICON_CATALOG_PATH.write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _rank_iconify_candidates(
    icons: list[str],
    query: str,
    preferred_set: str | None = None,
) -> list[str]:
    q_norm = re.sub(r"[^a-z0-9]", "", query.lower())

    def score(full_id: str) -> tuple[int, int, int, str]:
        if ":" not in full_id:
            return (99, 99, 99, full_id)
        prefix, name = full_id.split(":", 1)
        n_norm = re.sub(r"[^a-z0-9]", "", name.lower())
        if preferred_set:
            set_rank = 0 if prefix == preferred_set else (
                1 + ICONIFY_SET_PRIORITY.index(prefix) if prefix in ICONIFY_SET_PRIORITY else 50
            )
        else:
            set_rank = ICONIFY_SET_PRIORITY.index(prefix) if prefix in ICONIFY_SET_PRIORITY else 50
        if n_norm == q_norm:
            match_rank = 0
        elif n_norm.startswith(q_norm) or q_norm in n_norm:
            match_rank = 1
        else:
            match_rank = 2
        return (set_rank, match_rank, len(name), full_id)

    return sorted(icons, key=score)


def fetch_iconify_icon(
    query: str,
    out_slug: str,
    icon_set: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Tìm & tải icon SVG sạch từ Iconify API (ưu tiên simple-icons / lucide / tabler) và cập nhật catalog.json."""
    slug = slugify(out_slug)
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = ICONS_DIR / f"{slug}.svg"
    rel_path = f"video_studio/assets/icons/{slug}.svg"

    catalog_doc = _load_icon_catalog_doc()
    existing_entry = catalog_doc["icons"].get(slug) if isinstance(catalog_doc["icons"].get(slug), dict) else {}

    # Kiểm tra cache cục bộ trước khi gọi API
    if (
        not force
        and out_path.is_file()
        and out_path.stat().st_size > 60
        and str(existing_entry.get("source_url") or "").startswith("https://api.iconify.design/")
    ):
        return {
            "status": "cached",
            "slug": slug,
            "path": rel_path,
            "source_url": existing_entry["source_url"],
            "license": existing_entry.get("license", ""),
        }

    # Tìm trên Iconify Search API
    q_enc = urllib.parse.quote(query.strip())
    candidates: list[str] = []
    if icon_set:
        search_url = f"https://api.iconify.design/search?query={q_enc}&prefix={urllib.parse.quote(icon_set)}&limit=12"
        data = http_get_json(search_url)
        candidates = list(data.get("icons") or [])

    if not candidates:
        search_url = f"https://api.iconify.design/search?query={q_enc}&limit=32"
        data = http_get_json(search_url)
        candidates = list(data.get("icons") or [])

    if not candidates:
        raise RuntimeError(f"Không tìm thấy icon nào trên Iconify cho từ khóa '{query}'.")

    ranked = _rank_iconify_candidates(candidates, query=query, preferred_set=icon_set)
    chosen = ranked[0]
    prefix, icon_name = chosen.split(":", 1)

    # Giữ màu nhận diện gốc (nếu đã có trong catalog) hoặc màu cyan sáng cho icon kỹ thuật trên nền tối
    default_color = str(
        existing_entry.get("brand_color")
        or ("#FFFFFF" if prefix == "simple-icons" else "#00E5FF")
    )
    svg_url = f"https://api.iconify.design/{prefix}/{icon_name}.svg?width=256&height=256"
    svg_bytes = http_get_bytes(svg_url)
    svg_text = svg_bytes.decode("utf-8", errors="replace").strip()
    if "<svg" not in svg_text.lower() or "</svg>" not in svg_text.lower() or len(svg_text) < 60:
        raise RuntimeError(f"File SVG trả về từ {svg_url} không hợp lệ.")

    # Tránh currentColor hiển thị thành màu đen khi nhúng qua thẻ <img> trên nền tối Hatakey
    if "currentColor" in svg_text:
        svg_text = svg_text.replace("currentColor", default_color)

    out_path.write_text(svg_text + "\n", encoding="utf-8")

    is_brand = prefix in ("simple-icons", "logos")
    lic = ICONIFY_SET_LICENSES.get(prefix, f"Open Source ({prefix} via Iconify)")
    label_val = str(existing_entry.get("label") or query.strip().title())
    bg_val = str(existing_entry.get("bg_color") or ("#131D2E" if is_brand else "#0B1B30"))

    updated_entry = {
        **existing_entry,
        "name": slug,
        "file": f"{slug}.svg",
        "path": rel_path,
        "category": str(existing_entry.get("category") or ("brand" if is_brand else "tech")),
        "label": label_val,
        "brand_color": default_color,
        "bg_color": bg_val,
        "status": "official_svg" if is_brand else "tech_svg",
        "source": f"iconify ({chosen})",
        "source_url": svg_url,
        "license": lic,
        "fetched_at": utc_now_iso(),
    }
    catalog_doc["schema_version"] = "5.3"
    catalog_doc["icons"][slug] = updated_entry
    _save_icon_catalog_doc(catalog_doc)

    return {
        "status": "downloaded",
        "slug": slug,
        "chosen": chosen,
        "path": rel_path,
        "source_url": svg_url,
        "license": lic,
        "bytes": out_path.stat().st_size,
    }


# ==============================================================================
# NGUỒN 2: PIXABAY API (GRAPHIC / ILLUSTRATION / VECTOR / PHOTO & VIDEO)
# ==============================================================================


def _print_missing_key_guide(provider: str, env_var: str, docs_url: str) -> None:
    print(f"[THÔNG BÁO] Chưa cấu hình {env_var} trong file .env (nguồn {provider}).")
    print(f"  1. Đăng ký API key miễn phí tại: {docs_url}")
    print(f"  2. Tạo/mở file .env ở thư mục gốc (tham khảo .env.example) và thêm dòng:")
    print(f"     {env_var}=<api_key_cua_ban>")
    print("  3. Chạy lại lệnh này; mọi file tải về sẽ được cache cục bộ tối thiểu 24h.")


def fetch_pixabay_graphics(
    query: str,
    asset_type: str = "vector",
    limit: int = 5,
    force: bool = False,
) -> dict[str, Any]:
    """Tải graphic/illustration/vector/photo từ Pixabay API về cache cục bộ (>= 24h, lọc >= 720px)."""
    q_slug = slugify(query)
    t_norm = asset_type.strip().lower()
    if t_norm not in ("illustration", "vector", "photo"):
        raise ValueError(f"--type không hợp lệ ('{asset_type}'). Chọn: illustration | vector | photo.")

    cache_bucket = PIXABAY_CACHE_DIR / f"{t_norm}_{q_slug}"
    meta_path = cache_bucket / "meta.json"

    if not force:
        fresh, cached_meta = is_cache_fresh(meta_path, ttl_sec=CACHE_TTL_SEC)
        if fresh and cached_meta is not None:
            return {"status": "cached", "cache_dir": str(cache_bucket), "meta": cached_meta}

    api_key = get_api_key("PIXABAY_API_KEY")
    if not api_key:
        _print_missing_key_guide("Pixabay", "PIXABAY_API_KEY", "https://pixabay.com/api/docs/")
        return {"status": "missing_api_key", "env_var": "PIXABAY_API_KEY"}

    per_page = max(10, min(50, limit * 3))
    params = urllib.parse.urlencode(
        {
            "key": api_key,
            "q": query.strip(),
            "image_type": t_norm,
            "min_width": 720,
            "min_height": 720,
            "safesearch": "true",
            "per_page": per_page,
        }
    )
    data = http_get_json(f"https://pixabay.com/api/?{params}")
    hits = data.get("hits") or []

    cache_bucket.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    now_iso = utc_now_iso()

    for hit in hits:
        if len(items) >= limit:
            break
        w = int(hit.get("imageWidth") or hit.get("webformatWidth") or 0)
        h = int(hit.get("imageHeight") or hit.get("webformatHeight") or 0)
        if max(w, h) < 720:
            continue
        dl_url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
        if not dl_url:
            continue
        ext = Path(urllib.parse.urlparse(dl_url).path).suffix.lower() or ".png"
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
            ext = ".png"
        hit_id = hit.get("id", len(items) + 1)
        fname = f"pixabay_{t_norm}_{hit_id}{ext}"
        local_file = cache_bucket / fname
        blob = http_get_bytes(dl_url)
        local_file.write_bytes(blob)

        items.append(
            {
                "id": hit_id,
                "file": fname,
                "local_path": local_file.relative_to(REPO_ROOT).as_posix(),
                "source_url": str(hit.get("pageURL") or dl_url),
                "author": str(hit.get("user") or "Pixabay Contributor"),
                "license": "Pixabay Content License (Commercial Free)",
                "width": w,
                "height": h,
                "fetched_at": now_iso,
            }
        )

    meta = {
        "provider": "pixabay",
        "query": query.strip(),
        "type": t_norm,
        "ttl_hours": 24,
        "fetched_at": now_iso,
        "count": len(items),
        "items": items,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "downloaded", "cache_dir": str(cache_bucket), "meta": meta}


def fetch_pixabay_broll(
    query: str,
    limit: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Tải video B-roll từ Pixabay Videos API về cache cục bộ (>= 24h, lọc >= 720px)."""
    q_slug = slugify(query)
    cache_bucket = PIXABAY_CACHE_DIR / f"video_{q_slug}"
    meta_path = cache_bucket / "meta.json"

    if not force:
        fresh, cached_meta = is_cache_fresh(meta_path, ttl_sec=CACHE_TTL_SEC)
        if fresh and cached_meta is not None:
            return {"status": "cached", "cache_dir": str(cache_bucket), "meta": cached_meta}

    api_key = get_api_key("PIXABAY_API_KEY")
    if not api_key:
        _print_missing_key_guide("Pixabay", "PIXABAY_API_KEY", "https://pixabay.com/api/docs/")
        return {"status": "missing_api_key", "env_var": "PIXABAY_API_KEY"}

    per_page = max(10, min(30, limit * 3))
    params = urllib.parse.urlencode(
        {
            "key": api_key,
            "q": query.strip(),
            "safesearch": "true",
            "per_page": per_page,
        }
    )
    data = http_get_json(f"https://pixabay.com/api/videos/?{params}")
    hits = data.get("hits") or []

    cache_bucket.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    now_iso = utc_now_iso()

    for hit in hits:
        if len(items) >= limit:
            break
        videos_map = hit.get("videos") or {}
        chosen_v = None
        for tier in ("medium", "large", "small"):
            cand = videos_map.get(tier)
            if isinstance(cand, dict) and cand.get("url"):
                cw = int(cand.get("width") or 0)
                ch = int(cand.get("height") or 0)
                if max(cw, ch) >= 720:
                    chosen_v = cand
                    break
        if not chosen_v:
            continue
        hit_id = hit.get("id", len(items) + 1)
        fname = f"pixabay_video_{hit_id}.mp4"
        local_file = cache_bucket / fname
        blob = http_get_bytes(str(chosen_v["url"]))
        local_file.write_bytes(blob)

        items.append(
            {
                "id": hit_id,
                "file": fname,
                "local_path": local_file.relative_to(REPO_ROOT).as_posix(),
                "source_url": str(hit.get("pageURL") or chosen_v["url"]),
                "author": str(hit.get("user") or "Pixabay Contributor"),
                "license": "Pixabay Content License (Commercial Free)",
                "duration_s": float(hit.get("duration") or 0.0),
                "width": int(chosen_v.get("width") or 0),
                "height": int(chosen_v.get("height") or 0),
                "fetched_at": now_iso,
            }
        )

    meta = {
        "provider": "pixabay",
        "query": query.strip(),
        "type": "video",
        "ttl_hours": 24,
        "fetched_at": now_iso,
        "count": len(items),
        "items": items,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "downloaded", "cache_dir": str(cache_bucket), "meta": meta}


# ==============================================================================
# NGUỒN 3: PEXELS API (VIDEO B-ROLL DỌC 9:16 HD/FULLHD)
# ==============================================================================


def fetch_pexels_broll(
    query: str,
    orientation: str = "portrait",
    limit: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Tải clip MP4 dọc HD/FullHD từ Pexels API về video_studio/assets/broll/cache/ kèm meta.json."""
    q_slug = slugify(query)
    ori = orientation.strip().lower()
    if ori not in ("portrait", "landscape", "square"):
        raise ValueError(f"--orientation không hợp lệ ('{orientation}'). Chọn: portrait | landscape | square.")

    cache_bucket = BROLL_CACHE_DIR / f"pexels_{ori}_{q_slug}"
    meta_path = cache_bucket / "meta.json"

    if not force:
        fresh, cached_meta = is_cache_fresh(meta_path, ttl_sec=CACHE_TTL_SEC)
        if fresh and cached_meta is not None:
            return {"status": "cached", "cache_dir": str(cache_bucket), "meta": cached_meta}

    api_key = get_api_key("PEXELS_API_KEY")
    if not api_key:
        _print_missing_key_guide("Pexels", "PEXELS_API_KEY", "https://www.pexels.com/api/")
        return {"status": "missing_api_key", "env_var": "PEXELS_API_KEY"}

    per_page = max(10, min(30, limit * 3))
    params = urllib.parse.urlencode(
        {
            "query": query.strip(),
            "orientation": ori,
            "per_page": per_page,
        }
    )
    data = http_get_json(
        f"https://api.pexels.com/videos/search?{params}",
        headers={"Authorization": api_key},
    )
    videos = data.get("videos") or []

    cache_bucket.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    now_iso = utc_now_iso()

    for vid in videos:
        if len(items) >= limit:
            break
        vfiles = [
            vf for vf in (vid.get("video_files") or [])
            if str(vf.get("file_type") or "").lower() == "video/mp4" and vf.get("link")
        ]
        if not vfiles:
            continue

        # Ưu tiên clip dọc HD/FullHD (1080x1920 hoặc 720x1280), tránh 4K quá nặng
        def vf_rank(vf: dict[str, Any]) -> tuple[int, int, int]:
            w = int(vf.get("width") or 0)
            h = int(vf.get("height") or 0)
            is_hd = 0 if (720 <= min(w, h) <= 1200 and max(w, h) >= 1280) else (1 if max(w, h) >= 720 else 2)
            ori_ok = 0 if (ori != "portrait" or h > w) else 1
            return (ori_ok, is_hd, abs(max(w, h) - 1920))

        vfiles.sort(key=vf_rank)
        best = vfiles[0]
        bw = int(best.get("width") or 0)
        bh = int(best.get("height") or 0)
        if max(bw, bh) < 720:
            continue

        vid_id = vid.get("id", len(items) + 1)
        fname = f"pexels_{ori}_{vid_id}.mp4"
        local_file = cache_bucket / fname
        blob = http_get_bytes(str(best["link"]))
        local_file.write_bytes(blob)

        user_obj = vid.get("user") if isinstance(vid.get("user"), dict) else {}
        items.append(
            {
                "id": vid_id,
                "file": fname,
                "local_path": local_file.relative_to(REPO_ROOT).as_posix(),
                "source_url": str(vid.get("url") or best["link"]),
                "author": str(user_obj.get("name") or "Pexels Creator"),
                "license": "Pexels License (Commercial Free)",
                "duration_s": float(vid.get("duration") or 0.0),
                "width": bw,
                "height": bh,
                "fetched_at": now_iso,
            }
        )

    meta = {
        "provider": "pexels",
        "query": query.strip(),
        "orientation": ori,
        "ttl_hours": 24,
        "fetched_at": now_iso,
        "count": len(items),
        "items": items,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "downloaded", "cache_dir": str(cache_bucket), "meta": meta}


# ==============================================================================
# CLI ENTRYPOINT
# ==============================================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hatakey Video Studio V5.3 — Tải & cache tư liệu hợp pháp (Iconify, Pixabay, Pexels)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_icon = sub.add_parser("icon", help="Tìm & tải logo thương hiệu / icon SVG từ Iconify API")
    p_icon.add_argument("--query", required=True, help="Từ khóa tìm kiếm (vd: kicad, claude, microchip)")
    p_icon.add_argument("--out", required=True, dest="out_slug", help="Slug tên file lưu trong assets/icons/")
    p_icon.add_argument(
        "--set",
        default=None,
        dest="icon_set",
        choices=("simple-icons", "lucide", "tabler"),
        help="Ưu tiên bộ icon cụ thể (mặc định tự ưu tiên simple-icons -> lucide -> tabler)",
    )
    p_icon.add_argument("--force", action="store_true", help="Bỏ qua cache cục bộ và tải lại")

    p_gfx = sub.add_parser("graphic", help="Tìm & tải graphic/illustration/vector/photo từ Pixabay API")
    p_gfx.add_argument("--query", required=True, help="Từ khóa tìm kiếm")
    p_gfx.add_argument(
        "--type",
        default="vector",
        dest="asset_type",
        choices=("illustration", "vector", "photo"),
        help="Loại hình ảnh Pixabay",
    )
    p_gfx.add_argument("--limit", type=int, default=5, help="Số lượng file tối đa")
    p_gfx.add_argument("--force", action="store_true", help="Bỏ qua cache 24h và tải lại")

    p_broll = sub.add_parser("broll", help="Tìm & tải video B-roll dọc từ Pexels hoặc Pixabay")
    p_broll.add_argument("--source", required=True, choices=("pexels", "pixabay"), help="Nguồn video")
    p_broll.add_argument("--query", required=True, help="Từ khóa tìm kiếm")
    p_broll.add_argument(
        "--orientation",
        default="portrait",
        choices=("portrait", "landscape", "square"),
        help="Khung hình mục tiêu (mặc định: portrait 9:16)",
    )
    p_broll.add_argument("--limit", type=int, default=3, help="Số lượng clip tối đa")
    p_broll.add_argument("--force", action="store_true", help="Bỏ qua cache 24h và tải lại")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "icon":
            res = fetch_iconify_icon(
                query=args.query,
                out_slug=args.out_slug,
                icon_set=args.icon_set,
                force=args.force,
            )
            print(f"[ICON:{res['status'].upper()}] {res['path']}")
            print(f"  source_url : {res['source_url']}")
            print(f"  license    : {res['license']}")
            return 0

        if args.command == "graphic":
            res = fetch_pixabay_graphics(
                query=args.query,
                asset_type=args.asset_type,
                limit=max(1, args.limit),
                force=args.force,
            )
            if res["status"] == "missing_api_key":
                return 0
            meta = res["meta"]
            print(f"[GRAPHIC:{res['status'].upper()}] {meta['count']} file trong {res['cache_dir']}")
            for it in meta["items"]:
                print(f"  - {it['local_path']} ({it['width']}x{it['height']}) | {it['author']} | {it['source_url']}")
            return 0

        if args.command == "broll":
            if args.source == "pexels":
                res = fetch_pexels_broll(
                    query=args.query,
                    orientation=args.orientation,
                    limit=max(1, args.limit),
                    force=args.force,
                )
            else:
                res = fetch_pixabay_broll(
                    query=args.query,
                    limit=max(1, args.limit),
                    force=args.force,
                )
            if res["status"] == "missing_api_key":
                return 0
            meta = res["meta"]
            print(f"[BROLL:{res['status'].upper()}] {meta['count']} clip trong {res['cache_dir']}")
            for it in meta["items"]:
                print(
                    f"  - {it['local_path']} ({it['width']}x{it['height']}, {it['duration_s']}s) "
                    f"| {it['author']} | {it['source_url']}"
                )
            return 0
    except Exception as exc:
        print(f"[LỖI] asset_fetcher thất bại: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
