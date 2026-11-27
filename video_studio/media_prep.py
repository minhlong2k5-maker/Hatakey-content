"""Module chuẩn bị media V3 cho Hatakey Video Studio.

Hỗ trợ đầy đủ 5 kiểu bố cục V3 (trường tùy chọn 'layout_type' ở beat/scene)
và tương thích ngược 100% với kịch bản V2 (không có layout_type):
- kpi_card         : gọi manim_scenes.render_kpi_card (Manim hoặc Pillow)
- split_compare    : chia đôi trên/dưới (1080x940 + vạch chia 40px), nhãn đỏ/xanh góc trên trái
- focus_zoom       : zoom mượt ease-in-out quanh (focus_x, focus_y), tự hạ zoom_to nếu ảnh nhỏ
- broll_fullscreen : clip dọc 9:16, bỏ tiếng, phủ lớp đen 35% (broll_file -> local broll -> Pexels -> fallback focus_zoom)
- pan_wide         : pan ngang chậm quét hết bề rộng cho sơ đồ nguyên lý / kiến trúc rộng
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageStat

try:
    from video_studio.ffmpeg_tools import configure_stdio, find_ffmpeg, run_subprocess
    from video_studio.manim_scenes import DEFAULT_GFX_CACHE_DIR, render_kpi_card
    from video_studio.rules_loader import get_rule
except ImportError:
    from ffmpeg_tools import configure_stdio, find_ffmpeg, run_subprocess
    from manim_scenes import DEFAULT_GFX_CACHE_DIR, render_kpi_card
    from rules_loader import get_rule

configure_stdio()

REPO_ROOT = Path(__file__).resolve().parent.parent
VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
ASSETS_DIR = VIDEO_STUDIO_DIR / "assets"
BROLL_DIR = ASSETS_DIR / "broll"
PEXELS_CACHE_DIR = BROLL_DIR / "pexels_cache"
BROLL_LICENSES_MD = BROLL_DIR / "LICENSES.md"

VALID_LAYOUT_TYPES = (
    "kpi_card",
    "split_compare",
    "focus_zoom",
    "broll_fullscreen",
    "pan_wide",
)

VALID_MEDIA_ASSET_TYPES = (
    "hatakey_build",
    "source_photo",
    "extracted_frame",
    "source_video_clip",
    "broll_stock",
    "ai_generated",
    "reference_only",
)

ALLOWED_YOUTUBE_LICENSES = (
    "cc-by",
    "cc-by-4.0",
    "cc-by-3.0",
    "cc-by-sa",
    "cc-by-sa-4.0",
    "permitted",
    "hatakey_owned",
)

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm")

_YOUTUBE_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s)\"'>]+|shorts/[^\s)\"'>]+|embed/[^\s)\"'>]+)|youtu\.be/[^\s)\"'>]+)",
    re.IGNORECASE,
)


def _even(value: int) -> int:
    """Làm tròn số chẵn dương (>= 2) cho codec yuv420p."""
    v = max(2, int(round(value)))
    return v if v % 2 == 0 else v + 1


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Tìm font Windows hỗ trợ đầy đủ dấu tiếng Việt (Segoe UI / Arial)."""
    candidates = (
        [
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
        ]
        if bold
        else [
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=max(10, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def create_technical_background(
    out_path: Path,
    width: int = 1080,
    height: int = 1920,
    accent_seed: int = 1,
) -> Path:
    """Tạo nền tối kỹ thuật 1080x1920 (lưới PCB tinh tế) khi thiếu ảnh hoặc chạy selftest."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (width, height), (10, 16, 28))
    draw = ImageDraw.Draw(img)

    for y in range(height):
        t = y / max(1, height - 1)
        r = int(10 + 8 * math.sin(t * math.pi))
        g = int(16 + 16 * (1.0 - abs(t - 0.45)))
        b = int(28 + 26 * (1.0 - abs(t - 0.5)))
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    grid_step = 60
    grid_color = (24, 42, 66)
    for x in range(0, width, grid_step):
        draw.line([(x, 0), (x, height)], fill=grid_color, width=1)
    for y in range(0, height, grid_step):
        draw.line([(0, y), (width, y)], fill=grid_color, width=1)

    accent = (11, 172, 75) if accent_seed % 2 == 1 else (0, 178, 218)
    dim_accent = (18, 96, 62) if accent_seed % 2 == 1 else (18, 92, 122)

    cx, cy = width // 2, height // 2 - 40
    box_w, box_h = 340, 220
    x0, y0 = cx - box_w // 2, cy - box_h // 2
    x1, y1 = cx + box_w // 2, cy + box_h // 2
    draw.rectangle([x0, y0, x1, y1], outline=accent, width=3)
    draw.rectangle([x0 + 14, y0 + 14, x1 - 14, y1 - 14], outline=dim_accent, width=2)

    for i in range(6):
        py = y0 + 30 + i * 32
        draw.line([(x0 - 110, py), (x0, py)], fill=accent, width=3)
        draw.ellipse([x0 - 122, py - 8, x0 - 106, py + 8], outline=accent, width=3)
        draw.line([(x1, py), (x1 + 110, py)], fill=accent, width=3)
        draw.ellipse([x1 + 106, py - 8, x1 + 122, py + 8], outline=accent, width=3)

    margin = 48
    corner = 36
    for sx, sy, dx, dy in [
        (margin, margin, corner, corner),
        (width - margin, margin, -corner, corner),
        (margin, height - margin, corner, -corner),
        (width - margin, height - margin, -corner, -corner),
    ]:
        draw.line([(sx, sy), (sx + dx, sy)], fill=dim_accent, width=3)
        draw.line([(sx, sy), (sx, sy + dy)], fill=dim_accent, width=3)

    img.save(out_path, format="PNG")
    return out_path


def _normalize_image_to_rgb_png(src_path: Path, dst_png: Path) -> tuple[int, int]:
    """Chuẩn hóa ảnh bất kỳ (RGBA/CMYK/EXIF) về PNG RGB sạch trên nền tối kỹ thuật."""
    with Image.open(src_path) as raw:
        im = ImageOps.exif_transpose(raw)
        if im.mode in ("RGBA", "LA") or (
            im.mode == "P" and "transparency" in im.info
        ):
            rgba = im.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (14, 22, 36, 255))
            bg.alpha_composite(rgba)
            im = bg.convert("RGB")
        else:
            im = im.convert("RGB")
        dst_png.parent.mkdir(parents=True, exist_ok=True)
        im.save(dst_png, format="PNG")
        return im.size


def resolve_local_image_path(image_file: str, repo_root: Path = REPO_ROOT) -> Path:
    """Giải đường dẫn image_file tính từ gốc repo (hỗ trợ cả đường dẫn tuyệt đối)."""
    p = Path(image_file)
    if p.is_absolute():
        return p
    return repo_root / p


def _load_or_fallback_image(
    image_file: str,
    dst_png: Path,
    width: int,
    height: int,
    scene_index: int,
    repo_root: Path = REPO_ROOT,
) -> tuple[int, int, bool]:
    """Nạp và chuẩn hóa ảnh tĩnh; nếu thiếu hoặc lỗi đọc thì tạo nền tối kỹ thuật + cảnh báo."""
    resolved = resolve_local_image_path(image_file, repo_root=repo_root) if image_file else Path("__missing__")
    if not image_file or not resolved.is_file():
        print(
            f"[CẢNH BÁO] Beat/Scene {scene_index}: Không tìm thấy ảnh '{image_file}' "
            f"(đường dẫn đầy đủ: {resolved}) -> tự tạo nền tối kỹ thuật.",
            file=sys.stderr,
        )
        create_technical_background(dst_png, width=width, height=height, accent_seed=scene_index)
        return width, height, True
    try:
        ow, oh = _normalize_image_to_rgb_png(resolved, dst_png)
        return ow, oh, False
    except Exception as exc:
        print(
            f"[CẢNH BÁO] Beat/Scene {scene_index}: Lỗi đọc ảnh '{image_file}' ({exc}) "
            f"-> tự tạo nền tối kỹ thuật.",
            file=sys.stderr,
        )
        create_technical_background(dst_png, width=width, height=height, accent_seed=scene_index)
        return width, height, True


# ==============================================================================
# LAYOUT CƠ BẢN V2 (KEN BURNS / PAN_WIDE)
# ==============================================================================


def render_local_image_clip(
    image_file: str,
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    fg_scale: float = 1.0,
    scene_index: int = 1,
    motion_mode: str = "auto",
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Dựng clip câm 1080x1920 30fps từ ảnh tĩnh với Ken Burns (zoompan 4x) hoặc pan ngang (pan_wide)."""
    ffmpeg = find_ffmpeg()
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    fps = int(config.get("fps", 30))
    num_frames = max(1, int(num_frames))
    denom = max(1, num_frames - 1)

    with tempfile.TemporaryDirectory(prefix="hatakey_img_") as tmpdir:
        tmp_dir = Path(tmpdir)
        norm_png = tmp_dir / "source_norm.png"
        orig_w, orig_h, is_fallback = _load_or_fallback_image(
            image_file=image_file,
            dst_png=norm_png,
            width=width,
            height=height,
            scene_index=scene_index,
            repo_root=repo_root,
        )
        effective_scale = 1.0 if is_fallback else (float(fg_scale) if fg_scale is not None else 1.0)

        out_clip.parent.mkdir(parents=True, exist_ok=True)
        aspect = orig_w / float(max(1, orig_h))
        target_aspect = width / float(height)

        if effective_scale > 1.0 and not is_fallback:
            # Pan ngang chậm quét HẾT bề rộng ảnh (không crop mất mép sơ đồ mạch)
            scaled_w = _even(max(width + 20, round(width * effective_scale)))
            scaled_h = _even(round(scaled_w / aspect))
            max_fg_h = 1480
            if scaled_h > max_fg_h:
                scaled_h = _even(max_fg_h)
                scaled_w = _even(max(width + 20, round(scaled_h * aspect)))

            scale_mult = 2
            w_hi = scaled_w * scale_mult
            h_hi = scaled_h * scale_mult
            crop_w_hi = width * scale_mult
            pan_range_hi = max(0, w_hi - crop_w_hi)

            fg_hi_png = tmp_dir / "fg_hi.png"
            with Image.open(norm_png) as im_fg:
                im_fg.resize((w_hi, h_hi), Image.Resampling.LANCZOS).save(
                    fg_hi_png, format="PNG"
                )

            pan_rtl = motion_mode == "pan_rtl"
            x_expr = (
                f"{pan_range_hi}*(1-n/{denom})"
                if pan_rtl
                else f"{pan_range_hi}*n/{denom}"
            )
            clip_sec = (num_frames + 2) / float(fps)

            filter_complex = (
                f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},boxblur=24:4,"
                f"eq=brightness=-0.18:saturation=0.80,setsar=1,"
                f"loop=loop=-1:size=1:start=0,fps={fps}[bg];"
                f"[1:v]crop=w={crop_w_hi}:h={h_hi}:x='{x_expr}':y=0,"
                f"scale={width}:{scaled_h}:flags=lanczos,setsar=1[fg];"
                f"[bg][fg]overlay=x=0:y='(H-h)/2':shortest=1,format=yuv420p[v]"
            )
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(norm_png),
                "-loop",
                "1",
                "-framerate",
                str(fps),
                "-t",
                f"{clip_sec:.4f}",
                "-i",
                str(fg_hi_png),
                "-filter_complex",
                filter_complex,
                "-map",
                "[v]",
                "-frames:v",
                str(num_frames),
                "-r",
                str(fps),
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(out_clip),
            ]
        else:
            zoom_out = motion_mode == "zoom_out"
            z_expr = (
                f"max(1.0\\,1.08-0.08*on/{denom})"
                if zoom_out
                else f"min(1.08\\,1+0.08*on/{denom})"
            )
            is_full_portrait = is_fallback or (abs(aspect - target_aspect) < 0.08)
            if is_full_portrait:
                fg_w, fg_h = width, height
                up_w, up_h = fg_w * 4, fg_h * 4
                filter_complex = (
                    f"[0:v]scale={up_w}:{up_h}:flags=bicubic,"
                    f"zoompan=z='{z_expr}':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                    f"d={num_frames}:s={fg_w}x{fg_h}:fps={fps},"
                    f"setsar=1,format=yuv420p[v]"
                )
                cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(norm_png),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[v]",
                    "-frames:v",
                    str(num_frames),
                    "-r",
                    str(fps),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "medium",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(out_clip),
                ]
            else:
                max_fg_w = _even(round(width * max(0.5, min(1.0, effective_scale))))
                max_fg_h = 1180
                if max_fg_w / aspect <= max_fg_h:
                    fg_w = max_fg_w
                    fg_h = _even(round(fg_w / aspect))
                else:
                    fg_h = _even(max_fg_h)
                    fg_w = _even(round(fg_h * aspect))

                up_w, up_h = fg_w * 4, fg_h * 4
                filter_complex = (
                    f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                    f"crop={width}:{height},boxblur=24:4,"
                    f"eq=brightness=-0.18:saturation=0.80,setsar=1,"
                    f"loop=loop=-1:size=1:start=0,fps={fps}[bg];"
                    f"[1:v]scale={up_w}:{up_h}:flags=bicubic,"
                    f"zoompan=z='{z_expr}':"
                    f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                    f"d={num_frames}:s={fg_w}x{fg_h}:fps={fps},setsar=1[fg];"
                    f"[bg][fg]overlay=x='(W-w)/2':y='(H-h)/2':shortest=1,"
                    f"format=yuv420p[v]"
                )
                cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(norm_png),
                    "-i",
                    str(norm_png),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[v]",
                    "-frames:v",
                    str(num_frames),
                    "-r",
                    str(fps),
                    "-c:v",
                    "libx264",
                    "-preset",
                    "medium",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-an",
                    str(out_clip),
                ]

        proc = run_subprocess(cmd, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg render ảnh tĩnh scene/beat {scene_index} thất bại: {proc.stderr.strip()}"
            )

    return out_clip


