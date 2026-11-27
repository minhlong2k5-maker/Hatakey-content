#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Brand Logo Utility
--------------------------
Quản lý bộ nhận diện logo Điện tử Hatakey (assets/brand/) và gắn logo tự động lên:
1. Ảnh bài viết / Thumbnail (Web & Word)
2. Ảnh bài đăng mạng xã hội (Facebook / Zalo)
3. Video ngắn (TikTok / Reels / YouTube Shorts) thông qua ffmpeg (imageio-ffmpeg)

Ví dụ sử dụng:
  # Gắn logo vào 1 ảnh hoặc cả thư mục ảnh (bài đăng Facebook / ảnh bài viết)
  python scripts/brand_logo.py image --input assets/slug/orig_02.png --output out.png --variant badge --pos top-left
  python scripts/brand_logo.py image --input output/slug/images --output output/slug/fb_images --variant badge --pos bottom-right

  # Gắn logo vào video (Shorts / Reels / TikTok)
  python scripts/brand_logo.py video --input raw.mp4 --output branded.mp4 --variant white --pos top-right --scale 0.18 --opacity 0.85

  # Xuất lại toàn bộ biến thể PNG/SVG từ file vector gốc assets/brand/hatakey-logo.ai
  python scripts/brand_logo.py export
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

from PIL import Image, ImageDraw

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BRAND_DIR = PROJECT_ROOT / "assets" / "brand"

LOGO_VARIANTS = {
    "color": BRAND_DIR / "hatakey-logo.png",
    "white": BRAND_DIR / "hatakey-logo-white.png",
    "badge": BRAND_DIR / "hatakey-logo-badge.png",
    "square": BRAND_DIR / "hatakey-logo-square.png",
    "svg": BRAND_DIR / "hatakey-logo.svg",
    "ai": BRAND_DIR / "hatakey-logo.ai",
}

BRAND_GREEN_RGB = (11, 172, 75)
BRAND_GREEN_HEX = "#0BAC4B"


def get_logo_path(variant: str = "color") -> Path:
    """Trả về đường dẫn tới file logo theo biến thể (color, white, badge, square, svg, ai)."""
    key = variant.lower().strip()
    if key not in LOGO_VARIANTS:
        raise ValueError(f"Biến thể logo không hợp lệ: '{variant}'. Chọn một trong: {list(LOGO_VARIANTS.keys())}")
    path = LOGO_VARIANTS[key]
    if not path.exists():
        raise FileNotFoundError(f"Không tìm thấy file logo tại: {path}")
    return path


