#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Internal Linker
Chấm điểm độ liên quan (Relevance Scoring) trên kho bài viết kiến thức kỹ thuật (Blog Posts)
của hatakey.com.vn và chèn vào mục 'Bài viết liên quan' ở cuối bài viết.
Loại bỏ 100% việc chèn link rải rác giữa thân bài.
"""

import argparse
import os
import re
import sys
import json
import tempfile
import time
from typing import Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

import requests
import docx
from docx.oxml import parse_xml

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CACHE_REL = os.path.join("assets", "hatakey_sitemap_cache.json")


def clean_xml_text(val: str) -> str:
    """Lọc bỏ ký tự XML 1.0 không hợp lệ."""
    if not val:
        return ""
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(val))


# Danh sách các trang dịch vụ và bán hàng thuần túy cần LOẠI BỎ khỏi mục Bài viết liên quan
EXCLUDED_URL_PATTERNS = [
    r"^https?://(?:www\.)?hatakey\.com\.vn/?$",
    r"/dich-vu-dat-mach-in/?$",
    r"/linh-kien-dien-tu/?$",
    r"/gia-cong-lap-rap-smt/?$",
    r"/gioi-thieu/?$",
    r"/lien-he/?$",
    r"/cart/?",
    r"/checkout/?",
    r"/my-account/?",
    r"/dich-vu-[^/]+/?$",
    r"/bao-gia[^/]*/?$",
    r"/san-pham/?$",
    r"/cua-hang/?$",
    r"/shop/?$",
]

# Các token chung chung không dùng làm từ khóa khớp từ URL slug sitemap
SLUG_STOPWORDS = {
    "va", "cho", "khi", "cua", "voi", "trong", "cac", "nhung", "tren", "duoi",
    "tai", "tu", "den", "ve", "la", "de", "ma", "nhu", "sau", "truoc",
    "huong", "dan", "cach", "luu", "y", "ban", "can", "biet", "gioi", "thieu",
    "co", "ban", "mach", "in", "dien", "hatakey", "ung", "dung", "nguyen", "tac",
    "the", "and", "for", "with", "from", "how", "what", "why", "into", "your",
}

# Kho bài viết kiến thức / kỹ thuật chuẩn trên hatakey.com.vn kèm bộ Tags và tóm tắt lý do liên quan
DEFAULT_KNOWLEDGE_ARTICLES = [
    {
        "title": "Thiết kế mạch PCB – Các nguyên tắc cơ bản",
        "url": "https://hatakey.com.vn/gioi-thieu-co-ban-ve-thiet-ke-mach-in-pcb/",
        "tags": [
            "altium", "schematic", "layout", "placement", "bố trí linh kiện",
            "design rules", "drc", "erc", "stack-up", "solder mask", "annular ring",
            "nguyên lý", "thư viện", "symbol", "footprint", "bản vẽ"
        ],
        "summary": "Hướng dẫn các bước thiết lập layout, quy tắc vẽ schematic và kiểm tra ERC/DRC cơ bản."
    },
    {
        "title": "Tối ưu thiết kế đường mạch trên mạch in PCB",
        "url": "https://hatakey.com.vn/toi-uu-thiet-ke-duong-mach/",
        "tags": [
            "routing", "autoroute", "đi dây", "độ rộng đường mạch", "trace width",
            "clearance", "khoảng cách", "emi", "crosstalk", "trở kháng", "drc",
            "track", "định tuyến", "đường tín hiệu"
        ],
        "summary": "Kỹ thuật chọn độ rộng trace, khoảng cách cách điện Clearance và tối ưu đường chạy dây giảm nhiễu."
    },
    {
        "title": "Những lưu ý quan trọng về lỗ khoan và via khi đặt mạch PCB tại Hatakey",
        "url": "https://hatakey.com.vn/luu-y-ve-lo-khoan-khi-dat-mach-pcb-tai-hatakey/",
        "tags": [
            "via", "lỗ khoan", "drill", "nc drill", "đường kính via", "hole size",
            "vòng đệm", "dfm", "gerber", "annular ring", "mũi khoan", "via tenting",
            "che phủ via", "24/12"
        ],
        "summary": "Quy chuẩn chọn đường kính via, dung sai mũi khoan và các lưu ý DFM khi xuất file Gerber."
    },
    {
        "title": "Hướng dẫn chọn độ dày lớp đồng (Copper Thickness) trên PCB",
        "url": "https://hatakey.com.vn/do-day-lop-dong-copper-thickness-tren-mach-in-pcb/",
        "tags": [
            "1 oz", "2 oz", "copper pour", "phủ đồng", "đổ đồng", "gnd",
            "dẫn dòng", "tản nhiệt", "etching", "dòng tải", "nguồn công suất"
        ],
        "summary": "Cách tính toán độ dày lớp đồng, khả năng chịu dòng và kỹ thuật phủ đồng tản nhiệt."
    },
    {
        "title": "Công nghệ Via-in-Pad và ứng dụng trong thiết kế mạch PCB",
        "url": "https://hatakey.com.vn/cong-nghe-via-in-pad-nhung-dieu-ban-can-biet-va-cac-huong-dan-thiet-ke/",
        "tags": [
            "via-in-pad", "via trên pad", "tenting via", "bga", "solder mask",
            "mạch nhiều lớp", "hdi", "mạ lấp", "tiết kiệm diện tích"
        ],
        "summary": "Ứng dụng via-in-pad cho chip BGA chân dày đặc và giải pháp mạ lấp phẳng tiết kiệm diện tích."
    },
    {
        "title": "Nguyên tắc thiết kế đường mạch vi sai chống phản xạ tín hiệu",
        "url": "https://hatakey.com.vn/tin-hieu-vi-sai-trong-thiet-ke-mach-in/",
        "tags": [
            "differential pair", "cặp vi sai", "usb", "usb-c", "tốc độ cao",
            "trở kháng 90 ohm", "100 ohm", "impedance", "phản xạ tín hiệu"
        ],
        "summary": "Nguyên tắc cân bằng độ dài đường mạch vi sai và phối hợp trở kháng cho đường USB, cao tần."
    }
]


def _atomic_write_json(path: str, payload) -> None:
    """Ghi JSON UTF-8 không BOM ra file tạm cùng thư mục rồi dùng os.replace()."""
    abs_path = os.path.abspath(path)
    parent_dir = os.path.dirname(abs_path)
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent_dir,
            prefix=f".{os.path.basename(abs_path)}.",
            suffix=".tmp",
            delete=False,
            newline="\n",
        ) as tmp_f:
            tmp_path = tmp_f.name
            json.dump(payload, tmp_f, ensure_ascii=False, indent=2)
            tmp_f.write("\n")
            tmp_f.flush()
            os.fsync(tmp_f.fileno())
        os.replace(tmp_path, abs_path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


class InternalLinkManager:
    """Quản lý quét sitemap, lọc bài kiến thức và tính điểm độ liên quan."""

    def __init__(self, cache_path: str = "assets/hatakey_sitemap_cache.json"):
        if cache_path == "assets/hatakey_sitemap_cache.json" and not os.path.exists(cache_path):
            repo_cache = os.path.join(ROOT, DEFAULT_CACHE_REL)
            if os.path.exists(repo_cache) or not os.path.isdir(os.path.join(os.getcwd(), "assets")):
                cache_path = repo_cache
        self.cache_path = cache_path
        self.articles = self._load_or_refresh_sitemap()

    def _is_sales_page(self, url: str) -> bool:
        """Kiểm tra xem URL có phải là trang bán hàng/dịch vụ cần loại trừ không."""
        for pattern in EXCLUDED_URL_PATTERNS:
            if re.search(pattern, url, re.IGNORECASE):
                return True
        return False

    def _load_or_refresh_sitemap(self) -> List[Dict]:
        """Tải sitemap bài viết từ post-sitemap.xml, kết hợp danh mục chuẩn và lưu cache."""
        now = time.time()
        # 1. Kiểm tra cache còn hạn (< 7 ngày)
        if os.path.exists(self.cache_path):
            try:
                mtime = os.path.getmtime(self.cache_path)
                if now - mtime < 7 * 86400:
                    with open(self.cache_path, "r", encoding="utf-8-sig") as f:
                        cached = json.load(f)
                    if isinstance(cached, list) and len(cached) >= len(DEFAULT_KNOWLEDGE_ARTICLES):
                        return [
                            item for item in cached
                            if isinstance(item, dict) and item.get("url") and not self._is_sales_page(item["url"])
                        ]
            except Exception:
                pass

        # 2. Thử quét post-sitemap.xml
        scraped_articles = []
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HatakeyBot/1.0"}
        try:
            r = requests.get("https://hatakey.com.vn/post-sitemap.xml", headers=headers, timeout=6)
            if r.status_code == 200:
                root = ET.fromstring(r.content)
                ns = {"ns": "http://www.sitemaps.org/schemas/sitemap/0.9"}
                for url_tag in root.findall(".//ns:loc", ns):
                    loc = url_tag.text.strip() if url_tag.text else ""
                    if loc and not self._is_sales_page(loc):
                        slug_part = loc.strip("/").split("/")[-1]
                        tags = [
                            tok for tok in slug_part.split("-")
                            if len(tok) >= 3 and tok.lower() not in SLUG_STOPWORDS
                        ]
                        title = slug_part.replace("-", " ").title()
                        scraped_articles.append({
                            "title": title,
                            "url": loc,
                            "tags": tags,
                            "summary": f"Bài viết chuyên sâu về {title.lower()} trên Blog Điện tử Hatakey."
                        })
        except Exception:
            pass

        # Kết hợp kho chuẩn với sitemap cào được
        combined = []
        seen_urls = set()

        for item in DEFAULT_KNOWLEDGE_ARTICLES:
            seen_urls.add(item["url"])
            combined.append(item)

        for item in scraped_articles:
            if item["url"] not in seen_urls and not self._is_sales_page(item["url"]):
                seen_urls.add(item["url"])
                combined.append(item)

        try:
            _atomic_write_json(self.cache_path, combined)
        except Exception:
            pass

        return combined

    def _collect_article_texts(self, article_data: Dict) -> Tuple[str, str, str]:
        """Trích xuất văn bản theo vùng trọng số (tiêu đề/từ khóa, bảng thông số, thân bài)."""
        art = article_data.get("article", {})
        seo = article_data.get("seo", {})

        heading_parts = [
            str(art.get("title", "")),
            str(seo.get("focus_keyword", "")),
        ]
        table_parts = []
        body_parts = [
            str(art.get("sapo", "")),
            str(seo.get("tags", "")),
            " ".join(str(x) for x in (art.get("key_takeaways") or [])),
        ]

        for sec in art.get("sections", []):
            heading_parts.append(str(sec.get("heading", "")))
            for elem in sec.get("content", []):
                e_type = elem.get("type")
                if e_type == "paragraph":
                    body_parts.append(str(elem.get("text", "")))
                elif e_type == "list":
                    for it in elem.get("items", []):
                        body_parts.append(str(it))
                elif e_type == "table":
                    for h in elem.get("headers", []):
                        table_parts.append(str(h))
                    for row in elem.get("rows", []):
                        for cell in row:
                            table_parts.append(str(cell))

        for q in art.get("faq", []):
            if isinstance(q, dict):
                body_parts.append(str(q.get("question", "")))
                body_parts.append(str(q.get("answer", "")))

        return (
            " ".join(heading_parts).lower(),
            " ".join(table_parts).lower(),
            " ".join(body_parts).lower(),
        )

    def score_relevance_detailed(self, article_data: Dict, limit: int = 3) -> List[Dict]:
        """
        Thuật toán chấm điểm độ liên quan thực chất (Relevance Scoring):
        - Quét tiêu đề H1/H2/H3 + focus_keyword (x3), bảng số liệu (x2), sapo/thân bài/FAQ (x1).
        - Khớp theo ranh giới từ (word boundary) để tránh khớp nhầm chuỗi con.
        - Chỉ giữ bài thực sự liên quan (tối đa `limit`, không ép đủ 3 nếu không đạt ngưỡng).
        """
        headings_text, tables_text, body_text = self._collect_article_texts(article_data)
        seo = article_data.get("seo", {})
        self_slugs = {
            str(s).strip("/").lower()
            for s in (article_data.get("slug"), article_data.get("short_slug"), seo.get("url_slug"))
            if s
        }

        scored = []
        for post in self.articles:
            url = str(post.get("url", "")).strip()
            if not url or self._is_sales_page(url):
                continue
            post_slug = url.strip("/").split("/")[-1].lower()
            if post_slug in self_slugs:
                continue

            score = 0
            matched_tags = []
            for tag in post.get("tags", []):
                tag_lower = str(tag).lower().strip()
                if not tag_lower:
                    continue

                pattern = re.compile(r"(?<!\w)" + re.escape(tag_lower) + r"(?!\w)")
                h_hits = len(pattern.findall(headings_text))
                t_hits = len(pattern.findall(tables_text))
                b_hits = len(pattern.findall(body_text))

                tag_score = (h_hits * 3) + (t_hits * 2) + (b_hits * 1)
                if tag_score > 0:
                    score += tag_score
                    matched_tags.append(tag_lower)

            distinct_hits = len(matched_tags)
            # Chỉ giữ bài viết kiến thức có độ liên quan thực chất (không ép đủ 3 khi điểm yếu)
            if (distinct_hits >= 2 and score >= 4) or score >= 8:
                scored.append({
                    "score": score,
                    "distinct_hits": distinct_hits,
                    "matched_tags": matched_tags,
                    "post": post,
                })

        scored.sort(key=lambda x: (x["score"], x["distinct_hits"]), reverse=True)
        return scored[:max(0, limit)]

    def score_relevance(self, article_data: Dict, limit: int = 3) -> List[Dict]:
        """Trả về danh sách bài viết kiến thức liên quan nhất (tối đa `limit`)."""
        return [item["post"] for item in self.score_relevance_detailed(article_data, limit=limit)]


def append_hyperlink(paragraph, url: str, text: str, color: str = "0066CC", underline: bool = True):
    """Chèn một liên kết Hyperlink bấm được thực sự vào đoạn văn bản Word (chuẩn OpenXML)."""
    clean_txt = clean_xml_text(text)
    clean_url = clean_xml_text(url)

    part = paragraph.part
    r_id = part.relate_to(clean_url, docx.opc.constants.RELATIONSHIP_TYPE.HYPERLINK, is_external=True)

    hyperlink = parse_xml(
        f'<w:hyperlink xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        f'r:id="{r_id}" w:history="1"/>'
    )

    new_run = parse_xml(
        f'<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:rPr>'
        f'<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/>'
        f'<w:color w:val="{color}"/>'
        f'{"<w:u w:val=\"single\"/>" if underline else ""}'
        f'</w:rPr>'
        f'</w:r>'
    )
    t = parse_xml(
        f'<w:t xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xml:space="preserve"/>'
    )
    t.text = clean_txt
    new_run.append(t)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)
    return hyperlink


def link_article_json(json_path: str, limit: int = 3, cache_path: Optional[str] = None) -> List[Dict]:
    """Đọc article_data.json, chấm điểm bài viết kiến thức liên quan, ghi vào related_articles và in báo cáo."""
    if not os.path.exists(json_path):
        raise FileNotFoundError(f"Không tìm thấy file JSON: {json_path}")

    with open(json_path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"File '{json_path}' không phải JSON object hợp lệ.")

    mgr = InternalLinkManager(cache_path=cache_path) if cache_path else InternalLinkManager()
    detailed = mgr.score_relevance_detailed(data, limit=min(max(0, limit), 3))

    related_items = [
        {
            "title": entry["post"]["title"],
            "url": entry["post"]["url"],
            "summary": entry["post"].get("summary", ""),
        }
        for entry in detailed
    ]

    data["related_articles"] = related_items
    _atomic_write_json(json_path, data)

    print(f"Tổng số bài viết kiến thức trong kho: {len(mgr.articles)}")
    print(f"Đã cập nhật trường 'related_articles' ({len(related_items)} bài) vào: {json_path}")
    if related_items:
        print("\nDanh sách Bài viết liên quan đã gắn (để Reviewer kiểm duyệt):")
        for idx, entry in enumerate(detailed, 1):
            p = entry["post"]
            tags_preview = ", ".join(entry["matched_tags"][:6])
            print(
                f" {idx}. [{p['title']}]({p['url']}) "
                f"[score={entry['score']}, hits={entry['distinct_hits']}: {tags_preview}]"
            )
            if p.get("summary"):
                print(f"    Tóm tắt: {p['summary']}")
    else:
        print("\n[!] Không có bài viết kiến thức nào đạt ngưỡng liên quan thực chất (giữ danh sách rỗng []).")

    return related_items


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Hatakey Internal Linker: Chấm điểm và gắn link bài viết kiến thức liên quan cho bài Web."
    )
    parser.add_argument(
        "--json", "-j",
        type=str,
        default=None,
        help="Đường dẫn tới output/<folder_slug>/article_data.json để chấm điểm và cập nhật trường related_articles.",
    )
    parser.add_argument(
        "--limit", "-l",
        type=int,
        default=3,
        help="Số lượng bài viết liên quan tối đa (mặc định: 3).",
    )
    parser.add_argument(
        "--cache",
        type=str,
        default=None,
        help="Đường dẫn file cache sitemap tùy chọn.",
    )
    args = parser.parse_args()

    if args.json:
        try:
            link_article_json(args.json, limit=args.limit, cache_path=args.cache)
        except Exception as e:
            print(f"[LỖI] {e}", file=sys.stderr, flush=True)
            sys.exit(1)
        return

    mgr = InternalLinkManager(cache_path=args.cache) if args.cache else InternalLinkManager()
    print(f"Tổng số bài viết kiến thức: {len(mgr.articles)}")
    sample_article = {
        "article": {
            "title": "Tích Hợp Altium MCP Với Claude Code Thiết Kế PCB",
            "sections": [
                {
                    "heading": "Bố trí linh kiện (Placement) và Autorouting",
                    "content": [
                        {"type": "paragraph", "text": "Kỹ thuật sắp xếp linh kiện và chạy autorouting trên bo mạch 2 lớp với thông số clearance 0.20 mm, via 24/12 mil và kiểm tra luật thiết kế DRC."}
                    ]
                }
            ]
        }
    }
    top_3 = mgr.score_relevance(sample_article, limit=args.limit)
    print("\nKết quả chấm điểm 3 bài viết liên quan nhất:")
    for i, p in enumerate(top_3, 1):
        print(f" {i}. [{p['title']}]({p['url']}) – {p.get('summary', '')}")


if __name__ == "__main__":
    main()