# ==============================================================================
# LAYOUT V3: FOCUS_ZOOM (EASE-IN-OUT QUANH FOCUS_X, FOCUS_Y + TỰ HẠ ZOOM KHI ẢNH NHỎ)
# ==============================================================================


def render_focus_zoom_clip(
    image_file: str,
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    focus_x: float = 0.5,
    focus_y: float = 0.5,
    zoom_to: float = 1.25,
    scene_index: int = 1,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """Zoom mượt (ease-in-out) từ 1.0 -> zoom_to quanh (focus_x, focus_y), không vỡ hình."""
    ffmpeg = find_ffmpeg()
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    fps = int(config.get("fps", 30))
    num_frames = max(1, int(num_frames))
    denom = max(1, num_frames - 1)

    fx = max(0.0, min(1.0, float(focus_x if focus_x is not None else 0.5)))
    fy = max(0.0, min(1.0, float(focus_y if focus_y is not None else 0.5)))
    req_zoom = max(1.02, min(1.80, float(zoom_to if zoom_to is not None else 1.25)))

    with tempfile.TemporaryDirectory(prefix="hatakey_fzoom_") as tmpdir:
        tmp_dir = Path(tmpdir)
        norm_png = tmp_dir / "source_norm.png"
        orig_w, orig_h, is_fallback = _load_or_fallback_image(
            image_file=image_file,
            dst_png=norm_png,
            width=width,
            height=height,
            scene_index=scene_index,
            repo_root=repo_root,
        )

        aspect = orig_w / float(max(1, orig_h))
        target_aspect = width / float(height)
        is_full_portrait = is_fallback or (abs(aspect - target_aspect) < 0.08)

        if is_full_portrait:
            fg_w, fg_h = width, height
        else:
            max_fg_w = width
            max_fg_h = 1220
            if max_fg_w / aspect <= max_fg_h:
                fg_w = max_fg_w
                fg_h = _even(round(fg_w / aspect))
            else:
                fg_h = _even(max_fg_h)
                fg_w = _even(round(fg_h * aspect))

        # Tự hạ zoom_to nếu ảnh gốc quá nhỏ để tránh vỡ nét
        max_safe_zoom = max(1.08, (orig_w * 1.35) / float(max(1, fg_w)))
        eff_zoom = min(req_zoom, max_safe_zoom)
        if eff_zoom < req_zoom - 0.02:
            print(
                f"[THÔNG TIN] Beat {scene_index} (focus_zoom): Ảnh gốc {orig_w}x{orig_h} nhỏ -> "
                f"tự hạ zoom_to từ {req_zoom:.2f} xuống {eff_zoom:.2f} để giữ sắc nét.",
                file=sys.stderr,
            )

        # Upscale LANCZOS trước khi chạy zoompan (3x–4x để pan/zoom mượt không rung pixel)
        up_mult = 3 if (fg_w * 3 <= 3600) else 2
        up_w, up_h = _even(fg_w * up_mult), _even(fg_h * up_mult)
        up_png = tmp_dir / "fg_lanczos.png"
        with Image.open(norm_png) as im_fg:
            im_fg.resize((up_w, up_h), Image.Resampling.LANCZOS).save(up_png, format="PNG")

        # Ease-in-out: 0.5 * (1 - cos(PI * on / denom))
        dz = eff_zoom - 1.0
        z_expr = f"1+{dz:.4f}*0.5*(1-cos(PI*on/{denom}))"
        x_expr = f"clip(iw*{fx:.4f}-iw/zoom/2\\,0\\,iw-iw/zoom)"
        y_expr = f"clip(ih*{fy:.4f}-ih/zoom/2\\,0\\,ih-ih/zoom)"

        out_clip.parent.mkdir(parents=True, exist_ok=True)
        if is_full_portrait:
            filter_complex = (
                f"[0:v]zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':"
                f"d={num_frames}:s={fg_w}x{fg_h}:fps={fps},setsar=1,format=yuv420p[v]"
            )
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(up_png),
                "-filter_complex",
                filter_complex,
                "-map",
                "[v]",
                "-frames:v",
                str(num_frames),
                "-r",
                str(fps),
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(out_clip),
            ]
        else:
            filter_complex = (
                f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},boxblur=24:4,"
                f"eq=brightness=-0.18:saturation=0.80,setsar=1,"
                f"loop=loop=-1:size=1:start=0,fps={fps}[bg];"
                f"[1:v]zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':"
                f"d={num_frames}:s={fg_w}x{fg_h}:fps={fps},setsar=1[fg];"
                f"[bg][fg]overlay=x='(W-w)/2':y='(H-h)/2':shortest=1,format=yuv420p[v]"
            )
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(norm_png),
                "-i",
                str(up_png),
                "-filter_complex",
                filter_complex,
                "-map",
                "[v]",
                "-frames:v",
                str(num_frames),
                "-r",
                str(fps),
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(out_clip),
            ]

        proc = run_subprocess(cmd, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg render focus_zoom beat {scene_index} thất bại: {proc.stderr.strip()}"
            )
    return out_clip


# ==============================================================================
# LAYOUT V3: SPLIT_COMPARE (TRÊN/DƯỚI 1080x940 + VẠCH CHIA 40PX + NHÃN ĐỎ/XANH)
# ==============================================================================


def _compose_half_panel(
    img_path: Path,
    panel_w: int,
    panel_h: int,
    label_text: str,
    label_bg_rgba: tuple[int, int, int, int],
    label_y_offset: int,
) -> Image.Image:
    """Ghép 1 nửa màn hình (nền mờ + ảnh fit không méo + nhãn góc trên trái)."""
    from PIL import ImageFilter

    with Image.open(img_path) as raw:
        src = ImageOps.exif_transpose(raw).convert("RGB")

    # Nền mờ phủ kín nửa khung
    bg = ImageOps.fit(src, (panel_w, panel_h), method=Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(radius=18))
    # Làm tối nền nhẹ để ảnh chính nổi bật
    bg = Image.blend(bg, Image.new("RGB", (panel_w, panel_h), (8, 14, 24)), alpha=0.45)

    # Ảnh chính fit không méo bên trong vùng hiển thị sạch (chừa chỗ nhãn phía trên)
    pad_top = label_y_offset + 76
    pad_bot = 24
    pad_x = 32
    avail_w = max(200, panel_w - 2 * pad_x)
    avail_h = max(200, panel_h - pad_top - pad_bot)

    fg = ImageOps.contain(src, (avail_w, avail_h), method=Image.Resampling.LANCZOS)
    panel = bg.convert("RGBA")
    fx = (panel_w - fg.width) // 2
    fy = pad_top + (avail_h - fg.height) // 2

    # Khung viền mảnh cho ảnh so sánh
    draw = ImageDraw.Draw(panel)
    draw.rectangle(
        [fx - 3, fy - 3, fx + fg.width + 2, fy + fg.height + 2],
        outline=(255, 255, 255, 110),
        width=3,
    )
    panel.paste(fg, (fx, fy))

    # Nhãn góc trên trái mỗi nửa (nền đỏ #E53935 hoặc xanh #43A047)
    if label_text.strip():
        lbl = label_text.strip().upper()
        font = _load_font(34, bold=True)
        bb = draw.textbbox((0, 0), lbl, font=font)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        max_pill_w = panel_w - 80
        if tw + 44 > max_pill_w:
            font = _load_font(int(34 * (max_pill_w - 44) / max(1, tw)), bold=True)
            bb = draw.textbbox((0, 0), lbl, font=font)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
        px0, py0 = 40, label_y_offset
        px1, py1 = px0 + tw + 40, py0 + th + 24
        draw.rounded_rectangle([px0, py0, px1, py1], radius=12, fill=label_bg_rgba)
        draw.text((px0 + 20, py0 + 10 - bb[1]), lbl, font=font, fill=(255, 255, 255, 255))

    return panel.convert("RGB")


