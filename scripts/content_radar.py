#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Content Radar (Agent 0 - Scout)
Quét bài/video mới từ config/sources.json theo 2 tầng nguồn (`allowed_channels`):
- Nhóm chuyên sâu Website: allowed_channels = ["web", "fb", "video"]
  (chỉ đề xuất WEB ONLY khi đi sâu >= 1 trong 4 trụ cột Hatakey: Layout/Schematic PCB,
   Sản xuất PCB & DFM, Hàn lắp PCBA/SMT, hoặc Phân tích/Chọn linh kiện điện tử).
- Nhóm DIY / Video: allowed_channels = ["fb", "video"]
  (TUYỆT ĐỐI KHÔNG đề xuất cho kênh WEB).

Nhánh --mark / --decide / --show chạy thuần cục bộ (đọc/ghi JSON < 0.5 giây,
tuyệt đối không import requests/BeautifulSoup và không gọi HTTP).

Dùng:
  python scripts/content_radar.py                                  # quét + in bảng đề xuất
  python scripts/content_radar.py --show                           # in lại bảng từ shortlist.json
  python scripts/content_radar.py --decide 3                       # duyệt #3, đánh dấu skipped các bài còn lại
  python scripts/content_radar.py --mark skipped URL [URL...]      # đánh dấu cục bộ (< 0.5s)
  python scripts/content_radar.py --mark skipped_thin URL --reason "..."
"""

import os
import re
import sys
import json
import argparse
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(ROOT, "config", "sources.json")
RADAR_DIR = os.path.join(ROOT, "output", "radar")
PROCESSED = os.path.join(RADAR_DIR, "processed_urls.json")
RAW_OUT = os.path.join(RADAR_DIR, "candidates_raw.json")
SHORTLIST = os.path.join(RADAR_DIR, "shortlist.json")
TIMEOUT = (8, 15)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def log(msg):
    print(msg, flush=True)


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def norm_url(url):
    p = urllib.parse.urlparse(url.strip())
    q = urllib.parse.parse_qs(p.query)
    query = urllib.parse.urlencode({"v": q["v"][0]}) if "v" in q else ""
    return urllib.parse.urlunparse((p.scheme or "https", p.netloc.lower().replace("www.", ""),
                                    p.path.rstrip("/"), "", query, ""))


def url_slug(url):
    last = urllib.parse.urlparse(url).path.strip("/").split("/")[-1]
    last = re.sub(r"\.(html?|php|aspx)$", "", last.lower())
    return re.sub(r"[^a-z0-9]+", "-", last).strip("-")


# ---------- PURE LOCAL PROCESSED_URLS UPDATER (NO HTTP, < 0.5s) ----------
def update_processed_urls(urls, status, titles=None, reason=""):
    """
    Cập nhật thuần cục bộ file output/radar/processed_urls.json.
    Tuyệt đối KHÔNG gọi HTTP, KHÔNG import thư viện mạng, chạy nhanh < 0.5 giây.
    """
    clean_urls = [u.strip() for u in (urls or []) if isinstance(u, str) and u.strip()]
    if not clean_urls:
        log(f"[!] Không có URL nào để đánh dấu ({status}).")
        return 0

    processed = load_json(PROCESSED, {})
    if not isinstance(processed, dict):
        processed = {}

    norm_to_key = {norm_url(k): k for k in processed}

    shortlist_titles = {}
    if not titles:
        for item in load_json(SHORTLIST, []):
            if isinstance(item, dict) and item.get("url"):
                shortlist_titles[norm_url(item["url"])] = item.get("title", "")

    today = datetime.now().strftime("%Y-%m-%d")
    updated = 0
    for u in clean_urls:
        nu = norm_url(u)
        key = norm_to_key.get(nu, u)
        prev = processed.get(key, {}) if isinstance(processed.get(key), dict) else {}
        title = (
            (titles or {}).get(u)
            or (titles or {}).get(key)
            or shortlist_titles.get(nu)
            or prev.get("title", "")
        )
        entry = {"status": status, "date": today, "title": title}
        if reason:
            entry["reason"] = reason
        processed[key] = entry
        norm_to_key[nu] = key
        updated += 1

    save_json(PROCESSED, processed)
    log(f"[OK] Đánh dấu cục bộ {updated} URL = {status}")
    return updated


def mark(urls, status, titles=None, reason=""):
    """Alias giữ tương thích ngược -> gọi hàm cập nhật thuần cục bộ update_processed_urls."""
    return update_processed_urls(urls, status, titles=titles, reason=reason)


def decide_shortlist(indices):
    """Duyệt các số # trong shortlist.json thuần cục bộ (approved cho số chọn, skipped phần còn lại)."""
    short = load_json(SHORTLIST, [])
    if not short:
        log("[!] Không có dữ liệu trong output/radar/shortlist.json.")
        return []
    titles = {c["url"]: c.get("title", "") for c in short if c.get("url")}
    ok = [short[i - 1]["url"] for i in indices if 0 < i <= len(short)]
    if not ok:
        log(f"[!] Không tìm thấy số thứ tự hợp lệ trong shortlist (1..{len(short)}).")
        return []
    update_processed_urls(ok, "approved", titles=titles)
    rest = [c["url"] for c in short if c.get("url") and c["url"] not in ok]
    if rest:
        update_processed_urls(rest, "skipped", titles=titles)
    for u in ok:
        log(f"    approved: {u}")
    return ok


