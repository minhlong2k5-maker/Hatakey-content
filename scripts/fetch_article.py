#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Content Fetcher (v2 - tích hợp Quality Gate & Tự mở rộng 1 link dự án gốc)
Cơ chế tải 3 lớp dự phòng (Fallback) có timeout rõ ràng:
- Tầng 1: cloudscraper / requests.Session với Header Chrome thật.
- Tầng 2: Jina Reader API (https://r.jina.ai/<url>) cho các trang SPA / JavaScript (như jlcpcb.com/blog, hackster.io).
- Tầng 3: Offline fallback đọc từ assets/<slug>/manual_input.txt.

Quality Gate đầu vào (mặc định cho kênh Web):
- Tối thiểu >= 450 từ nội dung kỹ thuật và >= 2 ảnh hợp lệ (không tính thumbnail video gợi ý).
- Nếu bài gốc mỏng (< 450 từ), tự ghi nhận THIN_SOURCE và thử quét thêm 1 link dự án gốc
  (GitHub / Hackster project / Hackaday.io / Blog tác giả) có trong bài.
- Xuất kết quả kiểm tra (word_count, valid_image_count, quality_check, quality_pass, reason)
  cùng danh sách ảnh sạch PNG vào assets/<slug>/manifest.json.
"""

import os
import re
import sys
import json
import time
import urllib.parse
from io import BytesIO
import argparse
from typing import Dict, List, Tuple, Optional

import requests
from bs4 import BeautifulSoup
from PIL import Image

try:
    import cloudscraper
    HAS_CLOUDSCRAPER = True
except ImportError:
    HAS_CLOUDSCRAPER = False

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    HAS_YT_TRANSCRIPT = True
except ImportError:
    HAS_YT_TRANSCRIPT = False

# Ưu tiên ngôn ngữ transcript (bản gốc tiếng Anh trước, tiếng Việt sau)
YT_LANG_PREF = ["en", "en-US", "en-GB", "vi"]

# Ngưỡng Quality Gate theo kênh: (số từ kỹ thuật tối thiểu, số ảnh hợp lệ tối thiểu)
QUALITY_THRESHOLDS = {
    "web": (450, 2),
    "fb": (200, 1),
    "video": (150, 0),
}
MAX_IMAGES = 25

# Khối thường nằm TRONG <article>/<main> nhưng không phải nội dung bài (bài liên quan, chia sẻ, bình luận...)
NON_CONTENT_RE = re.compile(
    r'related|sidebar|widget|share|social|comment|newsletter|subscribe|author-box|'
    r'breadcrumb|recommend|promo|advert|\bads?\b|popular|trending|next-post|prev-post',
    re.I,
)

# Domain KHÔNG phải link dự án kỹ thuật gốc khi mở rộng bài mỏng
EXCLUDED_PROJECT_DOMAINS = {
    "twitter.com", "x.com", "facebook.com", "fb.com", "instagram.com", "linkedin.com",
    "reddit.com", "youtube.com", "youtu.be", "vimeo.com", "tiktok.com", "pinterest.com",
    "threads.net", "mastodon.social", "bsky.app", "discord.gg", "discord.com", "t.me",
    "amazon.com", "amzn.to", "aliexpress.com", "ebay.com", "banggood.com", "temu.com",
    "jlcpcb.com", "pcbway.com", "nextpcb.com", "seeedstudio.com", "digikey.com", "mouser.com",
    "lcsc.com", "farnell.com", "element14.com", "arrow.com", "newark.com", "adafruit.com",
    "sparkfun.com", "crowdsupply.com", "kickstarter.com", "indiegogo.com", "patreon.com",
    "ko-fi.com", "buymeacoffee.com", "paypal.com", "gofundme.com", "wikipedia.org",
    "en.wikipedia.org", "archive.org", "web.archive.org", "creativecommons.org",
    "google.com", "docs.google.com", "drive.google.com", "play.google.com", "apple.com",
    "apps.apple.com", "microsoft.com", "mailto", "javascript", "gravatar.com",
    "hackaday.com", "cnx-software.com", "tomshardware.com", "theverge.com", "techcrunch.com",
    "arstechnica.com", "wired.com", "engadget.com", "gizmodo.com", "ieee.org",
}

PROJECT_ANCHOR_KEYWORDS = (
    "github", "gitlab", "repo", "repository", "source", "code", "project", "write-up",
    "writeup", "blog", "guide", "tutorial", "documentation", "docs", "schematic", "pcb",
    "build", "details", "page", "post", "website", "readme", "maker", "creator",
    "hackster", "hackaday.io", "instructables", "here", "full", "design", "hardware",
)

# Từ khóa loại trừ ảnh không phải ảnh kỹ thuật trong bài (bao gồm thumbnail video gợi ý)
IMAGE_EXCLUDE_PATTERNS = [
    "avatar", "author", "/users/", "profile", "logo", "icon", "badge", "sponsor", "share",
    "facebook", "twitter", "linkedin", "1x1", "footer", "header", "gravatar", "shields.io",
    "badgen.net", "codecov.io", "coveralls.io", "doubleclick", "googlesyndication",
    "pixel", "tracker", "emoji", "smilies", "s.w.org", "wp-content/themes", "wp-includes",
    "newsletter", "banner-ad", "promo", "widget", "play-button", "play_button",
    "video-thumb", "video_thumb", "thumb_video", "vimeocdn.com",
    "star-history", "komarev.com", "/workflows/",
]

VIDEO_THUMB_PATTERNS = [
    "i.ytimg.com", "img.youtube.com", "ytimg.com", "vimeocdn.com",
    "maxresdefault.jpg", "sddefault.jpg", "hqdefault.jpg", "mqdefault.jpg", "default.jpg",
]


def extract_youtube_id(url: str) -> Optional[str]:
    """Trả về video ID nếu URL là YouTube (watch, youtu.be, shorts, embed, live), ngược lại None."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.netloc or "").lower()
    if host.startswith("www.") or host.startswith("m."):
        host = host.split(".", 1)[1]
    vid = None
    if host == "youtu.be":
        vid = parsed.path.strip("/").split("/")[0]
    elif host.endswith("youtube.com") or host == "youtube-nocookie.com":
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs:
            vid = qs["v"][0]
        else:
            m = re.match(r"^/(?:shorts|embed|live|v)/([^/?#]+)", parsed.path)
            if m:
                vid = m.group(1)
    if vid and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return vid
    return None


def _fmt_ts(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def make_slug(text: str) -> str:
    """Tạo slug an toàn không dấu."""
    text = text.lower().strip()
    patterns = {
        '[àáạảãâầấậẩẫăằắặẳẵ]': 'a',
        '[èéẹẻẽêềếệểễ]': 'e',
        '[ìíịỉĩ]': 'i',
        '[òóọỏõôồốộổỗơờớợởỡ]': 'o',
        '[ùúụủũưừứựửữ]': 'u',
        '[ỳýỵỷỹ]': 'y',
        'đ': 'd',
    }
    for regex, repl in patterns.items():
        text = re.sub(regex, repl, text)
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    text = re.sub(r'[\s_-]+', '-', text)
    return text.strip('-')[:70]


def extract_slug_from_url(url: str) -> str:
    """Rút slug từ URL nếu người dùng không truyền tham số --slug."""
    path = urllib.parse.urlparse(url).path.strip('/')
    parts = path.split('/')
    if parts:
        last_part = parts[-1]
        last_part = re.sub(r'\.(html|htm|php|aspx)$', '', last_part)
        clean = make_slug(last_part)
        if clean and len(clean) > 3:
            return clean
    return f"article-{int(time.time())}"


def clean_inline_text(text: str) -> str:
    """Làm sạch khoảng trắng khi trích text HTML để không bị dính từ quanh thẻ <a>/<code>."""
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"\s+([,.;:!?)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return text


def count_technical_words(markdown_text: str) -> int:
    """
    Đếm số từ nội dung kỹ thuật thực tế trong raw_article.md:
    - Bỏ dòng metadata đầu file (URL:, Title:, URL Source:, Published Time:, Markdown Content:...)
    - Bỏ cú pháp ảnh markdown ![alt](url) và các URL trần
    - Giữ phần nhãn chữ của liên kết [label](url) -> label
    """
    if not markdown_text:
        return 0
    lines = []
    meta_re = re.compile(
        r"^(?:URL|URL Source|Source-Type|Title|Published Time|Channel|Transcript-Language|Markdown Content)\s*:",
        re.I,
    )
    for line in markdown_text.splitlines():
        s = line.strip()
        if not s or meta_re.match(s):
            continue
        if re.fullmatch(r"[-=*_`~#\s]+", s):
            continue
        # Bỏ dòng tiêu đề chèn nội bộ của trình mở rộng
        if s.startswith("## NGUỒN DỰ ÁN GỐC BỔ SUNG"):
            continue
        lines.append(s)

    body = "\n".join(lines)
    # Bỏ ảnh markdown ![alt](url)
    body = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", body)
    # Giữ text trong [text](url)
    body = re.sub(r"\[([^\]]+)\]\((?:https?://|/)[^)]+\)", r"\1", body)
    # Bỏ URL trần
    body = re.sub(r"https?://\S+", " ", body)
    # Đếm từ thực tế (chữ cái/số tiếng Anh & tiếng Việt)
    tokens = re.findall(r"[0-9A-Za-zÀ-ỹ]+(?:['’-][0-9A-Za-zÀ-ỹ]+)*", body)
    return len(tokens)


def normalize_host(url: str) -> str:
    host = (urllib.parse.urlparse(url).netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def is_video_thumbnail_url(url: str) -> bool:
    low = (url or "").lower()
    return any(p in low for p in VIDEO_THUMB_PATTERNS)


def is_valid_project_candidate(href: str, source_url: str) -> Tuple[bool, int]:
    """
    Kiểm tra URL có phải ứng viên link dự án gốc (GitHub / Hackster project / Hackaday.io / Blog tác giả)
    hay không và chấm điểm ưu tiên. Trả về (is_valid, score).
    """
    if not href or not href.startswith(("http://", "https://")):
        return False, 0

    parsed = urllib.parse.urlparse(href)
    host = normalize_host(href)
    src_host = normalize_host(source_url)
    path = (parsed.path or "").rstrip("/")
    low_href = href.lower()

    # Bỏ file media/nhị phân/feed
    if re.search(r"\.(png|jpe?g|gif|webp|svg|ico|mp4|mov|webm|mp3|wav|zip|tar|gz|7z|stl|step|pdf|xml|rss)(\?|$)", low_href):
        return False, 0

    # Bỏ cùng đúng trang hiện tại
    if host == src_host and path == (urllib.parse.urlparse(source_url).path or "").rstrip("/"):
        return False, 0

    # Bỏ domain mạng xã hội / thương mại / xưởng ngoài / tin tức tổng hợp
    for ex in EXCLUDED_PROJECT_DOMAINS:
        if host == ex or host.endswith("." + ex):
            return False, 0

    # 1) GitHub / GitLab / Codeberg repo
    if host in ("github.com", "gitlab.com", "codeberg.org"):
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2:
            return False, 0
        bad_first = {"topics", "explore", "marketplace", "sponsors", "login", "signup", "features", "pricing", "about", "orgs", "settings"}
        bad_third = {"issues", "pulls", "stargazers", "forks", "watchers", "actions", "security", "insights", "releases", "commits"}
        if parts[0].lower() in bad_first:
            return False, 0
        if len(parts) >= 3 and parts[2].lower() in bad_third:
            return False, 0
        return True, 60

    # 2) Hackster project page (khác với hackster.io/news/...)
    if host == "hackster.io":
        parts = [p for p in path.split("/") if p]
        blocked_prefix = {
            "news", "channels", "contests", "videos", "users", "products", "platforms",
            "categories", "projects", "workshops", "about", "terms", "privacy", "signin", "signup",
        }
        blocked_second = {"projects", "following", "followers", "tools", "bookmarks", "about", "activity"}
        if len(parts) >= 2 and parts[0].lower() not in blocked_prefix and parts[1].lower() not in blocked_second:
            return True, 55
        return False, 0

    # 3) Hackaday.io project page hoặc Instructables / Printables
    if host == "hackaday.io":
        if re.match(r"^/project/\d+", path):
            return True, 55
        return False, 0
    if host in ("instructables.com", "printables.com", "thingiverse.com"):
        if len([p for p in path.split("/") if p]) >= 1:
            return True, 45
        return False, 0

    # Bỏ các link nội bộ dạng tag/category/author/news cùng site nguồn
    if host == src_host:
        if re.search(r"/(tag|tags|category|categories|author|page|news|search|privacy|terms|about|contact)/?", path, re.I):
            return False, 0
        return False, 0

    # 4) Blog / trang cá nhân kỹ thuật bên ngoài
    if re.search(r"/(privacy|terms|cookie|login|signup|register|cart|checkout|donate|subscribe|advertise)\b", path, re.I):
        return False, 0

    return True, 20


class ArticleFetcher:
    def __init__(
        self,
        url: str,
        slug: str,
        assets_root: str = "assets",
        channel: str = "web",
        min_words: Optional[int] = None,
        min_images: Optional[int] = None,
    ):
        self.url = url
        self.slug = slug
        self.slug_dir = os.path.join(assets_root, slug)
        os.makedirs(self.slug_dir, exist_ok=True)
        self.channel = channel if channel in QUALITY_THRESHOLDS else "web"
        default_w, default_i = QUALITY_THRESHOLDS[self.channel]
        self.min_words = default_w if min_words is None else min_words
        self.min_images = default_i if min_images is None else min_images
        self.browser_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "vi,en-US;q=0.9,en;q=0.8",
            "Referer": "https://www.google.com/",
        }

    def fetch(self) -> Dict:
        """Thực hiện tải bài viết với quy trình 3 tầng fallback + Quality Gate + mở rộng 1 link gốc."""
        print(f"[*] Bắt đầu thu thập bài viết cho slug: '{self.slug}' (kênh: {self.channel})", flush=True)
        print(f"[*] URL nguồn: {self.url}", flush=True)

        content_data = None
        youtube_id = extract_youtube_id(self.url)

        if youtube_id:
            print(f"\n--- [YOUTUBE] Lấy transcript cho video ID: {youtube_id} ---", flush=True)
            try:
                content_data = self._fetch_youtube(youtube_id)
            except Exception as e:
                print(f"[-] [YOUTUBE LỖI]: {e}", flush=True)
                content_data = None
            if not content_data:
                print("\n--- [TẦNG 3] Kiểm tra file dự phòng ngoại tuyến manual_input.txt ---", flush=True)
                content_data = self._fetch_tier3()
            if not content_data:
                raise RuntimeError(
                    f"Không lấy được transcript YouTube cho video {youtube_id}.\n"
                    f"Gợi ý: Dán transcript / ghi chú PDF vào {os.path.join(self.slug_dir, 'manual_input.txt')} và chạy lại."
                )
            return self._save_outputs(content_data)

        # --- Thu thập URL bài chính (Tầng 1 -> Tầng 2 -> Tầng 3) ---
        content_data = self._fetch_webpage(self.url, label="BÀI CHÍNH")

        if not content_data:
            print("\n--- [TẦNG 3] Kiểm tra file dự phòng ngoại tuyến manual_input.txt ---", flush=True)
            content_data = self._fetch_tier3()

        if not content_data:
            raise RuntimeError(
                f"Không thể thu thập nội dung từ cả 3 tầng cho URL: {self.url}.\n"
                f"Gợi ý: Dán nội dung bài gốc vào file: {os.path.join(self.slug_dir, 'manual_input.txt')} và chạy lại."
            )

        # --- Kiểm tra độ dày sơ bộ: nếu bài gốc quá mỏng (< min_words) -> thử mở rộng 1 link dự án gốc ---
        orig_word_count = count_technical_words(content_data["markdown"])
        content_data["original_word_count"] = orig_word_count
        content_data["expanded_from_url"] = ""

        if orig_word_count < self.min_words and not content_data.get("local_images"):
            print(
                f"\n[!] [QUALITY GATE] Nguồn gốc quá mỏng ({orig_word_count} từ < {self.min_words}) "
                f"-> Ghi nhận sơ bộ THIN_SOURCE, tìm 1 link dự án gốc (GitHub/Blog/Project) để mở rộng...",
                flush=True,
            )
            proj_url = self._pick_primary_project_link(content_data.get("links", []), self.url)
            if proj_url:
                print(f"[*] Tìm thấy link dự án gốc ưu tiên: {proj_url}", flush=True)
                extra = self._fetch_expanded_source(proj_url)
                if extra and extra.get("markdown"):
                    extra_words = count_technical_words(extra["markdown"])
                    extra_imgs = extra.get("images", [])
                    print(
                        f"[+] [MỞ RỘNG THÀNH CÔNG] Thu thêm {extra_words} từ và {len(extra_imgs)} ứng viên ảnh từ: {proj_url}",
                        flush=True,
                    )
                    content_data["markdown"] = (
                        content_data["markdown"].rstrip()
                        + f"\n\n---\n\n## NGUỒN DỰ ÁN GỐC BỔ SUNG\n\nURL: {proj_url}\n\n"
                        + extra["markdown"].strip()
                        + "\n"
                    )
                    # Gộp danh sách ảnh (giữ thứ tự, tránh trùng URL)
                    existing_urls = {img["url"] for img in content_data.get("images", [])}
                    for img in extra_imgs:
                        if img["url"] not in existing_urls:
                            existing_urls.add(img["url"])
                            content_data["images"].append(img)
                    content_data["expanded_from_url"] = proj_url
                else:
                    print(f"[-] Không lấy thêm được nội dung hợp lệ từ link mở rộng: {proj_url}", flush=True)
            else:
                print("[-] Không tìm thấy link dự án gốc (GitHub/Blog/Project) khả dụng trong bài.", flush=True)

        return self._save_outputs(content_data)

    def _fetch_webpage(self, target_url: str, label: str = "") -> Optional[Dict]:
        """Tải một trang web theo cơ chế Tầng 1 (HTTP/Cloudscraper) -> Tầng 2 (Jina Reader)."""
        tag = f" ({label})" if label else ""
        # --- TẦNG 1 ---
        print(f"\n--- [TẦNG 1{tag}] Thử tải trực tiếp bằng Cloudscraper / Session Chrome ---", flush=True)
        try:
            data = self._fetch_tier1(target_url)
            if data and data.get("is_valid"):
                print(f"[+] [TẦNG 1 THÀNH CÔNG] Đã lấy được nội dung qua HTTP trực tiếp.", flush=True)
                return data
            print("[-] [TẦNG 1 CHƯA ĐẠT] Nội dung rỗng, quá ngắn hoặc trang yêu cầu JavaScript.", flush=True)
        except Exception as e:
            print(f"[-] [TẦNG 1 LỖI]: {e}", flush=True)

        # --- TẦNG 2 ---
        print(f"\n--- [TẦNG 2{tag}] Kích hoạt Jina Reader API (Bóc tách SPA/JavaScript) ---", flush=True)
        try:
            data = self._fetch_tier2(target_url)
            if data and data.get("is_valid"):
                print("[+] [TẦNG 2 THÀNH CÔNG] Đã bóc tách thành công nội dung qua Jina Reader.", flush=True)
                return data
            print("[-] [TẦNG 2 CHƯA ĐẠT] Jina không trả về nội dung hợp lệ.", flush=True)
        except Exception as e:
            print(f"[-] [TẦNG 2 LỖI]: {e}", flush=True)

        return None

    def _fetch_expanded_source(self, project_url: str) -> Optional[Dict]:
        """Tải 1 link dự án gốc để làm dày nguồn (hỗ trợ tối ưu GitHub repo README + trang project/blog)."""
        host = normalize_host(project_url)
        if host == "github.com":
            gh_data = self._fetch_github_repo(project_url)
            if gh_data and count_technical_words(gh_data.get("markdown", "")) >= 60:
                return gh_data
        return self._fetch_webpage(project_url, label="MỞ RỘNG DỰ ÁN GỐC")

    def _fetch_github_repo(self, repo_url: str) -> Optional[Dict]:
        """Lấy README và ảnh kỹ thuật trực tiếp từ repo GitHub (nhanh, sạch, ưu tiên raw README)."""
        parsed = urllib.parse.urlparse(repo_url)
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if len(parts) < 2:
            return None
        owner, repo = parts[0], re.sub(r"\.git$", "", parts[1])

        # Thử tải raw README ở branch main / master
        for branch in ("main", "master"):
            for fname in ("README.md", "readme.md", "Readme.md"):
                raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{fname}"
                try:
                    r = requests.get(raw_url, headers=self.browser_headers, timeout=(8, 15))
                    if r.status_code == 200 and len(r.text.strip()) >= 150:
                        md_text = r.text
                        images = self._extract_github_readme_images(md_text, owner, repo, branch)
                        return {
                            "is_valid": True,
                            "title": f"{owner}/{repo}",
                            "markdown": md_text,
                            "images": images,
                            "links": [],
                        }
                except Exception:
                    continue
        return None

    def _extract_github_readme_images(self, md_text: str, owner: str, repo: str, branch: str) -> List[Dict]:
        """Rút link ảnh từ GitHub README (hỗ trợ cả markdown ![]() và thẻ <img src=...>, chuyển link tương đối sang raw)."""
        raw_base = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/"
        candidates = []
        for m in re.finditer(r"!\[(.*?)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", md_text):
            candidates.append((m.group(2).strip(), m.group(1).strip()))
        for m in re.finditer(r"<img\b[^>]*\bsrc=[\"']([^\"']+)[\"'][^>]*>", md_text, flags=re.I):
            alt_m = re.search(r"\balt=[\"']([^\"']*)[\"']", m.group(0), flags=re.I)
            candidates.append((m.group(1).strip(), alt_m.group(1).strip() if alt_m else ""))

        images, seen = [], set()
        for src, alt in candidates:
            if not src or src.startswith("data:"):
                continue
            if src.startswith(("http://", "https://")):
                full_url = self._normalize_github_image_url(src)
            else:
                full_url = urllib.parse.urljoin(raw_base, src.lstrip("./"))
            if full_url not in seen:
                seen.add(full_url)
                images.append({"url": full_url, "alt": alt})
        return images

    def _normalize_github_image_url(self, url: str) -> str:
        """Chuyển github.com/<o>/<r>/blob/<br>/<path> sang raw.githubusercontent.com để Pillow đọc được ảnh thật."""
        m = re.match(r"^https?://github\.com/([^/]+)/([^/]+)/(?:blob|raw)/([^/]+)/(.+?)(?:\?raw=true)?$", url)
        if m:
            owner, repo, branch, path = m.groups()
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}"
        return url

    def _pick_primary_project_link(self, links: List[Dict], source_url: str) -> Optional[str]:
        """Chọn đúng 1 link dự án gốc tốt nhất từ danh sách link trong bài."""
        best_url = None
        best_score = -1
        seen = set()

        for idx, item in enumerate(links):
            href = (item.get("url") or "").strip().split("#")[0]
            text = (item.get("text") or "").strip().lower()
            if not href or href in seen:
                continue
            seen.add(href)

            ok, base_score = is_valid_project_candidate(href, source_url)
            if not ok:
                continue

            score = base_score
            if any(kw in text for kw in PROJECT_ANCHOR_KEYWORDS):
                score += 20
            if any(kw in href.lower() for kw in ("github", "project", "hardware", "pcb", "schematic", "cube", "led")):
                score += 5
            if idx < 8:
                score += 5

            if score > best_score:
                best_score = score
                best_url = href

        return best_url

    def _evaluate_quality(
        self,
        markdown_text: str,
        clean_images: List[Dict],
        source_type: str,
        orig_word_count: int,
        expanded_from_url: str,
    ) -> Dict:
        """Đánh giá Quality Gate đầu vào và trả về metadata lưu vào manifest.json."""
        word_count = count_technical_words(markdown_text)

        # Với kênh Web: không tính thumbnail video gợi ý hoặc thumbnail đơn lẻ của YouTube vào ảnh kỹ thuật
        if self.channel == "web":
            valid_images = [
                img for img in clean_images
                if not img.get("is_video_thumbnail", False)
                and not is_video_thumbnail_url(img.get("orig_url", ""))
            ]
        else:
            valid_images = list(clean_images)

        valid_image_count = len(valid_images)
        words_ok = word_count >= self.min_words
        images_ok = valid_image_count >= self.min_images
        quality_pass = bool(words_ok and images_ok)

        if quality_pass:
            quality_check = "EXPANDED_PASS" if (expanded_from_url and orig_word_count < self.min_words) else "PASS"
            extra_note = f" (đã mở rộng từ {expanded_from_url})" if expanded_from_url else ""
            reason = (
                f"Đạt chuẩn kênh {self.channel} "
                f"({word_count} từ >= {self.min_words}, {valid_image_count} ảnh hợp lệ >= {self.min_images}){extra_note}."
            )
        else:
            if not words_ok and not images_ok:
                quality_check = "THIN_SOURCE"
                reason = (
                    f"Nguồn quá mỏng và thiếu ảnh hợp lệ "
                    f"({word_count} từ < {self.min_words}, {valid_image_count} ảnh < {self.min_images})."
                )
            elif not words_ok:
                quality_check = "THIN_SOURCE"
                reason = (
                    f"Nguồn quá mỏng ({word_count} từ < {self.min_words}; có {valid_image_count} ảnh hợp lệ)."
                )
            else:
                quality_check = "LOW_IMAGES"
                reason = (
                    f"Thiếu ảnh kỹ thuật hợp lệ ({valid_image_count} ảnh < {self.min_images}; có {word_count} từ)."
                )

            if orig_word_count < self.min_words:
                if expanded_from_url:
                    reason += f" Đã thử mở rộng từ {expanded_from_url} nhưng vẫn chưa đạt chuẩn."
                else:
                    reason += " Không tìm thấy link dự án gốc bổ sung đạt chuẩn."

        return {
            "word_count": word_count,
            "original_word_count": orig_word_count,
            "valid_image_count": valid_image_count,
            "min_words_required": self.min_words,
            "min_images_required": self.min_images,
            "quality_check": quality_check,
            "quality_pass": quality_pass,
            "reason": reason,
            "expanded_from_url": expanded_from_url,
            "source_type": source_type,
        }

    def _save_outputs(self, content_data: Dict) -> Dict:
        """Ghi raw_article.md, tải ảnh, chạy Quality Gate và ghi manifest.json."""
        raw_md_path = os.path.join(self.slug_dir, "raw_article.md")
        with open(raw_md_path, "w", encoding="utf-8") as f:
            f.write(content_data["markdown"])
        print(f"[+] Đã lưu nội dung thô vào: {raw_md_path}", flush=True)

        # Tải và lọc ảnh sạch
        print(f"\n[*] Đang xử lý tải và lọc ảnh (Yêu cầu >= 300x180px, bỏ thumbnail video gợi ý)...", flush=True)
        if not content_data.get("local_images"):
            for fname in os.listdir(self.slug_dir):
                if re.fullmatch(r"orig_\d+\.png", fname):
                    os.remove(os.path.join(self.slug_dir, fname))

        source_type = content_data.get("source_type", "Bài viết (Blog)")
        is_yt_source = source_type == "Video (YouTube)"
        clean_images = self._download_and_filter_images(
            content_data.get("images", []),
            allow_youtube_thumb=is_yt_source,
        )

        orig_word_count = content_data.get(
            "original_word_count", count_technical_words(content_data["markdown"])
        )
        expanded_from_url = content_data.get("expanded_from_url", "")
        quality = self._evaluate_quality(
            markdown_text=content_data["markdown"],
            clean_images=clean_images,
            source_type=source_type,
            orig_word_count=orig_word_count,
            expanded_from_url=expanded_from_url,
        )

        manifest_doc = {
            "slug": self.slug,
            "url": self.url,
            "title": content_data.get("title", ""),
            "source_type": source_type,
            "channel": self.channel,
            "word_count": quality["word_count"],
            "original_word_count": quality["original_word_count"],
            "valid_image_count": quality["valid_image_count"],
            "quality_check": quality["quality_check"],
            "quality_pass": quality["quality_pass"],
            "reason": quality["reason"],
            "expanded_from_url": quality["expanded_from_url"],
            "images": clean_images,
        }

        manifest_path = os.path.join(self.slug_dir, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest_doc, f, ensure_ascii=False, indent=2)
        print(f"[+] Đã lưu manifest + Quality Gate vào: {manifest_path}", flush=True)
        print(
            f"[+] Hoàn tất bóc tách! {quality['word_count']} từ | {quality['valid_image_count']} ảnh hợp lệ | "
            f"Quality Gate: {'PASS' if quality['quality_pass'] else 'FAIL'} ({quality['quality_check']})",
            flush=True,
        )

        return {
            "slug": self.slug,
            "title": content_data.get("title", ""),
            "source_type": source_type,
            "raw_md_path": raw_md_path,
            "manifest_path": manifest_path,
            "image_count": quality["valid_image_count"],
            "word_count": quality["word_count"],
            "quality_check": quality["quality_check"],
            "quality_pass": quality["quality_pass"],
            "reason": quality["reason"],
            "expanded_from_url": quality["expanded_from_url"],
        }

    def _get_youtube_transcript(self, video_id: str) -> Tuple[List[Dict], str]:
        """Lấy transcript, hỗ trợ cả youtube-transcript-api >= 1.0 và 0.6.x."""
        if not HAS_YT_TRANSCRIPT:
            raise RuntimeError("Chưa cài youtube-transcript-api. Chạy: pip install -r scripts/requirements.txt")

        def _norm(items) -> List[Dict]:
            out = []
            for it in items:
                if isinstance(it, dict):
                    out.append({"text": it.get("text", ""), "start": float(it.get("start", 0))})
                else:
                    out.append({"text": getattr(it, "text", ""), "start": float(getattr(it, "start", 0))})
            return out

        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            listing = YouTubeTranscriptApi.list_transcripts(video_id)
        else:
            listing = YouTubeTranscriptApi().list(video_id)

        transcripts = list(listing)
        if not transcripts:
            raise RuntimeError("Video không có transcript nào.")

        chosen = None
        for want_generated in (False, True):
            for lang in YT_LANG_PREF:
                for t in transcripts:
                    if t.is_generated == want_generated and t.language_code == lang:
                        chosen = t
                        break
                if chosen:
                    break
            if chosen:
                break
        if not chosen:
            chosen = sorted(transcripts, key=lambda t: t.is_generated)[0]

        return _norm(chosen.fetch()), f"{chosen.language_code}{' (tự động)' if chosen.is_generated else ''}"

    def _fetch_youtube(self, video_id: str) -> Optional[Dict]:
        """Nguồn YouTube: metadata qua oEmbed + toàn bộ transcript + đúng 1 thumbnail của chính video."""
        watch_url = f"https://www.youtube.com/watch?v={video_id}"

        title, author = "", ""
        try:
            r = requests.get(
                "https://www.youtube.com/oembed",
                params={"url": watch_url, "format": "json"},
                headers=self.browser_headers, timeout=15,
            )
            if r.status_code == 200:
                meta = r.json()
                title = meta.get("title", "")
                author = meta.get("author_name", "")
        except Exception as e:
            print(f"[-] Không lấy được metadata oEmbed: {e}", flush=True)

        segments, lang = self._get_youtube_transcript(video_id)
        segments = [s for s in segments if s["text"].strip()]
        if not segments:
            return None
        print(f"[+] [YOUTUBE THÀNH CÔNG] Transcript {len(segments)} đoạn, ngôn ngữ: {lang}", flush=True)

        paragraphs, buf, block_start = [], [], segments[0]["start"]
        for seg in segments:
            if buf and seg["start"] - block_start >= 60:
                paragraphs.append(f"[{_fmt_ts(block_start)}] " + " ".join(buf))
                buf, block_start = [], seg["start"]
            buf.append(re.sub(r"\s+", " ", seg["text"]).strip())
        if buf:
            paragraphs.append(f"[{_fmt_ts(block_start)}] " + " ".join(buf))

        md = [
            f"# {title or video_id}\n",
            f"URL: {watch_url}",
            "Source-Type: Video (YouTube)",
            f"Channel: {author}" if author else "",
            f"Transcript-Language: {lang}\n",
            "## Transcript\n",
            "\n\n".join(paragraphs),
            "",
        ]

        thumb_alt = f"Ảnh thumbnail video: {title}" if title else "Ảnh thumbnail video"
        thumb = None
        for name in ("maxresdefault.jpg", "sddefault.jpg", "hqdefault.jpg"):
            url = f"https://i.ytimg.com/vi/{video_id}/{name}"
            try:
                r = requests.get(url, headers=self.browser_headers, timeout=15)
                if r.status_code == 200:
                    with Image.open(BytesIO(r.content)) as im:
                        if im.size[0] >= 300 and im.size[1] >= 180:
                            thumb = {"url": url, "alt": thumb_alt, "is_video_thumbnail": True}
                            break
            except Exception:
                continue

        return {
            "is_valid": True,
            "title": title or video_id,
            "source_type": "Video (YouTube)",
            "markdown": "\n".join(line for line in md if line is not None),
            "images": [thumb] if thumb else [],
            "links": [],
        }

    def _img_alt(self, img) -> str:
        """Alt chuẩn cho 1 thẻ <img>: alt -> title -> figcaption của <figure> chứa nó."""
        alt = (img.get("alt") or "").strip() or (img.get("title") or "").strip()
        if not alt:
            fig = img.find_parent("figure")
            cap = fig.find("figcaption") if fig else None
            if cap:
                alt = clean_inline_text(cap.get_text(" ", strip=True))
        return alt

    def _extract_html_links(self, container, base_url: str) -> List[Dict]:
        """Trích toàn bộ link <a href=...> bên trong khung bài viết để phục vụ mở rộng nguồn mỏng."""
        links, seen = [], set()
        for a in container.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            full_url = urllib.parse.urljoin(base_url, href)
            if full_url not in seen:
                seen.add(full_url)
                links.append({"url": full_url, "text": clean_inline_text(a.get_text(" ", strip=True))})
        return links

    def _extract_md_links(self, md_text: str, base_url: str) -> List[Dict]:
        """Trích các liên kết markdown [text](url) (không lấy ảnh ![alt](url))."""
        links, seen = [], set()
        for m in re.finditer(r"(?<!!)\[([^\]]{1,160})\]\((https?://[^\s\)]+)\)", md_text):
            text, href = m.group(1).strip(), m.group(2).strip()
            href = href.rstrip(".,;:")
            if href not in seen:
                seen.add(href)
                links.append({"url": href, "text": text})
        return links

    def _fetch_tier1(self, target_url: str) -> Optional[Dict]:
        """Tầng 1: Sử dụng cloudscraper hoặc requests.Session với timeout=(10, 20)."""
        session = cloudscraper.create_scraper() if HAS_CLOUDSCRAPER else requests.Session()
        resp = session.get(target_url, headers=self.browser_headers, timeout=(10, 20))
        if resp.status_code >= 400:
            print(f"[-] [TẦNG 1] HTTP {resp.status_code} cho {target_url}", flush=True)
            return None
        resp.encoding = resp.apparent_encoding or "utf-8"
        text = resp.text

        if "This website requires JavaScript" in text or "enable JavaScript to continue" in text:
            return None

        soup = BeautifulSoup(text, "html.parser")
        for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "aside"]):
            tag.decompose()

        article = (
            soup.find("article", class_=re.compile(r"markdown-body", re.I))
            or soup.find("article")
            or soup.find("main")
            or soup.find(attrs={"role": "main"})
            or soup.find(class_=re.compile(
                r'blog-content-area|blog-content|post-content|entry-content|article-body|article-content|project-story',
                re.I,
            ))
            or soup.find(id=re.compile(r'toc_content|article-body|post-content', re.I))
        )
        if not article:
            print("[-] Không tìm thấy khung <article>/<main> — chuyển sang Tầng 2.", flush=True)
            return None

        # Bỏ các khối không phải nội dung nằm bên trong khung bài (bài liên quan, chia sẻ, bình luận...)
        total_len = max(len(article.get_text(strip=True)), 1)
        for blk in article.find_all(True):
            if blk.decomposed:
                continue
            ident = " ".join(blk.get("class") or []) + " " + (blk.get("id") or "")
            if ident.strip() and NON_CONTENT_RE.search(ident):
                if len(blk.get_text(strip=True)) / total_len <= 0.4:
                    blk.decompose()

        article_text = clean_inline_text(article.get_text(" ", strip=True))
        if len(article_text) < 400:
            return None

        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        h1 = soup.find("h1")
        if h1:
            h1_text = clean_inline_text(h1.get_text(" ", strip=True))
            if h1_text:
                title = h1_text

        # Trích link dự án gốc trước khi dựng markdown
        links = self._extract_html_links(article, target_url)

        # Trích xuất ảnh
        images, seen = [], set()
        for img in article.find_all("img"):
            src = (img.get("data-src") or img.get("data-lazy-src") or img.get("data-original")
                   or img.get("src") or "")
            if (not src or src.startswith("data:")) and img.get("srcset"):
                src = img["srcset"].split(",")[-1].strip().split(" ")[0]
            if not src or src.startswith("data:"):
                continue
            full_src = self._normalize_github_image_url(urllib.parse.urljoin(target_url, src))
            if full_src in seen:
                continue
            seen.add(full_src)
            images.append({"url": full_src, "alt": self._img_alt(img)})

        # Xây dựng markdown sạch (hỗ trợ tiêu đề, đoạn văn, danh sách, code block, bảng thông số)
        md_lines = [f"# {title}\n", f"URL: {target_url}\n\n"]
        for elem in article.find_all(["h1", "h2", "h3", "h4", "p", "ul", "ol", "pre", "table"]):
            # Tránh lặp nội dung của phần tử con nằm trong li / table / pre
            if elem.find_parent(["ul", "ol", "table", "pre"]):
                continue
            if elem.name in ("h1", "h2", "h3", "h4"):
                txt = clean_inline_text(elem.get_text(" ", strip=True))
                if txt:
                    md_lines.append(f"{'#' * int(elem.name[1])} {txt}\n")
            elif elem.name == "p":
                p_text = clean_inline_text(elem.get_text(" ", strip=True))
                if p_text:
                    md_lines.append(f"{p_text}\n")
            elif elem.name in ("ul", "ol"):
                li_items = []
                for li in elem.find_all("li", recursive=False):
                    li_txt = clean_inline_text(li.get_text(" ", strip=True))
                    if li_txt:
                        li_items.append(f"- {li_txt}")
                if li_items:
                    md_lines.extend(li_items)
                    md_lines.append("")
            elif elem.name == "pre":
                code_txt = elem.get_text().strip()
                if code_txt:
                    md_lines.append(f"```\n{code_txt}\n```\n")
            elif elem.name == "table":
                rows_md = []
                for r_idx, tr in enumerate(elem.find_all("tr")):
                    cells = [clean_inline_text(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
                    if any(cells):
                        rows_md.append("| " + " | ".join(cells) + " |")
                        if r_idx == 0:
                            rows_md.append("| " + " | ".join(["---"] * len(cells)) + " |")
                if rows_md:
                    md_lines.extend(rows_md)
                    md_lines.append("")

        return {
            "is_valid": True,
            "title": title,
            "markdown": "\n".join(md_lines),
            "images": images,
            "links": links,
        }

    def _fetch_tier2(self, target_url: str) -> Optional[Dict]:
        """Tầng 2: Jina Reader API (https://r.jina.ai/<url>) cho các trang SPA/JS."""
        jina_url = f"https://r.jina.ai/{target_url}"
        headers = {
            "X-Target-Selector": "article, main, [role=main], .blog-content-area, .blog-content, .entry-content, .post-content, .article-body",
            "X-Remove-Selector": "aside, nav, footer, header, [class*=related], [class*=sidebar], [class*=share], [class*=comment]",
            "X-No-Cache": "true",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        }
        resp = requests.get(jina_url, headers=headers, timeout=30)
        resp.encoding = "utf-8"
        text = resp.text

        if resp.status_code != 200 or len(text) < 400:
            return None

        title = ""
        m_title = re.search(r"^Title:\s*(.+)$", text, flags=re.MULTILINE)
        if m_title:
            title = m_title.group(1).strip()
        else:
            m_h1 = re.search(r"^#\s+(.+)$", text, flags=re.MULTILINE)
            if m_h1:
                title = m_h1.group(1).strip()

        images = []
        seen_urls = set()
        img_pattern = re.compile(r'!\[(.*?)\]\((https?://[^\s\)]+)\)')
        for match in img_pattern.finditer(text):
            alt, img_url = match.group(1), match.group(2)
            alt = re.sub(r"^Image\s+\d+(?:\s*:\s*)?", "", alt).strip()
            img_url = self._normalize_github_image_url(img_url)
            if img_url not in seen_urls:
                seen_urls.add(img_url)
                images.append({"url": img_url, "alt": alt})

        links = self._extract_md_links(text, target_url)

        return {
            "is_valid": True,
            "title": title or self.slug,
            "markdown": text,
            "images": images,
            "links": links,
        }

    def _fetch_tier3(self) -> Optional[Dict]:
        """Tầng 3: Đọc file ngoại tuyến manual_input.txt nếu tồn tại."""
        manual_path = os.path.join(self.slug_dir, "manual_input.txt")
        if os.path.exists(manual_path):
            with open(manual_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read().strip()
            if len(content) > 100:
                print(f"[+] [TẦNG 3 THÀNH CÔNG] Đọc dữ liệu từ: {manual_path}", flush=True)
                images = []
                for fname in sorted(os.listdir(self.slug_dir)):
                    if fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                        images.append({"url": os.path.join(self.slug_dir, fname), "alt": fname})
                return {
                    "is_valid": True,
                    "title": self.slug,
                    "markdown": content,
                    "images": images,
                    "links": self._extract_md_links(content, self.url),
                    "local_images": True,
                }
        return None

    def _download_and_filter_images(self, images: List[Dict], allow_youtube_thumb: bool = False) -> List[Dict]:
        """
        Tải từng ảnh với timeout=15 và retry 2 lần.
        Kiểm tra qua Pillow: kích thước width >= 300 và height >= 180, bỏ thumbnail video gợi ý & banner méo.
        Chuyển đổi sang chuẩn PNG sắc nét: orig_01.png, orig_02.png...
        """
        manifest = []
        valid_idx = 1
        seen_hashes = set()

        for item in images:
            if len(manifest) >= MAX_IMAGES:
                break

            img_url = item["url"]
            alt_hint = item.get("alt", "")
            is_vid_thumb = bool(item.get("is_video_thumbnail", False)) or is_video_thumbnail_url(img_url)
            low_url = img_url.lower()

            # Loại ảnh SVG hoặc khớp từ khóa rác
            if low_url.endswith(".svg") or ".svg?" in low_url:
                continue
            if any(k in low_url for k in IMAGE_EXCLUDE_PATTERNS):
                continue
            # Bỏ thumbnail video gợi ý (trừ trường hợp chính nguồn là YouTube)
            if is_vid_thumb and not allow_youtube_thumb:
                print(f"     [BỎ QUA THUMBNAIL VIDEO]: {img_url[:70]}", flush=True)
                continue

            print(f"  -> Đang kiểm tra ảnh: {img_url[:75]}...", flush=True)

            img_bytes = None
            if img_url.startswith("http://") or img_url.startswith("https://"):
                for attempt in range(2):
                    try:
                        r = requests.get(img_url, headers=self.browser_headers, timeout=15)
                        if r.status_code == 200 and len(r.content) > 3000:
                            img_bytes = r.content
                            break
                    except Exception:
                        time.sleep(1)
            elif os.path.exists(img_url):
                with open(img_url, "rb") as f:
                    img_bytes = f.read()

            if not img_bytes:
                continue

            try:
                with Image.open(BytesIO(img_bytes)) as im:
                    w, h = im.size
                    if w < 300 or h < 180:
                        print(f"     [BỎ QUA] Kích thước nhỏ ({w}x{h} < 300x180): {img_url[:60]}", flush=True)
                        continue

                    ratio = w / max(1, h)
                    if ratio > 5.0 or ratio < 0.2:
                        print(f"     [BỎ QUA] Tỷ lệ banner méo ({w}x{h}): {img_url[:60]}", flush=True)
                        continue

                    im_hash = (w, h, len(img_bytes))
                    if im_hash in seen_hashes:
                        continue
                    seen_hashes.add(im_hash)

                    filename = f"orig_{valid_idx:02d}.png"
                    save_path = os.path.join(self.slug_dir, filename)

                    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                        conv_im = im.convert("RGBA")
                    else:
                        conv_im = im.convert("RGB")
                    conv_im.save(save_path, "PNG", optimize=True)

                    print(f"     [LƯU HỢP LỆ] -> {filename} ({w}x{h})", flush=True)
                    entry = {
                        "filename": filename,
                        "orig_url": img_url,
                        "width": w,
                        "height": h,
                        "alt_hint": alt_hint,
                    }
                    if is_vid_thumb:
                        entry["is_video_thumbnail"] = True
                    manifest.append(entry)
                    valid_idx += 1
            except Exception as e:
                print(f"     [LỖI ĐỌC ẢNH]: {e}", flush=True)

        return manifest


def main():
    parser = argparse.ArgumentParser(
        description="Hatakey Content Fetcher: Thu thập bài viết, lọc ảnh sạch 3 tầng & kiểm tra Quality Gate."
    )
    parser.add_argument("--url", "-u", type=str, required=True, help="URL bài viết cần thu thập.")
    parser.add_argument("--slug", "-s", type=str, help="Slug định danh bài viết (tùy chọn, tự động trích xuất nếu để trống).")
    parser.add_argument("--assets", type=str, default="assets", help="Thư mục assets gốc.")
    parser.add_argument("--channel", "-c", type=str, choices=["web", "fb", "video"], default="web",
                        help="Kênh đầu ra để áp ngưỡng Quality Gate (mặc định: web).")
    parser.add_argument("--min-words", type=int, default=None, help="Ghi đè số từ tối thiểu cho Quality Gate.")
    parser.add_argument("--min-images", type=int, default=None, help="Ghi đè số ảnh hợp lệ tối thiểu cho Quality Gate.")

    args = parser.parse_args()

    slug = args.slug or extract_slug_from_url(args.url)
    slug = make_slug(slug)

    fetcher = ArticleFetcher(
        url=args.url,
        slug=slug,
        assets_root=args.assets,
        channel=args.channel,
        min_words=args.min_words,
        min_images=args.min_images,
    )
    try:
        result = fetcher.fetch()
        print("\n" + "=" * 65, flush=True)
        print("          BÁO CÁO THU THẬP BÀI VIẾT (FETCH ARTICLE)", flush=True)
        print("=" * 65, flush=True)
        print(f"Slug:              {result['slug']}", flush=True)
        print(f"Loại nguồn:        {result['source_type']}", flush=True)
        print(f"Nội dung thô:      {result['raw_md_path']} ({result['word_count']} từ)", flush=True)
        print(f"Manifest & ảnh:    {result['manifest_path']} ({result['image_count']} ảnh hợp lệ)", flush=True)
        if result.get("expanded_from_url"):
            print(f"Mở rộng nguồn từ:  {result['expanded_from_url']}", flush=True)
        status_txt = "ĐẠT (PASS)" if result["quality_pass"] else f"KHÔNG ĐẠT ({result['quality_check']})"
        print(f"Quality Gate:      {status_txt}", flush=True)
        print(f"Chi tiết:          {result['reason']}", flush=True)
        print("=" * 65, flush=True)
    except Exception as e:
        print(f"\n[LỖI NGHIÊM TRỌNG]: {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
