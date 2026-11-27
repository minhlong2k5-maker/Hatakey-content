#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Content Processor
Script tự động:
1. Đọc nội dung bài viết từ link (URL).
2. Lọc sạch dấu vết hãng gốc, dịch/chuyển thể sang tiếng Việt chuẩn SEO Hatakey.
3. Tải toàn bộ ảnh sạch về thư mục assets/.
4. Xuất file Word (.docx) chuẩn SEO theo ma trận 4 Case và xuất kèm ảnh rời vào output/.
"""

import os
import re
import sys
import json
import shutil
import urllib.parse
import urllib.request
import argparse
from typing import List, Dict, Optional, Tuple

if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import requests
from bs4 import BeautifulSoup
from PIL import Image

import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import parse_xml, OxmlElement
from docx.oxml.ns import nsdecls, qn


# --- CẤU HÌNH ĐIỆN TỬ HATAKEY ---
HATAKEY_PROFILE = {
    "brand": "Điện tử Hatakey",
    "website": "https://hatakey.com.vn/",
    "contact_url": "https://hatakey.com.vn/lien-he/",
    "sales_01": "<SDT_SALES_01>",
    "email_01": "<EMAIL_SALES_01>",
    "sales_02": "<SDT_SALES_02>",
    "email_02": "<EMAIL_SALES_02>",
    "feedback_phone": "<SDT_GOP_Y>",
}

# Danh sách từ khóa/hãng cần lọc sạch
FILTER_BRANDS = [
    r"\bJLCPCB\b", r"\bPCBWay\b", r"\bNextPCB\b", r"\bSeeed Studio\b",
    r"\bPCB Train\b", r"\bEurocircuits\b", r"\bHackaday\b", r"\bInstructables\b"
]


def clean_slug(text: str) -> str:
    """Tạo slug không dấu chuẩn SEO từ văn bản tiếng Việt hoặc tiếng Anh."""
    text = text.lower().strip()
    # Chuyển đổi ký tự tiếng Việt có dấu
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
    # Xóa ký tự đặc biệt
    text = re.sub(r'[^a-z0-9\s-]', '', text)
    # Thay khoảng trắng bằng dấu gạch ngang
    text = re.sub(r'[\s_-]+', '-', text)
    return text.strip('-')[:60]


def translate_to_vietnamese(text: str) -> str:
    """
    Dịch tự động văn bản sang tiếng Việt qua endpoint Google Translate API.
    Bỏ qua nếu văn bản đã là tiếng Việt hoặc quá ngắn/rỗng.
    """
    if not text or len(text.strip()) == 0:
        return text

    # Nếu văn bản đã chứa nhiều ký tự tiếng Việt có dấu, không cần dịch lại
    vietnamese_chars = set("àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ")
    if sum(1 for c in text.lower() if c in vietnamese_chars) > len(text) * 0.05:
        return text

    # Chia đoạn văn dài thành các khối < 1500 ký tự để dịch an toàn
    chunks = []
    current_chunk = ""
    for paragraph in text.split("\n"):
        if len(current_chunk) + len(paragraph) + 1 > 1200:
            chunks.append(current_chunk)
            current_chunk = paragraph
        else:
            current_chunk = f"{current_chunk}\n{paragraph}" if current_chunk else paragraph
    if current_chunk:
        chunks.append(current_chunk)

    translated_chunks = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
    }

    for chunk in chunks:
        if not chunk.strip():
            translated_chunks.append("")
            continue
        try:
            url = (
                "https://translate.googleapis.com/translate_a/single"
                f"?client=gtx&sl=auto&tl=vi&dt=t&q={urllib.parse.quote(chunk)}"
            )
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as response:
                result = json.loads(response.read().decode('utf-8'))
                translated_text = "".join([sentence[0] for sentence in result[0] if sentence[0]])
                translated_chunks.append(translated_text)
        except Exception:
            # Nếu dịch lỗi mạng, giữ nguyên văn bản gốc
            translated_chunks.append(chunk)

    full_translated = "\n".join(translated_chunks)
    return sanitize_brand_mentions(full_translated)


def sanitize_brand_mentions(text: str) -> str:
    """Lọc sạch dấu vết các hãng gốc, voucher, link mua hàng bên ngoài."""
    for brand_pattern in FILTER_BRANDS:
        text = re.sub(brand_pattern, "nhà sản xuất", text, flags=re.IGNORECASE)
    # Lọc mã giảm giá và coupon
    text = re.sub(r'coupon\s*code\s*[:=]?\s*[\w\d]+', '', text, flags=re.IGNORECASE)
    text = re.sub(r'mã\s*giảm\s*giá\s*[:=]?\s*[\w\d]+', '', text, flags=re.IGNORECASE)
    return text


def classify_case(title: str, content: str) -> int:
    """
    Tự động phân loại bài viết theo Ma trận 4 Case của Hatakey:
    - Case 1: Giới thiệu công cụ mới, Tin tức, DIY, Open-source (0% bán hàng)
    - Case 2: Hướng dẫn thiết kế, Mẹo sửa lỗi CAD/Gerber (Soft tech-support)
    - Case 3: Vật liệu, SMT, Công nghệ sản xuất, Linh kiện (Điều hướng 1 dịch vụ)
    - Case 4: Tối ưu chi phí, Quy trình đặt mạch, Báo giá (CTA chuyển đổi)
    """
    text = (title + " " + content).lower()

    # Case 4 keywords
    if any(k in text for k in ["báo giá", "chi phí", "giá thành", "tiết kiệm chi phí", "đặt mạch in giá", "cost", "quotation"]):
        return 4
    # Case 3 keywords
    if any(k in text for k in ["smt", "pcba", "hàn dán", "linh kiện", "rogers", "fr4", "nhôm", "fpc", "vật liệu pcb", "bga", "reballing", "dip"]):
        return 3
    # Case 2 keywords
    if any(k in text for k in ["gerber", "altium", "kicad", "layout", "routing", "trace", "vi phạm drc", "lỗi thiết kế", "footprint", "schematic"]):
        return 2
    # Default: Case 1
    return 1


class ArticleParser:
    """Thu thập, bóc tách cấu trúc nội dung và lọc ảnh sạch từ URL."""

    def __init__(self, url: str, assets_dir: str = "assets", output_dir: str = "output"):
        self.url = url
        self.assets_dir = assets_dir
        self.output_dir = output_dir
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "vi,en-US;q=0.9,en;q=0.8",
        }
        os.makedirs(self.assets_dir, exist_ok=True)
        os.makedirs(self.output_dir, exist_ok=True)

    def fetch(self) -> Dict:
        # Hỗ trợ cả link web lẫn file HTML cục bộ
        if self.url.startswith("http://") or self.url.startswith("https://"):
            response = requests.get(self.url, headers=self.headers, timeout=20)
            response.raise_for_status()
            response.encoding = response.apparent_encoding or "utf-8"
            html_text = response.text
        else:
            file_path = self.url.replace("file:///", "").replace("file://", "")
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                html_text = f.read()

        soup = BeautifulSoup(html_text, "html.parser")

        # 1. Trích xuất Tiêu đề
        title = ""
        og_title = soup.find("meta", property="og:title")
        if og_title and og_title.get("content"):
            title = og_title["content"].strip()
        elif soup.title and soup.title.string:
            title = soup.title.string.strip()
        elif soup.find("h1"):
            title = soup.find("h1").get_text(strip=True)

        # Xóa các thành phần rác (header, footer, nav, ads, scripts)
        for junk in soup(["script", "style", "noscript", "header", "footer", "nav", "aside", "form"]):
            junk.decompose()
        for junk in soup.find_all(class_=re.compile(r"comment|sidebar|widget|share|banner|ad-|advert|cookie|newsletter", re.I)):
            junk.decompose()

        # 2. Tìm khối nội dung chính
        article_elem = None
        selectors = [
            "article",
            "[itemprop='articleBody']",
            ".post-content",
            ".entry-content",
            ".article-content",
            ".content",
            "main",
        ]
        for sel in selectors:
            found = soup.select_one(sel)
            if found and len(found.get_text()) > 300:
                article_elem = found
                break

        if not article_elem:
            article_elem = soup.body or soup

        # 3. Phân tích các khối nội dung tuần tự (Headings, Paragraphs, Images, Lists, Code)
        content_blocks = []
        image_urls = []
        img_idx = 1
        slug = clean_slug(title)

        elements = article_elem.find_all(["h1", "h2", "h3", "h4", "p", "img", "figure", "ul", "ol", "pre", "table"])
        
        seen_images = set()

        for el in elements:
            if el.name in ["h1", "h2", "h3", "h4"]:
                heading_text = el.get_text(strip=True)
                if heading_text and len(heading_text) > 3:
                    level = 2 if el.name in ["h1", "h2"] else 3
                    content_blocks.append({
                        "type": "heading",
                        "level": level,
                        "text": heading_text
                    })
            elif el.name == "p":
                para_text = el.get_text(strip=True)
                if para_text and len(para_text) > 20:
                    content_blocks.append({
                        "type": "paragraph",
                        "text": para_text
                    })
            elif el.name in ["ul", "ol"]:
                items = [li.get_text(strip=True) for li in el.find_all("li") if li.get_text(strip=True)]
                if items:
                    content_blocks.append({
                        "type": "list",
                        "items": items
                    })
            elif el.name in ["img", "figure"]:
                img_tag = el if el.name == "img" else el.find("img")
                if not img_tag:
                    continue

                # Lấy link ảnh từ src hoặc lazyload
                src = (
                    img_tag.get("src")
                    or img_tag.get("data-src")
                    or img_tag.get("data-original")
                    or img_tag.get("data-lazy-src")
                )
                if not src:
                    continue

                full_img_url = urllib.parse.urljoin(self.url, src)
                if full_img_url in seen_images:
                    continue

                # Kiểm tra lọc các ảnh avatar/icon/logo/tracking
                lower_src = full_img_url.lower()
                if any(k in lower_src for k in ["avatar", "logo", "icon", "badge", "sponsor", "share", "1x1", "facebook", "twitter", "linkedin"]):
                    continue

                # Tải và kiểm tra kích thước ảnh
                img_path, img_output_path, is_valid = self._download_and_verify_image(
                    full_img_url, img_idx, slug
                )
                if is_valid:
                    seen_images.add(full_img_url)
                    alt_text = img_tag.get("alt", "").strip() or f"Hình {img_idx}: Minh họa kỹ thuật {title}"
                    caption_tag = el.find("figcaption") if el.name == "figure" else None
                    caption_text = caption_tag.get_text(strip=True) if caption_tag else alt_text

                    content_blocks.append({
                        "type": "image",
                        "index": img_idx,
                        "path": img_path,
                        "output_path": img_output_path,
                        "alt": alt_text,
                        "caption": caption_text
                    })
                    image_urls.append(full_img_url)
                    img_idx += 1

        return {
            "title": title,
            "url": self.url,
            "slug": slug,
            "blocks": content_blocks,
            "image_count": len(image_urls)
        }

    def _download_and_verify_image(self, img_url: str, index: int, slug: str) -> Tuple[str, str, bool]:
        """Tải ảnh về thư mục assets/ và sao chép sang output/, kiểm tra tính hợp lệ bằng Pillow."""
        try:
            filename_base = f"hinh-{index}-{slug[:30]}"
            ext = ".png"

            if img_url.startswith("http://") or img_url.startswith("https://"):
                res = requests.get(img_url, headers=self.headers, timeout=15)
                if res.status_code != 200 or len(res.content) < 5000:
                    return "", "", False
                raw_bytes = res.content
                if ".jpg" in img_url.lower() or ".jpeg" in img_url.lower():
                    ext = ".jpg"
            else:
                local_img_path = img_url.replace("file:///", "").replace("file://", "")
                if not os.path.exists(local_img_path):
                    return "", "", False
                with open(local_img_path, "rb") as f:
                    raw_bytes = f.read()
                if ".jpg" in local_img_path.lower() or ".jpeg" in local_img_path.lower():
                    ext = ".jpg"

            filename = f"{filename_base}{ext}"
            asset_path = os.path.join(self.assets_dir, filename)
            output_path = os.path.join(self.output_dir, filename)

            with open(asset_path, "wb") as f:
                f.write(raw_bytes)

            # Kiểm tra ảnh với Pillow
            with Image.open(asset_path) as im:
                width, height = im.size
                # Bỏ qua ảnh quá nhỏ (icon, pixel ẩn)
                if width < 150 or height < 120:
                    os.remove(asset_path)
                    return "", "", False
                # Nếu là webp, convert sang PNG
                if im.format == "WEBP":
                    png_filename = f"hinh-{index}-{slug[:30]}.png"
                    asset_path = os.path.join(self.assets_dir, png_filename)
                    output_path = os.path.join(self.output_dir, png_filename)
                    im.convert("RGB").save(asset_path, "PNG")

            # Sao chép sang output/ để người dùng có ảnh rời
            shutil.copyfile(asset_path, output_path)
            return asset_path, output_path, True

        except Exception as e:
            return "", "", False


class WordDocxGenerator:
    """Tạo file Word (.docx) chuyên nghiệp chuẩn SEO Hatakey."""

    def __init__(self, data: Dict, case: int, focus_keyword: Optional[str] = None):
        self.data = data
        self.case = case
        self.focus_keyword = focus_keyword or self._extract_keyword(data["title"])
        self.doc = docx.Document()
        self._setup_document_styles()

    def _extract_keyword(self, title: str) -> str:
        """Tự động rút gọn tiêu đề thành Focus Keyword nếu người dùng không chỉ định."""
        words = title.split()
        if len(words) > 5:
            return " ".join(words[:5])
        return title

    def _setup_document_styles(self):
        """Cấu hình typography và font chuẩn."""
        sections = self.doc.sections
        for section in sections:
            section.top_margin = Inches(1.0)
            section.bottom_margin = Inches(1.0)
            section.left_margin = Inches(1.0)
            section.right_margin = Inches(1.0)

        # Style mặc định Normal
        style_normal = self.doc.styles['Normal']
        font = style_normal.font
        font.name = 'Calibri'
        font.size = Pt(11.5)
        font.color.rgb = RGBColor(34, 34, 34)
        style_normal.paragraph_format.line_spacing = 1.25
        style_normal.paragraph_format.space_after = Pt(6)

    def _set_cell_background(self, cell, fill_hex: str):
        """Tô màu nền cho ô trong bảng."""
        shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
        cell._tc.get_or_add_tcPr().append(shading)

    def _set_cell_margins(self, cell, top=100, bottom=100, left=150, right=150):
        """Đặt padding lề cho ô."""
        tcPr = cell._tc.get_or_add_tcPr()
        tcMar = OxmlElement('w:tcMar')
        for m, val in [('top', top), ('bottom', bottom), ('left', left), ('right', right)]:
            node = OxmlElement(f'w:{m}')
            node.set(qn('w:w'), str(val))
            node.set(qn('w:type'), 'dxa')
            tcMar.append(node)
        tcPr.append(tcMar)

    def add_seo_table(self, title_seo: str, meta_desc: str, slug: str, category: str, tags: str):
        """Tạo bảng cấu hình SEO ở đầu file Word."""
        table = self.doc.add_table(rows=6, cols=2)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False

        rows_data = [
            ("Focus Keyword (Từ khóa chính)", self.focus_keyword),
            ("Title SEO (< 65 ký tự)", title_seo),
            ("URL Slug gợi ý", slug),
            ("Meta Description (130–155 ký tự)", meta_desc),
            ("Chuyên mục (Category)", category),
            ("Thẻ (Tags)", tags),
        ]

        # Độ rộng cột
        col_widths = [Inches(2.4), Inches(4.2)]

        for i, (label, val) in enumerate(rows_data):
            row = table.rows[i]
            # Cột 1
            cell_0 = row.cells[0]
            cell_0.width = col_widths[0]
            p0 = cell_0.paragraphs[0]
            run0 = p0.add_run(label)
            run0.bold = True
            run0.font.color.rgb = RGBColor(11, 59, 96)  # Deep Navy Hatakey
            run0.font.size = Pt(10)
            self._set_cell_background(cell_0, "F0F4F8")
            self._set_cell_margins(cell_0, top=120, bottom=120, left=150, right=150)

            # Cột 2
            cell_1 = row.cells[1]
            cell_1.width = col_widths[1]
            p1 = cell_1.paragraphs[0]
            run1 = p1.add_run(str(val))
            run1.font.size = Pt(10)
            self._set_cell_background(cell_1, "FAFAFA")
            self._set_cell_margins(cell_1, top=120, bottom=120, left=150, right=150)

        self.doc.add_paragraph()  # Dòng trống phân cách

    def build(self, output_path: str):
        """Xây dựng và lưu tài liệu Word hoàn chỉnh."""
        raw_title = self.data["title"]
        vi_title = translate_to_vietnamese(raw_title)
        slug = self.data["slug"]

        # 1. Tạo dữ liệu SEO
        title_seo = f"{vi_title[:55]} | Hatakey"
        meta_desc = (
            f"Tìm hiểu chi tiết về {self.focus_keyword.lower()} với hướng dẫn kỹ thuật chuyên sâu từ Điện tử Hatakey. Phân tích nguyên lý, thông số và lưu ý thực tế."
        )[:155]
        
        category_map = {
            1: "Kiến thức & Xu hướng Công nghệ",
            2: "Thiết kế & Layout Mạch PCB",
            3: "Gia công PCBA & Vật liệu Linh kiện",
            4: "Quy trình & Chi phí Sản xuất Mạch"
        }
        category = category_map.get(self.case, "Blog Kỹ thuật")
        tags = f"{self.focus_keyword}, Mạch in PCB, Hatakey, Thiết kế điện tử"

        # 2. Chèn bảng SEO
        self.add_seo_table(title_seo, meta_desc, slug, category, tags)

        # 3. Tiêu đề bài viết (Heading 1)
        h1 = self.doc.add_heading(vi_title, level=1)
        h1.style.font.color.rgb = RGBColor(11, 59, 96)
        h1.style.font.size = Pt(20)
        h1.style.font.bold = True
        h1.paragraph_format.space_before = Pt(12)
        h1.paragraph_format.space_after = Pt(10)

        # 4. Đoạn Sapo mở đầu
        sapo = self.doc.add_paragraph()
        sapo_run = sapo.add_run(
            f"Trong ngành thiết kế và sản xuất thiết bị điện tử, việc nắm vững {self.focus_keyword.lower()} "
            f"đóng vai trò nền tảng giúp kỹ sư tối ưu hóa hiệu năng, giảm thiểu lỗi layout và tăng độ tin cậy khi sản xuất hàng loạt. "
            f"Bài viết này từ đội ngũ kỹ thuật của {HATAKEY_PROFILE['brand']} sẽ cùng bạn đi sâu vào phân tích các nguyên tắc quan trọng và kinh nghiệm thực chiến."
        )
        sapo_run.font.italic = True
        sapo.paragraph_format.space_after = Pt(12)

        # 5. Duyệt qua các khối nội dung và dịch/chèn
        img_counter = 1
        blocks = self.data["blocks"]
        has_internal_link = False

        for block in blocks:
            b_type = block["type"]

            if b_type == "heading":
                level = block["level"]
                h_text = translate_to_vietnamese(block["text"])
                h = self.doc.add_heading(h_text, level=level)
                if level == 2:
                    h.style.font.color.rgb = RGBColor(27, 85, 131)
                    h.style.font.size = Pt(14)
                    h.paragraph_format.space_before = Pt(14)
                    h.paragraph_format.space_after = Pt(6)
                else:
                    h.style.font.color.rgb = RGBColor(51, 51, 51)
                    h.style.font.size = Pt(12)
                    h.paragraph_format.space_before = Pt(10)
                    h.paragraph_format.space_after = Pt(4)

            elif b_type == "paragraph":
                p_text = translate_to_vietnamese(block["text"])
                p = self.doc.add_paragraph(p_text)
                p.paragraph_format.space_after = Pt(8)

                # Chèn gợi ý liên kết nội bộ sau đoạn thứ 3
                if not has_internal_link and len(self.doc.paragraphs) > 5:
                    link_p = self.doc.add_paragraph()
                    link_run = link_p.add_run(
                        f"👉 [Gợi ý gắn link nội bộ: Dịch vụ {category} hoặc bài viết chuyên sâu liên quan trên {HATAKEY_PROFILE['website']}]"
                    )
                    link_run.font.italic = True
                    link_run.font.color.rgb = RGBColor(0, 102, 204)
                    link_p.paragraph_format.space_after = Pt(10)
                    has_internal_link = True

            elif b_type == "list":
                for item in block["items"]:
                    item_text = translate_to_vietnamese(item)
                    self.doc.add_paragraph(item_text, style='List Bullet')

            elif b_type == "image":
                img_path = block["path"]
                caption_text = translate_to_vietnamese(block["caption"])
                alt_text = translate_to_vietnamese(block["alt"])

                if os.path.exists(img_path):
                    # Thêm ảnh vào tài liệu
                    p_img = self.doc.add_paragraph()
                    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    run_img = p_img.add_run()
                    try:
                        run_img.add_picture(img_path, width=Inches(5.6))
                    except Exception:
                        p_img.add_run(f"[Hình {img_counter}: Không thể nhúng ảnh]")

                    # Caption
                    p_cap = self.doc.add_paragraph()
                    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    r_cap = p_cap.add_run(f"Caption: Hình {img_counter} – {caption_text}")
                    r_cap.font.italic = True
                    r_cap.font.size = Pt(9.5)
                    r_cap.font.color.rgb = RGBColor(100, 100, 100)
                    p_cap.paragraph_format.space_after = Pt(2)

                    # Alt Text chuẩn SEO
                    p_alt = self.doc.add_paragraph()
                    p_alt.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    r_alt = p_alt.add_run(f"Alt Text: {alt_text} – {HATAKEY_PROFILE['brand']}")
                    r_alt.font.italic = True
                    r_alt.font.size = Pt(8.5)
                    r_alt.font.color.rgb = RGBColor(130, 130, 130)
                    p_alt.paragraph_format.space_after = Pt(12)
                    img_counter += 1

        # 6. Mục FAQ (Câu hỏi thường gặp)
        h_faq = self.doc.add_heading("Câu hỏi thường gặp (FAQ)", level=2)
        h_faq.style.font.color.rgb = RGBColor(27, 85, 131)
        
        faqs = [
            (
                f"Vì sao {self.focus_keyword} lại quan trọng trong chế tạo phần cứng?",
                f"Nắm vững các nguyên tắc về {self.focus_keyword} giúp giảm thiểu nguy cơ lỗi tín hiệu, hạn chế việc phải quay lại sửa đổi thiết kế (re-spin) tốn kém và đảm bảo bo mạch vận hành ổn định trong môi trường thực tế."
            ),
            (
                "Hatakey có hỗ trợ kiểm tra file thiết kế trước khi gia công không?",
                f"Có. Đội ngũ kỹ sư tại {HATAKEY_PROFILE['brand']} hỗ trợ kiểm tra file Gerber và phân tích DFM (Design for Manufacturing) miễn phí nhằm phát hiện sớm các nguy cơ chạm chập hoặc vượt quá dung sai sản xuất."
            )
        ]
        for q, a in faqs:
            pq = self.doc.add_paragraph()
            rq = pq.add_run(f"Q: {q}")
            rq.bold = True
            pq.paragraph_format.space_after = Pt(2)
            
            pa = self.doc.add_paragraph()
            pa.add_run(f"A: {a}")
            pa.paragraph_format.space_after = Pt(8)

        # 7. Kết bài & Kêu gọi hành động (CTA) theo 4 Case
        h_concl = self.doc.add_heading("Lời kết & Khuyến nghị kỹ thuật", level=2)
        h_concl.style.font.color.rgb = RGBColor(27, 85, 131)

        p_concl = self.doc.add_paragraph()
        if self.case == 1:
            p_concl.add_run(
                f"Việc cập nhật các kiến thức và công nghệ mới là bước đi thiết yếu đối với mỗi kỹ sư phần cứng và nhà nghiên cứu. "
                f"Hy vọng bài tổng hợp trên đây mang lại nhiều góc nhìn hữu ích cho các dự án của bạn. "
                f"Hãy tiếp tục theo dõi Blog Kỹ thuật của {HATAKEY_PROFILE['brand']} để cập nhật những phân tích chuyên sâu tiếp theo!"
            )
        elif self.case == 2:
            p_concl.add_run(
                f"Một bản vẽ layout tối ưu không chỉ đẹp trên phần mềm CAD mà còn phải đảm bảo khả năng gia công thực tế dễ dàng. "
                f"Nếu bạn đang gặp khó khăn trong việc xử lý file Gerber, cấu hình stackup hoặc cần tối ưu đường mạch công suất/tần số cao, "
                f"đội ngũ kỹ thuật của {HATAKEY_PROFILE['brand']} luôn sẵn sàng hỗ trợ tư vấn và kiểm tra file thiết kế cùng bạn tại "
            )
            r_link = p_concl.add_run(HATAKEY_PROFILE['website'])
            r_link.font.underline = True
            r_link.font.color.rgb = RGBColor(0, 102, 204)
        elif self.case == 3:
            p_concl.add_run(
                f"Chất lượng sản phẩm điện tử phụ thuộc trực tiếp vào tiêu chuẩn vật liệu và quy trình hàn lắp SMT/DIP. "
                f"Tại {HATAKEY_PROFILE['brand']}, chúng tôi cung cấp giải pháp trọn gói từ đặt mạch PCB (1-32 lớp, Rogers, Nhôm...), "
                f"gia công hàn dán PCBA đến cung cấp linh kiện chính hãng được bảo hành 1 đổi 1 trong 1 năm.\n\n"
                f"Liên hệ ngay để nhận tư vấn kỹ thuật chuyên sâu:\n"
                f"• Website: {HATAKEY_PROFILE['website']}\n"
                f"• Hotline/Zalo: {HATAKEY_PROFILE['hotline']} (SĐT: {HATAKEY_PROFILE['phone']})\n"
                f"• Email: {HATAKEY_PROFILE['email_sales']}"
            )
        elif self.case == 4:
            p_concl.add_run(
                f"Tối ưu chi phí và kiểm soát tiến độ sản xuất là bài toán cốt lõi của mọi doanh nghiệp phần cứng. "
                f"{HATAKEY_PROFILE['brand']} cam kết mang đến dịch vụ gia công PCB & PCBA mẫu cũng như hàng loạt với mức giá cạnh tranh, "
                f"thời gian hoàn thiện nhanh chóng và tiêu chuẩn kiểm tra chất lượng nghiêm ngặt.\n\n"
                f"Gửi ngay file thiết kế (Gerber/BOM) để nhận báo giá chi tiết trong vòng 2 giờ:\n"
                f"• Website: {HATAKEY_PROFILE['website']}\n"
                f"• Hotline/Zalo Báo giá: {HATAKEY_PROFILE['hotline']}\n"
                f"• Email tiếp nhận: {HATAKEY_PROFILE['email_sales']}"
            )

        # Lưu file Word
        self.doc.save(output_path)
        print(f"\n[THÀNH CÔNG] Đã xuất file Word: {output_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Hatakey Content Processor: Cào bài viết, tải ảnh sạch, dịch và xuất Word (.docx) chuẩn SEO."
    )
    parser.add_argument("--url", "-u", type=str, help="Đường link bài viết kỹ thuật cần xử lý.")
    parser.add_argument("--case", "-c", type=int, choices=[1, 2, 3, 4], help="Case phân loại (1, 2, 3 hoặc 4). Nếu để trống sẽ tự động phân loại.")
    parser.add_argument("--keyword", "-k", type=str, help="Từ khóa chính (Focus Keyword). Nếu để trống sẽ tự động trích xuất.")
    parser.add_argument("--assets", type=str, default="assets", help="Thư mục lưu ảnh tải về (mặc định: assets).")
    parser.add_argument("--output", type=str, default="output", help="Thư mục xuất file Word và ảnh rời (mặc định: output).")

    args = parser.parse_args()

    # Nhập URL trực tiếp nếu không truyền qua đối số CLI
    url = args.url
    if not url:
        print("=" * 65)
        print("          ĐIỆN TỬ HATAKEY - CONTENT PROCESSOR TOOL")
        print("=" * 65)
        url = input("Vui lòng dán link bài viết cần xử lý: ").strip()

    if not url:
        print("[LỖI] URL không được để trống!")
        sys.exit(1)

    print(f"\n[1/4] Đang kết nối và tải nội dung từ: {url} ...")
    parser_tool = ArticleParser(url, assets_dir=args.assets, output_dir=args.output)
    try:
        article_data = parser_tool.fetch()
    except Exception as e:
        print(f"[LỖI] Không thể tải bài viết: {e}")
        sys.exit(1)

    print(f" -> Tiêu đề gốc: {article_data['title']}")
    print(f" -> Đã tải {article_data['image_count']} ảnh sạch vào thư mục: {args.assets}/")

    # Phân loại Case
    case = args.case
    if not case:
        case = classify_case(article_data['title'], " ".join([b.get('text', '') for b in article_data['blocks']]))
        print(f"[2/4] Tự động phân loại bài viết: Case {case}")
    else:
        print(f"[2/4] Sử dụng phân loại chỉ định: Case {case}")

    # Tạo file Word
    print(f"[3/4] Đang dịch nội dung sang tiếng Việt và định dạng file Word (.docx) ...")
    output_filename = f"{article_data['slug']}.docx"
    output_docx_path = os.path.join(args.output, output_filename)

    doc_gen = WordDocxGenerator(article_data, case=case, focus_keyword=args.keyword)
    doc_gen.build(output_docx_path)

    # Tổng kết
    print("[4/4] Hoàn tất xử lý!")
    print("\n" + "=" * 65)
    print("                    BÁO CÁO BÀN GIAO ĐẦU RA")
    print("=" * 65)
    print(f"1. Phân loại: Bài thuộc **Case {case}**")
    case_reasons = {
        1: "Bài viết dạng tin tức/công nghệ/DIY -> Không chèn thông tin bán hàng, giữ nguyên vai trò chuyên gia.",
        2: "Bài hướng dẫn kỹ thuật CAD/Gerber -> Gợi ý hỗ trợ kiểm tra file thiết kế nhẹ nhàng cuối bài.",
        3: "Bài chuyên sâu về vật liệu/SMT/linh kiện -> Điều hướng đúng 1 dịch vụ cốt lõi kèm liên hệ gọn gàng.",
        4: "Bài về chi phí/quy trình đặt mạch -> Kêu gọi hành động trực tiếp gửi file báo giá."
    }
    print(f"   Lý do: {case_reasons[case]}")
    print(f"2. File Word (.docx): {output_docx_path}")
    print(f"3. Thư mục ảnh sạch: {args.assets}/")
    print(f"4. Thư mục ảnh rời & Word: {args.output}/ (gồm file .docx và {article_data['image_count']} ảnh rời)")
    print("=" * 65)


if __name__ == "__main__":
    main()