# ---------- NETWORK / SCAN HELPERS (LAZY IMPORT) ----------
def clean_text(s, limit=220):
    from bs4 import BeautifulSoup
    s = BeautifulSoup(s or "", "html.parser").get_text(" ")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].rstrip() + ("…" if len(s) > limit else "")


def fmt_date(s):
    if not s:
        return ""
    try:
        return parsedate_to_datetime(s).strftime("%Y-%m-%d")
    except Exception:
        m = re.search(r"\d{4}-\d{2}-\d{2}", s)
        return m.group(0) if m else ""


def http_get(url, use_scraper=False):
    import requests
    if use_scraper:
        try:
            import cloudscraper
            sess = cloudscraper.create_scraper()
            r = sess.get(url, headers=HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            r.encoding = r.encoding or "utf-8"
            return r.text
        except Exception:
            pass
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    r.encoding = r.encoding or "utf-8"
    return r.text


def _src_allowed_channels(src):
    ch = src.get("allowed_channels")
    if isinstance(ch, list) and ch:
        return [str(x).lower().strip() for x in ch]
    return ["fb", "video"] if src.get("type") == "youtube" else ["web", "fb", "video"]


# ---------- FETCHERS ----------
def parse_feed(xml_text, src, limit, content_type="article"):
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom", "media": "http://search.yahoo.com/mrss/"}
    allowed = _src_allowed_channels(src)
    items = []
    for it in root.iter("item"):  # RSS 2.0
        items.append({
            "title": (it.findtext("title") or "").strip(),
            "url": (it.findtext("link") or "").strip(),
            "published_date": fmt_date(it.findtext("pubDate")),
            "summary": clean_text(it.findtext("description")),
        })
    for e in root.findall("a:entry", ns):  # Atom (YouTube)
        link = e.find("a:link", ns)
        desc = e.find("media:group/media:description", ns)
        items.append({
            "title": (e.findtext("a:title", namespaces=ns) or "").strip(),
            "url": link.get("href") if link is not None else "",
            "published_date": fmt_date(e.findtext("a:published", namespaces=ns)),
            "summary": clean_text(desc.text if desc is not None else e.findtext("a:summary", namespaces=ns)),
        })
    out = []
    for i in items:
        if i["title"] and i["url"]:
            i.update(
                source_name=src["name"],
                content_type=content_type,
                allowed_channels=allowed,
            )
            out.append(i)
    return out[:limit]


def fetch_rss(src, limit):
    return parse_feed(http_get(src["url"]), src, limit)


def fetch_youtube(src, limit):
    html = http_get(src["url"])
    m = (re.search(r'"channelId":"(UC[\w-]{22})"', html)
         or re.search(r'youtube\.com/channel/(UC[\w-]{22})', html)
         or re.search(r'"externalId":"(UC[\w-]{22})"', html))
    if not m:
        raise RuntimeError("không tìm thấy channel_id")
    feed = http_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}")
    items = parse_feed(feed, src, limit * 3, content_type="video")
    items = [i for i in items if "/shorts/" not in i["url"]] or items
    return items[:limit]


def extract_links_html(html, base, pattern):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    found = []
    for a in soup.find_all("a", href=True):
        href = urllib.parse.urljoin(base, a["href"])
        title = re.sub(r"\s+", " ", a.get_text(" ")).strip()
        if not title:
            h = a.find_parent().find(["h2", "h3", "h4"]) if a.find_parent() else None
            title = h.get_text(" ").strip() if h else ""
        found.append((href, title, a))
    return found


