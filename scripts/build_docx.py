#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Word Builder (JSON -> DOCX + Images)
Bản nâng cấp tối ưu hóa thị giác và liên kết nội bộ:
1. Sửa triệt để lỗi cắt mất góc ảnh trong Thumbnail:
   - Tự động crop bỏ vùng text bên trái (0 -> 38%) của banner gốc hoặc dùng ảnh bo mạch sạch.
   - Dùng tỷ lệ co giãn fit-contain (Image.Resampling.LANCZOS) đặt gọn gàng trong khung bo góc, không bị cắt xén linh kiện.
2. Việt hóa sơ đồ khối kỹ thuật (như Hình 2 / orig_03.png):
   - Tự động vẽ đè thanh chú thích tiếng Việt chuyên ngành sắc nét ở đáy sơ đồ.
3. Tích hợp scripts/internal_linker.py chèn Hyperlink thật của hatakey.com.vn:
   - Tự động so khớp ngữ cảnh và tạo thẻ Hyperlink bấm được thật sự (màu xanh, gạch chân).
4. Tuân thủ 100% 4 quy tắc an toàn Word:
   - Không can thiệp XML thủ công gây lỗi OpenXML (dùng Table Grid chuẩn).
   - Làm sạch mọi ảnh sang true RGB PNG trước khi nhúng.
   - Loại bỏ ký tự điều khiển XML 1.0 không hợp lệ.
   - Đường dẫn ngắn gọn (output/<short_slug>/bai-viet.docx).