def _compute_position(
    base_size: Tuple[int, int],
    logo_size: Tuple[int, int],
    pos: str,
    margin_x: int,
    margin_y: int,
) -> Tuple[int, int]:
    bw, bh = base_size
    lw, lh = logo_size
    pos = pos.lower().strip()
    if pos == "top-left":
        return (margin_x, margin_y)
    if pos == "top-right":
        return (bw - lw - margin_x, margin_y)
    if pos == "bottom-left":
        return (margin_x, bh - lh - margin_y)
    if pos == "bottom-right":
        return (bw - lw - margin_x, bh - lh - margin_y)
    if pos == "top-center":
        return ((bw - lw) // 2, margin_y)
    if pos == "bottom-center":
        return ((bw - lw) // 2, bh - lh - margin_y)
    raise ValueError(f"Vị trí không hợp lệ: '{pos}'. Hỗ trợ: top-left, top-right, bottom-left, bottom-right, top-center, bottom-center.")


def apply_logo_to_image(
    input_path: str,
    output_path: str,
    variant: str = "badge",
    pos: str = "top-left",
    scale: float = 0.16,
    opacity: float = 0.92,
    margin_ratio: float = 0.03,
) -> str:
    """
    Gắn logo Hatakey lên ảnh (PNG/JPG/WebP) giữ nguyên chất lượng ảnh gốc.
    - scale: tỷ lệ chiều rộng logo so với chiều rộng ảnh (mặc định 0.16 = 16%).
    - opacity: độ mờ đục logo (0.0 -> 1.0).
    - margin_ratio: lề cách mép theo cạnh ngắn nhất (mặc định 3%).
    """
    logo_path = get_logo_path(variant)

    with Image.open(input_path) as base_raw:
        orig_ext = Path(output_path).suffix.lower()
        base = base_raw.convert("RGBA")
        bw, bh = base.size

        with Image.open(logo_path) as logo_raw:
            logo = logo_raw.convert("RGBA")
            target_lw = max(48, int(round(bw * scale)))
            target_lh = max(24, int(round(logo.height * (target_lw / logo.width))))
            logo_resized = logo.resize((target_lw, target_lh), Image.Resampling.LANCZOS)

            if 0.0 <= opacity < 1.0:
                r, g, b, a = logo_resized.split()
                a = a.point(lambda px: int(round(px * opacity)))
                logo_resized = Image.merge("RGBA", (r, g, b, a))

            margin = max(12, int(round(min(bw, bh) * margin_ratio)))
            x, y = _compute_position((bw, bh), logo_resized.size, pos, margin, margin)

            composed = base.copy()
            composed.alpha_composite(logo_resized, (x, y))

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        if orig_ext in (".jpg", ".jpeg"):
            composed.convert("RGB").save(output_path, "JPEG", quality=95)
        else:
            composed.save(output_path, "PNG")

    return output_path


def apply_logo_to_video(
    input_path: str,
    output_path: str,
    variant: str = "white",
    pos: str = "top-right",
    scale: float = 0.18,
    opacity: float = 0.85,
    margin_px: int = 36,
) -> str:
    """
    Gắn logo Hatakey lên video (MP4/MOV) dùng ffmpeg (tự động lấy từ imageio-ffmpeg).
    - variant: khuyên dùng 'white' (video nền tối) hoặc 'badge' (video sáng/phức tạp).
    - scale: chiều rộng logo theo tỷ lệ chiều rộng khung hình video (mặc định 0.18).
    """
    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise RuntimeError("Thiếu gói imageio-ffmpeg trong .venv để xử lý video.") from exc

    logo_path = get_logo_path(variant)
    pos_map = {
        "top-left": f"{margin_px}:{margin_px}",
        "top-right": f"main_w-overlay_w-{margin_px}:{margin_px}",
        "bottom-left": f"{margin_px}:main_h-overlay_h-{margin_px}",
        "bottom-right": f"main_w-overlay_w-{margin_px}:main_h-overlay_h-{margin_px}",
        "top-center": f"(main_w-overlay_w)/2:{margin_px}",
        "bottom-center": f"(main_w-overlay_w)/2:main_h-overlay_h-{margin_px}",
    }
    if pos not in pos_map:
        raise ValueError(f"Vị trí video không hợp lệ: '{pos}'. Chọn một trong: {list(pos_map.keys())}")

    # Scale logo theo chiều rộng video gốc thông qua scale2ref + chỉnh opacity
    filter_complex = (
        f"[1:v]format=rgba,colorchannelmixer=aa={opacity:.2f}[logo_alpha];"
        f"[logo_alpha][0:v]scale2ref=w=main_w*{scale:.3f}:h=-1[logo_scaled][base];"
        f"[base][logo_scaled]overlay={pos_map[pos]}:format=auto[outv]"
    )

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i", str(input_path),
        "-i", str(logo_path),
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "0:a?",
        "-c:v", "libx264",
        "-crf", "18",
        "-preset", "medium",
        "-c:a", "copy",
        str(output_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Lỗi ffmpeg khi gắn logo vào video:\n{res.stderr[-800:]}")
    return output_path


def export_logo_assets(ai_path: Optional[str] = None) -> None:
    """Xuất lại toàn bộ biến thể SVG & PNG chuẩn từ file vector gốc .ai."""
    import numpy as np
    import pymupdf

    src = Path(ai_path) if ai_path else LOGO_VARIANTS["ai"]
    if not src.exists():
        raise FileNotFoundError(f"Không tìm thấy file vector gốc: {src}")

    BRAND_DIR.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(src))
    page = doc[0]

    # 1. Vector SVG
    svg_text = page.get_svg_image(text_as_path=True)
    LOGO_VARIANTS["svg"].write_text(svg_text, encoding="utf-8")

    # 2. Render độ phân giải cao nền trong suốt
    pix = page.get_pixmap(matrix=pymupdf.Matrix(6.0, 6.0), alpha=True)
    im = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
    bbox = im.getbbox()
    cropped = im.crop(bbox)
    pad = max(12, int(cropped.height * 0.02))
    tight = Image.new("RGBA", (cropped.width + 2 * pad, cropped.height + 2 * pad), (0, 0, 0, 0))
    tight.paste(cropped, (pad, pad))

    target_w = 2000
    tight_2000 = tight.resize((target_w, int(round(tight.height * (target_w / tight.width)))), Image.Resampling.LANCZOS)
    tight_2000.save(LOGO_VARIANTS["color"], "PNG")

    # 3. Khổ vuông 1024x1024
    sq = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    fit_w = 880
    fit_h = int(round(tight.height * (fit_w / tight.width)))
    resized_sq = tight.resize((fit_w, fit_h), Image.Resampling.LANCZOS)
    sq.paste(resized_sq, ((1024 - fit_w) // 2, (1024 - fit_h) // 2), resized_sq)
    sq.save(LOGO_VARIANTS["square"], "PNG")

    # 4. Bản trắng đục chữ (knockout) cho nền tối & video
    arr = np.array(tight_2000)
    opaque = arr[arr[:, :, 3] == 255]
    green_pixels = opaque[(opaque[:, 0] < 100) & (opaque[:, 1] > 100)]
    r_green = float(np.median(green_pixels[:, 0]))
    arr_f = arr.astype(np.float32)
    t = 1.0 - np.clip((arr_f[:, :, 0] - r_green) / max(1.0, 255.0 - r_green), 0.0, 1.0)
    white_arr = np.zeros_like(arr)
    white_arr[:, :, :3] = 255
    white_arr[:, :, 3] = np.clip(arr_f[:, :, 3] * t, 0, 255).astype(np.uint8)
    Image.fromarray(white_arr, "RGBA").save(LOGO_VARIANTS["white"], "PNG")

    # 5. Bản Badge nền trắng bo góc cho mọi ảnh/video phức tạp
    badge_logo_w = 1000
    badge_logo_h = int(round(tight.height * (badge_logo_w / tight.width)))
    badge_logo = tight.resize((badge_logo_w, badge_logo_h), Image.Resampling.LANCZOS)
    px, py = 72, 48
    bw, bh = badge_logo_w + 2 * px, badge_logo_h + 2 * py
    badge = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    bd = ImageDraw.Draw(badge)
    bd.rounded_rectangle([4, 4, bw - 5, bh - 5], radius=64, fill=(255, 255, 255, 240), outline=(226, 232, 240, 255), width=4)
    badge.paste(badge_logo, (px, py), badge_logo)
    badge.save(LOGO_VARIANTS["badge"], "PNG")

    print(f"[+] Đã xuất trọn bộ logo Hatakey tại: {BRAND_DIR}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Công cụ gắn logo thương hiệu Điện tử Hatakey cho ảnh và video.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_img = sub.add_parser("image", help="Gắn logo lên 1 ảnh hoặc cả thư mục ảnh.")
    p_img.add_argument("--input", "-i", required=True, help="Đường dẫn ảnh hoặc thư mục ảnh đầu vào.")
    p_img.add_argument("--output", "-o", required=True, help="Đường dẫn ảnh hoặc thư mục đầu ra.")
    p_img.add_argument("--variant", default="badge", choices=["color", "white", "badge", "square"], help="Biến thể logo (mặc định: badge).")
    p_img.add_argument("--pos", default="top-left", choices=["top-left", "top-right", "bottom-left", "bottom-right", "top-center", "bottom-center"])
    p_img.add_argument("--scale", type=float, default=0.16, help="Tỷ lệ chiều rộng logo / chiều rộng ảnh (mặc định: 0.16).")
    p_img.add_argument("--opacity", type=float, default=0.92, help="Độ mờ đục 0.0–1.0 (mặc định: 0.92).")

    p_vid = sub.add_parser("video", help="Gắn logo lên video (Shorts/Reels/TikTok/YouTube).")
    p_vid.add_argument("--input", "-i", required=True, help="File video đầu vào (.mp4/.mov).")
    p_vid.add_argument("--output", "-o", required=True, help="File video đầu ra (.mp4).")
    p_vid.add_argument("--variant", default="white", choices=["color", "white", "badge"], help="Biến thể logo (mặc định: white).")
    p_vid.add_argument("--pos", default="top-right", choices=["top-left", "top-right", "bottom-left", "bottom-right", "top-center", "bottom-center"])
    p_vid.add_argument("--scale", type=float, default=0.18, help="Tỷ lệ chiều rộng logo / chiều rộng video (mặc định: 0.18).")
    p_vid.add_argument("--opacity", type=float, default=0.85, help="Độ mờ đục 0.0–1.0 (mặc định: 0.85).")
    p_vid.add_argument("--margin", type=int, default=36, help="Khoảng cách mép (pixel, mặc định: 36).")

    p_exp = sub.add_parser("export", help="Xuất lại bộ PNG/SVG từ file gốc assets/brand/hatakey-logo.ai.")
    p_exp.add_argument("--ai", default=None, help="Đường dẫn file .ai nguồn (mặc định: assets/brand/hatakey-logo.ai).")

    args = parser.parse_args()

    if args.cmd == "export":
        export_logo_assets(args.ai)
    elif args.cmd == "image":
        in_p = Path(args.input)
        out_p = Path(args.output)
        if in_p.is_dir():
            out_p.mkdir(parents=True, exist_ok=True)
            exts = {".png", ".jpg", ".jpeg", ".webp"}
            count = 0
            for item in sorted(in_p.iterdir()):
                if item.is_file() and item.suffix.lower() in exts:
                    apply_logo_to_image(str(item), str(out_p / item.name), args.variant, args.pos, args.scale, args.opacity)
                    count += 1
            print(f"[+] Đã gắn logo ({args.variant}) cho {count} ảnh -> {out_p}")
        else:
            apply_logo_to_image(str(in_p), str(out_p), args.variant, args.pos, args.scale, args.opacity)
            print(f"[+] Đã gắn logo ({args.variant}) -> {out_p}")
    elif args.cmd == "video":
        apply_logo_to_video(args.input, args.output, args.variant, args.pos, args.scale, args.opacity, args.margin)
        print(f"[+] Đã gắn logo ({args.variant}) vào video -> {args.output}")


if __name__ == "__main__":
    main()