NON_ARTICLE_PATH_RE = re.compile(
    r"/(page|category|categories|tag|tags|author|topics|calculators|tools|webinars|ebooks|"
    r"design-guides|careers|about|contact|privacy|terms|login|register|search|feed|rss)(/|$)|\?|#",
    re.I,
)


def fetch_html(src, limit):
    pattern = src.get("link_pattern", "")
    allowed = _src_allowed_channels(src)
    base_norm = norm_url(src["url"])
    results, seen = [], set()

    def add(href, title, summary="", date=""):
        href = (href or "").strip()
        n = norm_url(href)
        if pattern not in href or n == base_norm or n in seen:
            return
        title = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", title or "")
        title = re.sub(r"[#*_`]+", "", title)
        title = re.sub(r"\s+\d+\s*min\b.*$", "", title, flags=re.I)
        title = re.sub(r"\s+", " ", title).strip()
        if len(title) < 20 or len(url_slug(href)) < 8:
            return
        if NON_ARTICLE_PATH_RE.search(href):
            return
        if title.lower().startswith(("read more", "learn more", "view all", "see all", "image ")):
            return
        seen.add(n)
        results.append({
            "title": title[:200],
            "url": href,
            "published_date": date,
            "summary": summary,
            "source_name": src["name"],
            "content_type": "article",
            "allowed_channels": allowed,
        })

    errors = []
    try:
        html = http_get(src["url"], use_scraper=True)
        for href, title, a in extract_links_html(html, src["url"], pattern):
            card = a.find_parent(["article", "li", "div"])
            summ = ""
            date = ""
            if card is not None:
                p = card.find("p")
                summ = clean_text(p.get_text(" ")) if p else ""
                t = card.find("time")
                date = fmt_date(t.get("datetime") or t.get_text()) if t else ""
            add(href, title, summ, date)
    except Exception as e:
        errors.append(f"direct: {e}")

    if len(results) < 3:  # SPA / chặn bot -> Jina Reader
        try:
            md = http_get(f"https://r.jina.ai/{src['url']}")
            for title, href in re.findall(r"(?<!!)\[([^\]\[]{20,200})\]\((https?://[^)\s]+)\)", md):
                add(href, title)
        except Exception as e:
            errors.append(f"jina: {e}")
    if not results and errors:
        raise RuntimeError("; ".join(errors))
    return results[:limit]


FETCHERS = {"rss": fetch_rss, "youtube": fetch_youtube, "html": fetch_html}


# ---------- DEDUP & SCORING (4 TRỤ CỘT ĐIỆN TỬ HATAKEY) ----------
def existing_slugs():
    slugs = set()
    for d in ("assets", "output"):
        p = os.path.join(ROOT, d)
        if os.path.isdir(p):
            slugs.update(n.lower() for n in os.listdir(p) if os.path.isdir(os.path.join(p, n)))
    return slugs


# 4 trụ cột kỹ thuật bắt buộc cho bài Website Điện tử Hatakey
HATAKEY_PILLARS = {
    "Layout/Schematic PCB": re.compile(
        r"\bpcb\b|printed circuit|layout|routing|schematic|stack-?up|impedance|differential pair|"
        r"signal integrity|power integrity|ground plane|\bemi\b|\bemc\b|crosstalk|altium|kicad|"
        r"orcad|allegro|easyeda|eagle|footprint|gerber|\bdrc\b|\bvia\b|trace|high-?speed|multilayer|hdi|rigid-?flex",
        re.I,
    ),
    "Sản xuất PCB & DFM": re.compile(
        r"\bdfm\b|\bdfa\b|fabrication|manufactur|solder mask|silkscreen|surface finish|\benig\b|\bhasl\b|"
        r"\bosp\b|copper weight|fr-?4|rogers|substrate|laminate|paneliz|v-?score|annular ring|via-in-pad|"
        r"microvia|blind via|buried via|drill|plating|tolerance|ipc-?2221|ipc-?6012|prototype|production",
        re.I,
    ),
    "Hàn lắp PCBA/SMT": re.compile(
        r"\bsmt\b|\bsmd\b|\bpcba\b|assembly|reflow|wave solder|stencil|solder paste|\bbga\b|\bqfn\b|"
        r"tombston|solder bridge|pick.?and.?place|\baoi\b|x-?ray|rework|\bdip\b|through-?hole|\bbom\b|"
        r"thermal relief|pad design|ipc-?a-?610|fiducial|solder(?:ing)?",
        re.I,
    ),
    "Linh kiện điện tử": re.compile(
        r"mosfet|igbt|bjt|transistor|op-?amp|regulator|\bldo\b|buck|boost|smps|power supply|dc-?dc|"
        r"capacitor|mlcc|inductor|resistor|diode|tvs|esd|crystal|oscillator|\badc\b|\bdac\b|"
        r"\bmcu\b|microcontroller|stm32|esp32|rp2040|ch32|fpga|pmic|gate driver|isolator|sensor|"
        r"datasheet|derating|semiconductor|amplifier|oscilloscope|\bic\b|chip\b|component",
        re.I,
    ),
}