def render_split_compare_clip(
    image_file: str,
    image_file_2: str,
    label_top: str,
    label_bottom: str,
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    scene_index: int = 1,
    repo_root: Path = REPO_ROOT,
) -> tuple[Path, str, str | None]:
    """Chia đôi trên/dưới (1080x940 + vạch chia 40px) kèm nhãn đỏ/xanh; thiếu ảnh 2 -> fallback focus_zoom."""
    p2 = resolve_local_image_path(image_file_2, repo_root=repo_root) if image_file_2 else Path("__missing__")
    if not image_file_2 or not p2.is_file():
        print(
            f"[CẢNH BÁO] Beat {scene_index} (split_compare): Thiếu image_file_2 ('{image_file_2}') "
            f"-> fallback sang focus_zoom.",
            file=sys.stderr,
        )
        render_focus_zoom_clip(
            image_file=image_file,
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            scene_index=scene_index,
            repo_root=repo_root,
        )
        return out_clip, "focus_zoom", "split_compare"

    ffmpeg = find_ffmpeg()
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    fps = int(config.get("fps", 30))
    num_frames = max(1, int(num_frames))
    denom = max(1, num_frames - 1)

    divider_h = 40
    half_h = (height - divider_h) // 2  # 940px mỗi nửa

    with tempfile.TemporaryDirectory(prefix="hatakey_split_") as tmpdir:
        tmp_dir = Path(tmpdir)
        top_norm = tmp_dir / "top_norm.png"
        bot_norm = tmp_dir / "bot_norm.png"
        _load_or_fallback_image(image_file, top_norm, width, half_h, scene_index, repo_root)
        _load_or_fallback_image(image_file_2, bot_norm, width, half_h, scene_index + 1, repo_root)

        # Nửa trên đặt nhãn ở y=260 (góc trên trái vùng nhìn rõ, ngay dưới logo y=170..245)
        top_panel = _compose_half_panel(
            top_norm,
            panel_w=width,
            panel_h=half_h,
            label_text=label_top or "TRƯỚC",
            label_bg_rgba=(229, 57, 53, 240),  # Đỏ #E53935
            label_y_offset=260,
        )
        # Nửa dưới đặt nhãn ở y=24 tính từ mép trên nửa dưới (tức y=1004 trên khung 1920)
        bot_panel = _compose_half_panel(
            bot_norm,
            panel_w=width,
            panel_h=half_h,
            label_text=label_bottom or "SAU",
            label_bg_rgba=(67, 160, 71, 240),  # Xanh lá #43A047
            label_y_offset=24,
        )

        canvas = Image.new("RGB", (width, height), (10, 16, 28))
        canvas.paste(top_panel, (0, 0))
        # Vạch chia giữa 40px với đường nhấn sáng kỹ thuật
        cd = ImageDraw.Draw(canvas)
        cd.rectangle([0, half_h, width, half_h + divider_h], fill=(10, 16, 28))
        cd.rectangle([0, half_h + 17, width, half_h + 23], fill=(0, 229, 255))
        canvas.paste(bot_panel, (0, half_h + divider_h))

        split_png = tmp_dir / "split_composed.png"
        canvas.save(split_png, format="PNG")

        # Chuyển động nhẹ 1.00 -> 1.03 để khung so sánh sống động nhưng không cắt mất nhãn
        up_w, up_h = width * 2, height * 2
        up_png = tmp_dir / "split_2x.png"
        canvas.resize((up_w, up_h), Image.Resampling.LANCZOS).save(up_png, format="PNG")

        out_clip.parent.mkdir(parents=True, exist_ok=True)
        filter_complex = (
            f"[0:v]zoompan=z='min(1.03\\,1+0.03*on/{denom})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={num_frames}:s={width}x{height}:fps={fps},setsar=1,format=yuv420p[v]"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(up_png),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-frames:v",
            str(num_frames),
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out_clip),
        ]
        proc = run_subprocess(cmd, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg render split_compare beat {scene_index} thất bại: {proc.stderr.strip()}"
            )

    return out_clip, "split_compare", None


# ==============================================================================
# LAYOUT V3: BROLL_FULLSCREEN (LOCAL -> PEXELS API CACHE -> FALLBACK FOCUS_ZOOM)
# ==============================================================================


def _append_broll_license(video_id: str, author: str, url: str) -> None:
    """Ghi nhận nguồn video Pexels vào video_studio/assets/broll/LICENSES.md (không trùng lặp)."""
    BROLL_LICENSES_MD.parent.mkdir(parents=True, exist_ok=True)
    if not BROLL_LICENSES_MD.is_file():
        BROLL_LICENSES_MD.write_text(
            "# Bản quyền Video B-Roll — Hatakey Video Studio\n\n"
            "| ID / Tên file | Tác giả / Nguồn | URL gốc | Giấy phép |\n"
            "| :--- | :--- | :--- | :--- |\n",
            encoding="utf-8",
        )
    existing = BROLL_LICENSES_MD.read_text(encoding="utf-8")
    marker = f"pexels_{video_id}.mp4"
    if marker in existing:
        return
    line = f"| `{marker}` | {author} (Pexels) | {url} | Pexels License (Miễn phí thương mại) |\n"
    with open(BROLL_LICENSES_MD, "a", encoding="utf-8") as f:
        f.write(line)


def _fetch_pexels_broll(query: str, seed_int: int) -> Path | None:
    """Tải clip dọc từ Pexels Video API (nếu có PEXELS_API_KEY trong .env, KHÔNG in key ra log)."""
    api_key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not api_key:
        return None
    try:
        import requests

        resp = requests.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": api_key},
            params={
                "query": query.strip() or "circuit board electronics",
                "orientation": "portrait",
                "per_page": 10,
            },
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        videos = data.get("videos") or []
        if not videos:
            return None

        chosen = videos[seed_int % len(videos)]
        vid_id = str(chosen.get("id") or "unknown")
        author = str((chosen.get("user") or {}).get("name") or "Pexels Creator")
        page_url = str(chosen.get("url") or f"https://www.pexels.com/video/{vid_id}/")

        PEXELS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cached_mp4 = PEXELS_CACHE_DIR / f"pexels_{vid_id}.mp4"
        if cached_mp4.is_file() and cached_mp4.stat().st_size > 10_000:
            _append_broll_license(vid_id, author, page_url)
            return cached_mp4

        vfiles = [
            vf
            for vf in (chosen.get("video_files") or [])
            if str(vf.get("file_type", "")).lower() == "video/mp4" and vf.get("link")
        ]
        if not vfiles:
            return None

        # Ưu tiên file dọc có chiều cao >= 1920, sau đó chọn độ phân giải cao nhất
        high_res = [vf for vf in vfiles if int(vf.get("height") or 0) >= 1920]
        pool = high_res if high_res else vfiles
        best = sorted(
            pool,
            key=lambda vf: (int(vf.get("height") or 0), int(vf.get("width") or 0)),
            reverse=True,
        )[0]

        dl = requests.get(str(best["link"]), timeout=15)
        dl.raise_for_status()
        cached_mp4.write_bytes(dl.content)
        _append_broll_license(vid_id, author, page_url)
        return cached_mp4
    except Exception as exc:
        # Tuyệt đối không in PEXELS_API_KEY ra log
        print(
            f"[CẢNH BÁO] Pexels Video API không khả dụng ({type(exc).__name__}) -> chuyển fallback.",
            file=sys.stderr,
        )
        return None


def _resolve_broll_source(
    broll_file: str,
    broll_query: str,
    folder_slug: str,
    beat_index: int,
    repo_root: Path = REPO_ROOT,
) -> Path | None:
    """Tìm nguồn B-roll theo thứ tự (a) broll_file -> (b) assets/broll/*.mp4 -> (c) Pexels API."""
    # (a) broll_file chỉ định trong JSON
    if broll_file:
        for cand in (
            resolve_local_image_path(broll_file, repo_root=repo_root),
            BROLL_DIR / broll_file,
        ):
            if cand.is_file():
                return cand

    seed_hex = hashlib.sha256(f"{folder_slug}:{beat_index}".encode("utf-8")).hexdigest()
    seed_int = int(seed_hex, 16)

    # (b) video_studio/assets/broll/*.mp4 theo seed cố định
    if BROLL_DIR.is_dir():
        local_mp4s = sorted(p for p in BROLL_DIR.glob("*.mp4") if p.is_file())
        if local_mp4s:
            return local_mp4s[seed_int % len(local_mp4s)]

    # (c) Pexels Video API (nếu có PEXELS_API_KEY trong .env)
    return _fetch_pexels_broll(query=broll_query, seed_int=seed_int)


def render_broll_fullscreen_clip(
    broll_file: str,
    broll_query: str,
    fallback_image_file: str,
    folder_slug: str,
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    scene_index: int = 1,
    focus_x: float = 0.5,
    focus_y: float = 0.5,
    zoom_to: float = 1.22,
    repo_root: Path = REPO_ROOT,
) -> tuple[Path, str, str | None]:
    """Dựng clip dọc 9:16 từ B-roll (bỏ tiếng, phủ đen 35%, loop nếu ngắn, crop giữa nếu ngang)."""
    src_video = _resolve_broll_source(
        broll_file=broll_file,
        broll_query=broll_query,
        folder_slug=folder_slug,
        beat_index=scene_index,
        repo_root=repo_root,
    )
    if src_video is None:
        print(
            f"[CẢNH BÁO] Beat {scene_index} (broll_fullscreen): Không có clip B-roll khả dụng "
            f"(assets/broll/*.mp4 trống & không có PEXELS_API_KEY) -> fallback sang focus_zoom.",
            file=sys.stderr,
        )
        render_focus_zoom_clip(
            image_file=fallback_image_file,
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            focus_x=focus_x,
            focus_y=focus_y,
            zoom_to=zoom_to,
            scene_index=scene_index,
            repo_root=repo_root,
        )
        return out_clip, "focus_zoom", "broll_fullscreen"

    ffmpeg = find_ffmpeg()
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    fps = int(config.get("fps", 30))
    num_frames = max(1, int(num_frames))

    out_clip.parent.mkdir(parents=True, exist_ok=True)
    # Loop vô hạn (-stream_loop -1), crop giữa về 9:16, phủ lớp đen 35%, cắt đúng num_frames, bỏ tiếng
    vf = (
        f"fps={fps},"
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"drawbox=x=0:y=0:w={width}:h={height}:color=black@0.35:t=fill,"
        f"setsar=1,format=yuv420p"
    )
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-stream_loop",
        "-1",
        "-i",
        str(src_video),
        "-vf",
        vf,
        "-frames:v",
        str(num_frames),
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(out_clip),
    ]
    proc = run_subprocess(cmd, check=False)
    if proc.returncode != 0:
        print(
            f"[CẢNH BÁO] Beat {scene_index} (broll_fullscreen): Lỗi xử lý clip '{src_video.name}' "
            f"({proc.stderr.strip()}) -> fallback sang focus_zoom.",
            file=sys.stderr,
        )
        render_focus_zoom_clip(
            image_file=fallback_image_file,
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            focus_x=focus_x,
            focus_y=focus_y,
            zoom_to=zoom_to,
            scene_index=scene_index,
            repo_root=repo_root,
        )
        return out_clip, "focus_zoom", "broll_fullscreen"

    return out_clip, "broll_fullscreen", None


# ==============================================================================
# OUTRO CARD & YOUTUBE CLIP
# ==============================================================================