"""

import os
import re
import sys
import json
import shutil
import argparse
from typing import Dict, List, Any, Optional

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps

import docx
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT

# Nạp module liên kết nội bộ Hatakey
try:
    from internal_linker import InternalLinkManager, append_hyperlink
except ImportError:
    from scripts.internal_linker import InternalLinkManager, append_hyperlink

# Nạp module logo thương hiệu Hatakey
try:
    from brand_logo import get_logo_path, apply_logo_to_image
except ImportError:
    try:
        from scripts.brand_logo import get_logo_path, apply_logo_to_image
    except ImportError:
        get_logo_path = None
        apply_logo_to_image = None

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


def clean_xml_text(val: Any) -> str:
    """Loại bỏ triệt để các ký tự điều khiển không hợp lệ trong XML 1.0."""
    if val is None:
        return ""
    if not isinstance(val, str):
        val = str(val)
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', val)


def shorten_name(slug: str, max_chars: int = 25) -> str:
    """Rút gọn slug dài thành tên thư mục ngắn gọn an toàn cho Windows."""
    slug = slug.strip().strip("-")
    if len(slug) <= max_chars:
        return slug
    parts = slug.split("-")
    short_parts = []
    curr_len = 0
    for p in parts:
        if curr_len + len(p) + 1 <= max_chars:
            short_parts.append(p)
            curr_len += len(p) + 1
        else:
            break
    if not short_parts:
        return slug[:max_chars].strip("-")
    return "-".join(short_parts)


def sanitize_image_to_png(src_path: str, clean_path: str) -> Optional[str]:
    """Mở ảnh qua PIL.Image.open(p).convert('RGB') và lưu lại PNG chuẩn."""
    try:
        if not os.path.exists(src_path):
            return None
        with Image.open(src_path) as im:
            rgb_im = im.convert("RGB")
            os.makedirs(os.path.dirname(clean_path), exist_ok=True)
            rgb_im.save(clean_path, format="PNG")
        return clean_path
    except Exception as e:
        print(f"[-] Lỗi làm sạch ảnh ({src_path}): {e}", flush=True)
        return None


def vietnamize_diagram(src_path: str, dst_path: str, vi_text: str) -> str:
    """
    Việt hóa sơ đồ khối kỹ thuật:
    Che phủ hoàn toàn thanh chú thích tiếng Anh cũ ở đáy ảnh (từ y = 0.86 * h đến h)
    bằng thanh nền xanh Navy đậm Hatakey và in lại câu chú thích chuẩn tiếng Việt chuyên ngành.
    """
    try:
        with Image.open(src_path) as im:
            w, h = im.size
            im_rgb = im.convert("RGB")
            draw = ImageDraw.Draw(im_rgb)

            # Che phủ hoàn toàn dải xám tiếng Anh ở đáy ảnh (bắt đầu từ 86% chiều cao ảnh)
            bar_y = int(h * 0.86)
            bar_h = h - bar_y

            # Vẽ thanh nền xanh Navy đậm Hatakey (15, 61, 94)
            draw.rectangle([0, bar_y, w, h], fill=(15, 61, 94))
            # Viền trên thanh điểm nhấn màu Cyan
            draw.line([(0, bar_y), (w, bar_y)], fill=(0, 168, 232), width=3)

            # Font chữ tiếng Việt với cơ chế tự co giãn để không tràn viền
            font_size = 28
            font = load_font("segoeui.ttf", font_size)
            bbox = draw.textbbox((0, 0), vi_text, font=font)
            text_w = bbox[2] - bbox[0]
            while text_w > w - 60 and font_size > 14:
                font_size -= 2
                font = load_font("segoeui.ttf", font_size)
                bbox = draw.textbbox((0, 0), vi_text, font=font)
                text_w = bbox[2] - bbox[0]

            text_h = bbox[3] - bbox[1]
            text_x = max(20, (w - text_w) // 2)
            text_y = bar_y + (bar_h - text_h) // 2 - 2

            draw.text((text_x, text_y), vi_text, font=font, fill=(255, 255, 255))

            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            im_rgb.save(dst_path, format="PNG")
            return dst_path
    except Exception as e:
        print(f"[-] Không thể việt hóa sơ đồ ({src_path}): {e}", flush=True)
        return src_path


# --- CẤU HÌNH THƯƠNG HIỆU HATAKEY ---
HATAKEY_INFO = {
    "brand": "Điện tử Hatakey",
    "website": "https://hatakey.com.vn/",
    "contact_url": "https://hatakey.com.vn/lien-he/",
    "sales_01": "<SDT_SALES_01>",
    "email_01": "<EMAIL_SALES_01>",
    "sales_02": "<SDT_SALES_02>",
    "email_02": "<EMAIL_SALES_02>",
    "feedback_phone": "<SDT_GOP_Y>",
}


def load_font(font_name: str, size: int) -> ImageFont.FreeTypeFont:
    """Tải font Truetype an toàn trên Windows."""
    candidates = [
        font_name,
        f"C:\\Windows\\Fonts\\{font_name}",
        "segoeuib.ttf", "C:\\Windows\\Fonts\\segoeuib.ttf",
        "arialbd.ttf", "C:\\Windows\\Fonts\\arialbd.ttf",
        "arial.ttf", "C:\\Windows\\Fonts\\arial.ttf"
    ]
    for c in candidates:
        try:
            return ImageFont.truetype(c, size)
        except Exception:
            continue
    return ImageFont.load_default()


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int, draw: ImageDraw.ImageDraw) -> List[str]:
    """Tự động xuống dòng văn bản theo chiều rộng tối đa (tiếng Việt chuẩn dấu)."""
    words = text.split()
    lines = []
    current_line = ""

    for word in words:
        test_line = f"{current_line} {word}".strip()
        bbox = draw.textbbox((0, 0), test_line, font=font)
        w = bbox[2] - bbox[0]
        if w <= max_width:
            current_line = test_line
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    if current_line:
        lines.append(current_line)
    return lines


def _cover_crop(im: Image.Image, target_w: int, target_h: int, anchor_x: float = 0.5, anchor_y: float = 0.5) -> Image.Image:
    """Co giãn ảnh full-bleed (object-fit: cover), loại bỏ hoàn toàn viền trắng thừa."""
    w, h = im.size
    scale = max(target_w / max(1, w), target_h / max(1, h))
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, min(nw - target_w, int(round((nw - target_w) * anchor_x))))
    top = max(0, min(nh - target_h, int(round((nh - target_h) * anchor_y))))
    return resized.crop((left, top, left + target_w, top + target_h))


COVER_PALETTES = {
    "hatakey_mint": {
        "dark": False,
        "bg_start": (248, 252, 249),
        "bg_end": (208, 240, 222),
        "ray_color": (11, 172, 75, 22),
        "badge_bg": (11, 172, 75, 255),
        "badge_fg": (255, 255, 255, 255),
        "title_l1": (15, 61, 94, 255),
        "title_l2": (30, 41, 59, 255),
        "highlight": (11, 172, 75, 255),
        "subtitle": (71, 85, 105, 255),
        "accent": (11, 172, 75, 255),
        "overlay_rgb": (244, 251, 247),
        "wash_tint": (222, 247, 232),
    },
    "warm_sand": {
        "dark": False,
        "bg_start": (253, 251, 247),
        "bg_end": (232, 237, 243),
        "ray_color": (217, 119, 6, 18),
        "badge_bg": (15, 61, 94, 255),
        "badge_fg": (255, 255, 255, 255),
        "title_l1": (15, 43, 70, 255),
        "title_l2": (51, 65, 85, 255),
        "highlight": (11, 172, 75, 255),
        "subtitle": (71, 85, 105, 255),
        "accent": (217, 119, 6, 255),
        "overlay_rgb": (252, 249, 243),
        "wash_tint": (250, 243, 232),
    },
    "cool_slate": {
        "dark": False,
        "bg_start": (248, 251, 255),
        "bg_end": (200, 224, 250),
        "ray_color": (148, 184, 226, 26),
        "badge_bg": (11, 172, 75, 255),
        "badge_fg": (255, 255, 255, 255),
        "title_l1": (10, 108, 232, 255),
        "title_l2": (30, 41, 59, 255),
        "highlight": (11, 172, 75, 255),
        "subtitle": (71, 85, 105, 255),
        "accent": (10, 108, 232, 255),
        "overlay_rgb": (244, 249, 255),
        "wash_tint": (236, 245, 255),
    },
    "deep_navy": {
        "dark": True,
        "bg_start": (12, 35, 56),
        "bg_end": (22, 82, 132),
        "ray_color": (56, 189, 248, 24),
        "badge_bg": (11, 172, 75, 255),
        "badge_fg": (255, 255, 255, 255),
        "title_l1": (255, 255, 255, 255),
        "title_l2": (226, 232, 240, 255),
        "highlight": (74, 234, 134, 255),
        "subtitle": (203, 213, 225, 255),
        "accent": (11, 172, 75, 255),
        "overlay_rgb": (15, 72, 122),
        "wash_tint": (12, 35, 56),
    },
}


def _make_studio_bg(w: int, h: int, palette_name: str = "hatakey_mint", text_side: str = "left") -> Image.Image:
    """Nền studio theo bảng màu Hatakey độc bản (hỗ trợ đảo hướng sáng theo text_side)."""
    pal = COVER_PALETTES.get(palette_name, COVER_PALETTES["hatakey_mint"])
    c0, c1 = pal["bg_start"], pal["bg_end"]
    if text_side == "right":
        c0, c1 = c1, c0

    bg = Image.new("RGBA", (w, h), (*c0, 255))
    px = bg.load()
    for x in range(w):
        t = x / max(1, w - 1)
        curve = t ** 1.1
        r = int(round(c0[0] + (c1[0] - c0[0]) * curve))
        g = int(round(c0[1] + (c1[1] - c0[1]) * curve))
        b = int(round(c0[2] + (c1[2] - c0[2]) * curve))
        for y in range(h):
            px[x, y] = (r, g, b, 255)

    # Vệt sáng chéo nhẹ góc trên (đảo bên tương ứng với vùng chữ)
    rays = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rays)
    rc = pal["ray_color"]
    if text_side == "right":
        rd.polygon([(w, 0), (w - 260, 0), (w - 540, 320), (w - 360, 320)], fill=rc)
        rd.polygon([(w, 140), (w - 140, 140), (w - 420, 460), (w - 240, 460)], fill=rc)
    else:
        rd.polygon([(0, 0), (260, 0), (540, 320), (360, 320)], fill=rc)
        rd.polygon([(0, 140), (140, 140), (420, 460), (240, 460)], fill=rc)
    rays = rays.filter(ImageFilter.GaussianBlur(28))
    return Image.alpha_composite(bg, rays)


def _paste_studio_card(
    canvas: Image.Image,
    img: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    radius: int = 20,
    border_col: tuple = (255, 255, 255, 225),
    border_w: int = 3,
    shadow_alpha: int = 54,
):
    m2 = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(m2).rounded_rectangle([0, 0, w * 2 - 1, h * 2 - 1], radius=radius * 2, fill=255)
    mask = m2.resize((w, h), Image.Resampling.LANCZOS)

    pad = 24
    shadow = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([pad, pad, w + pad, h + pad], radius=radius, fill=(15, 43, 70, shadow_alpha))
    shadow = shadow.filter(ImageFilter.GaussianBlur(15))
    canvas.paste(shadow, (x - pad, y - pad + 10), shadow)

    canvas.paste(img, (x, y), mask)
    ImageDraw.Draw(canvas).rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=border_col, width=border_w)


def _format_badge_label(raw_badge: str) -> str:
    """Chuyển badge sang dạng câu tự nhiên hiện đại, giữ nguyên từ viết tắt kỹ thuật."""
    txt = clean_xml_text(raw_badge).strip()
    if not txt:
        return "Kiến thức kỹ thuật"
    if not txt.isupper():
        return txt
    keep_upper = {"PCB", "PCBA", "SMT", "AI", "MCP", "CAD", "EDA", "BJT", "RF", "IC", "IOT", "MCU", "DRC", "DFM", "USB", "LED", "SMD"}
    words = txt.split()
    out = []
    for i, w in enumerate(words):
        clean_w = re.sub(r'[^A-Z0-9]', '', w)
        if clean_w in keep_upper:
            out.append(w)
        elif i == 0:
            out.append(w.capitalize())
        else:
            out.append(w.lower())
    return " ".join(out)


def _draw_highlighted_line(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    line: str,
    font: ImageFont.FreeTypeFont,
    base_color: tuple,
    highlight_color: tuple,
    highlight_token: str = "",
):
    """Vẽ một dòng tiêu đề, tự động tô nhấn màu thương hiệu cho ký hiệu kỹ thuật nổi bật."""
    auto_tokens = {"fT", "PCB", "PCBA", "MCP", "KiCad", "Altium", "SMT", "AI", "BJT", "DRC", "DFM", "SpO2", "LDO"}
    target = highlight_token.strip()
    words = line.split(" ")
    cx = x
    for idx, word in enumerate(words):
        token = word + (" " if idx < len(words) - 1 else "")
        stripped = word.strip(".,:;!?()[]")
        is_hi = (target and stripped.lower() == target.lower()) or (not target and stripped in auto_tokens)
        col = highlight_color if is_hi else base_color
        draw.text((cx, y), token, font=font, fill=col)
        cx += draw.textbbox((0, 0), token, font=font)[2]


def generate_graphic_cover(
    output_path: str,
    badge: str,
    title: str,
    tags: List[str],
    product_img_path: Optional[str] = None,
    subtitle: str = "",
    hero_bg_path: Optional[str] = None,
    secondary_img_path: Optional[str] = None,
    template: str = "auto",
    palette: str = "hatakey_mint",
    text_side: str = "left",
    crop_mode: str = "cover",
    highlight_token: str = "",
) -> str:
    """
    Hệ thống dựng ảnh đại diện 16:9 (1280x720) đa phong cách mang nhận diện riêng Hatakey (khử răng cưa 2x):
    - 4 Template: `bright_hero`, `bright_card`, `bright_layered`, `hero_overlay` (hỗ trợ tên cũ `hero_overlay_bright`).
    - 4 Bảng màu: `hatakey_mint` (mặc định), `warm_sand`, `cool_slate`, `deep_navy`.
    - Đảo bố cục linh hoạt: `text_side = "left"` hoặc `"right"` để không lặp lại trên lưới blog.
    """
    W, H = 1280, 720
    if template == "hero_overlay_bright":
        template = "hero_overlay"
    if palette not in COVER_PALETTES:
        palette = "hatakey_mint"
    side = "right" if str(text_side).lower() == "right" else "left"

    has_hero = bool(hero_bg_path and os.path.exists(hero_bg_path))
    valid_tpls = ("bright_hero", "bright_card", "bright_layered", "hero_overlay")
    mode = template if template in valid_tpls else ("bright_hero" if has_hero else "bright_card")

    pal = COVER_PALETTES[palette]
    is_dark = pal["dark"]

    # 1. Dựng lớp nền + hình ảnh minh họa theo template & palette
    if mode == "bright_hero" and has_hero:
        with Image.open(hero_bg_path) as h_im:
            im = _cover_crop(h_im.convert("RGBA"), W, H, anchor_x=0.5, anchor_y=0.5)
        # Nếu dùng bảng màu riêng Hatakey (mint/warm_sand) trên nền sáng, phủ lớp sắc nhẹ ở vùng chữ để không đụng hàng
        if palette in ("hatakey_mint", "warm_sand"):
            wash = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            wpx = wash.load()
            wt = pal["wash_tint"]
            for x in range(W):
                t = (1.0 - x / (W - 1)) if side == "right" else (x / (W - 1))
                if t < 0.34:
                    a = 155
                elif t < 0.58:
                    u = (t - 0.34) / (0.58 - 0.34)
                    a = int(round(155 * (1 - u * u * (3 - 2 * u))))
                else:
                    a = 0
                for y in range(H):
                    wpx[x, y] = (*wt, a)
            im = Image.alpha_composite(im, wash)
    elif mode == "hero_overlay" and product_img_path and os.path.exists(product_img_path):
        with Image.open(product_img_path) as p_im:
            anchor_x = 0.42 if side == "right" else 0.58
            bg = _cover_crop(p_im.convert("RGBA"), W, H, anchor_x=anchor_x, anchor_y=0.5)
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        opx = overlay.load()
        ov_rgb = pal["overlay_rgb"]
        for x in range(W):
            t = (1.0 - x / max(1, W - 1)) if side == "right" else (x / max(1, W - 1))
            if t < 0.36:
                a = 248
            elif t < 0.78:
                u = (t - 0.36) / (0.78 - 0.36)
                u_s = u * u * (3 - 2 * u)
                a = int(round(248 * (1 - u_s) + 16 * u_s))
            else:
                a = 16
            for y in range(H):
                opx[x, y] = (*ov_rgb, a)
        im = Image.alpha_composite(bg, overlay)
    elif mode == "bright_layered":
        im = _make_studio_bg(W, H, palette_name=palette, text_side=side)
        border_col = (255, 255, 255, 230) if not is_dark else (148, 163, 184, 150)
        # Vùng hình chiếm 54% đối diện với text_side
        base_x = 52 if side == "right" else 632
        if product_img_path and os.path.exists(product_img_path):
            try:
                with Image.open(product_img_path) as p1:
                    p1 = p1.convert("RGBA")
                    if crop_mode == "right_banner" and p1.width > 1000 and (p1.width / max(1, p1.height) > 1.4):
                        p1 = p1.crop((int(p1.width * 0.38), 0, p1.width, p1.height))
                    c1 = _cover_crop(p1, 430, 490, anchor_x=0.5, anchor_y=0.5)
                    _paste_studio_card(im, c1, base_x, 54, 430, 490, radius=20, border_col=border_col, border_w=4, shadow_alpha=54)
            except Exception as e:
                print(f"[-] Lỗi ảnh chính bright_layered: {e}", flush=True)
        sec_path = secondary_img_path if (secondary_img_path and os.path.exists(secondary_img_path)) else product_img_path
        if sec_path and os.path.exists(sec_path):
            try:
                with Image.open(sec_path) as p2:
                    c2 = _cover_crop(p2.convert("RGBA"), 330, 232, anchor_x=0.5, anchor_y=0.48)
                    sec_x = (base_x + 266) if side == "left" else (base_x + 258)
                    _paste_studio_card(im, c2, sec_x, 428, 330, 232, radius=18, border_col=border_col, border_w=4, shadow_alpha=68)
            except Exception as e:
                print(f"[-] Lỗi ảnh phụ bright_layered: {e}", flush=True)
    else:
        mode = "bright_card"
        im = _make_studio_bg(W, H, palette_name=palette, text_side=side)
        box_w, box_h = 568, 608
        box_x = 56 if side == "right" else 656
        box_y = 56
        border_col = (255, 255, 255, 225) if not is_dark else (148, 163, 184, 150)

        if product_img_path and os.path.exists(product_img_path):
            try:
                with Image.open(product_img_path) as p_img:
                    p_img = p_img.convert("RGBA")
                    img_w, img_h = p_img.size
                    if crop_mode == "right_banner" and img_w > 1000 and (img_w / max(1, img_h) > 1.4):
                        p_img = p_img.crop((int(img_w * 0.38), 0, img_w, img_h))

                    if crop_mode == "contain":
                        scale = min(box_w / p_img.width, box_h / p_img.height)
                        nw, nh = int(p_img.width * scale), int(p_img.height * scale)
                        fitted = p_img.resize((nw, nh), Image.Resampling.LANCZOS)
                        card = Image.new("RGBA", (box_w, box_h), (255, 255, 255, 255))
                        card.paste(fitted, ((box_w - nw) // 2, (box_h - nh) // 2), fitted)
                    else:
                        card = _cover_crop(p_img, box_w, box_h, anchor_x=0.5, anchor_y=0.5)

                    _paste_studio_card(im, card, box_x, box_y, box_w, box_h, radius=20, border_col=border_col, border_w=3, shadow_alpha=52)
            except Exception as e:
                print(f"[-] Lỗi khi xử lý ảnh bìa: {e}", flush=True)

    # 2. Lớp chữ tối giản + Logo Hatakey vẽ 2x (supersampling)
    S = 2
    ov = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # Thanh định vị mảnh mang sắc màu thương hiệu Hatakey ở mép vùng chữ (tạo nhận diện riêng)
    stripe_w = 10 * S
    if side == "right":
        d.rectangle([(W * S) - stripe_w, 0, W * S, H * S], fill=pal["accent"])
        lx = 674 * S
        max_text_w = 535 * S
    else:
        d.rectangle([0, 0, stripe_w, H * S], fill=pal["accent"])
        lx = 62 * S
        max_text_w = (515 if mode == "bright_hero" else 555) * S

    clean_title = clean_xml_text(title).strip()
    if len(clean_title) <= 24:
        t_size = 60
    elif len(clean_title) <= 38:
        t_size = 50
    else:
        t_size = 42

    f_title = load_font("segoeuib.ttf", t_size * S)
    title_lines = wrap_text(clean_title, f_title, max_text_w, d)[:3]
    line_step = int(t_size * 1.24) * S

    clean_sub = clean_xml_text(subtitle).strip()
    badge_h = 38 * S
    title_block_h = len(title_lines) * line_step
    sub_h = (36 * S) if clean_sub else 0
    total_h = badge_h + 24 * S + title_block_h + (16 * S + sub_h if clean_sub else 0)
    start_y = max(110 * S, int((550 * S - total_h) / 2))

    # Badge chuyên mục gọn
    f_badge = load_font("segoeuib.ttf", 18 * S)
    badge_text = _format_badge_label(badge)
    bb = d.textbbox((0, 0), badge_text, font=f_badge)
    bw = (bb[2] - bb[0]) + 40 * S
    d.rounded_rectangle([lx, start_y, lx + bw, start_y + badge_h], radius=19 * S, fill=pal["badge_bg"])
    bh_txt = bb[3] - bb[1]
    d.text((lx + 20 * S, start_y + (badge_h - bh_txt) // 2 - bb[1]), badge_text, font=f_badge, fill=pal["badge_fg"])

    # Tiêu đề 2–3 dòng phân cấp màu theo palette
    curr_y = start_y + badge_h + 24 * S
    for idx, line in enumerate(title_lines):
        base_col = pal["title_l1"] if idx == 0 else pal["title_l2"]
        _draw_highlighted_line(d, lx, curr_y, line, f_title, base_col, pal["highlight"], highlight_token=highlight_token)
        curr_y += line_step

    if clean_sub:
        f_sub = load_font("segoeui.ttf", 22 * S)
        d.text((lx + 2 * S, curr_y + 12 * S), clean_sub, font=f_sub, fill=pal["subtitle"])

    # Logo chính thức Điện tử Hatakey ở đáy vùng chữ
    logo_y = 602 * S
    f_url = load_font("segoeuib.ttf", 18 * S)
    f_blog = load_font("segoeui.ttf", 15 * S)
    logo_placed = False
    if get_logo_path is not None:
        try:
            logo_variant = "badge" if is_dark else "color"
            logo_file = get_logo_path(logo_variant)
            with Image.open(logo_file) as lg:
                lg = lg.convert("RGBA")
                target_h = (48 if is_dark else 52) * S
                target_w = int(round(lg.width * (target_h / lg.height)))
                lg_resized = lg.resize((target_w, target_h), Image.Resampling.LANCZOS)
                ov.paste(lg_resized, (lx, logo_y), lg_resized)
                sep_x = lx + target_w + 18 * S
                sep_col = (147, 197, 253, 180) if is_dark else (148, 163, 184, 180)
                url_col = (255, 255, 255, 255) if is_dark else (15, 43, 70, 255)
                sub_col = (191, 219, 254, 255) if is_dark else (71, 85, 105, 255)
                d.line([(sep_x, logo_y + 8 * S), (sep_x, logo_y + target_h - 8 * S)], fill=sep_col, width=2 * S)
                d.text((sep_x + 16 * S, logo_y + 5 * S), "hatakey.com.vn", font=f_url, fill=url_col)
                d.text((sep_x + 16 * S, logo_y + 28 * S), "Blog Kỹ thuật Điện tử", font=f_blog, fill=sub_col)
                logo_placed = True
        except Exception as e:
            print(f"[!] Không thể chèn logo lên Thumbnail: {e}", flush=True)

    if not logo_placed:
        fallback_col = (226, 232, 240, 255) if is_dark else (71, 85, 105, 255)
        d.text((lx, 636 * S), "hatakey.com.vn | Blog Kỹ thuật Điện tử", font=f_url, fill=fallback_col)

    ov_down = ov.resize((W, H), Image.Resampling.LANCZOS)
    final_im = Image.alpha_composite(im, ov_down).convert("RGB")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    final_im.save(output_path, "PNG", optimize=True)
    print(f"[+] Đã tạo Ảnh chủ đề (Thumbnail - {mode} / {palette} / {side}): {output_path}", flush=True)
    return output_path


class DocxBuilder:
    def __init__(
        self,
        json_path: str,
        assets_root: str = "assets",
        output_root: str = "output",
        target_folder: Optional[str] = None,
        watermark_images: bool = False,
        cover_template: Optional[str] = None,
        cover_palette: Optional[str] = None,
        cover_text_side: Optional[str] = None,
    ):
        self.json_path = json_path
        self.assets_root = assets_root
        self.output_root = output_root
        self.cover_template_override = cover_template
        self.cover_palette_override = cover_palette
        self.cover_text_side_override = cover_text_side

        with open(json_path, "r", encoding="utf-8-sig") as f:
            self.data = json.load(f)

        self.watermark_images = bool(watermark_images or self.data.get("watermark_images", False))

        self.slug = self.data["slug"]
        self.short_dir_name = target_folder or self.data.get("short_slug") or shorten_name(self.slug, max_chars=25)

        self.assets_dir = os.path.join(self.assets_root, self.slug)
        if not os.path.exists(self.assets_dir):
            alt_assets = os.path.join(self.assets_root, self.short_dir_name)
            if os.path.exists(alt_assets):
                self.assets_dir = alt_assets

        self.output_dir = os.path.join(self.output_root, self.short_dir_name)
        os.makedirs(self.output_dir, exist_ok=True)

        self.images_dir = os.path.join(self.output_dir, "images")
        os.makedirs(self.images_dir, exist_ok=True)
        # Dọn file PNG cũ trong thư mục ảnh rời trước khi xuất bản mới để tránh sót ảnh trùng số Hình
        for old_png in os.listdir(self.images_dir):
            if old_png.lower().endswith(".png"):
                try:
                    os.remove(os.path.join(self.images_dir, old_png))
                except OSError:
                    pass
        for old_png in os.listdir(self.output_dir):
            if old_png.lower().endswith(".png") and old_png.lower().startswith("hinh-"):
                try:
                    os.remove(os.path.join(self.output_dir, old_png))
                except OSError:
                    pass

        self.max_body_images = 5
        self.clean_imgs_dir = os.path.join(self.output_dir, "clean_images")
        os.makedirs(self.clean_imgs_dir, exist_ok=True)

        # Quản lý liên kết nội bộ
        self.link_manager = InternalLinkManager()
        self.used_internal_urls = set()

        self.doc = docx.Document()
        self._setup_styles()

    def add_formatted_runs(self, paragraph, text: str):
        """
        Phân tích và chèn các run có định dạng markdown inline vào paragraph:
        - **in đậm** -> run.bold = True
        - *in nghiêng* -> run.font.italic = True
        - `code` -> run.font.name = 'Consolas', font size 10pt
        - [anchor](url) -> append_hyperlink hoặc run màu xanh gạch chân
        Loại bỏ 100% tình trạng sót ký tự Markdown thô như *Trả lời:*.
        """
        if not text:
            return

        clean_text = clean_xml_text(text)
        # Tách chuỗi theo các token markdown: **bold**, *italic*, `code`, [anchor](url)
        pattern = re.compile(r'(\*\*.*?\*\*|\*.*?\*|`[^`]+`|\[.*?\]\(.*?\))')
        tokens = pattern.split(clean_text)

        for token in tokens:
            if not token:
                continue
            if token.startswith('**') and token.endswith('**') and len(token) >= 4:
                run = paragraph.add_run(token[2:-2])
                run.bold = True
            elif token.startswith('*') and token.endswith('*') and len(token) >= 2:
                run = paragraph.add_run(token[1:-1])
                run.font.italic = True
            elif token.startswith('`') and token.endswith('`') and len(token) >= 2:
                run = paragraph.add_run(token[1:-1])
                run.font.name = 'Consolas'
                run.font.size = Pt(10)
                run.font.color.rgb = RGBColor(15, 61, 94)
            elif token.startswith('[') and '](' in token and token.endswith(')'):
                m = re.match(r'^\[(.*?)\]\((.*?)\)$', token)
                if m:
                    anchor, url = m.groups()
                    try:
                        append_hyperlink(paragraph, url, anchor, color="0066CC", underline=True)
                    except Exception:
                        run = paragraph.add_run(anchor)
                        run.font.color.rgb = RGBColor(0, 102, 204)
                        run.font.underline = True
                else:
                    paragraph.add_run(token)
            else:
                paragraph.add_run(token)

    def _setup_styles(self):
        """Thiết lập kích thước trang, lề và font chữ chuẩn mà không đụng chạm Oxml."""
        for section in self.doc.sections:
            section.top_margin = Inches(1.0)
            section.bottom_margin = Inches(1.0)
            section.left_margin = Inches(1.0)
            section.right_margin = Inches(1.0)

        normal = self.doc.styles['Normal']
        normal.font.name = 'Calibri'
        normal.font.size = Pt(11.5)
        normal.font.color.rgb = RGBColor(34, 34, 34)
        normal.paragraph_format.line_spacing = 1.25
        normal.paragraph_format.space_after = Pt(6)

    def add_seo_table(self):
        """Tạo bảng cấu hình SEO thuần python-docx (Table Grid)."""
        seo = self.data.get("seo", {})
        table = self.doc.add_table(rows=6, cols=2)
        table.style = 'Table Grid'
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = False

        rows = [
            ("Focus Keyword (Từ khóa chính)", clean_xml_text(seo.get("focus_keyword", ""))),
            ("Title SEO (< 65 ký tự)", clean_xml_text(seo.get("title_seo", ""))),
            ("URL Slug gợi ý", clean_xml_text(seo.get("url_slug", self.short_dir_name))),
            ("Meta Description (130–155 ký tự)", clean_xml_text(seo.get("meta_description", ""))),
            ("Chuyên mục (Category)", clean_xml_text(seo.get("category", "Blog Kỹ thuật"))),
            ("Thẻ (Tags)", clean_xml_text(seo.get("tags", ""))),
        ]

        col_widths = [Inches(2.5), Inches(4.3)]

        for i, (label, val) in enumerate(rows):
            row = table.rows[i]
            c0 = row.cells[0]
            c0.width = col_widths[0]
            p0 = c0.paragraphs[0]
            r0 = p0.add_run(clean_xml_text(label))
            r0.bold = True
            r0.font.color.rgb = RGBColor(15, 61, 94)
            r0.font.size = Pt(10)

            c1 = row.cells[1]
            c1.width = col_widths[1]
            p1 = c1.paragraphs[0]
            r1 = p1.add_run(clean_xml_text(val))
            r1.font.size = Pt(10)

        self.doc.add_paragraph()

    def process_images_and_thumbnail(self) -> str:
        """Tạo thumbnail và chuẩn bị ảnh vào output/<short_dir>/."""
        thumb_mode = self.data.get("thumbnail_mode", "graphic_cover")
        cover_cfg = self.data.get("cover_config", {})
        thumb_out_path = os.path.join(self.output_dir, "hinh-1-thumbnail.png")

        if thumb_mode == "graphic_cover":
            # Tự động nhận ảnh nền studio sạch không chữ (assets/<slug>/hero_clean.png hoặc cover_config.hero_image)
            hero_bg_path = ""
            hero_candidates = []
            if cover_cfg.get("hero_image"):
                hero_candidates.append(cover_cfg.get("hero_image"))
            hero_candidates.extend(["hero_clean.png", "hero_clean.jpg", "hero_clean.webp"])
            for hc in hero_candidates:
                cand = hc if os.path.isabs(hc) else os.path.join(self.assets_dir, hc)
                if os.path.exists(cand):
                    hero_bg_path = cand
                    break

            # Ảnh minh họa từ bài viết (dùng khi không có hero_clean hoặc chọn bright_card / hero_overlay_bright)
            prod_img_name = cover_cfg.get("image_source", "")
            prod_img_path = ""
            if prod_img_name:
                cand_path = os.path.join(self.assets_dir, prod_img_name)
                if os.path.exists(cand_path):
                    prod_img_path = cand_path

            if not prod_img_path:
                for pref in ["orig_02.png", "orig_08.png", "orig_09.png", "orig_01.png"]:
                    cand_path = os.path.join(self.assets_dir, pref)
                    if os.path.exists(cand_path):
                        prod_img_path = cand_path
                        break

            # Ảnh phụ cho chế độ bright_layered (ưu tiên cover_config.secondary_image, sau đó tự lấy ảnh khác trong assets)
            sec_img_path = ""
            sec_name = cover_cfg.get("secondary_image", "")
            if sec_name:
                cand_sec = os.path.join(self.assets_dir, sec_name)
                if os.path.exists(cand_sec):
                    sec_img_path = cand_sec
            if not sec_img_path:
                for pref in ["orig_03.png", "orig_02.png", "orig_05.png", "orig_08.png"]:
                    cand_sec = os.path.join(self.assets_dir, pref)
                    if os.path.exists(cand_sec) and os.path.abspath(cand_sec) != os.path.abspath(prod_img_path or ""):
                        sec_img_path = cand_sec
                        break

            # Cho phép chọn nhanh template/palette/text_side từ CLI hoặc từ cover_config JSON
            resolved_tpl = self.cover_template_override or cover_cfg.get("template", "auto")
            resolved_pal = self.cover_palette_override or cover_cfg.get("palette", "hatakey_mint")
            resolved_side = self.cover_text_side_override or cover_cfg.get("text_side", "left")

            generate_graphic_cover(
                output_path=thumb_out_path,
                badge=cover_cfg.get("badge", "Kiến thức kỹ thuật"),
                title=cover_cfg.get("title", self.data.get("article", {}).get("title", "")),
                tags=cover_cfg.get("tags", []),
                product_img_path=prod_img_path,
                subtitle=cover_cfg.get("subtitle", ""),
                hero_bg_path=hero_bg_path,
                secondary_img_path=sec_img_path,
                template=resolved_tpl,
                palette=resolved_pal,
                text_side=resolved_side,
                crop_mode=cover_cfg.get("crop_mode", "cover"),
                highlight_token=cover_cfg.get("highlight_token", ""),
            )
        else:
            src_name = cover_cfg.get("image_source", "orig_02.png")
            src_path = os.path.join(self.assets_dir, src_name)
            if os.path.exists(src_path):
                sanitize_image_to_png(src_path, thumb_out_path)
                print(f"[+] Đã copy ảnh thực tế làm Thumbnail: {thumb_out_path}", flush=True)

        if os.path.exists(thumb_out_path):
            shutil.copyfile(thumb_out_path, os.path.join(self.images_dir, "hinh-1-thumbnail.png"))
            shutil.copyfile(thumb_out_path, os.path.join(self.images_dir, f"hinh-1-thumbnail-{self.short_dir_name}.png"))

        return thumb_out_path

    def render_content(self, thumb_path: str):
        """Xây dựng nội dung bài viết và chèn liên kết nội bộ thật."""
        article = self.data.get("article", {})

        # 1. Bảng SEO
        self.add_seo_table()

        # 2. Tiêu đề bài viết (Heading 1)
        raw_title = clean_xml_text(article.get("title", ""))
        h1 = self.doc.add_heading(raw_title, level=1)
        h1.style.font.color.rgb = RGBColor(15, 61, 94)
        h1.style.font.size = Pt(20)
        h1.style.font.bold = True
        h1.paragraph_format.space_before = Pt(10)
        h1.paragraph_format.space_after = Pt(8)

        # 3. Sapo
        sapo = clean_xml_text(article.get("sapo", ""))
        if sapo:
            p_sapo = self.doc.add_paragraph()
            self.add_formatted_runs(p_sapo, sapo)
            for r in p_sapo.runs:
                r.font.italic = True
                r.font.size = Pt(11.5)
            p_sapo.paragraph_format.space_after = Pt(12)

        # 4. Key Takeaways
        takeaways = article.get("key_takeaways", [])
        if takeaways:
            p_kt_h = self.doc.add_paragraph()
            r_kt_h = p_kt_h.add_run("💡 TÓM TẮT NHANH (KEY TAKEAWAYS)")
            r_kt_h.bold = True
            r_kt_h.font.color.rgb = RGBColor(15, 61, 94)
            r_kt_h.font.size = Pt(11)
            p_kt_h.paragraph_format.space_before = Pt(6)
            p_kt_h.paragraph_format.space_after = Pt(4)

            for item in takeaways:
                p_it = self.doc.add_paragraph(style='List Bullet')
                self.add_formatted_runs(p_it, item)
                p_it.paragraph_format.space_after = Pt(3)

            self.doc.add_paragraph()

        # 5. Nhúng Thumbnail Hình 1
        has_thumbnail = False
        if os.path.exists(thumb_path):
            clean_thumb = os.path.join(self.clean_imgs_dir, "clean_thumb.png")
            verified_thumb = sanitize_image_to_png(thumb_path, clean_thumb)
            if verified_thumb:
                has_thumbnail = True
                p_th = self.doc.add_paragraph()
                p_th.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_th.add_run().add_picture(verified_thumb, width=Inches(6.0))

                p_cap = self.doc.add_paragraph()
                p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r_c = p_cap.add_run(clean_xml_text(f"Caption: Hình 1 – {raw_title}"))
                r_c.font.italic = True
                r_c.font.size = Pt(9.5)
                r_c.font.color.rgb = RGBColor(100, 100, 100)
                p_cap.paragraph_format.space_after = Pt(2)

                p_alt = self.doc.add_paragraph()
                p_alt.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r_a = p_alt.add_run(clean_xml_text(f"Alt Text: {raw_title} – {HATAKEY_INFO['brand']}"))
                r_a.font.italic = True
                r_a.font.size = Pt(8.5)
                r_a.font.color.rgb = RGBColor(130, 130, 130)
                p_alt.paragraph_format.space_after = Pt(14)

        # Đồng bộ đánh số tự động: nếu có Thumbnail (Hình 1) thì ảnh đầu tiên trong thân bài bắt đầu từ Hình 2
        next_fig_num = 2 if has_thumbnail else 1
        body_img_count = 0
        lifestyle_img_re = re.compile(
            r"\b(chân dung|bàn ăn|thú cưng|phòng ngủ|selfie|portrait|bedroom|bedside|dining table|pet|cat|dog)\b",
            re.I,
        )

        # 6. Các Section nội dung chính
        sections = article.get("sections", [])
        for sec in sections:
            h_text = clean_xml_text(sec.get("heading", ""))
            h_level = sec.get("level", 2)
            if h_text:
                h = self.doc.add_heading(h_text, level=h_level)
                if h_level == 2:
                    h.style.font.color.rgb = RGBColor(27, 85, 131)
                    h.style.font.size = Pt(14)
                    h.paragraph_format.space_before = Pt(14)
                    h.paragraph_format.space_after = Pt(6)
                else:
                    h.style.font.color.rgb = RGBColor(51, 51, 51)
                    h.style.font.size = Pt(12)
                    h.paragraph_format.space_before = Pt(10)
                    h.paragraph_format.space_after = Pt(4)

            # Thu thập toàn bộ text của section để so khớp link nội bộ
            sec_text_corpus = h_text + " "
            for elem in sec.get("content", []):
                if elem.get("type") == "paragraph":
                    sec_text_corpus += elem.get("text", "") + " "

            elements = sec.get("content", [])
            for elem in elements:
                e_type = elem.get("type")

                if e_type == "paragraph":
                    text = clean_xml_text(elem.get("text", ""))
                    p = self.doc.add_paragraph()
                    self.add_formatted_runs(p, text)
                    p.paragraph_format.space_after = Pt(8)

                elif e_type == "list":
                    items = elem.get("items", [])
                    for it in items:
                        p_li = self.doc.add_paragraph(style='List Bullet')
                        self.add_formatted_runs(p_li, it)
                        p_li.paragraph_format.space_after = Pt(3)

                elif e_type == "internal_link":
                    # Không chèn link rải rác giữa thân bài để tránh đứt mạch đọc
                    pass

                elif e_type == "image":
                    src_file = elem.get("source", "")
                    raw_out_name = elem.get("output_filename", src_file) or src_file
                    raw_caption = clean_xml_text(elem.get("caption", ""))
                    alt = clean_xml_text(elem.get("alt", ""))

                    # Lọc cứng ảnh đời sống không mang giá trị kỹ thuật
                    if lifestyle_img_re.search(f"{raw_caption} {alt} {raw_out_name}"):
                        print(f"[!] Bỏ qua ảnh đời sống phi kỹ thuật: {raw_out_name}", flush=True)
                        continue

                    # Giới hạn tối đa 5 ảnh kỹ thuật thực sự trong thân bài Website
                    if body_img_count >= self.max_body_images:
                        print(f"[!] Đã đạt giới hạn tối đa {self.max_body_images} ảnh kỹ thuật thân bài — bỏ qua {raw_out_name}", flush=True)
                        continue

                    # Chuẩn hóa số Hình (Hình 2, Hình 3...) và tên file đồng bộ (không bao giờ trùng Hình 1)
                    fig_num = next_fig_num
                    cap_body = re.sub(r"^(?:Caption\s*:\s*)?(?:Hình|Hinh|Figure|Fig\.?)\s*\d+\s*[:\-–—.]?\s*", "", raw_caption, flags=re.I).strip()
                    caption = f"Hình {fig_num}: {cap_body}" if cap_body else f"Hình {fig_num}"

                    base_out = os.path.basename(raw_out_name).strip()
                    if not base_out.lower().endswith(".png"):
                        base_out = f"{os.path.splitext(base_out)[0]}.png"
                    if re.match(r"^hinh-\d+-", base_out, flags=re.I):
                        out_name = re.sub(r"^hinh-\d+-", f"hinh-{fig_num}-", base_out, count=1, flags=re.I)
                    else:
                        out_name = f"hinh-{fig_num}-{base_out}"

                    src_full = os.path.join(self.assets_dir, src_file)
                    dst_full = os.path.join(self.output_dir, out_name)
                    clean_target = os.path.join(self.clean_imgs_dir, f"clean_{out_name}")

                    # QUY TẮC 3: Việt hóa sơ đồ khối kỹ thuật nếu là Altium orig_03.png (Data Path)
                    if ("altium" in self.slug) and ("orig_03" in src_file or "so-do-luong-du-lieu" in out_name):
                        vi_caption = "Mỗi lệnh gọi (tool call) được lưu thành tệp yêu cầu; DelphiScript trong Altium thực thi và trả kết quả phản hồi."
                        vietnamize_diagram(src_full, clean_target, vi_caption)
                        shutil.copyfile(clean_target, dst_full)
                        verified_img = clean_target
                    else:
                        verified_img = None
                        if os.path.exists(src_full):
                            verified_img = sanitize_image_to_png(src_full, clean_target)
                            if verified_img:
                                shutil.copyfile(clean_target, dst_full)
                        elif os.path.exists(dst_full):
                            verified_img = sanitize_image_to_png(dst_full, clean_target)

                    if verified_img and os.path.exists(verified_img):
                        next_fig_num += 1
                        body_img_count += 1
                        if self.watermark_images and apply_logo_to_image is not None:
                            try:
                                apply_logo_to_image(
                                    verified_img,
                                    verified_img,
                                    variant="badge",
                                    pos="bottom-right",
                                    scale=0.14,
                                    opacity=0.88,
                                )
                                shutil.copyfile(verified_img, dst_full)
                            except Exception as e:
                                print(f"[!] Không thể gắn watermark lên {out_name}: {e}", flush=True)

                        # Copy sang thư mục images riêng biệt để người up web kéo thả
                        dst_in_images = os.path.join(self.images_dir, out_name)
                        shutil.copyfile(verified_img, dst_in_images)

                        p_im = self.doc.add_paragraph()
                        p_im.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        p_im.add_run().add_picture(verified_img, width=Inches(6.0))

                        p_cap = self.doc.add_paragraph()
                        p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        r_c = p_cap.add_run(clean_xml_text(f"Caption: {caption}"))
                        r_c.font.italic = True
                        r_c.font.size = Pt(9.5)
                        r_c.font.color.rgb = RGBColor(100, 100, 100)
                        p_cap.paragraph_format.space_after = Pt(2)

                        p_alt = self.doc.add_paragraph()
                        p_alt.alignment = WD_ALIGN_PARAGRAPH.CENTER
                        r_a = p_alt.add_run(clean_xml_text(f"Alt Text: {alt} – {HATAKEY_INFO['brand']}"))
                        r_a.font.italic = True
                        r_a.font.size = Pt(8.5)
                        r_a.font.color.rgb = RGBColor(130, 130, 130)
                        p_alt.paragraph_format.space_after = Pt(12)
                    else:
                        p_ph = self.doc.add_paragraph()
                        p_ph.add_run(f"[CHÈN ẢNH THỰC TẾ: {caption}]")

                elif e_type == "table":
                    tbl_headers = elem.get("headers", [])
                    tbl_rows = elem.get("rows", [])
                    if tbl_headers:
                        t = self.doc.add_table(rows=len(tbl_rows) + 1, cols=len(tbl_headers))
                        t.style = 'Table Grid'
                        t.alignment = WD_TABLE_ALIGNMENT.CENTER

                        for c_idx, h_name in enumerate(tbl_headers):
                            cell = t.cell(0, c_idx)
                            p = cell.paragraphs[0]
                            p.text = ""
                            self.add_formatted_runs(p, h_name)
                            for r in p.runs:
                                r.bold = True
                                r.font.color.rgb = RGBColor(15, 61, 94)
                                r.font.size = Pt(10)

                        for r_idx, row_data in enumerate(tbl_rows):
                            for c_idx, val in enumerate(row_data):
                                cell = t.cell(r_idx + 1, c_idx)
                                p = cell.paragraphs[0]
                                p.text = ""
                                self.add_formatted_runs(p, val)
                                for r in p.runs:
                                    r.font.size = Pt(9.5)

                        self.doc.add_paragraph()

        # 7. FAQ
        faqs = article.get("faq", [])
        if faqs:
            h_faq = self.doc.add_heading("Câu hỏi thường gặp (FAQ)", level=2)
            h_faq.style.font.color.rgb = RGBColor(27, 85, 131)
            h_faq.paragraph_format.space_before = Pt(14)
            h_faq.paragraph_format.space_after = Pt(6)

            for faq in faqs:
                pq = self.doc.add_paragraph()
                q_text = faq.get('question', '')
                if not q_text.startswith("Q:") and not q_text.startswith("Hỏi:"):
                    q_text = f"Q: {q_text}"
                self.add_formatted_runs(pq, q_text)
                for r in pq.runs:
                    r.bold = True
                pq.paragraph_format.space_after = Pt(2)

                pa = self.doc.add_paragraph()
                a_text = faq.get('answer', '')
                if not a_text.startswith("A:") and not a_text.startswith("Trả lời:") and not a_text.startswith("*Trả lời:*"):
                    a_text = f"A: {a_text}"
                self.add_formatted_runs(pa, a_text)
                pa.paragraph_format.space_after = Pt(8)

        # 8. Kết bài & CTA
        concl = article.get("conclusion", {})
        h_concl = self.doc.add_heading(clean_xml_text(concl.get("heading", "Lời kết & Góc nhìn từ Điện tử Hatakey")), level=2)
        h_concl.style.font.color.rgb = RGBColor(27, 85, 131)
        h_concl.paragraph_format.space_before = Pt(14)
        h_concl.paragraph_format.space_after = Pt(6)

        c_paragraphs = concl.get("paragraphs", [])
        for cp in c_paragraphs:
            p = self.doc.add_paragraph()
            self.add_formatted_runs(p, cp)
            p.paragraph_format.space_after = Pt(8)

        case_num = self.data.get("case", 1)
        if case_num in (3, 4):
            p_cta = self.doc.add_paragraph()
            p_cta.add_run("Hãy ")
            append_hyperlink(p_cta, HATAKEY_INFO["contact_url"], "liên hệ", color="0BAC4B", underline=True)
            p_cta.add_run(" ngay với chúng tôi để được tư vấn và hỗ trợ!")
            p_cta.paragraph_format.space_before = Pt(4)
            p_cta.paragraph_format.space_after = Pt(6)

            contact_items = [
                (f"Sales 01: {HATAKEY_INFO['sales_01']}", f"tel:{HATAKEY_INFO['sales_01'].replace(' ', '')}"),
                (f"Email 01: {HATAKEY_INFO['email_01']}", f"mailto:{HATAKEY_INFO['email_01']}"),
                (f"Sales 02: {HATAKEY_INFO['sales_02']}", f"tel:{HATAKEY_INFO['sales_02'].replace(' ', '')}"),
                (f"Email 02: {HATAKEY_INFO['email_02']}", f"mailto:{HATAKEY_INFO['email_02']}"),
                (f"Góp ý dịch vụ: {HATAKEY_INFO['feedback_phone']}", f"tel:{HATAKEY_INFO['feedback_phone'].replace(' ', '')}"),
            ]
            for label, href in contact_items:
                p_item = self.doc.add_paragraph(style='List Bullet')
                append_hyperlink(p_item, href, label, color="0BAC4B", underline=True)
                p_item.paragraph_format.space_after = Pt(3)

        # 9. Bài viết liên quan (Ưu tiên danh sách đã duyệt trong related_articles; fallback chấm điểm tự động)
        raw_related = self.data.get("related_articles")
        if raw_related is None:
            raw_related = article.get("related_articles")
        if isinstance(raw_related, list):
            top_related = [
                item for item in raw_related
                if isinstance(item, dict)
                and item.get("url")
                and item.get("title")
                and not self.link_manager._is_sales_page(item["url"])
            ][:3]
        else:
            top_related = self.link_manager.score_relevance(self.data, limit=3)
        if top_related:
            h_rel = self.doc.add_heading("Bài viết liên quan", level=2)
            h_rel.style.font.color.rgb = RGBColor(27, 85, 131)
            h_rel.style.font.size = Pt(14)
            h_rel.paragraph_format.space_before = Pt(14)
            h_rel.paragraph_format.space_after = Pt(6)

            for item in top_related:
                p_rel = self.doc.add_paragraph(style='List Bullet')
                append_hyperlink(p_rel, item["url"], item["title"], color="0066CC", underline=True)
                summary_text = item.get("summary", "")
                if summary_text:
                    r_desc = p_rel.add_run(clean_xml_text(f" – {summary_text}"))
                    r_desc.font.size = Pt(11)
                p_rel.paragraph_format.space_after = Pt(4)

    def save_safe(self, filename: Optional[str] = None) -> str:
        """Lưu an toàn với kiểm tra file-lock và dọn dẹp tạm."""
        if not filename or filename == "bai-viet.docx":
            filename = f"{self.short_dir_name}-web.docx"
        target_path = os.path.join(self.output_dir, filename)
        version = 1
        saved_path = None

        while True:
            if version == 1:
                cur_target = target_path
            else:
                base, ext = os.path.splitext(target_path)
                cur_target = f"{base}_v{version}{ext}"

            try:
                self.doc.save(cur_target)
                saved_path = cur_target
                break
            except PermissionError:
                print(f"[!] File '{os.path.basename(cur_target)}' đang mở bởi Microsoft Word (bị khóa quyền ghi).", flush=True)
                version += 1
                print(f"    -> Đang tự động chuyển sang lưu thành version mới: v{version}...", flush=True)
            except Exception as e:
                print(f"[-] Lỗi khi lưu file: {e}", flush=True)
                raise e

        try:
            if os.path.exists(self.clean_imgs_dir):
                shutil.rmtree(self.clean_imgs_dir, ignore_errors=True)
        except Exception:
            pass

        print(f"[+] Đã xuất file Word thành công tại: {saved_path}", flush=True)
        return saved_path


    def export_review_email(self, docx_path: str) -> str:
        """Tự động xuất mẫu email gửi duyệt đăng web vào output/<short_dir>/email_gui_duyet.txt."""
        seo = self.data.get("seo", {})
        article = self.data.get("article", {})
        case_num = self.data.get("case", 1)
        case_note = clean_xml_text(self.data.get("case_note", "")).lower()

        title = clean_xml_text(article.get("title", "")).strip() or clean_xml_text(seo.get("title_seo", "")).strip()
        category = clean_xml_text(seo.get("category", "Blog Kỹ thuật")).strip()
        focus_kw = clean_xml_text(seo.get("focus_keyword", "")).strip()

        if case_num == 1:
            orientation = "Chia sẻ kiến thức và góc nhìn kỹ thuật khách quan (thuần chuyên môn, không chèn bán hàng) nhằm xây dựng uy tín cho Hatakey."
        elif case_num == 2:
            orientation = "Hướng dẫn kỹ thuật & mẹo tối ưu thiết kế thực tế, kết bài gợi ý nhẹ đội ngũ kỹ thuật Hatakey hỗ trợ kiểm tra file thiết kế."
        elif case_num == 3:
            if "linh kiện" in case_note or "bán dẫn" in case_note or "linh kiện" in category.lower():
                service_desc = "dịch vụ cung cấp linh kiện điện tử chính hãng của Hatakey"
            elif "smt" in case_note or "pcba" in case_note or "hàn" in case_note:
                service_desc = "dịch vụ gia công lắp ráp PCBA SMT & DIP của Hatakey"
            else:
                service_desc = "dịch vụ đặt mạch in PCB chất lượng cao của Hatakey"
            orientation = f"Chia sẻ kiến thức kỹ thuật thực tế, kết bài điều hướng tự nhiên về {service_desc}."
        else:
            orientation = "Phân tích giải pháp tối ưu chi phí và quy trình thực tế, kèm CTA chuyển đổi và thông tin liên hệ tư vấn báo giá của Hatakey."

        cat_line = f"{category} (từ khóa chính: {focus_kw})" if focus_kw else category
        docx_name = os.path.basename(docx_path)

        content = (
            f"Người nhận: <EMAIL_NGUOI_DUYET>\n"
            f"Tiêu đề: [Duyệt bài đăng Web Hatakey] {title}\n"
            f"\n"
            f"--- NỘI DUNG EMAIL (Copy dán trực tiếp) ---\n"
            f"Gửi bài đăng web để duyệt.\n"
            f"\n"
            f"- Chủ đề: {title}\n"
            f"- Chuyên mục: {cat_line}\n"
            f"- Định hướng nội dung: {orientation}\n"
            f"\n"
            f"--- TỆP ĐÍNH KÈM GỢI Ý ---\n"
            f"- File Word: {docx_name}\n"
            f"- Thư mục ảnh rời: images/\n"
        )

        email_path = os.path.join(self.output_dir, "email_gui_duyet.txt")
        with open(email_path, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"[+] Đã xuất mẫu email gửi duyệt: {email_path}", flush=True)
        return email_path


def main():
    parser = argparse.ArgumentParser(description="Hatakey Word Builder: Xuất file Word .docx an toàn không lỗi.")
    parser.add_argument("--json", "-j", type=str, required=True, help="Đường dẫn tới file article_data.json.")
    parser.add_argument("--folder", "-f", type=str, help="Tên thư mục rút gọn (ví dụ: altium-mcp). Mặc định tự rút gọn slug.")
    parser.add_argument("--filename", type=str, default="bai-viet.docx", help="Tên file Word ngắn gọn (mặc định: bai-viet.docx).")
    parser.add_argument("--assets", type=str, default="assets", help="Thư mục assets gốc.")
    parser.add_argument("--output", type=str, default="output", help="Thư mục output gốc.")
    parser.add_argument("--watermark-images", action="store_true", help="Gắn logo badge Hatakey nhẹ ở góc dưới phải các ảnh minh họa trong bài.")
    parser.add_argument("--template", type=str, choices=["auto", "bright_hero", "bright_card", "bright_layered", "hero_overlay"], help="Chọn nhanh phong cách Thumbnail.")
    parser.add_argument("--palette", type=str, choices=["hatakey_mint", "warm_sand", "cool_slate", "deep_navy"], help="Chọn bảng màu nhận diện Hatakey cho Thumbnail.")
    parser.add_argument("--text-side", type=str, choices=["left", "right"], help="Chọn phía đặt chữ trên Thumbnail (left/right) để đa dạng hóa lưới bài.")

    args = parser.parse_args()

    if not os.path.exists(args.json):
        print(f"[LỖI] Không tìm thấy file JSON: {args.json}", flush=True)
        sys.exit(1)

    print(f"\n[*] Bắt đầu tạo file Word và ảnh rời từ: {args.json}", flush=True)
    builder = DocxBuilder(
        json_path=args.json,
        assets_root=args.assets,
        output_root=args.output,
        target_folder=args.folder,
        watermark_images=args.watermark_images,
        cover_template=args.template,
        cover_palette=args.palette,
        cover_text_side=args.text_side,
    )

    print("[1/3] Đang tạo ảnh Thumbnail 16:9 (Không cắt chữ) & Việt hóa sơ đồ khối...", flush=True)
    thumb_path = builder.process_images_and_thumbnail()

    print("[2/3] Đang dựng cấu trúc nội dung & chèn Hyperlink nội bộ thật của hatakey.com.vn...", flush=True)
    builder.render_content(thumb_path)

    print("[3/3] Đang lưu file Word an toàn với tên rút gọn...", flush=True)
    final_docx = builder.save_safe(filename=args.filename)

    output_dir = os.path.dirname(final_docx)
    images_dir = os.path.join(output_dir, "images")
    os.makedirs(images_dir, exist_ok=True)
    for f in os.listdir(output_dir):
        if f.endswith(".png"):
            shutil.copyfile(os.path.join(output_dir, f), os.path.join(images_dir, f))

    png_files = [f for f in os.listdir(images_dir) if f.endswith(".png")]
    email_path = builder.export_review_email(final_docx)

    print("\n" + "=" * 65, flush=True)
    print("               BÁO CÁO XUẤT BẢN FILE WORD HOÀN TẤT", flush=True)
    print("=" * 65, flush=True)
    print(f"File Word (.docx): {final_docx}", flush=True)
    print(f"Mẫu email duyệt:   {email_path}", flush=True)
    print(f"Thư mục xuất bản:  {output_dir}/", flush=True)
    print(f"Danh sách ảnh rời: {len(png_files)} file .png", flush=True)
    for p in sorted(png_files):
        print(f"  • {p}", flush=True)
    print("=" * 65, flush=True)


if __name__ == "__main__":
    main()