KEYWORDS = {
    # (trọng số, case gợi ý)
    r"\bpcb\b|printed circuit|layout|routing|stack-?up|impedance|signal integrity|power integrity": (3, 2),
    r"gerber|\bdrc\b|\bdfm\b|\bdfa\b|design rule|footprint|schematic|emi|emc|crosstalk": (3, 2),
    r"altium|kicad|eagle|easyeda|orcad|allegro": (2, 2),
    r"\bsmt\b|\bpcba\b|assembly|reflow|solder|stencil|\bbga\b|\bqfn\b|tombston|aoi": (3, 3),
    r"component|capacitor|resistor|inductor|mosfet|igbt|transistor|op-?amp|ldo|buck|boost|sensor|\bic\b|\bmcu\b|stm32|esp32|fpga": (2, 3),
    r"\bhdi\b|multilayer|\bvia\b|copper|substrate|fr-?4|rogers|flex|enig|hasl|solder mask": (2, 3),
    r"cost|price|order|manufactur|fabrication|prototype|production|quote|bom": (2, 4),
    r"\bai\b|llm|claude|gpt|mcp|agent|open.?source|diy|tool": (1, 1),
}
NOISE = re.compile(
    r"black friday|sale|coupon|discount|giveaway|hiring|onboarding|payoneer|pay for orders|"
    r"electronica|meet (us|pcbway|jlcpcb)|tariff|customs|crowdfund|manufacturing information|"
    r"getting started guide|christmas|halloween|contest winner|merch|podcast|webinar|live stream|"
    r"\bquiz\b|\btest:\s*which|best gifts",
    re.I,
)
CHANNEL_HINT_WEB_ELIGIBLE = {1: "WEB ONLY", 2: "WEB ONLY", 3: "WEB ONLY", 4: "WEB ONLY"}
CHANNEL_HINT_YOUTUBE = {1: "FACEBOOK", 2: "VIDEO NGẮN (Reels/Shorts)", 3: "VIDEO NGẮN (Reels/Shorts)", 4: "FACEBOOK"}


def score(c):
    text = f"{c['title']} {c.get('summary', '')}".lower()
    total, case_votes = 0, {}
    for pat, (w, case) in KEYWORDS.items():
        if re.search(pat, text):
            total += w
            case_votes[case] = case_votes.get(case, 0) + w
    if NOISE.search(c["title"]):
        total -= 10
    case = max(case_votes, key=case_votes.get) if case_votes else 1

    matched_pillars = [name for name, pat in HATAKEY_PILLARS.items() if pat.search(text)]
    allowed = c.get("allowed_channels") or ["web", "fb", "video"]
    can_web = "web" in allowed

    is_yt = c.get("content_type") == "video" or "youtube.com" in c.get("url", "") or "youtu.be" in c.get("url", "")
    source_type = "Video (YouTube)" if is_yt else "Bài viết (Blog)"

    # Phân tầng kênh NGHIÊM NGẶT theo allowed_channels + 4 trụ cột Hatakey:
    # - Nguồn DIY/Video (allowed_channels = ["fb", "video"]): TUYỆT ĐỐI KHÔNG xếp vào WEB.
    # - Nguồn chuyên sâu (allowed_channels có "web"): chỉ xếp WEB ONLY khi chạm >= 1 trụ cột Hatakey.
    if is_yt:
        channel = CHANNEL_HINT_YOUTUBE.get(case, "VIDEO NGẮN (Reels/Shorts)")
    elif not can_web:
        channel = "FACEBOOK"
    elif matched_pillars:
        channel = CHANNEL_HINT_WEB_ELIGIBLE.get(case, "WEB ONLY")
        total += 3  # Ưu tiên bài chuyên sâu đạt chuẩn Website Hatakey
    else:
        channel = "FACEBOOK"

    try:
        age = (datetime.now() - datetime.strptime(c["published_date"], "%Y-%m-%d")).days
        total += 2 if age <= 7 else (1 if age <= 30 else 0)
    except Exception:
        pass

    c.update(
        score=total,
        case_guess=case,
        channel_guess=channel,
        source_type=source_type,
        allowed_channels=allowed,
        matched_pillars=matched_pillars,
    )
    return c