def render_outro_clip(
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    tagline: str = "hatakey.com.vn",
    subtitle: str = "CHIA SẺ KIẾN THỨC THIẾT KẾ PCB & ĐIỆN TỬ",
) -> Path:
    """Dựng thẻ Outro Logo gọn gàng 1.5–2.0s cuối chuẩn nhận diện Điện tử Hatakey."""
    ffmpeg = find_ffmpeg()
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    fps = int(config.get("fps", 30))
    num_frames = max(1, int(num_frames))
    denom = max(1, num_frames - 1)

    with tempfile.TemporaryDirectory(prefix="hatakey_outro_") as tmpdir:
        card_png = Path(tmpdir) / "outro_card.png"
        create_technical_background(card_png, width=width, height=height, accent_seed=1)

        img = Image.open(card_png).convert("RGBA")
        overlay = Image.new("RGBA", (width, height), (8, 14, 24, 155))
        img = Image.alpha_composite(img, overlay)
        draw = ImageDraw.Draw(img)

        cx, cy = width // 2, height // 2 - 60
        hatakey_green = (11, 172, 75, 255)

        logo_path = ASSETS_DIR / "hatakey_logo.png"
        text_top_y = cy + 40
        if logo_path.is_file():
            with Image.open(logo_path) as logo_raw:
                logo = logo_raw.convert("RGBA")
                target_w = 460
                ratio = target_w / float(max(1, logo.width))
                target_h = int(round(logo.height * ratio))
                logo = logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
                lx = cx - target_w // 2
                ly = cy - target_h - 10
                img.alpha_composite(logo, dest=(lx, ly))
                text_top_y = ly + target_h + 36
        else:
            f_brand = _load_font(78, bold=True)
            brand = "ĐIỆN TỬ HATAKEY"
            bb = draw.textbbox((0, 0), brand, font=f_brand)
            bw = bb[2] - bb[0]
            draw.text((cx - bw // 2, cy - 80), brand, font=f_brand, fill=(255, 255, 255, 255))
            text_top_y = cy + 30

        bar_w = 240
        draw.rounded_rectangle(
            [cx - bar_w // 2, text_top_y, cx + bar_w // 2, text_top_y + 8],
            radius=4,
            fill=hatakey_green,
        )

        f_tag = _load_font(54, bold=True)
        tag_str = tagline.strip() or "hatakey.com.vn"
        tbb = draw.textbbox((0, 0), tag_str, font=f_tag)
        tw = tbb[2] - tbb[0]
        draw.text(
            (cx - tw // 2, text_top_y + 34),
            tag_str,
            font=f_tag,
            fill=(240, 248, 255, 255),
        )

        if subtitle.strip():
            f_sub = _load_font(34, bold=False)
            sbb = draw.textbbox((0, 0), subtitle.strip(), font=f_sub)
            sw = sbb[2] - sbb[0]
            draw.text(
                (cx - sw // 2, text_top_y + 116),
                subtitle.strip(),
                font=f_sub,
                fill=(175, 200, 222, 240),
            )

        img.convert("RGB").save(card_png, format="PNG")
        out_clip.parent.mkdir(parents=True, exist_ok=True)

        up_w, up_h = width * 2, height * 2
        filter_complex = (
            f"[0:v]scale={up_w}:{up_h}:flags=bicubic,"
            f"zoompan=z='min(1.04\\,1+0.04*on/{denom})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={num_frames}:s={width}x{height}:fps={fps},"
            f"fade=t=in:st=0:d=0.20,setsar=1,format=yuv420p[v]"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(card_png),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-frames:v",
            str(num_frames),
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out_clip),
        ]
        proc = run_subprocess(cmd, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg dựng Outro Card thất bại: {proc.stderr.strip()}"
            )

    return out_clip


def is_valid_youtube_license(license_val: str | None) -> bool:
    """Kiểm tra license YouTube có thuộc danh sách hợp lệ (CC-BY / permitted / hatakey_owned)."""
    raw = str(license_val or "").strip().lower()
    if not raw or "|" in raw:
        return False
    return raw in ALLOWED_YOUTUBE_LICENSES or raw.startswith("cc-by")


def validate_youtube_scene_fields(
    scene: dict[str, Any],
    fallback_source_url: str = "",
) -> tuple[str, float, float, str]:
    """Xác thực bắt buộc license hợp lệ, clip_start < clip_end và URL cho youtube_clip."""
    sid = scene.get("scene_id", "?")
    license_val = str(scene.get("license") or "").strip()
    if not is_valid_youtube_license(license_val):
        raise ValueError(
            f"Scene {sid} (youtube_clip): Thiếu trường 'license' hợp lệ "
            f"(chỉ chấp nhận: CC-BY / permitted / hatakey_owned; nhận được: '{license_val}'). "
            f"Từ chối render để đảm bảo bản quyền."
        )

    raw_start = scene.get("clip_start")
    raw_end = scene.get("clip_end")
    if raw_start is None or raw_end is None:
        raise ValueError(
            f"Scene {sid} (youtube_clip): Thiếu 'clip_start' hoặc 'clip_end'."
        )
    try:
        clip_start = float(raw_start)
        clip_end = float(raw_end)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Scene {sid} (youtube_clip): clip_start/clip_end phải là số giây hợp lệ."
        ) from exc

    if clip_start < 0 or clip_end <= clip_start:
        raise ValueError(
            f"Scene {sid} (youtube_clip): Yêu cầu 0 <= clip_start < clip_end "
            f"(nhận được clip_start={clip_start}, clip_end={clip_end})."
        )

    url = str(
        scene.get("source_url") or scene.get("clip_url") or fallback_source_url or ""
    ).strip()
    if not url:
        raise ValueError(
            f"Scene {sid} (youtube_clip): Thiếu source_url để tải đoạn video từ YouTube."
        )
    return url, clip_start, clip_end, license_val


def render_youtube_clip(
    scene: dict[str, Any],
    fallback_source_url: str,
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
) -> Path:
    """Tải đúng đoạn YouTube cần dùng (--download-sections), tắt tiếng, clone khung cuối nếu ngắn."""
    url, clip_start, clip_end, _license = validate_youtube_scene_fields(
        scene, fallback_source_url=fallback_source_url
    )
    ffmpeg = find_ffmpeg()
    ffmpeg_dir = str(Path(ffmpeg).parent)
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    fps = int(config.get("fps", 30))
    num_frames = max(1, int(num_frames))
    target_dur = num_frames / float(fps)

    out_clip.parent.mkdir(parents=True, exist_ok=True)
    section_spec = f"*{clip_start:.3f}-{clip_end:.3f}"

    with tempfile.TemporaryDirectory(prefix="hatakey_yt_") as tmpdir:
        tmp_dir = Path(tmpdir)
        out_tmpl = str(tmp_dir / "yt_section.%(ext)s")

        yt_cmd = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--no-playlist",
            "--ffmpeg-location",
            ffmpeg_dir,
            "--download-sections",
            section_spec,
            "--force-keyframes-at-cuts",
            "-f",
            "bestvideo[height<=1080][ext=mp4]/bestvideo[height<=1080]/best[height<=1080]/best",
            "-o",
            out_tmpl,
            url,
        ]
        yt_proc = run_subprocess(yt_cmd, check=False)
        if yt_proc.returncode != 0:
            raise RuntimeError(
                f"yt-dlp tải đoạn {section_spec} từ '{url}' thất bại: "
                f"{yt_proc.stderr.strip() or yt_proc.stdout.strip()}"
            )

        downloaded_files = [
            p for p in tmp_dir.glob("yt_section.*") if p.is_file() and p.suffix != ".part"
        ]
        if not downloaded_files:
            raise RuntimeError(
                f"yt-dlp không xuất được file video cho đoạn {section_spec}."
            )
        src_video = downloaded_files[0]

        pad_sec = max(1.0, target_dur + 1.0)
        filter_complex = (
            f"[0:v]fps={fps},tpad=stop_mode=clone:stop_duration={pad_sec:.3f},"
            f"setpts=PTS-STARTPTS,split=2[vbg][vfg];"
            f"[vbg]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur=24:4,"
            f"eq=brightness=-0.18:saturation=0.80,setsar=1[bg];"
            f"[vfg]scale={width}:1180:force_original_aspect_ratio=decrease,"
            f"setsar=1[fg];"
            f"[bg][fg]overlay=x='(W-w)/2':y='(H-h)/2',format=yuv420p[v]"
        )

        ff_cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_video),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-frames:v",
            str(num_frames),
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(out_clip),
        ]
        ff_proc = run_subprocess(ff_cmd, check=False)
        if ff_proc.returncode != 0:
            raise RuntimeError(
                f"FFmpeg chuẩn hóa clip YouTube thất bại: {ff_proc.stderr.strip()}"
            )

    return out_clip


# ==============================================================================
# ĐIỀU PHỐI CHUNG CHO 1 SCENE HOẶC 1 BEAT (V3 + TƯƠNG THÍCH NGƯỢC V2)
# ==============================================================================


