#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Safe URL Marker
Cập nhật thuần cục bộ đúng 1 khóa URL trong output/radar/processed_urls.json
bằng cơ chế Atomic Write (ghi file tạm cùng thư mục rồi os.replace), UTF-8 không BOM.
"""

import argparse
import json
import os
import sys
import tempfile
import urllib.parse
from datetime import datetime
from typing import Any, Dict

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RADAR_DIR = os.path.join(ROOT, "output", "radar")
PROCESSED_PATH = os.path.join(RADAR_DIR, "processed_urls.json")
LATEST_SHORTLIST_PATH = os.path.join(RADAR_DIR, "latest_shortlist.json")
SHORTLIST_PATH = os.path.join(RADAR_DIR, "shortlist.json")
VALID_STATUSES = ("thin", "approved", "skipped")


def norm_url(url: str) -> str:
    """Chuẩn hóa URL để đối chiếu trùng khớp (giữ ?v= cho YouTube, bỏ www và dấu / cuối)."""
    p = urllib.parse.urlparse(url.strip())
    q = urllib.parse.parse_qs(p.query)
    query = urllib.parse.urlencode({"v": q["v"][0]}) if "v" in q else ""
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    return urllib.parse.urlunparse((p.scheme or "https", netloc, p.path.rstrip("/"), "", query, ""))


def load_processed(path: str) -> Dict[str, Any]:
    """Đọc processed_urls.json; tạo dict rỗng nếu file chưa tồn tại."""
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8-sig") as f:
        raw = f.read().strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"File '{path}' không phải JSON object hợp lệ.")
    return data


def lookup_shortlist_title(target_norm: str) -> str:
    """Tìm tiêu đề bài viết trong latest_shortlist.json hoặc shortlist.json nếu có."""
    for candidate_path in (LATEST_SHORTLIST_PATH, SHORTLIST_PATH):
        if not os.path.exists(candidate_path):
            continue
        try:
            with open(candidate_path, "r", encoding="utf-8-sig") as f:
                items = json.load(f)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("url") and norm_url(item["url"]) == target_norm:
                        return str(item.get("title", "")).strip()
        except Exception:
            continue
    return ""


def atomic_write_json(path: str, data: Dict[str, Any]) -> None:
    """Ghi JSON (UTF-8 không BOM) ra file tạm cùng thư mục rồi thay thế bằng os.replace()."""
    parent_dir = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent_dir,
            prefix=".processed_urls.",
            suffix=".tmp",
            delete=False,
            newline="\n",
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(data, tmp_file, ensure_ascii=False, indent=2)
            tmp_file.write("\n")
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def mark_url(
    url: str,
    status: str,
    title: str = "",
    reason: str = "",
    processed_path: str = PROCESSED_PATH,
) -> str:
    """Cập nhật đúng 1 khóa URL trong processed_urls.json và ghi an toàn."""
    clean_url = (url or "").strip()
    if not clean_url:
        raise ValueError("URL không được để trống.")
    if status not in VALID_STATUSES:
        raise ValueError(f"Trạng thái không hợp lệ: {status}. Chỉ nhận: {', '.join(VALID_STATUSES)}")

    data = load_processed(processed_path)
    target_norm = norm_url(clean_url)

    matched_key = None
    if clean_url in data:
        matched_key = clean_url
    else:
        for existing_key in data:
            if isinstance(existing_key, str) and norm_url(existing_key) == target_norm:
                matched_key = existing_key
                break

    key = matched_key or clean_url
    prev = data.get(key) if isinstance(data.get(key), dict) else {}
    resolved_title = (
        title.strip()
        or str(prev.get("title", "")).strip()
        or lookup_shortlist_title(target_norm)
    )

    entry: Dict[str, Any] = {
        "status": status,
        "date": datetime.now().strftime("%Y-%m-%d"),
        "title": resolved_title,
    }
    if reason.strip():
        entry["reason"] = reason.strip()

    data[key] = entry
    atomic_write_json(processed_path, data)
    return key


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Cập nhật an toàn đúng 1 URL vào output/radar/processed_urls.json."
    )
    parser.add_argument("--url", required=True, help="URL cần đánh dấu trạng thái.")
    parser.add_argument(
        "--status",
        required=True,
        choices=VALID_STATUSES,
        help="Trạng thái đánh dấu: thin, approved, hoặc skipped.",
    )
    parser.add_argument("--title", default="", help="Tiêu đề tùy chọn đi kèm URL.")
    parser.add_argument("--reason", default="", help="Lý do tùy chọn đi kèm trạng thái.")
    args = parser.parse_args()

    try:
        key = mark_url(url=args.url, status=args.status, title=args.title, reason=args.reason)
        print(f"[OK] Đã đánh dấu {args.status}: {key}", flush=True)
    except Exception as e:
        print(f"[LỖI] Không thể cập nhật processed_urls.json: {e}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