# ---------- OUTPUT ----------
def print_table(rows):
    log("\n| # | Tiêu đề | Nguồn | Loại nguồn | Kênh đề xuất | Case | Trụ cột Hatakey | Điểm |")
    log("|---|---|---|---|---|---|---|---|")
    for i, c in enumerate(rows, 1):
        st = c.get("source_type") or ("Video (YouTube)" if c.get("content_type") == "video" else "Bài viết (Blog)")
        pillars = ", ".join(c.get("matched_pillars") or []) or "-"
        log(
            f"| #{i} | {c['title'][:66]} | {c['source_name']} | {st} | {c['channel_guess']} | "
            f"{c['case_guess']} | {pillars} | {c['score']} |"
        )


def scan(top):
    cfg = load_json(CONFIG, {})
    limit = int(cfg.get("max_items_per_source", 5))
    processed = load_json(PROCESSED, {})
    if not isinstance(processed, dict):
        processed = {}
    skip_statuses = {"thin", "approved", "skipped", "skipped_thin"}
    done = {
        norm_url(u)
        for u, entry in processed.items()
        if isinstance(u, str)
        and u.strip()
        and (
            not isinstance(entry, dict)
            or not entry.get("status")
            or str(entry.get("status", "")).strip().lower() in skip_statuses
        )
    }
    slugs = existing_slugs()
    all_items, seen = [], set()

    for src in cfg.get("sources", []):
        if not src.get("enabled", True):
            continue
        allowed = _src_allowed_channels(src)
        tier = "WEB/FB/VIDEO" if "web" in allowed else "FB/VIDEO ONLY"
        log(f"[*] Quét {src['name']} [{tier}] ...")
        try:
            items = FETCHERS[src["type"]](src, limit)
            log(f"    -> {len(items)} mục")
        except Exception as e:
            log(f"    [CẢNH BÁO] {src['name']} lỗi: {str(e)[:150]} — bỏ qua.")
            continue
        for it in items:
            n = norm_url(it["url"])
            s = url_slug(it["url"])
            if n in seen or n in done or (s and any(s.startswith(x) or x.startswith(s) for x in slugs if len(x) > 8)):
                continue
            seen.add(n)
            all_items.append(score(it))

    all_items.sort(key=lambda c: (1 if c.get("channel_guess") == "WEB ONLY" else 0, c["score"]), reverse=True)
    if not all_items:
        log("\n[CẢNH BÁO] Không có ứng viên mới (mạng lỗi hoặc đã xử lý hết) — giữ nguyên dữ liệu radar cũ.")
        return
    save_json(RAW_OUT, {"scanned_at": datetime.now().isoformat(timespec="seconds"),
                        "count": len(all_items), "candidates": all_items})
    short = [c for c in all_items if c["score"] > 0][:top]
    save_json(SHORTLIST, short)
    log(f"\n[OK] {len(all_items)} ứng viên mới -> {os.path.relpath(RAW_OUT, ROOT)}")
    print_table(short)
    log("\n>> DỪNG: chọn số # + kênh để chạy orchestrate.py. (Radar không tự viết bài.)")


def main():
    ap = argparse.ArgumentParser(description="Hatakey Content Radar")
    ap.add_argument("--top", type=int, default=8, help="Số bài trong bảng đề xuất (5-8).")
    ap.add_argument("--show", action="store_true", help="In lại bảng từ shortlist.json (thuần cục bộ).")
    ap.add_argument("--decide", type=int, nargs="+", help="Duyệt các số # (approved), còn lại skipped (thuần cục bộ).")
    ap.add_argument("--mark", nargs="+", metavar=("STATUS", "URL"),
                    help="Đánh dấu thuần cục bộ: approved|skipped|skipped_thin URL [URL...]")
    ap.add_argument("--reason", type=str, default="", help="Lý do tùy chọn ghi kèm khi dùng --mark.")
    a = ap.parse_args()

    if a.mark is not None:
        if len(a.mark) < 2:
            log("[LỖI] Thiếu tham số cho --mark. Dùng: --mark <status> <URL> [URL...]")
            sys.exit(1)
        update_processed_urls(a.mark[1:], a.mark[0], reason=a.reason)
    elif a.decide is not None:
        decide_shortlist(a.decide)
    elif a.show:
        print_table(load_json(SHORTLIST, []))
    else:
        scan(max(1, a.top))


if __name__ == "__main__":
    main()