def prepare_scene_clip(
    scene: dict[str, Any],
    fallback_source_url: str,
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    scene_index: int,
    motion_mode: str = "auto",
    folder_slug: str = "video",
    gfx_backend: str = "auto",
    gfx_cache_dir: Path = DEFAULT_GFX_CACHE_DIR,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Điều phối dựng clip câm cho 1 scene/beat theo layout_type (V3) hoặc logic V2 mặc định.

    Trả về dict:
        {"clip_path": Path, "actual_layout": str | None, "fallback_from": str | None, "gfx_backend": str | None}
    """
    layout_type = str(scene.get("layout_type") or "").strip().lower()

    if layout_type == "kpi_card":
        clip_p, used_backend = render_kpi_card(
            kpi_title=str(scene.get("kpi_title") or scene.get("kpi_badge") or ""),
            kpi_items=list(scene.get("kpi_items") or []),
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            cache_dir=gfx_cache_dir,
            backend=gfx_backend,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": "kpi_card",
            "fallback_from": None,
            "gfx_backend": used_backend,
        }

    if layout_type == "split_compare":
        clip_p, actual_layout, fb_from = render_split_compare_clip(
            image_file=str(scene.get("image_file") or "").strip(),
            image_file_2=str(scene.get("image_file_2") or "").strip(),
            label_top=str(scene.get("label_top") or "TRƯỚC"),
            label_bottom=str(scene.get("label_bottom") or "SAU"),
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            scene_index=scene_index,
            repo_root=repo_root,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": actual_layout,
            "fallback_from": fb_from,
            "gfx_backend": None,
        }

    if layout_type == "focus_zoom":
        clip_p = render_focus_zoom_clip(
            image_file=str(scene.get("image_file") or "").strip(),
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            focus_x=float(scene["focus_x"]) if scene.get("focus_x") is not None else 0.5,
            focus_y=float(scene["focus_y"]) if scene.get("focus_y") is not None else 0.5,
            zoom_to=float(scene["zoom_to"]) if scene.get("zoom_to") is not None else 1.25,
            scene_index=scene_index,
            repo_root=repo_root,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": "focus_zoom",
            "fallback_from": None,
            "gfx_backend": None,
        }

    if layout_type == "broll_fullscreen":
        clip_p, actual_layout, fb_from = render_broll_fullscreen_clip(
            broll_file=str(scene.get("broll_file") or "").strip(),
            broll_query=str(scene.get("broll_query") or "circuit board electronics"),
            fallback_image_file=str(scene.get("image_file") or "").strip(),
            folder_slug=folder_slug,
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            scene_index=scene_index,
            focus_x=float(scene["focus_x"]) if scene.get("focus_x") is not None else 0.5,
            focus_y=float(scene["focus_y"]) if scene.get("focus_y") is not None else 0.5,
            zoom_to=float(scene["zoom_to"]) if scene.get("zoom_to") is not None else 1.22,
            repo_root=repo_root,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": actual_layout,
            "fallback_from": fb_from,
            "gfx_backend": None,
        }

    if layout_type == "pan_wide":
        raw_fg = float(scene["fg_scale"]) if scene.get("fg_scale") is not None else 1.45
        fg_scale = max(1.35, raw_fg)
        pan_mode = motion_mode if motion_mode in ("pan_ltr", "pan_rtl") else (
            "pan_ltr" if scene_index % 2 == 1 else "pan_rtl"
        )
        clip_p = render_local_image_clip(
            image_file=str(scene.get("image_file") or "").strip(),
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            fg_scale=fg_scale,
            scene_index=scene_index,
            motion_mode=pan_mode,
            repo_root=repo_root,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": "pan_wide",
            "fallback_from": None,
            "gfx_backend": None,
        }

    if layout_type:
        raise ValueError(
            f"Scene/Beat {scene_index}: layout_type không hợp lệ ('{layout_type}'). "
            f"Chỉ chấp nhận: {', '.join(VALID_LAYOUT_TYPES)}."
        )

    # Nhánh V2 mặc định khi KHÔNG có layout_type (tương thích ngược 100%)
    visual_source = str(scene.get("visual_source") or "").strip()
    if visual_source == "local_image":
        image_file = str(scene.get("image_file") or "").strip()
        fg_scale = float(scene.get("fg_scale", 1.0))
        clip_p = render_local_image_clip(
            image_file=image_file,
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
            fg_scale=fg_scale,
            scene_index=scene_index,
            motion_mode=motion_mode,
            repo_root=repo_root,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": None,
            "fallback_from": None,
            "gfx_backend": None,
        }
    if visual_source == "youtube_clip":
        clip_p = render_youtube_clip(
            scene=scene,
            fallback_source_url=fallback_source_url,
            out_clip=out_clip,
            num_frames=num_frames,
            config=config,
        )
        return {
            "clip_path": clip_p,
            "actual_layout": None,
            "fallback_from": None,
            "gfx_backend": None,
        }
    raise ValueError(
        f"Scene/Beat {scene_index}: visual_source không hợp lệ ('{visual_source}'). "
        f"Chỉ chấp nhận 'local_image' hoặc 'youtube_clip'."
    )


# ==============================================================================
# CHUẨN HÓA 4 LOẠI MEDIA V5 & CLI CẮT CLIP (2-4s, -an) / TÁCH FRAME TỪ VIDEO GỐC
# ==============================================================================


def classify_media_asset(
    asset_path: str | Path,
    media_type: str | None = None,
) -> dict[str, Any]:
    """Chuẩn hóa phân loại 1 tư liệu media vào đúng 1 trong 4 loại: source_photo, extracted_frame, source_video_clip, broll_stock."""
    p = Path(asset_path)
    ext = p.suffix.lower()
    norm_str = str(p).replace("\\", "/").lower()
    if media_type:
        mt = str(media_type).strip().lower()
        if mt not in VALID_MEDIA_ASSET_TYPES:
            raise ValueError(
                f"media_type không hợp lệ ('{mt}'). Chỉ chấp nhận: {', '.join(VALID_MEDIA_ASSET_TYPES)}."
            )
    elif ext in (".mp4", ".mov", ".mkv", ".webm"):
        mt = "broll_stock" if "assets/broll" in norm_str else "source_video_clip"
    else:
        mt = "extracted_frame" if ("/frames/" in norm_str or "frame_" in p.name.lower()) else "source_photo"

    return {
        "media_type": mt,
        "path": str(p).replace("\\", "/"),
        "exists": p.is_file(),
    }


def parse_timestamp_to_sec(raw_ts: str) -> float:
    """Chuyển mốc thời gian dạng 'SS', 'MM:SS' hoặc 'HH:MM:SS' sang số giây (float)."""
    s = str(raw_ts or "").strip()
    if not s:
        raise ValueError("Mốc thời gian trống.")
    parts = s.split(":")
    if len(parts) == 1:
        return max(0.0, float(parts[0]))
    if len(parts) == 2:
        return max(0.0, int(parts[0]) * 60 + float(parts[1]))
    if len(parts) == 3:
        return max(0.0, int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2]))
    raise ValueError(f"Định dạng mốc thời gian không hợp lệ: '{raw_ts}'.")


def _parse_range_list(raw_ranges: str) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for chunk in str(raw_ranges or "").split(","):
        item = chunk.strip()
        if not item:
            continue
        if "-" not in item:
            raise ValueError(f"Khoảng cắt clip phải có dạng 'start-end', nhận: '{item}'.")
        a_s, b_s = item.split("-", 1)
        st = parse_timestamp_to_sec(a_s)
        en = parse_timestamp_to_sec(b_s)
        if en <= st:
            raise ValueError(f"Khoảng cắt clip không hợp lệ ({st:.2f}s >= {en:.2f}s).")
        out.append((st, en))
    return out


def extract_source_video_clips(
    video_path: Path,
    ranges: list[tuple[float, float]],
    out_dir: Path,
    fps: int = 30,
    min_dur: float = 2.0,
    max_dur: float = 4.0,
) -> list[dict[str, Any]]:
    """Cắt các đoạn clip ngắn 2.0–4.0s từ video gốc bằng FFmpeg (tắt tiếng -an, chuẩn hóa FPS/yuv420p)."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy video nguồn: {video_path}")
    ffmpeg = find_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for idx, (st, en) in enumerate(ranges, start=1):
        dur = en - st
        if dur < min_dur - 0.05:
            dur = min_dur
        elif dur > max_dur + 0.05:
            dur = max_dur
        clip_name = f"clip_{idx:02d}_{int(round(st)):04d}s.mp4"
        out_mp4 = out_dir / clip_name
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{st:.3f}",
            "-i",
            str(video_path),
            "-t",
            f"{dur:.3f}",
            "-an",
            "-r",
            str(int(fps)),
            "-vf",
            "setsar=1,format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
        proc = run_subprocess(cmd, check=False)
        if proc.returncode != 0 or not out_mp4.is_file():
            raise RuntimeError(f"Cắt clip #{idx} ({st:.2f}s+{dur:.2f}s) thất bại: {proc.stderr.strip()}")
        results.append(
            {
                "media_type": "source_video_clip",
                "path": str(out_mp4).replace("\\", "/"),
                "start_sec": round(st, 3),
                "end_sec": round(st + dur, 3),
                "duration_sec": round(dur, 3),
                "fps": int(fps),
            }
        )
    return results


def extract_sharp_frames(
    video_path: Path,
    timestamps: list[float],
    out_dir: Path,
    min_sharpness: float = 8.0,
) -> list[dict[str, Any]]:
    """Tách các khung hình PNG sắc nét theo mốc thời gian từ video nguồn và đánh giá độ nét."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy video nguồn: {video_path}")
    ffmpeg = find_ffmpeg()
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []

    for idx, ts in enumerate(timestamps, start=1):
        out_png = out_dir / f"frame_{idx:02d}_{int(round(ts)):04d}s.png"
        proc = run_subprocess(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{max(0.0, ts):.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                str(out_png),
            ],
            check=False,
        )
        if proc.returncode != 0 or not out_png.is_file():
            raise RuntimeError(f"Tách frame tại {ts:.2f}s thất bại: {proc.stderr.strip()}")
        with Image.open(out_png) as im:
            w, h = im.size
            gray_edges = im.convert("L").filter(ImageFilter.FIND_EDGES)
            sharpness = float(ImageStat.Stat(gray_edges).stddev[0])
        results.append(
            {
                "media_type": "extracted_frame",
                "path": str(out_png).replace("\\", "/"),
                "time_sec": round(ts, 3),
                "width": w,
                "height": h,
                "sharpness_score": round(sharpness, 2),
                "sharp_ok": sharpness >= float(min_sharpness),
            }
        )
    return results


def scan_youtube_links(raw_article_path: Path) -> list[str]:
    """Quét toàn bộ đường link YouTube trong raw_article.md (mặc định chỉ phục vụ reference_only)."""
    if not raw_article_path.is_file():
        return []
    text = raw_article_path.read_text(encoding="utf-8", errors="replace")
    seen: list[str] = []
    for m in _YOUTUBE_URL_RE.finditer(text):
        url = m.group(0).rstrip(".,);]")
        if url not in seen:
            seen.append(url)
    return seen


def extract_youtube_reference_frames(
    video_path: Path,
    timestamps: list[float],
    folder_slug: str,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Trích khung hình từ video YouTube ở chế độ reference_only (CHỈ tham khảo cho Director, CẤM đưa lên video)."""
    ref_dir = repo_root / "assets" / folder_slug / "reference_only"
    frames = extract_sharp_frames(video_path=video_path, timestamps=timestamps, out_dir=ref_dir)
    for item in frames:
        item["source_type"] = "reference_only"
        item["media_type"] = "reference_only"
        item["usable_in_final_video"] = False
    ref_manifest = {
        "folder_slug": folder_slug,
        "source_type": "reference_only",
        "usable_in_final_video": False,
        "notice": "Chỉ dùng làm tư liệu tham khảo cho hatakey-video-director; CẤM đưa lên video thành phẩm khi chưa có license hợp lệ.",
        "frames": frames,
    }
    (ref_dir / "reference_manifest.json").write_text(
        json.dumps(ref_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return ref_manifest


def prepare_hatakey_build_footage(
    folder_slug: str,
    fps: int = 30,
    repo_root: Path = REPO_ROOT,
) -> list[dict[str, Any]]:
    """Quét assets/<folder_slug>/hatakey_build/ và chuẩn hóa footage tự quay tại Hatakey sang dọc 9:16 (ưu tiên Hero Shot)."""
    hb_dir = repo_root / "assets" / folder_slug / "hatakey_build"
    if not hb_dir.is_dir():
        return []
    norm_dir = hb_dir / "normalized"
    ffmpeg = find_ffmpeg()
    results: list[dict[str, Any]] = []

    for item in sorted(hb_dir.iterdir()):
        if not item.is_file():
            continue
        ext = item.suffix.lower()
        if ext in VIDEO_EXTS:
            norm_dir.mkdir(parents=True, exist_ok=True)
            out_mp4 = norm_dir / f"{item.stem}_9x16.mp4"
            if not out_mp4.is_file() or out_mp4.stat().st_mtime < item.stat().st_mtime:
                cmd = [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(item),
                    "-an",
                    "-r",
                    str(int(fps)),
                    "-vf",
                    "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,format=yuv420p",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "medium",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(out_mp4),
                ]
                proc = run_subprocess(cmd, check=False)
                if proc.returncode != 0:
                    raise RuntimeError(f"Chuẩn hóa hatakey_build '{item.name}' thất bại: {proc.stderr.strip()}")
            results.append(
                {
                    "source_type": "hatakey_build",
                    "media_type": "hatakey_build",
                    "kind": "video",
                    "priority": 1,
                    "raw_path": str(item.relative_to(repo_root)).replace("\\", "/"),
                    "path": str(out_mp4.relative_to(repo_root)).replace("\\", "/"),
                }
            )
        elif ext in IMAGE_EXTS:
            results.append(
                {
                    "source_type": "hatakey_build",
                    "media_type": "hatakey_build",
                    "kind": "image",
                    "priority": 1,
                    "path": str(item.relative_to(repo_root)).replace("\\", "/"),
                }
            )
    return results


def _norm_rel_key(p: Path, repo_root: Path = REPO_ROOT) -> str:
    try:
        return str(p.resolve().relative_to(repo_root.resolve())).replace("\\", "/").lower()
    except Exception:
        return str(p).replace("\\", "/").lower()


def load_asset_source_map(
    folder_slug: str,
    repo_root: Path = REPO_ROOT,
) -> dict[str, dict[str, Any]]:
    """Đọc phân loại source_type của mọi file trong assets/<folder_slug>/ từ manifest.json và cấu trúc thư mục."""
    asset_dir = repo_root / "assets" / folder_slug
    manifest_path = asset_dir / "manifest.json"
    source_map: dict[str, dict[str, Any]] = {}
    manifest_images_declared: dict[str, dict[str, Any]] = {}
    manifest_valid_count: int | None = None

    if manifest_path.is_file():
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            mdata = {}
        if not isinstance(mdata, dict):  # manifest định dạng cũ (list) -> phân loại theo file trên đĩa
            mdata = {}
        raw_vc = mdata.get("valid_image_count")
        if isinstance(raw_vc, int):
            manifest_valid_count = raw_vc

        for img_entry in mdata.get("images") or []:
            if isinstance(img_entry, str):
                cand = resolve_local_image_path(img_entry, repo_root=repo_root)
                if not cand.is_file():
                    cand = asset_dir / img_entry
                k = _norm_rel_key(cand, repo_root)
                manifest_images_declared[k] = {
                    "source_type": "source_photo",
                    "license": str(mdata.get("license") or ""),
                    "path": k,
                }
            elif isinstance(img_entry, dict):
                raw_p = str(img_entry.get("path") or img_entry.get("file") or img_entry.get("local_path") or "").strip()
                if not raw_p:
                    continue
                cand = resolve_local_image_path(raw_p, repo_root=repo_root)
                if not cand.is_file():
                    cand = asset_dir / raw_p
                k = _norm_rel_key(cand, repo_root)
                st = str(img_entry.get("source_type") or "source_photo").strip().lower()
                if st not in VALID_MEDIA_ASSET_TYPES:
                    st = "source_photo"
                manifest_images_declared[k] = {
                    "source_type": st,
                    "license": str(img_entry.get("license") or mdata.get("license") or ""),
                    "path": k,
                }

        for clip_entry in mdata.get("clips") or []:
            if not isinstance(clip_entry, dict):
                continue
            raw_p = str(clip_entry.get("path") or clip_entry.get("file") or "").strip()
            if not raw_p:
                continue
            cand = resolve_local_image_path(raw_p, repo_root=repo_root)
            if not cand.is_file():
                cand = asset_dir / raw_p
            k = _norm_rel_key(cand, repo_root)
            st = str(clip_entry.get("source_type") or "source_video_clip").strip().lower()
            lic = str(clip_entry.get("license") or mdata.get("license") or "").strip()
            source_map[k] = {"source_type": st, "license": lic, "path": k}

    source_map.update(manifest_images_declared)

    if asset_dir.is_dir():
        for fp in sorted(asset_dir.rglob("*")):
            if not fp.is_file():
                continue
            ext = fp.suffix.lower()
            if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                continue
            k = _norm_rel_key(fp, repo_root)
            rel_inside = str(fp.relative_to(asset_dir)).replace("\\", "/").lower()

            if rel_inside.startswith("hatakey_build/"):
                if rel_inside.startswith("hatakey_build/normalized/"):
                    continue
                source_map[k] = {"source_type": "hatakey_build", "license": "hatakey_owned", "path": k}
                continue
            if rel_inside.startswith("reference_only/"):
                source_map[k] = {"source_type": "reference_only", "license": "", "path": k}
                continue

            if k in source_map:
                continue

            if ext in IMAGE_EXTS:
                # Nếu manifest.json xác nhận valid_image_count == 0 hoặc ảnh nằm ngoài danh mục ảnh gốc bài viết
                # -> mặc định đánh dấu ai_generated để KHÔNG bao giờ tính nhầm vào ảnh thật.
                if manifest_valid_count == 0 or (manifest_images_declared and k not in manifest_images_declared):
                    st = "ai_generated"
                elif any(tok in fp.stem.lower() for tok in ("_ai", "ai_", "_hd", "render_", "diagram_", "mockup")):
                    st = "ai_generated"
                else:
                    st = "source_photo"
                source_map[k] = {"source_type": st, "license": "", "path": k}
            elif ext in VIDEO_EXTS:
                # Clip nằm trong assets/<slug>/ nhưng không khai báo license hợp lệ trong manifest
                if manifest_valid_count == 0 and fp.name.lower().startswith("broll_"):
                    st = "ai_generated"
                else:
                    st = "reference_only"
                source_map[k] = {"source_type": st, "license": "", "path": k}

    return source_map


def check_source_readiness(
    folder_slug: str,
    out_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Đánh giá Cổng duyệt nguồn & Bản quyền V5.5a và xuất video_studio/output/<slug>/qa/source_report.json."""
    asset_dir = repo_root / "assets" / folder_slug
    raw_article = asset_dir / "raw_article.md"
    manifest_path = asset_dir / "manifest.json"
    source_map = load_asset_source_map(folder_slug, repo_root=repo_root)
    yt_links = scan_youtube_links(raw_article)

    real_images = 0
    ai_images = 0
    clips_licensed = 0
    hatakey_build_clips = 0
    reference_only_files = 0
    has_hero = False

    real_list: list[str] = []
    ai_list: list[str] = []
    licensed_clip_list: list[str] = []
    hb_list: list[str] = []

    for rel_key, meta in sorted(source_map.items()):
        fp = repo_root / rel_key
        if not fp.is_file():
            continue
        ext = fp.suffix.lower()
        st = str(meta.get("source_type") or "").strip().lower()
        lic = str(meta.get("license") or "").strip()

        if st == "hatakey_build":
            hatakey_build_clips += 1
            hb_list.append(rel_key)
            has_hero = True
        elif st == "reference_only":
            reference_only_files += 1
        elif st == "ai_generated":
            if ext in IMAGE_EXTS:
                ai_images += 1
                ai_list.append(rel_key)
            else:
                ai_list.append(rel_key)
        elif ext in IMAGE_EXTS and st in ("source_photo", "extracted_frame"):
            try:
                with Image.open(fp) as im:
                    w, h = im.size
            except Exception:
                w, h = 0, 0
            real_images += 1
            real_list.append(rel_key)
            if max(w, h) >= 640:
                has_hero = True
        elif ext in VIDEO_EXTS and st in ("source_video_clip", "youtube_clip"):
            if is_valid_youtube_license(lic):
                clips_licensed += 1
                licensed_clip_list.append(rel_key)
                has_hero = True
            else:
                reference_only_files += 1

    # Kiểm tra thêm mục youtube_clips có license trực tiếp trong manifest.json
    if manifest_path.is_file():
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            mdata = {}
        if not isinstance(mdata, dict):
            mdata = {}
        for yclip in mdata.get("youtube_clips") or []:
            if isinstance(yclip, dict) and is_valid_youtube_license(yclip.get("license")):
                clips_licensed += 1
                has_hero = True
                licensed_clip_list.append(str(yclip.get("url") or "youtube_clip"))

    total_real_media = real_images + clips_licensed + hatakey_build_clips
    verdict = "OK" if (has_hero and total_real_media >= 5) else "VIDEO_SOURCE_WEAK"

    report: dict[str, Any] = {
        "real_images": real_images,
        "ai_images": ai_images,
        "clips_licensed": clips_licensed,
        "hatakey_build_clips": hatakey_build_clips,
        "has_hero": has_hero,
        "verdict": verdict,
        "folder_slug": folder_slug,
        "reference_only_count": reference_only_files,
        "youtube_links_reference_only": yt_links,
        "details": {
            "real_image_files": real_list,
            "ai_generated_files": ai_list,
            "licensed_clips": licensed_clip_list,
            "hatakey_build_files": hb_list,
        },
    }

    target_json = out_path or (
        repo_root / "video_studio" / "output" / folder_slug / "qa" / "source_report.json"
    )
    target_json.parent.mkdir(parents=True, exist_ok=True)
    target_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report


def enforce_source_gate(
    folder_slug: str,
    repo_root: Path = REPO_ROOT,
) -> tuple[bool, str]:
    """Cổng chặn nguồn ảnh cho render/QA: tính lại source_report.json (không tin báo cáo cũ).

    Trả (đạt, mô tả). Không xác định được nguồn hoặc lỗi đọc nguồn đều tính là KHÔNG đạt.
    """
    slug = str(folder_slug or "").strip()
    if not slug or not (repo_root / "assets" / slug).is_dir():
        return False, f"Không tìm thấy thư mục nguồn assets/{slug or '<thiếu folder_slug>'}."
    try:
        r = check_source_readiness(slug, repo_root=repo_root)
    except Exception as exc:  # fail-closed: không kiểm được thì không cho qua
        return False, f"Không kiểm được nguồn '{slug}': {type(exc).__name__}: {exc}"
    detail = (
        f"verdict={r['verdict']}, real_images={r['real_images']}, ai_images={r['ai_images']}, "
        f"clips_licensed={r['clips_licensed']}, hatakey_build_clips={r['hatakey_build_clips']}, "
        f"has_hero={r['has_hero']}"
    )
    return r["verdict"] == "OK", detail


def generate_phone_shoot_list(
    folder_slug: str,
    out_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> Path:
    """V6: Xuất shoot_list.md (3–5 cảnh quay điện thoại 9:16 tại bàn kỹ thuật + lời đọc sạch cho tts_provider: 'recorded')."""
    out_dir = repo_root / "video_studio" / "output" / folder_slug
    target_md = out_path if out_path is not None else (out_dir / "shoot_list.md")
    target_md.parent.mkdir(parents=True, exist_ok=True)

    story_p = out_dir / "story_script.json"
    vscript_p = out_dir / "video_script.json"
    raw_art_p = repo_root / "assets" / folder_slug / "raw_article.md"

    script_obj: dict[str, Any] = {}
    if story_p.is_file():
        script_obj = json.loads(story_p.read_text(encoding="utf-8"))
    elif vscript_p.is_file():
        script_obj = json.loads(vscript_p.read_text(encoding="utf-8"))

    title = str(script_obj.get("title") or folder_slug.replace("-", " ").title()).strip()
    scenes = script_obj.get("scenes") if isinstance(script_obj.get("scenes"), list) else []

    # Nếu chưa có story_script.json, đọc tiêu đề từ raw_article.md (nếu có)
    if not scenes and raw_art_p.is_file():
        first_h = next(
            (ln.lstrip("# ").strip() for ln in raw_art_p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip().startswith("#")),
            "",
        )
        if first_h:
            title = first_h

    # Xây dựng 4–5 cảnh quay 9:16 thực chiến trên bàn kỹ thuật Hatakey
    shots: list[dict[str, str]] = [
        {
            "id": "Cảnh 1 (Hero Shot mở đầu — bắt buộc < 6.0s)",
            "file": f"assets/{folder_slug}/hatakey_build/shot_01_hero_overview.mp4",
            "duration": "4–6 giây (quay dư 2s đầu/cuối)",
            "angle": "Góc nghiêng 45° cầm tay hoặc chân máy mini, quay dọc 9:16 (1080×1920, 30/60fps)",
            "action": f"Đặt vật mẫu / bo mạch '{title}' giữa thảm chống tĩnh điện sạch, tay kỹ sư xoay nhẹ hoặc cắm nguồn/nhấc vỏ để lộ sản phẩm thật rõ nét ngay khung hình.",
            "lighting": "Đèn bàn LED ánh sáng trắng 5000K–5600K chiếu xéo 45°, tránh bóng gắt & tránh lóa mặt nhựa/kim loại.",
        },
        {
            "id": "Cảnh 2 (Mổ xẻ / Tháo mở thực tế)",
            "file": f"assets/{folder_slug}/hatakey_build/shot_02_teardown_open.mp4",
            "duration": "5–8 giây",
            "angle": "Góc top-down 90° thẳng từ trên xuống bàn kỹ thuật (9:16)",
            "action": "Dùng nhíp/tua-vít mở nắp vỏ hoặc tách bo mạch PCB đặt song song với vỏ ngoài để người xem thấy rõ cấu tạo bên trong.",
            "lighting": "Ánh sáng đều toàn bàn (đảm bảo R14 sáng rõ và R15 không tụt tối so với thẻ chữ).",
        },
        {
            "id": "Cảnh 3 (Cận cảnh Macro linh kiện chính — phục vụ callout_pin / magnifier_loupe)",
            "file": f"assets/{folder_slug}/hatakey_build/shot_03_macro_ic_pcb.mp4",
            "duration": "4–6 giây (giữ tay thật vững hoặc khóa nét AE/AF Lock)",
            "angle": "Cận cảnh Macro 1x–2x, đặt linh kiện trọng tâm đúng vùng giữa khung hình (`y = 240..1245`)",
            "action": "Quay chậm qua IC nguồn / cuộn cảm / tụ lọc / đường mạch đồng (có thể dùng đầu nhíp không dẫn điện chỉ nhẹ vào linh kiện chính).",
            "lighting": "Chiếu xiên nhẹ để hiện rõ chữ in laser trên lưng IC và độ sắc nét của mối hàn.",
        },
        {
            "id": "Cảnh 4 (Đo kiểm / Thử nghiệm thực tế)",
            "file": f"assets/{folder_slug}/hatakey_build/shot_04_bench_test.mp4",
            "duration": "5–7 giây",
            "angle": "Góc 3/4 nhìn thấy cả mạch đang chạy và màn hình đồng hồ đo / máy cấp nguồn / tải giả",
            "action": "Đo điện áp, dòng điện, nhiệt độ (camera nhiệt / súng đo nhiệt) hoặc kiểm tra hoạt động thực tế để chứng minh kết quả bằng mắt thật.",
            "lighting": "Tránh phản chiếu đèn trực tiếp lên màn hình đồng hồ đo.",
        },
        {
            "id": "Cảnh 5 (Toàn cảnh chốt & So sánh nhanh)",
            "file": f"assets/{folder_slug}/hatakey_build/shot_05_wrap_compare.mp4",
            "duration": "4–5 giây",
            "angle": "Top-down nhẹ hoặc pan ngang chậm toàn bộ linh kiện đã bày gọn trên bàn",
            "action": "Đặt mạch thật cạnh vật đối chiếu quen thuộc (đồng xu / ngón tay / cục sạc chuẩn) giúp khán giả đại chúng dễ hình dung kích thước & giá trị.",
            "lighting": "Giữ cùng mức phơi sáng với Cảnh 1–4 để đảm bảo R15 (ΔYAVG ≤ 60/255).",
        },
    ]

    lines: list[str] = [
        f"# Shotlist Quay Điện Thoại 9:16 & Kịch Bản Thu Giọng — `{folder_slug}`",
        "",
        f"- **Chủ đề:** {title}",
        f"- **Thư mục thả footage thật (`hatakey_build`):** `assets/{folder_slug}/hatakey_build/`",
        "- **Chuẩn khung hình:** Quay dọc **9:16** (`1080×1920`, `30fps` hoặc `60fps`), khóa lấy nét & phơi sáng (AE/AF Lock), không bật bộ lọc tối.",
        "- **Vùng an toàn bắt buộc (RULES.md R5/R6):** Đặt chủ thể chính nằm gọn ở khoảng **giữa màn hình** (`15%` dưới mép trên tới `65%` chiều cao khung), chừa trống góc trên trái cho Logo Hatakey và dải dưới cho phụ đề karaoke.",
        "",
        "## 1. Danh sách 5 cảnh quay tại bàn kỹ thuật Hatakey",
        "",
    ]

    for sh in shots:
        lines.extend(
            [
                f"### {sh['id']}",
                f"- **Tên file gợi ý:** `{sh['file']}`",
                f"- **Thời lượng quay:** {sh['duration']}",
                f"- **Góc máy:** {sh['angle']}",
                f"- **Hành động & Bố cục:** {sh['action']}",
                f"- **Ánh sáng:** {sh['lighting']}",
                "",
            ]
        )

    lines.extend(
        [
            "## 2. Lời đọc sạch cho chế độ thu giọng thật (`tts_provider: \"recorded\"`)",
            "",
            "> **Mẹo thu âm rõ sạch bằng điện thoại / micro cài áo:**",
            "> - Thu trong phòng ít vang, giữ khoảng cách micro `15–20 cm`, đọc tốc độ tự nhiên hơi nhanh dứt khoát (~4 âm tiết/giây, tổng ~45–50 giây).",
            "> - Ngắt hơi nhẹ `0.2–0.3s` giữa các đoạn, đọc rõ từng cụm viết tắt tách biệt (ví dụ: *GaN*, *USB-C*, *PCB*).",
            f"> - Lưu file thu âm vào: `video_studio/output/{folder_slug}/voice_recorded.wav` (hoặc `.mp3`).",
            "",
        ]
    )

    if scenes:
        for sc in scenes:
            sid = sc.get("scene_id", "?")
            role = str(sc.get("role") or "body").upper()
            vo = str(sc.get("voiceover_text") or "").strip()
            lines.append(f"### Scene {sid} — [{role}]")
            lines.append(f"> {vo}")
            lines.append("")
    else:
        lines.extend(
            [
                "*(Chưa tìm thấy `story_script.json` cho slug này. Sau khi chạy `hatakey-video-writer` để sinh `story_script.json`, chạy lại `python video_studio/media_prep.py --shoot-list " + folder_slug + "` để tự động chèn toàn bộ lời đọc sạch theo từng scene.)*",
                "",
            ]
        )

    lines.extend(
        [
            "## 3. Lệnh chuẩn hóa footage & dựng video bằng giọng thu thật",
            "",
            "```powershell",
            f"# 1. Chuẩn hóa toàn bộ clip vừa quay trong assets/{folder_slug}/hatakey_build/ sang 9:16 chuẩn 30fps (-an)",
            f".venv\\Scripts\\python.exe video_studio/media_prep.py --prepare-hatakey-build {folder_slug}",
            "",
            "# 2. Kiểm tra cổng nguồn thực tế (verdict phải đạt OK)",
            f".venv\\Scripts\\python.exe video_studio/media_prep.py --check-source {folder_slug}",
            "",
            "# 3. Render video bằng giọng thu thật (recorded)",
            f".venv\\Scripts\\python.exe video_studio/render_video.py --json \"video_studio/output/{folder_slug}/video_script.json\" --provider recorded --v4-engine hyperframes",
            "```",
            "",
        ]
    )

    target_md.write_text("\n".join(lines), encoding="utf-8")
    return target_md


# ==============================================================================
# V6.1: CỔNG KIỂM TRA TÀI NGUYÊN ẢNH THẬT TỪ URL TRƯỚC KHI ĐỀ XUẤT (--probe-url)
# ==============================================================================

_RESTRICTED_EDITORIAL_DOMAINS = (
    "lumafield.com",
    "gettyimages.com",
    "shutterstock.com",
    "istockphoto.com",
    "alamy.com",
    "reuters.com",
    "apnews.com",
    "bloomberg.com",
    "theverge.com",
    "wired.com",
    "techcrunch.com",
    "wsj.com",
    "nytimes.com",
    "cnet.com",
    "engadget.com",
    "9to5mac.com",
    "macrumors.com",
    "theguardian.com",
    "bbc.com",
    "cnn.com",
    "forbes.com",
)

_JUNK_IMG_HINT_RE = re.compile(
    r"(?:logo|icon|favicon|avatar|gravatar|emoji|sprite|banner|advert|doubleclick|googlesyndication|"
    r"pixel|tracker|badge|author|profile|share|social|facebook|twitter|linkedin|pinterest|youtube-play|"
    r"subscribe|newsletter|promo|coupon|sponsor|placeholder|spinner|loading)",
    re.IGNORECASE,
)


def _classify_url_copyright(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    for dom in _RESTRICTED_EDITORIAL_DOMAINS:
        if host == dom or host.endswith(f".{dom}"):
            return "RESTRICTED_EDITORIAL_MEDIA"
    return "SAFE_TECH_SOURCE"


def _pick_best_srcset_url(srcset_val: str) -> str:
    best_url = ""
    best_w = -1
    for part in str(srcset_val or "").split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        u = tokens[0].strip()
        w = 0
        if len(tokens) >= 2:
            m = re.match(r"(\d+)w", tokens[1].strip().lower())
            if m:
                w = int(m.group(1))
        if w >= best_w:
            best_w = w
            best_url = u
    return best_url


def probe_url_visual_assets(url: str, max_candidates: int = 24, timeout_sec: float = 12.0) -> dict[str, Any]:
    """V6.1: Tải kiểm tra thực tế ảnh thật HTTP 200 (>= 800px) & bản quyền trước khi đề xuất bài web."""
    import requests

    min_usable = int(get_rule("source_probe.min_usable_images_800px", 5))
    min_long = int(get_rule("source_probe.min_long_edge_px", 800))
    min_short = int(get_rule("source_probe.min_short_edge_px", 300))

    copyright_flag = _classify_url_copyright(url)
    reject_reasons: list[str] = []
    if copyright_flag == "RESTRICTED_EDITORIAL_MEDIA":
        reject_reasons.append(f"Nguồn thuộc danh mục ảnh báo chí/thương mại độc quyền ({copyright_flag}).")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    html_text = ""
    http_status = 0
    fetch_error = ""
    try:
        resp = requests.get(url, headers=headers, timeout=timeout_sec, allow_redirects=True)
        http_status = int(resp.status_code)
        if resp.status_code != 200:
            fetch_error = f"HTTP {resp.status_code}"
        else:
            html_text = resp.text or ""
    except Exception as exc:
        fetch_error = str(exc)

    if fetch_error:
        reject_reasons.append(f"Không tải được trang gốc ({fetch_error}).")
        return {
            "url": url,
            "http_status": http_status,
            "usable_images_800px": 0,
            "has_pcb_hero": False,
            "copyright_flag": copyright_flag,
            "probe_verdict": "REJECT_WEAK_ASSETS",
            "visual_readiness_score": 0,
            "checked_candidates": 0,
            "reject_reasons": reject_reasons,
            "usable_samples": [],
        }

    # Trích ứng viên ảnh từ nội dung bài (ưu tiên thẻ <article>/<main> nếu có)
    candidates: list[str] = []
    seen_urls: set[str] = set()
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html_text, "html.parser")
        # Loại trừ header/footer/nav/aside để không đếm nhầm logo/banner
        for tag in soup.find_all(["nav", "footer", "aside"]):
            tag.decompose()
        root_node = soup.find("article") or soup.find("main") or soup
        for img in root_node.find_all("img"):
            attrs_blob = " ".join(
                str(img.get(k) or "") for k in ("class", "id", "alt", "title")
            )
            raw_src = (
                _pick_best_srcset_url(str(img.get("srcset") or img.get("data-srcset") or ""))
                or str(img.get("data-large-file") or "")
                or str(img.get("data-orig-file") or "")
                or str(img.get("data-src") or "")
                or str(img.get("data-lazy-src") or "")
                or str(img.get("src") or "")
            ).strip()
            if not raw_src or raw_src.startswith("data:"):
                continue
            abs_u = urllib.parse.urljoin(url, raw_src)
            low_u = abs_u.lower()
            if any(low_u.split("?")[0].endswith(ext) for ext in (".svg", ".ico", ".gif")):
                continue
            if _JUNK_IMG_HINT_RE.search(low_u) or _JUNK_IMG_HINT_RE.search(attrs_blob):
                continue
            if abs_u not in seen_urls:
                seen_urls.add(abs_u)
                candidates.append(abs_u)
    except Exception:
        for m in re.finditer(r'<img[^>]+src=["\']([^"\']+)["\']', html_text, re.IGNORECASE):
            raw_src = m.group(1).strip()
            if not raw_src or raw_src.startswith("data:"):
                continue
            abs_u = urllib.parse.urljoin(url, raw_src)
            if abs_u not in seen_urls and not _JUNK_IMG_HINT_RE.search(abs_u):
                seen_urls.add(abs_u)
                candidates.append(abs_u)

    candidates = candidates[:max_candidates]

    def _probe_one(img_url: str) -> dict[str, Any] | None:
        try:
            r = requests.get(
                img_url,
                headers={**headers, "Referer": url, "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
                timeout=min(10.0, timeout_sec),
                allow_redirects=True,
            )
            if r.status_code != 200 or not r.content:
                return None
            ctype = str(r.headers.get("Content-Type") or "").lower()
            if "svg" in ctype or "html" in ctype:
                return None
            with Image.open(io.BytesIO(r.content)) as im:
                w, h = int(im.width), int(im.height)
            long_e = max(w, h)
            short_e = min(w, h)
            aspect = w / float(max(1, h))
            if long_e < min_long or short_e < min_short or not (0.35 <= aspect <= 3.0):
                return None
            is_hero = (long_e >= min_long) and (short_e >= 450) and (0.50 <= aspect <= 2.25)
            return {"url": img_url, "width": w, "height": h, "is_hero": is_hero}
        except Exception:
            return None

    usable_list: list[dict[str, Any]] = []
    if candidates:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for item in pool.map(_probe_one, candidates):
                if item is not None:
                    usable_list.append(item)

    usable_count = len(usable_list)
    has_pcb_hero = any(bool(x.get("is_hero")) for x in usable_list)
    if usable_count < min_usable:
        reject_reasons.append(f"usable_images_800px={usable_count} < {min_usable} ảnh thật >= {min_long}px.")
    if not has_pcb_hero:
        reject_reasons.append("Thiếu ảnh toàn cảnh bo mạch/sản phẩm sắc nét (has_pcb_hero=false).")

    passed = (
        usable_count >= min_usable
        and has_pcb_hero
        and copyright_flag == "SAFE_TECH_SOURCE"
    )
    probe_verdict = "PASS" if passed else "REJECT_WEAK_ASSETS"
    visual_score = 0 if not passed else min(30, 20 + max(0, (usable_count - min_usable) * 2))

    return {
        "url": url,
        "http_status": http_status,
        "usable_images_800px": usable_count,
        "has_pcb_hero": has_pcb_hero,
        "copyright_flag": copyright_flag,
        "probe_verdict": probe_verdict,
        "visual_readiness_score": visual_score,
        "checked_candidates": len(candidates),
        "reject_reasons": reject_reasons,
        "usable_samples": usable_list[:8],
    }


def _cli_main() -> int:
    parser = argparse.ArgumentParser(
        description="Hatakey Video Studio V5.5 — Cổng duyệt nguồn, bản quyền, hatakey_build & cắt clip/frame"
    )
    parser.add_argument(
        "--check-source",
        default=None,
        metavar="FOLDER_SLUG",
        help="Kiểm tra cổng nguồn/bản quyền/ảnh AI và xuất video_studio/output/<slug>/qa/source_report.json",
    )
    parser.add_argument(
        "--prepare-hatakey-build",
        default=None,
        metavar="FOLDER_SLUG",
        help="Chuẩn hóa footage tự quay trong assets/<slug>/hatakey_build/ sang dọc 9:16",
    )
    parser.add_argument(
        "--shoot-list",
        default=None,
        metavar="FOLDER_SLUG",
        help="V6: Xuất shoot_list.md (3–5 cảnh quay điện thoại 9:16 tại bàn kỹ thuật + lời đọc sạch cho tts_provider: 'recorded')",
    )
    parser.add_argument(
        "--probe-url",
        default=None,
        metavar="URL",
        help="V6.1: Tải kiểm tra thực tế số ảnh thật HTTP 200 >= 800px, has_pcb_hero, copyright_flag & probe_verdict",
    )
    parser.add_argument(
        "--reference-only",
        action="store_true",
        help="Trích frame YouTube ở chế độ reference_only (chỉ tham khảo, cấm đưa lên video)",
    )
    parser.add_argument("--folder-slug", default=None, help="Slug bài viết khi dùng --reference-only")
    parser.add_argument("--from-video", default=None, help="Đường dẫn file video nguồn (.mp4/.mkv/.mov)")
    parser.add_argument(
        "--extract-clips",
        "--ranges",
        dest="extract_clips",
        default=None,
        help="Danh sách khoảng cắt clip 2–4s, vd: '00:12-00:15,01:05-01:08'",
    )
    parser.add_argument(
        "--extract-frames",
        dest="extract_frames",
        default=None,
        help="Danh sách mốc tách frame PNG, vd: '00:10,00:42,01:15'",
    )
    parser.add_argument("--out-dir", default=None, help="Thư mục xuất clip/frame")
    parser.add_argument("--fps", type=int, default=30, help="FPS chuẩn hóa cho clip (mặc định: 30)")
    parser.add_argument("--manifest-out", default=None, help="File JSON lưu danh mục media đã trích xuất")
    args = parser.parse_args()

    if args.check_source:
        report = check_source_readiness(args.check_source)
        out_file = REPO_ROOT / "video_studio" / "output" / args.check_source / "qa" / "source_report.json"
        print(f"Source Report : {out_file}")
        print(json.dumps({
            "real_images": report["real_images"],
            "ai_images": report["ai_images"],
            "clips_licensed": report["clips_licensed"],
            "hatakey_build_clips": report["hatakey_build_clips"],
            "has_hero": report["has_hero"],
            "verdict": report["verdict"],
        }, ensure_ascii=False, indent=2))
        if report["verdict"] == "VIDEO_SOURCE_WEAK":
            print(
                f"[CẢNH BÁO NGUỒN YẾU] Bài '{args.check_source}': real_images={report['real_images']}, "
                f"ai_images={report['ai_images']}, clips_licensed={report['clips_licensed']}, "
                f"hatakey_build_clips={report['hatakey_build_clips']}, has_hero={report['has_hero']}. "
                "Vui lòng bổ sung ảnh/clip thật (hoặc footage hatakey_build) hay đổi bài khác trước khi dựng.",
                file=sys.stderr,
            )
        return 0

    if args.prepare_hatakey_build:
        items = prepare_hatakey_build_footage(args.prepare_hatakey_build, fps=args.fps)
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0

    if args.shoot_list:
        md_out = generate_phone_shoot_list(args.shoot_list)
        print(f"Shoot List    : {md_out.resolve()}")
        return 0

    if args.probe_url:
        probe_res = probe_url_visual_assets(args.probe_url)
        print(json.dumps(probe_res, ensure_ascii=False, indent=2))
        return 0

    if not args.from_video:
        parser.error(
            "Cần truyền --probe-url <URL>, --check-source <slug>, --prepare-hatakey-build <slug>, --shoot-list <slug>, hoặc --from-video <path>."
        )

    src_vid = Path(args.from_video)
    if args.reference_only:
        if not args.folder_slug or not args.extract_frames:
            parser.error("--reference-only yêu cầu --folder-slug và --extract-frames.")
        ts_list = [parse_timestamp_to_sec(x) for x in args.extract_frames.split(",") if x.strip()]
        ref_res = extract_youtube_reference_frames(src_vid, timestamps=ts_list, folder_slug=args.folder_slug)
        print(json.dumps(ref_res, ensure_ascii=False, indent=2))
        return 0

    if not args.out_dir:
        parser.error("Cần truyền --out-dir khi trích xuất clip/frame.")
    out_dir = Path(args.out_dir)
    extracted: list[dict[str, Any]] = []

    if args.extract_clips:
        ranges = _parse_range_list(args.extract_clips)
        extracted.extend(extract_source_video_clips(src_vid, ranges=ranges, out_dir=out_dir, fps=args.fps))

    if args.extract_frames:
        ts_list = [parse_timestamp_to_sec(x) for x in args.extract_frames.split(",") if x.strip()]
        extracted.extend(extract_sharp_frames(src_vid, timestamps=ts_list, out_dir=out_dir))

    if not extracted:
        parser.error("Cần truyền ít nhất --extract-clips/--ranges hoặc --extract-frames.")

    if args.manifest_out:
        mp = Path(args.manifest_out)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(extracted, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(extracted, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
