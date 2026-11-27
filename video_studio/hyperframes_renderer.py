"""Trình dựng đồ họa V4.1 bằng HyperFrames (Apache-2.0, HTML/CSS/SVG/GSAP) đọc trực tiếp từ timeline.json.

Chuẩn V4.1 (theo video_studio/RULES.md):
- Logo thương hiệu giữ nguyên màu xanh gốc (cấm filter trắng/grayscale), đặt trên viên nền trắng bo góc
  rgba(255,255,255,0.92) tại (x=40, y=170), rộng mặc định 120px; hỗ trợ xuất 2 khung thử 140px và 110px.
- Module dùng chung video_studio/hyperframes/HatakeyOutro (2.5s) tự động ghép vào cuối mọi video.
- Mọi chữ phụ trong thẻ / diagram / callout / outro >= 36px trên khung 1080px (R4); bỏ các tag nhỏ.
- Chuyển động chủ thể thực chất (camera follow / pan-push qua chi tiết mạch / kinetic choreography),
  tuyệt đối không dùng nhiễu nền giả để lách freezedetect (đạt cả R1a cứng và R1b mềm).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    from video_studio.ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )
    from video_studio.rules_loader import get_rule
    from video_studio.visual_sources import fetch_stock_video
except ImportError:
    from ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )
    from rules_loader import get_rule
    from visual_sources import fetch_stock_video

configure_stdio()

REPO_ROOT = Path(__file__).resolve().parent.parent
VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
ASSETS_DIR = VIDEO_STUDIO_DIR / "assets"
BROLL_DIR = ASSETS_DIR / "broll"
ICONS_DIR = ASSETS_DIR / "icons"
ICON_CATALOG_PATH = ICONS_DIR / "catalog.json"
LOTTIE_DIR = ASSETS_DIR / "lottie"
LOTTIE_CATALOG_PATH = LOTTIE_DIR / "catalog.json"
HYPERFRAMES_DIR = VIDEO_STUDIO_DIR / "hyperframes"
HYPERFRAMES_BIN = HYPERFRAMES_DIR / "node_modules" / ".bin" / "hyperframes.cmd"
GSAP_LOCAL_JS = HYPERFRAMES_DIR / "node_modules" / "gsap" / "dist" / "gsap.min.js"
LOTTIE_LOCAL_JS = HYPERFRAMES_DIR / "node_modules" / "lottie-web" / "build" / "player" / "lottie_svg.min.js"
HATAKEY_OUTRO_DIR = HYPERFRAMES_DIR / "HatakeyOutro"
HATAKEY_OUTRO_CSS = HATAKEY_OUTRO_DIR / "outro.css"
HATAKEY_OUTRO_JS = HATAKEY_OUTRO_DIR / "outro.js"
LOTTIE_OVERLAY_DIR = HYPERFRAMES_DIR / "LottieOverlay"
LOTTIE_OVERLAY_CSS = LOTTIE_OVERLAY_DIR / "lottie_overlay.css"
LOTTIE_OVERLAY_JS = LOTTIE_OVERLAY_DIR / "lottie_overlay.js"
CHECK_DOM_BOUNDS_MJS = HYPERFRAMES_DIR / "check_dom_bounds.mjs"

HATAKEY_OUTRO_DURATION_SEC = float(get_rule("speech.outro_duration_sec", 2.5))
DEFAULT_LOGO_PILL_WIDTH_PX = int(get_rule("layout_9x16.logo_width_px", 120))
DEFAULT_HOOK_BG_OPACITY = 0.35
MIN_SECONDARY_TEXT_PX = int(get_rule("layout_9x16.min_font_size_px", 36))
DOM_SAFE_MARGIN_PX = int(get_rule("layout_9x16.dom_safe_margin_px", 64))
CHAPTER_BADGE_MIN_Y_PX = int(get_rule("layout_9x16.chapter_badge_min_y_px", 192))
VISUAL_ZONE_TOP_PX = int(get_rule("layout_9x16.visual_zone_top_px", 240))
VISUAL_ZONE_BOTTOM_PX = int(get_rule("layout_9x16.visual_zone_bottom_px", 1248))
VISUAL_ZONE_HEIGHT_PX = int(get_rule("layout_9x16.visual_zone_height_px", 1008))
COUNTER_DIRECT_THRESHOLD = float(get_rule("content.counter_direct_threshold", 20))

VALID_INTERACTIONS = ("none", "cursor_click", "terminal_toast", "spotlight_pulse")
VALID_TRANSITIONS = ("cut", "slide_up", "zoom_push", "wipe_tech")
VALID_THEMES = ("dark", "light_editorial")
VALID_CALLOUT_STYLES = ("rect_zoom", "callout_pin", "magnifier_loupe", "full_bleed_pan", "radar_ring")
MIN_LOUPE_CROP_PX = int(get_rule("layout_9x16.min_loupe_crop_px", 400))


def normalize_theme(raw_theme: str | None) -> str:
    t = str(raw_theme or "dark").strip().lower()
    return t if t in VALID_THEMES else "dark"


def normalize_callout_style(raw_style: str | None) -> str:
    s = str(raw_style or "rect_zoom").strip().lower()
    return s if s in VALID_CALLOUT_STYLES else "rect_zoom"


VALID_LOTTIE_POSITIONS = ("top_right", "center", "above_title")

ACTIVE_V4_SHOT_TYPES = (
    "kinetic_text",
    "focus_zoom",
    "diagram_build",
    "split_compare",
    "counter_card",
    "broll",
    "screen_rec",
    "stage_morph",
    "borderless_kinetic",
    "scrolling_ui_card",
)
INFINITE_STAGE_SHOT_TYPES = ("stage_morph", "borderless_kinetic", "scrolling_ui_card")
DEFERRED_V4_SHOT_TYPES = ("trace_draw", "log_scroll", "pcb_3d_orbit")


def load_icon_catalog() -> dict[str, dict[str, Any]]:
    """Đọc danh mục icon từ video_studio/assets/icons/catalog.json."""
    if not ICON_CATALOG_PATH.is_file():
        return {}
    raw = json.loads(ICON_CATALOG_PATH.read_text(encoding="utf-8"))
    icons = raw.get("icons")
    return dict(icons) if isinstance(icons, dict) else {}


def _resolve_icon_file(icon_id: str, catalog: dict[str, dict[str, Any]]) -> Path | None:
    """Ưu tiên file .png thả đè (nếu người dùng thay thế), sau đó lấy file .svg khai báo trong catalog.json."""
    key = str(icon_id or "").strip().lower()
    if not key or key not in catalog:
        return None
    png_override = ICONS_DIR / f"{key}.png"
    if png_override.is_file():
        return png_override
    entry = catalog[key]
    cand = ICONS_DIR / str(entry.get("file") or f"{key}.svg")
    return cand if cand.is_file() else None


def load_lottie_catalog() -> dict[str, dict[str, Any]]:
    """Đọc danh mục animation Lottie từ video_studio/assets/lottie/catalog.json."""
    if not LOTTIE_CATALOG_PATH.is_file():
        return {}
    raw = json.loads(LOTTIE_CATALOG_PATH.read_text(encoding="utf-8"))
    anims = raw.get("animations")
    return dict(anims) if isinstance(anims, dict) else {}


def _resolve_lottie_file(name: str, catalog: dict[str, dict[str, Any]]) -> Path | None:
    """Tìm file .json Lottie hợp lệ theo tên trong catalog.json."""
    key = str(name or "").strip().lower()
    if not key or key not in catalog:
        return None
    entry = catalog[key]
    cand = LOTTIE_DIR / str(entry.get("file") or f"{key}.json")
    return cand if cand.is_file() else None


def find_chrome_binary() -> str | None:
    """Tìm trình duyệt Chrome/Edge có sẵn trên Windows cho HyperFrames."""
    env_p = os.environ.get("HYPERFRAMES_BROWSER_PATH", "").strip()
    if env_p and Path(env_p).is_file():
        return env_p
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return None


def is_hyperframes_ready() -> tuple[bool, str]:
    """Kiểm tra HyperFrames CLI, gsap nội bộ, module HatakeyOutro và Chrome đã sẵn sàng chưa."""
    if not HYPERFRAMES_BIN.is_file():
        return False, f"Chưa cài đặt HyperFrames CLI tại {HYPERFRAMES_BIN}"
    if not GSAP_LOCAL_JS.is_file():
        return False, f"Chưa có gsap.min.js tại {GSAP_LOCAL_JS}"
    if not HATAKEY_OUTRO_CSS.is_file() or not HATAKEY_OUTRO_JS.is_file():
        return False, f"Thiếu module HatakeyOutro tại {HATAKEY_OUTRO_DIR}"
    chrome = find_chrome_binary()
    if not chrome:
        return False, "Không tìm thấy Chrome/Edge trên hệ thống."
    return True, chrome


def _resolve_asset_file(raw_path: str) -> Path | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    if p.is_absolute() and p.is_file():
        return p
    cand = REPO_ROOT / p
    if cand.is_file():
        return cand
    cand2 = BROLL_DIR / p
    if cand2.is_file():
        return cand2
    return None


def _count_frames(video_path: Path) -> int:
    ffprobe = find_ffprobe()
    proc = run_subprocess(
        [
            ffprobe,
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "json",
            str(video_path),
        ],
        check=False,
    )
    if proc.returncode != 0:
        return -1
    streams = (json.loads(proc.stdout).get("streams")) or []
    return int(streams[0].get("nb_read_frames") or -1) if streams else -1


def _normalize_exact_mp4(src_mp4: Path, dst_mp4: Path, num_frames: int, fps: int = 30) -> Path:
    """Chuẩn hóa clip từ HyperFrames về chính xác 1080x1920, 30fps, yuv420p, đúng num_frames."""
    ffmpeg = find_ffmpeg()
    dst_mp4.parent.mkdir(parents=True, exist_ok=True)
    pad_sec = max(1.0, (num_frames / float(fps)) + 1.0)
    vf = (
        f"scale=1080:1920,fps={fps},"
        f"tpad=stop_mode=clone:stop_duration={pad_sec:.3f},"
        f"setpts=PTS-STARTPTS,setsar=1,format=yuv420p"
    )
    proc = run_subprocess(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_mp4),
            "-vf",
            vf,
            "-frames:v",
            str(num_frames),
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(dst_mp4),
        ],
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg chuẩn hóa clip HyperFrames thất bại: {proc.stderr.strip()}")
    actual = _count_frames(dst_mp4)
    if actual != num_frames:
        raise AssertionError(
            f"Clip {dst_mp4.name} lệch số frame: kỳ vọng {num_frames}, thực tế {actual}."
        )
    return dst_mp4


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"]
        if bold
        else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]
    )
    for fp in candidates:
        if Path(fp).is_file():
            try:
                return ImageFont.truetype(fp, size=max(10, int(size)))
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_white_logo_pill_pil(
    canvas: Image.Image,
    logo_path: Path,
    pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    x: int = 40,
    y: int = 170,
) -> None:
    """Vẽ viên nền trắng bo góc rgba(255,255,255,0.92) + logo màu xanh gốc tại (x=40, y=170)."""
    d = ImageDraw.Draw(canvas)
    pad_x, pad_y = 10, 6
    inner_w = max(40, int(pill_width) - 2 * pad_x)
    if logo_path.is_file():
        with Image.open(logo_path) as lg_raw:
            lg = lg_raw.convert("RGBA")
            ih = max(18, int(round(lg.height * inner_w / max(1, lg.width))))
            lg = lg.resize((inner_w, ih), Image.Resampling.LANCZOS)
            pill_h = ih + 2 * pad_y
            # Bóng đổ nhẹ
            d.rounded_rectangle(
                [x + 2, y + 4, x + pill_width + 2, y + pill_h + 4],
                radius=14,
                fill=(0, 0, 0, 58),
            )
            # Viên trắng rgba(255,255,255,0.92) ~ alpha 235
            d.rounded_rectangle(
                [x, y, x + pill_width, y + pill_h],
                radius=14,
                fill=(255, 255, 255, 235),
                outline=(15, 23, 42, 38),
                width=1,
            )
            canvas.alpha_composite(lg, dest=(x + pad_x, y + pad_y))
    else:
        d.rounded_rectangle(
            [x, y, x + pill_width, y + 54],
            radius=14,
            fill=(255, 255, 255, 235),
            outline=(15, 23, 42, 38),
            width=1,
        )


# ==============================================================================
# DỰNG CLIP VIDEO BẰNG FFMPEG CHO BROLL & SCREEN_REC (VÙNG NỘI DUNG + VIÊN LOGO TRẮNG)
# ==============================================================================


def _resolve_broll_or_screenrec_video(
    beat: dict[str, Any],
    folder_slug: str,
    beat_num: int,
) -> Path | None:
    params = beat.get("params") or {}
    shot_type = str(beat.get("shot_type") or "").strip().lower()

    if shot_type == "screen_rec":
        vf = str(params.get("video_file") or beat.get("video_file") or "").strip()
        return _resolve_asset_file(vf)

    bf = str(params.get("broll_file") or beat.get("broll_file") or "").strip()
    if bf:
        found = _resolve_asset_file(bf)
        if found:
            return found

    if BROLL_DIR.is_dir():
        locals_mp4 = sorted(p for p in BROLL_DIR.glob("*.mp4") if p.is_file())
        if locals_mp4:
            seed = int(hashlib.sha256(f"{folder_slug}:{beat_num}".encode("utf-8")).hexdigest(), 16)
            return locals_mp4[seed % len(locals_mp4)]

    query = str(params.get("broll_query") or beat.get("broll_query") or "electronics circuit board").strip()
    stock = fetch_stock_video(query=query, seed_key=f"{folder_slug}:{beat_num}")
    if stock and Path(stock["path"]).is_file():
        return Path(stock["path"])
    return None


def render_video_shot_ffmpeg(
    src_video: Path,
    out_clip: Path,
    num_frames: int,
    fps: int = 30,
    speed: float = 1.0,
    callout: str = "",
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    theme: str = "dark",
    is_ai_generated: bool = False,
) -> Path:
    """Dựng shot broll hoặc screen_rec (tăng tốc 2–4x) vào vùng y=240..1245 + viên logo trắng R6."""
    ffmpeg = find_ffmpeg()
    out_clip.parent.mkdir(parents=True, exist_ok=True)
    spd = max(1.0, min(6.0, float(speed)))
    pts_expr = f"PTS/{spd:.3f}" if spd > 1.01 else "PTS-STARTPTS"
    is_light = normalize_theme(theme) == "light_editorial"

    with tempfile.TemporaryDirectory(prefix="hatakey_vshot_") as td:
        frame_overlay = Path(td) / "v4_chrome.png"
        ov = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        if is_light:
            d.rectangle([0, 0, 1080, 240], fill=(244, 247, 251, 252))
            d.rectangle([0, 1248, 1080, 1920], fill=(244, 247, 251, 254))
            d.rectangle([0, 238, 1080, 241], fill=(12, 173, 75, 120))
            d.rectangle([0, 1248, 1080, 1251], fill=(12, 173, 75, 130))
        else:
            d.rectangle([0, 0, 1080, 240], fill=(20, 34, 56, 245))
            d.rectangle([0, 1248, 1080, 1920], fill=(20, 34, 56, 248))
            d.rectangle([0, 238, 1080, 241], fill=(0, 229, 255, 80))
            d.rectangle([0, 1248, 1080, 1251], fill=(0, 229, 255, 95))

        _draw_white_logo_pill_pil(
            ov,
            ASSETS_DIR / "hatakey_logo.png",
            pill_width=logo_pill_width,
            x=40,
            y=170,
        )

        if callout.strip():
            f_c = _load_font(38, bold=True)
            txt = callout.strip().upper()
            bb = d.textbbox((0, 0), txt, font=f_c)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            # V6.1 R6: Khóa cứng y >= 260px (cy0=270px) & lề >= 64px cho nhãn trên clip full-width
            cx0, cy0 = DOM_SAFE_MARGIN_PX, 270
            pill_r = min(1080 - DOM_SAFE_MARGIN_PX, cx0 + tw + 40)
            if is_light:
                d.rounded_rectangle(
                    [cx0, cy0, pill_r, cy0 + th + 26],
                    radius=16,
                    fill=(255, 255, 255, 246),
                    outline=(12, 173, 75, 235),
                    width=3,
                )
                d.text((cx0 + 20, cy0 + 11 - bb[1]), txt, font=f_c, fill=(15, 23, 42, 255))
            else:
                d.rounded_rectangle(
                    [cx0, cy0, pill_r, cy0 + th + 26],
                    radius=16,
                    fill=(18, 32, 58, 232),
                    outline=(0, 229, 255, 220),
                    width=2,
                )
                d.text((cx0 + 20, cy0 + 11 - bb[1]), txt, font=f_c, fill=(255, 212, 0, 255))

        if is_ai_generated:
            f_ai = _load_font(36, bold=True)
            ai_txt = "Minh họa"
            abb = d.textbbox((0, 0), ai_txt, font=f_ai)
            atw, ath = abb[2] - abb[0], abb[3] - abb[1]
            ax1 = 1080 - DOM_SAFE_MARGIN_PX
            ax0 = ax1 - (atw + 36)
            ay1 = 1222
            ay0 = ay1 - (ath + 20)
            if is_light:
                d.rounded_rectangle(
                    [ax0, ay0, ax1, ay1],
                    radius=12,
                    fill=(255, 255, 255, 242),
                    outline=(217, 119, 6, 235),
                    width=2,
                )
                d.text((ax0 + 18, ay0 + 8 - abb[1]), ai_txt, font=f_ai, fill=(146, 64, 14, 255))
            else:
                d.rounded_rectangle(
                    [ax0, ay0, ax1, ay1],
                    radius=12,
                    fill=(15, 28, 50, 224),
                    outline=(255, 212, 0, 200),
                    width=2,
                )
                d.text((ax0 + 18, ay0 + 8 - abb[1]), ai_txt, font=f_ai, fill=(255, 212, 0, 255))

        ov.save(frame_overlay, format="PNG")

        pad_hex = "#F4F7FB" if is_light else "#142238"
        tone_vf = "eq=brightness=0.05:contrast=1.02," if is_light else "drawbox=x=0:y=0:w=1080:h=1008:color=black@0.05:t=fill,"
        filter_complex = (
            f"[0:v]setpts={pts_expr},fps={fps},"
            f"scale=1080:1008:force_original_aspect_ratio=increase,crop=1080:1008,"
            f"{tone_vf}"
            f"pad=1080:1920:0:240:color={pad_hex}[vid];"
            f"[vid][1:v]overlay=0:0,setsar=1,format=yuv420p[v]"
        )
        proc = run_subprocess(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-stream_loop",
                "-1",
                "-i",
                str(src_video),
                "-i",
                str(frame_overlay),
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
                "-profile:v",
                "high",
                "-preset",
                "medium",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(out_clip),
            ],
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg render broll/screen_rec thất bại: {proc.stderr.strip()}")
    return out_clip


# ==============================================================================
# TRÌNH SINH HTML/CSS/SVG/GSAP CHO HYPERFRAMES (DÙNG CHUNG MODULE HATAKEYOUTRO)
# ==============================================================================


def _build_hyperframes_html(
    segment_beats: list[dict[str, Any]],
    total_dur: float,
    total_video_dur: float,
    segment_start_offset: float,
    assets_map: dict[str, str],
    has_logo: bool,
    outro_segment: dict[str, Any] | None = None,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    seek_time_override: float | None = None,
    logo_svg_markup: str = "",
    icons_map: dict[str, dict[str, Any]] | None = None,
    lottie_map: dict[str, dict[str, Any]] | None = None,
    theme: str = "dark",
    minimal_chrome: bool = False,
) -> str:
    """Tạo file index.html cho HyperFrames V6.1 (dark | light_editorial, Infinite-Stage, minimal_chrome, HatakeyOutro)."""
    active_theme = normalize_theme(theme)
    minimal_flag = "true" if minimal_chrome else "false"
    safe_json = json.dumps(
        {
            "beats": segment_beats,
            "totalDur": round(total_dur, 4),
            "totalVideoDur": round(max(total_dur, total_video_dur), 4),
            "segmentStart": round(segment_start_offset, 4),
            "assets": assets_map,
            "icons": icons_map or {},
            "lottie": lottie_map or {},
            "hasLogo": has_logo,
            "logoSvgMarkup": logo_svg_markup,
            "outro": outro_segment,
            "logoPillWidth": int(logo_pill_width),
            "seekOverride": seek_time_override,
            "theme": active_theme,
            "minimalChrome": bool(minimal_chrome),
            "counterDirectThreshold": float(COUNTER_DIRECT_THRESHOLD),
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=1080, height=1920" />
  <link rel="icon" href="data:," />
  <link rel="stylesheet" href="./outro.css" />
  <link rel="stylesheet" href="./lottie_overlay.css" />
  <script src="./gsap.min.js"></script>
  <script src="./lottie.min.js"></script>
  <script src="./lottie_overlay.js"></script>
  <script src="./outro.js"></script>
  <style>
    :root {{
      --bg: #142238;
      --card: rgba(28, 48, 82, 0.94);
      --gold: #FFD400;
      --cyan: #00E5FF;
      --green: #0CAD4B;
      --green-hi: #22E58B;
      --red: #E53935;
      --ink: #F4F8FF;
      --font: "Segoe UI", "Arial", sans-serif;
    }}
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    html, body {{
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: var(--bg);
      color: var(--ink);
      font-family: var(--font);
    }}
    #root {{
      position: relative;
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: radial-gradient(circle at 50% 35%, #263F66 0%, #142238 76%);
    }}

    /* Nền lưới kỹ thuật tĩnh sạch (KHÔNG dùng nhiễu nền để gian lận freezedetect) */
    #bg-static-grid {{
      position: absolute;
      inset: 0;
      background-image:
        linear-gradient(to right, rgba(0, 229, 255, 0.065) 1px, transparent 1px),
        linear-gradient(to bottom, rgba(0, 229, 255, 0.065) 1px, transparent 1px);
      background-size: 60px 60px;
      pointer-events: none;
    }}

    /* Vùng nội dung chính V6.1 kéo tới 65% chiều cao y = 240..1248 (1008px) */
    #content-stage {{
      position: absolute;
      top: 240px;
      left: 0;
      width: 1080px;
      height: 1008px;
      overflow: hidden;
      border-top: 2px solid rgba(0, 229, 255, 0.28);
      border-bottom: 2px solid rgba(0, 229, 255, 0.32);
      background: rgba(24, 42, 70, 0.62);
    }}

    /* Vùng phụ đề V6.1 tại 68%–76% chiều cao (y = 1306..1460), chừa 18% đáy cho UI TikTok/Shorts */
    #subtitle-band {{
      position: absolute;
      top: 1296px;
      left: 0;
      width: 1080px;
      height: 180px;
      background: linear-gradient(180deg, rgba(7, 13, 25, 0.88) 0%, rgba(7, 13, 25, 0.96) 100%);
      pointer-events: none;
    }}
    #progress-track {{
      position: absolute;
      top: 1492px;
      left: 64px;
      width: 952px;
      height: 6px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.10);
      overflow: hidden;
    }}
    #progress-fill {{
      width: 0%;
      height: 100%;
      background: linear-gradient(90deg, var(--green), var(--cyan), var(--gold));
      border-radius: 999px;
    }}
    /* V6.1 minimal_chrome: Ẩn progress bar & hộp nền đặc phụ đề, sân khấu vô cực liền mạch */
    body[data-minimal-chrome="true"] #progress-track,
    body[data-minimal-chrome="true"] #subtitle-band {{
      display: none !important;
      opacity: 0 !important;
    }}
    body[data-minimal-chrome="true"] #content-stage {{
      border-top: none;
      border-bottom: none;
      background: transparent;
    }}

    /* R6: Logo Hatakey màu xanh gốc đặt trên viên nền trắng bo góc rgba(255,255,255,0.92) tại (x=40, y=170) */
    #logo-pill {{
      position: absolute;
      left: 40px;
      top: 170px;
      width: {int(logo_pill_width)}px;
      z-index: 60;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 6px 10px;
      border-radius: 14px;
      background: rgba(255, 255, 255, 0.92);
      border: 1px solid rgba(15, 23, 42, 0.14);
      box-shadow: 0 4px 14px rgba(0, 0, 0, 0.24);
    }}
    #logo-pill img {{
      width: 100%;
      height: auto;
      display: block;
      filter: none !important;
    }}
    #logo-pill .brand-fallback {{
      font-size: 22px;
      font-weight: 900;
      color: #0CAD4B;
    }}
    /* R6 V6.1: chapter_badge đặt thấp hơn ~10% chiều cao (y >= 192px) và lề phải >= 64px */
    .chapter-badge {{
      position: absolute;
      top: 192px;
      right: 64px;
      z-index: 60;
      height: 58px;
      max-width: 720px;
      padding: 0 24px;
      border-radius: 14px;
      background: rgba(12, 26, 48, 0.90);
      border: 2px solid rgba(0, 229, 255, 0.55);
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 36px;
      font-weight: 800;
      color: #EBF7FF;
      letter-spacing: 0.03em;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      opacity: 0;
      visibility: hidden;
    }}

    .shot-layer {{
      position: absolute;
      inset: 0;
      width: 1080px;
      height: 1008px;
      opacity: 0;
      visibility: hidden;
      overflow: hidden;
      transform-origin: 50% 50%;
    }}
    /* Lớp chiều sâu dot-grid / mạch kỹ thuật parallax cực chậm trên nền thẻ chữ & diagram */
    .tech-parallax-bg {{
      position: absolute;
      inset: -48px;
      width: calc(100% + 96px);
      height: calc(100% + 96px);
      background-image:
        radial-gradient(rgba(0, 229, 255, 0.22) 1.5px, transparent 1.5px),
        linear-gradient(135deg, rgba(12, 173, 75, 0.06) 25%, transparent 25%, transparent 75%, rgba(0, 229, 255, 0.05) 75%);
      background-size: 36px 36px, 144px 144px;
      opacity: 0.30;
      pointer-events: none;
      will-change: transform;
      z-index: 1;
    }}
    /* Thanh laser quét cho chuyển cảnh wipe_tech (V5.5a: gọn sạch, không kẹt vệt sáng mép phải) */
    .tech-wipe-bar {{
      position: absolute;
      top: 0;
      left: -80px;
      width: 38px;
      height: 1008px;
      z-index: 55;
      background: linear-gradient(90deg, transparent, rgba(0, 229, 255, 0.88), rgba(255, 255, 255, 0.92), transparent);
      box-shadow: 0 0 18px rgba(0, 229, 255, 0.65);
      pointer-events: none;
      opacity: 0;
      visibility: hidden;
    }}
    /* V5.5a/V6.1: Nhãn góc 'Minh họa' bắt buộc khi dùng ảnh ai_generated (lề >= 64px) */
    .ai-illust-badge {{
      position: absolute;
      right: 64px;
      bottom: 24px;
      z-index: 42;
      padding: 6px 18px;
      border-radius: 12px;
      background: rgba(15, 28, 50, 0.86);
      border: 2px solid rgba(255, 212, 0, 0.72);
      color: #FFD400;
      font-size: 36px;
      font-weight: 800;
      letter-spacing: 0.02em;
      pointer-events: none;
    }}

    /* ---- SHOT 1: KINETIC TEXT (nền bo mạch mờ 0.30-0.40 + scrim tối + thanh hero_icons, lề DOM >= 40px) ---- */
    .kt-hero-icons {{
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 18px;
      margin-bottom: 4px;
      max-width: 820px;
    }}
    .hero-badge {{
      display: flex;
      align-items: center;
      gap: 14px;
      height: 78px;
      padding: 10px 24px 10px 14px;
      border-radius: 20px;
      border: 2.5px solid rgba(0, 229, 255, 0.65);
      box-shadow: 0 10px 24px rgba(0, 0, 0, 0.45);
    }}
    .hero-badge-ico {{
      width: 54px;
      height: 54px;
      border-radius: 14px;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 8px;
      flex-shrink: 0;
    }}
    .hero-badge-ico img {{
      width: 100%;
      height: 100%;
      object-fit: contain;
      display: block;
    }}
    .hero-badge-lbl {{
      font-size: 36px;
      font-weight: 800;
      color: #F4F8FF;
      letter-spacing: 0.02em;
      white-space: nowrap;
    }}
    .hero-link {{
      position: relative;
      width: 88px;
      height: 44px;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .hero-link svg {{
      position: absolute;
      inset: 0;
      width: 88px;
      height: 44px;
    }}
    .hero-link-sym {{
      position: relative;
      z-index: 2;
      font-size: 36px;
      font-weight: 900;
      color: #FFD400;
      text-shadow: 0 0 14px rgba(255, 212, 0, 0.75);
      line-height: 1;
    }}
    .kt-wrap {{
      position: relative;
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 44px 68px;
      text-align: center;
      overflow: hidden;
    }}
    .kt-bg-img {{
      position: absolute;
      inset: -44px;
      width: calc(100% + 88px);
      height: calc(100% + 88px);
      object-fit: cover;
      filter: blur(4px) saturate(1.18) contrast(1.06);
      will-change: transform;
      pointer-events: none;
    }}
    .kt-scrim {{
      position: absolute;
      inset: 0;
      background: radial-gradient(
        ellipse at 50% 50%,
        rgba(16, 30, 54, 0.46) 0%,
        rgba(16, 30, 54, 0.34) 58%,
        rgba(16, 30, 54, 0.54) 100%
      );
      pointer-events: none;
    }}
    .kt-phrase {{
      position: absolute;
      inset: 44px 68px;
      display: flex;
      align-items: center;
      justify-content: center;
      opacity: 0;
      z-index: 5;
    }}
    .kt-card {{
      width: 880px;
      min-height: 620px;
      padding: 40px 44px;
      border-radius: 34px;
      background: linear-gradient(165deg, rgba(32, 54, 92, 0.88) 0%, rgba(20, 36, 66, 0.92) 100%);
      border: 3px solid rgba(0, 229, 255, 0.58);
      box-shadow: 0 22px 54px rgba(0, 0, 0, 0.46);
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 22px;
      will-change: transform;
    }}
    .kt-kicker {{
      padding: 12px 30px;
      border-radius: 999px;
      background: rgba(0, 229, 255, 0.16);
      border: 2px solid rgba(0, 229, 255, 0.72);
      color: var(--cyan);
      font-size: 38px;
      font-weight: 800;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      max-width: 820px;
      overflow-wrap: break-word;
    }}
    .kt-big {{
      font-size: 100px;
      line-height: 1.08;
      font-weight: 900;
      letter-spacing: -0.015em;
      color: var(--gold);
      text-shadow: 0 10px 32px rgba(0, 0, 0, 0.80);
      text-transform: uppercase;
      max-width: 820px;
      overflow-wrap: break-word;
    }}
    .kt-sub {{
      font-size: 46px;
      line-height: 1.20;
      font-weight: 800;
      color: #FFFFFF;
      text-shadow: 0 6px 20px rgba(0, 0, 0, 0.78);
      max-width: 820px;
      overflow-wrap: break-word;
    }}
    .kt-bar {{
      width: 580px;
      height: 10px;
      border-radius: 999px;
      background: linear-gradient(90deg, var(--gold), var(--cyan));
      transform-origin: left center;
    }}

    /* ---- SHOT 2: FOCUS ZOOM (focus_box + pan/push chủ thể + khung SVG + mũi tên + nhãn >= 36px, lề >= 64px) ---- */
    .fz-stage {{
      position: relative;
      width: 1080px;
      height: 1008px;
      overflow: hidden;
      background: #091222;
    }}
    .fz-camera {{
      position: absolute;
      top: 0;
      left: 0;
      transform-origin: 0 0;
      will-change: transform;
    }}
    .fz-camera img {{
      display: block;
    }}
    .fz-overlay-svg {{
      position: absolute;
      top: 0;
      left: 0;
      pointer-events: none;
    }}
    .fz-callout {{
      position: absolute;
      top: 30px;
      left: 64px;
      z-index: 20;
      padding: 16px 28px;
      border-radius: 18px;
      background: rgba(8, 16, 30, 0.92);
      border: 3px solid var(--gold);
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.58);
      display: flex;
      align-items: center;
      gap: 14px;
      max-width: 952px;
    }}
    .fz-callout-dot {{
      width: 16px;
      height: 16px;
      border-radius: 50%;
      background: var(--gold);
      flex-shrink: 0;
    }}
    .fz-callout-txt {{
      font-size: 38px;
      font-weight: 900;
      color: #FFFFFF;
      letter-spacing: 0.02em;
    }}
    /* V6: 4 kiểu Callout chọn theo mục đích (callout_pin, magnifier_loupe, full_bleed_pan, radar_ring) */
    .fz-screen-svg {{
      position: absolute;
      inset: 0;
      width: 1080px;
      height: 1008px;
      z-index: 22;
      pointer-events: none;
    }}
    .cp-label, .ml-label, .rr-label, .fbp-label {{
      position: absolute;
      z-index: 26;
      padding: 14px 26px;
      border-radius: 16px;
      background: rgba(8, 16, 30, 0.92);
      border: 3px solid var(--gold);
      box-shadow: 0 12px 28px rgba(0, 0, 0, 0.52);
      display: flex;
      align-items: center;
      gap: 12px;
      max-width: 952px;
      font-size: 38px;
      font-weight: 900;
      color: #FFFFFF;
      letter-spacing: 0.02em;
    }}
    .ml-loupe {{
      position: absolute;
      width: 370px;
      height: 370px;
      border-radius: 50%;
      overflow: hidden;
      z-index: 24;
      border: 6px solid var(--gold);
      box-shadow: 0 18px 42px rgba(0, 0, 0, 0.56), inset 0 0 0 2px rgba(255, 255, 255, 0.25);
      background: #091222;
    }}
    .ml-loupe img {{
      position: absolute;
      top: 0;
      left: 0;
      display: block;
      transform-origin: 0 0;
      will-change: transform;
    }}
    .ml-loupe-cross {{
      position: absolute;
      inset: 0;
      pointer-events: none;
    }}
    /* V5.2 Screen-Interaction Overlays: cursor_click & terminal_toast */
    .ic-cursor-wrap {{
      position: absolute;
      top: 0;
      left: 0;
      z-index: 35;
      pointer-events: none;
      width: 0;
      height: 0;
    }}
    .ic-cursor-svg {{
      position: absolute;
      top: -4px;
      left: -4px;
      width: 58px;
      height: 58px;
      filter: drop-shadow(0 6px 12px rgba(0, 0, 0, 0.75));
      transform-origin: 6px 6px;
    }}
    .ic-ripple {{
      position: absolute;
      top: -46px;
      left: -46px;
      width: 92px;
      height: 92px;
      border-radius: 50%;
      border: 5px solid var(--gold);
      box-shadow: 0 0 22px rgba(255, 212, 0, 0.75);
      opacity: 0;
      pointer-events: none;
    }}
    .hud-toast {{
      position: absolute;
      left: 64px;
      right: 64px;
      bottom: 44px;
      max-width: 952px;
      z-index: 30;
      padding: 16px 26px 20px;
      border-radius: 18px;
      background: rgba(7, 15, 28, 0.94);
      border: 2.5px solid rgba(0, 229, 255, 0.80);
      box-shadow: 0 14px 36px rgba(0, 0, 0, 0.65);
      display: flex;
      flex-direction: column;
      gap: 10px;
      overflow: hidden;
    }}
    .hud-toast.top-dock {{
      top: 28px;
      bottom: auto;
    }}
    .hud-toast-row {{
      display: flex;
      align-items: center;
      gap: 14px;
    }}
    .hud-toast-dot {{
      width: 14px;
      height: 14px;
      border-radius: 50%;
      background: #22E58B;
      box-shadow: 0 0 12px #22E58B;
      flex-shrink: 0;
    }}
    .hud-toast-prompt {{
      font-family: "Consolas", "Courier New", monospace;
      font-size: 36px;
      font-weight: 900;
      color: #22E58B;
      flex-shrink: 0;
    }}
    .hud-toast-txt {{
      font-family: "Consolas", "Segoe UI", monospace;
      font-size: 36px;
      font-weight: 800;
      color: #F4F8FF;
      letter-spacing: 0.01em;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      flex: 1;
      min-width: 0;
    }}
    .hud-toast-track {{
      width: 100%;
      height: 8px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.14);
      overflow: hidden;
    }}
    .hud-toast-fill {{
      width: 0%;
      height: 100%;
      border-radius: 999px;
      background: linear-gradient(90deg, #0CAD4B, #00E5FF, #FFD400);
    }}

    /* ---- SHOT 3: DIAGRAM BUILD (camera follow + chữ phụ >= 36px, bỏ tag nhỏ) ---- */
    .dg-wrap {{
      position: relative;
      width: 100%;
      height: 100%;
      padding: 28px 48px;
      display: flex;
      flex-direction: column;
      align-items: center;
      overflow: hidden;
    }}
    .dg-title {{
      position: relative;
      z-index: 15;
      font-size: 44px;
      font-weight: 900;
      color: var(--cyan);
      letter-spacing: 0.04em;
      text-transform: uppercase;
      margin-bottom: 18px;
      text-align: center;
      padding: 8px 28px;
      border-radius: 16px;
      background: rgba(7, 13, 25, 0.85);
    }}
    .dg-viewport {{
      position: relative;
      width: 1000px;
      height: 860px;
      flex-shrink: 0;
      overflow: visible;
    }}
    .dg-camera {{
      position: relative;
      width: 1000px;
      height: 860px;
      transform-origin: 50% 50%;
      will-change: transform;
    }}
    .dg-svg {{
      position: absolute;
      inset: 0;
      width: 1000px;
      height: 860px;
      pointer-events: none;
    }}
    .dg-node {{
      position: absolute;
      left: 60px;
      width: 880px;
      border-radius: 24px;
      background: rgba(28, 48, 82, 0.96);
      border: 3.5px solid var(--cyan);
      padding: 16px 28px;
      display: flex;
      flex-direction: row;
      align-items: center;
      gap: 22px;
      box-shadow: 0 14px 36px rgba(0, 0, 0, 0.40);
    }}
    .dg-node-icon {{
      width: 86px;
      height: 86px;
      border-radius: 20px;
      border: 2.5px solid rgba(0, 229, 255, 0.65);
      padding: 13px;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      box-shadow: 0 6px 16px rgba(0, 0, 0, 0.35);
    }}
    .dg-node-icon img {{
      width: 100%;
      height: 100%;
      object-fit: contain;
      display: block;
    }}
    .dg-node-body {{
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: 6px;
      flex: 1;
      min-width: 0;
    }}
    .dg-node-title {{
      font-size: 44px;
      font-weight: 900;
      color: #FFFFFF;
      line-height: 1.12;
    }}
    .dg-node-sub {{
      font-size: 36px;
      font-weight: 700;
      color: #D2E6FA;
      line-height: 1.18;
    }}
    .dg-edge-lbl {{
      position: absolute;
      left: 530px;
      max-width: 410px;
      padding: 6px 20px;
      border-radius: 12px;
      background: rgba(8, 17, 32, 0.95);
      font-size: 36px;
      font-weight: 800;
      letter-spacing: 0.03em;
      opacity: 0;
    }}
    .dg-footer {{
      position: absolute;
      left: 60px;
      bottom: 8px;
      width: 880px;
      padding: 16px 28px;
      border-radius: 20px;
      background: rgba(12, 173, 75, 0.22);
      border: 2.5px solid #22E58B;
      color: #EAFFF3;
      font-size: 38px;
      font-weight: 800;
      text-align: center;
      opacity: 0;
    }}

    /* ---- SHOT 4: SPLIT COMPARE (Trên/Dưới trong y=240..1248, nhãn >= 36px, lề >= 64px) ---- */
    .sc-wrap {{
      position: relative;
      width: 1080px;
      height: 1008px;
      display: flex;
      flex-direction: column;
    }}
    .sc-panel {{
      position: relative;
      width: 1080px;
      height: 488px;
      overflow: hidden;
      background: #08101E;
    }}
    .sc-panel img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
      will-change: transform;
    }}
    .sc-badge {{
      position: absolute;
      top: 28px;
      left: 64px;
      max-width: 952px;
      z-index: 15;
      padding: 12px 26px;
      border-radius: 14px;
      font-size: 38px;
      font-weight: 900;
      color: #FFFFFF;
      box-shadow: 0 8px 20px rgba(0, 0, 0, 0.48);
      letter-spacing: 0.02em;
    }}
    .sc-badge.top {{ background: #E53935; }}
    .sc-badge.bottom {{ background: #2E9E4F; }}
    .sc-divider {{
      position: relative;
      width: 1080px;
      height: 32px;
      background: #070D19;
      display: flex;
      align-items: center;
      justify-content: center;
      z-index: 20;
    }}
    .sc-divider-line {{
      width: 100%;
      height: 5px;
      background: linear-gradient(90deg, #E53935, #00E5FF, #2E9E4F);
    }}
    .sc-scanbar {{
      position: absolute;
      top: 0;
      left: -140px;
      width: 120px;
      height: 488px;
      background: linear-gradient(90deg, transparent, rgba(0, 229, 255, 0.45), transparent);
      z-index: 12;
      pointer-events: none;
    }}

    /* ---- SHOT 5: COUNTER CARD (1 thẻ KPI duy nhất R7, chữ phụ >= 36px, lề DOM >= 64px kể cả khi scale 1.02) ---- */
    .cc-wrap {{
      position: relative;
      width: 100%;
      height: 100%;
      padding: 36px 78px;
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: 28px;
    }}
    .cc-title {{
      font-size: 46px;
      font-weight: 900;
      color: var(--cyan);
      text-align: center;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }}
    .cc-list {{
      display: flex;
      flex-direction: column;
      gap: 26px;
      will-change: transform;
    }}
    .cc-card {{
      position: relative;
      width: 100%;
      border-radius: 26px;
      background: rgba(15, 28, 48, 0.96);
      border: 3.5px solid var(--gold);
      padding: 28px 36px;
      overflow: hidden;
      box-shadow: 0 14px 36px rgba(0, 0, 0, 0.48);
    }}
    .cc-row {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 24px;
    }}
    .cc-val {{
      font-size: 106px;
      line-height: 1.0;
      font-weight: 900;
      font-variant-numeric: tabular-nums;
      color: var(--gold);
    }}
    .cc-lbl {{
      font-size: 42px;
      font-weight: 800;
      color: #FFFFFF;
      text-transform: uppercase;
      text-align: right;
    }}
    .cc-bar-track {{
      margin-top: 18px;
      width: 100%;
      height: 12px;
      border-radius: 999px;
      background: rgba(255, 255, 255, 0.12);
      overflow: hidden;
    }}
    .cc-bar-fill {{
      width: 0%;
      height: 100%;
      border-radius: 999px;
      background: var(--gold);
    }}

    /* ==== V6.1 INFINITE-STAGE / 200LAB STYLE (stage_morph, borderless_kinetic, scrolling_ui_card) ==== */
    /* SHOT 8: STAGE MORPH (6-12s sân khấu biến hình liên tục, chữ >= 36px, lề >= 64px) */
    .sm-wrap {{
      position: relative;
      width: 1080px;
      height: 1008px;
      overflow: hidden;
      background: radial-gradient(circle at 50% 48%, rgba(12, 173, 75, 0.16) 0%, rgba(20, 34, 56, 0.92) 66%);
    }}
    .sm-svg {{
      position: absolute;
      inset: 0;
      width: 1080px;
      height: 1008px;
      z-index: 6;
      pointer-events: none;
    }}
    .sm-title {{
      position: absolute;
      top: 28px;
      left: 68px;
      right: 68px;
      text-align: center;
      font-size: 40px;
      font-weight: 900;
      color: var(--cyan);
      letter-spacing: 0.04em;
      text-transform: uppercase;
      z-index: 20;
    }}
    .sm-ctx-pill {{
      position: absolute;
      left: 72px;
      right: 72px;
      padding: 14px 28px;
      border-radius: 999px;
      background: rgba(12, 26, 48, 0.90);
      border: 2.5px solid var(--cyan);
      box-shadow: 0 10px 26px rgba(0, 0, 0, 0.40);
      color: #F4F8FF;
      font-size: 38px;
      font-weight: 800;
      text-align: center;
      z-index: 22;
      opacity: 0;
    }}
    .sm-ctx-pill.top-pos {{ top: 28px; }}
    .sm-ctx-pill.bot-pos {{ bottom: 32px; }}
    .sm-center-stage {{
      position: absolute;
      left: 380px;
      top: 344px;
      width: 320px;
      height: 320px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 10px;
      z-index: 12;
      will-change: transform;
    }}
    .sm-center-svg {{
      width: 230px;
      height: 230px;
      filter: drop-shadow(0 12px 26px rgba(0, 229, 255, 0.25));
    }}
    .sm-center-lbl {{
      padding: 6px 22px;
      border-radius: 12px;
      background: rgba(12, 26, 48, 0.92);
      border: 2px solid var(--green-hi);
      color: #FFFFFF;
      font-size: 36px;
      font-weight: 900;
      white-space: nowrap;
    }}
    .sm-node {{
      position: absolute;
      padding: 12px 22px;
      border-radius: 18px;
      background: rgba(16, 34, 62, 0.94);
      border: 2.5px solid var(--gold);
      box-shadow: 0 10px 26px rgba(0, 0, 0, 0.42);
      z-index: 16;
      opacity: 0;
      max-width: 360px;
    }}
    .sm-node-lbl {{
      font-size: 36px;
      font-weight: 800;
      color: #FFFFFF;
      line-height: 1.15;
    }}
    .sm-bubble {{
      position: absolute;
      padding: 10px 24px;
      border-radius: 999px;
      background: linear-gradient(135deg, rgba(12, 173, 75, 0.96), rgba(5, 150, 105, 0.96));
      border: 2px solid #A7F3D0;
      box-shadow: 0 10px 24px rgba(0, 0, 0, 0.42);
      color: #FFFFFF;
      font-size: 36px;
      font-weight: 900;
      white-space: nowrap;
      z-index: 24;
      opacity: 0;
    }}

    /* SHOT 9: BORDERLESS KINETIC (Chữ lớn không hộp cứng + pinned_context_card neo góc phải y >= 260) */
    .bk-wrap {{
      position: relative;
      width: 1080px;
      height: 1008px;
      padding: 48px 72px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 28px;
      overflow: hidden;
      background: radial-gradient(circle at 50% 44%, rgba(0, 229, 255, 0.16) 0%, rgba(12, 173, 75, 0.08) 38%, rgba(18, 32, 56, 0.96) 76%);
    }}
    .bk-wrap.has-pin {{
      justify-content: flex-start;
      padding-top: 276px;
    }}
    .bk-kicker {{
      padding: 10px 28px;
      border-radius: 999px;
      background: rgba(12, 173, 75, 0.22);
      border: 2px solid var(--green-hi);
      color: var(--green-hi);
      font-size: 38px;
      font-weight: 800;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      z-index: 8;
    }}
    .bk-text {{
      width: 920px;
      text-align: center;
      font-size: 74px;
      line-height: 1.18;
      font-weight: 900;
      color: #F4F8FF;
      text-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
      z-index: 8;
      display: flex;
      flex-wrap: wrap;
      justify-content: center;
      column-gap: 18px;
      row-gap: 8px;
    }}
    .bk-word {{
      display: inline-block;
      will-change: transform, opacity;
    }}
    .bk-word.hi {{
      color: var(--gold);
      text-shadow: 0 0 24px rgba(255, 212, 0, 0.42);
    }}
    .bk-sub {{
      width: 900px;
      text-align: center;
      font-size: 42px;
      line-height: 1.25;
      font-weight: 700;
      color: #CBD5E1;
      z-index: 8;
    }}
    .bk-icon-row {{
      display: inline-flex;
      align-items: center;
      gap: 16px;
      padding: 12px 28px;
      border-radius: 999px;
      background: rgba(16, 34, 62, 0.88);
      border: 2.5px solid var(--cyan);
      z-index: 8;
    }}
    .bk-icon-lbl {{
      font-size: 38px;
      font-weight: 900;
      color: var(--cyan);
    }}
    .bk-pin-card {{
      position: absolute;
      right: 68px;
      top: 28px;
      width: 310px;
      border-radius: 22px;
      background: rgba(16, 34, 62, 0.94);
      border: 3px solid var(--green-hi);
      box-shadow: 0 14px 36px rgba(0, 0, 0, 0.50);
      overflow: hidden;
      z-index: 20;
      transform-origin: top right;
      will-change: transform;
    }}
    .bk-pin-card img {{
      width: 100%;
      height: 158px;
      object-fit: cover;
      display: block;
    }}
    .bk-pin-lbl {{
      padding: 10px 16px;
      font-size: 36px;
      font-weight: 800;
      color: #FFFFFF;
      text-align: center;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    /* SHOT 10: SCROLLING UI CARD (Thẻ UI danh sách >= 36px cuộn mượt thay thế ảnh log chữ nhỏ) */
    .su-wrap {{
      position: relative;
      width: 1080px;
      height: 1008px;
      padding: 36px 68px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      background: radial-gradient(circle at 50% 45%, rgba(0, 229, 255, 0.12) 0%, rgba(18, 32, 56, 0.96) 72%);
    }}
    .su-frame {{
      width: 944px;
      height: 916px;
      border-radius: 28px;
      background: rgba(14, 26, 48, 0.96);
      border: 3px solid rgba(0, 229, 255, 0.58);
      box-shadow: 0 18px 46px rgba(0, 0, 0, 0.50);
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }}
    .su-header {{
      display: flex;
      align-items: center;
      gap: 16px;
      padding: 22px 30px;
      background: rgba(24, 42, 74, 0.94);
      border-bottom: 2px solid rgba(0, 229, 255, 0.30);
      flex-shrink: 0;
    }}
    .su-dots {{
      display: flex;
      gap: 10px;
    }}
    .su-dot {{
      width: 16px;
      height: 16px;
      border-radius: 50%;
    }}
    .su-title {{
      font-size: 40px;
      font-weight: 900;
      color: var(--cyan);
      letter-spacing: 0.02em;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .su-scroll-viewport {{
      position: relative;
      flex: 1;
      overflow: hidden;
      padding: 20px 26px;
    }}
    .su-list {{
      display: flex;
      flex-direction: column;
      gap: 18px;
      will-change: transform;
    }}
    .su-row {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 20px;
      padding: 20px 26px;
      border-radius: 20px;
      background: rgba(26, 46, 80, 0.92);
      border: 2px solid rgba(0, 229, 255, 0.28);
    }}
    .su-row.active {{
      border-color: var(--green-hi);
      background: rgba(12, 173, 75, 0.22);
    }}
    .su-row-main {{
      display: flex;
      flex-direction: column;
      gap: 6px;
      min-width: 0;
      flex: 1;
    }}
    .su-row-title {{
      font-size: 40px;
      font-weight: 900;
      color: #FFFFFF;
      line-height: 1.15;
    }}
    .su-row-sub {{
      font-size: 36px;
      font-weight: 700;
      color: #CBD5E1;
      line-height: 1.15;
    }}
    .su-row-val {{
      padding: 8px 20px;
      border-radius: 14px;
      background: rgba(12, 173, 75, 0.26);
      border: 2px solid var(--green-hi);
      color: var(--gold);
      font-size: 38px;
      font-weight: 900;
      white-space: nowrap;
      flex-shrink: 0;
    }}

    /* ==== V5.5b: THEME SÁNG LIGHT_EDITORIAL (YAVG >= 150/255, tương phản mực đậm >= 10:1) ==== */
    body[data-theme="light_editorial"] {{
      --bg: #F4F7FB;
      --card: #FFFFFF;
      --gold: #B45309;
      --cyan: #0284C7;
      --green: #0CAD4B;
      --green-hi: #059669;
      --red: #DC2626;
      --ink: #0F172A;
      background: #F4F7FB;
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] #root {{
      background: radial-gradient(circle at 50% 35%, #FFFFFF 0%, #EEF3FA 78%);
    }}
    body[data-theme="light_editorial"] #bg-static-grid {{
      background-image:
        linear-gradient(to right, rgba(15, 23, 42, 0.055) 1px, transparent 1px),
        linear-gradient(to bottom, rgba(15, 23, 42, 0.055) 1px, transparent 1px);
    }}
    body[data-theme="light_editorial"] #content-stage {{
      background: rgba(255, 255, 255, 0.90);
      border-top: 2px solid rgba(12, 173, 75, 0.34);
      border-bottom: 2px solid rgba(12, 173, 75, 0.36);
    }}
    body[data-theme="light_editorial"] #subtitle-band {{
      background: linear-gradient(180deg, rgba(244, 247, 251, 0.96) 0%, rgba(236, 242, 250, 0.99) 100%);
    }}
    body[data-theme="light_editorial"] #progress-track {{
      background: rgba(15, 23, 42, 0.12);
    }}
    body[data-theme="light_editorial"] .chapter-badge {{
      background: #FFFFFF;
      border: 2px solid rgba(12, 173, 75, 0.55);
      color: #0F172A;
      box-shadow: 0 6px 16px rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .tech-parallax-bg {{
      background-image:
        radial-gradient(rgba(12, 173, 75, 0.16) 1.5px, transparent 1.5px),
        linear-gradient(135deg, rgba(2, 132, 199, 0.05) 25%, transparent 25%, transparent 75%, rgba(12, 173, 75, 0.05) 75%);
      opacity: 0.45;
    }}
    body[data-theme="light_editorial"] .kt-scrim {{
      background: radial-gradient(
        ellipse at 50% 50%,
        rgba(248, 251, 255, 0.78) 0%,
        rgba(244, 247, 251, 0.68) 58%,
        rgba(236, 242, 250, 0.84) 100%
      );
    }}
    body[data-theme="light_editorial"] .kt-card {{
      background: linear-gradient(165deg, rgba(255, 255, 255, 0.96) 0%, rgba(246, 250, 255, 0.98) 100%);
      border: 3px solid rgba(12, 173, 75, 0.55);
      box-shadow: 0 18px 42px rgba(15, 23, 42, 0.12);
    }}
    body[data-theme="light_editorial"] .kt-kicker {{
      color: #0CAD4B;
      background: rgba(12, 173, 75, 0.12);
      border-color: rgba(12, 173, 75, 0.40);
    }}
    body[data-theme="light_editorial"] .kt-big {{
      color: #0F172A !important;
      text-shadow: none;
    }}
    body[data-theme="light_editorial"] .kt-sub {{
      color: #334155;
    }}
    body[data-theme="light_editorial"] .hero-badge {{
      background: #F1F5F9 !important;
      border-color: rgba(12, 173, 75, 0.45) !important;
      box-shadow: 0 8px 18px rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .hero-badge-ico {{
      background: #E2E8F0 !important;
    }}
    body[data-theme="light_editorial"] .hero-badge-lbl {{
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] .hero-link-sym {{
      color: #0CAD4B;
      text-shadow: none;
    }}
    body[data-theme="light_editorial"] .fz-stage {{
      background: #EEF3FA;
    }}
    body[data-theme="light_editorial"] .fz-camera img,
    body[data-theme="light_editorial"] .sc-panel img,
    body[data-theme="light_editorial"] .ml-loupe img {{
      filter: brightness(1.06) contrast(1.02);
    }}
    body[data-theme="light_editorial"] .fz-callout,
    body[data-theme="light_editorial"] .cp-label,
    body[data-theme="light_editorial"] .ml-label,
    body[data-theme="light_editorial"] .rr-label,
    body[data-theme="light_editorial"] .fbp-label {{
      background: rgba(255, 255, 255, 0.96);
      border-color: #0CAD4B;
      color: #0F172A;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.14);
    }}
    body[data-theme="light_editorial"] .fz-callout-txt {{
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] .ml-loupe {{
      background: #EEF3FA;
      border-color: #0CAD4B;
      box-shadow: 0 14px 32px rgba(15, 23, 42, 0.20), inset 0 0 0 2px rgba(255, 255, 255, 0.85);
    }}
    body[data-theme="light_editorial"] .hud-toast {{
      background: rgba(255, 255, 255, 0.96);
      border-color: #0284C7;
      box-shadow: 0 10px 26px rgba(15, 23, 42, 0.14);
    }}
    body[data-theme="light_editorial"] .hud-toast-txt {{
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] .hud-toast-track {{
      background: rgba(15, 23, 42, 0.12);
    }}
    body[data-theme="light_editorial"] .dg-node-icon {{
      background: #EFF6FF !important;
      box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
    }}
    body[data-theme="light_editorial"] .ai-illust-badge {{
      background: rgba(255, 255, 255, 0.94);
      border-color: #D97706;
      color: #92400E;
    }}
    body[data-theme="light_editorial"] .dg-title {{
      background: #FFFFFF;
      color: #0F172A;
      border: 2px solid rgba(12, 173, 75, 0.35);
      box-shadow: 0 6px 16px rgba(15, 23, 42, 0.08);
    }}
    body[data-theme="light_editorial"] .dg-node {{
      background: #FFFFFF;
      box-shadow: 0 12px 28px rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .dg-node-title {{
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] .dg-node-sub {{
      color: #334155;
    }}
    body[data-theme="light_editorial"] .dg-edge-lbl {{
      background: #FFFFFF;
      color: #0F172A;
      border: 2px solid rgba(2, 132, 199, 0.40);
    }}
    body[data-theme="light_editorial"] .dg-footer {{
      background: #ECFDF5;
      border-color: #0CAD4B;
      color: #065F46;
    }}
    body[data-theme="light_editorial"] .sc-panel {{
      background: #F1F5F9;
    }}
    body[data-theme="light_editorial"] .sc-divider {{
      background: #F4F7FB;
    }}
    body[data-theme="light_editorial"] .cc-title {{
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] .cc-card {{
      background: #FFFFFF;
      box-shadow: 0 12px 28px rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .cc-lbl {{
      color: #1E293B;
    }}
    body[data-theme="light_editorial"] .cc-bar-track {{
      background: rgba(15, 23, 42, 0.10);
    }}
    /* V6.1 Light Editorial overrides cho Infinite-Stage shots (đảm bảo R15 không trộn thẻ tối) */
    body[data-theme="light_editorial"] .sm-wrap {{
      background: radial-gradient(circle at 50% 48%, rgba(12, 173, 75, 0.10) 0%, #F4F7FB 68%);
    }}
    body[data-theme="light_editorial"] .sm-title {{ color: #0F172A; }}
    body[data-theme="light_editorial"] .sm-ctx-pill {{
      background: #FFFFFF;
      border-color: #0CAD4B;
      color: #0F172A;
      box-shadow: 0 8px 22px rgba(15, 23, 42, 0.12);
    }}
    body[data-theme="light_editorial"] .sm-center-lbl {{
      background: #FFFFFF;
      border-color: #0CAD4B;
      color: #0F172A;
    }}
    body[data-theme="light_editorial"] .sm-node {{
      background: #FFFFFF;
      border-color: #0284C7;
      box-shadow: 0 8px 22px rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .sm-node-lbl {{ color: #0F172A; }}
    body[data-theme="light_editorial"] .sm-bubble {{
      background: #0CAD4B;
      border-color: #065F46;
      color: #FFFFFF;
    }}
    body[data-theme="light_editorial"] .bk-wrap {{
      background: radial-gradient(circle at 50% 44%, rgba(12, 173, 75, 0.12) 0%, #FFFFFF 44%, #EEF3FA 82%);
    }}
    body[data-theme="light_editorial"] .bk-kicker {{
      background: rgba(12, 173, 75, 0.12);
      border-color: #0CAD4B;
      color: #065F46;
    }}
    body[data-theme="light_editorial"] .bk-text {{
      color: #0F172A;
      text-shadow: none;
    }}
    body[data-theme="light_editorial"] .bk-word.hi {{
      color: #0CAD4B;
      text-shadow: none;
    }}
    body[data-theme="light_editorial"] .bk-sub {{ color: #334155; }}
    body[data-theme="light_editorial"] .bk-icon-row {{
      background: #FFFFFF;
      border-color: #0CAD4B;
      box-shadow: 0 8px 20px rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .bk-icon-lbl {{ color: #0CAD4B; }}
    body[data-theme="light_editorial"] .bk-pin-card {{
      background: #FFFFFF;
      border-color: #0CAD4B;
      box-shadow: 0 12px 26px rgba(15, 23, 42, 0.14);
    }}
    body[data-theme="light_editorial"] .bk-pin-lbl {{ color: #0F172A; }}
    body[data-theme="light_editorial"] .su-wrap {{
      background: radial-gradient(circle at 50% 45%, rgba(12, 173, 75, 0.08) 0%, #F4F7FB 72%);
    }}
    body[data-theme="light_editorial"] .su-frame {{
      background: #FFFFFF;
      border-color: rgba(12, 173, 75, 0.50);
      box-shadow: 0 14px 36px rgba(15, 23, 42, 0.12);
    }}
    body[data-theme="light_editorial"] .su-header {{
      background: #F1F5F9;
      border-bottom-color: rgba(15, 23, 42, 0.10);
    }}
    body[data-theme="light_editorial"] .su-title {{ color: #0F172A; }}
    body[data-theme="light_editorial"] .su-row {{
      background: #F8FAFC;
      border-color: rgba(15, 23, 42, 0.12);
    }}
    body[data-theme="light_editorial"] .su-row.active {{
      background: #ECFDF5;
      border-color: #0CAD4B;
    }}
    body[data-theme="light_editorial"] .su-row-title {{ color: #0F172A; }}
    body[data-theme="light_editorial"] .su-row-sub {{ color: #334155; }}
    body[data-theme="light_editorial"] .su-row-val {{
      background: #ECFDF5;
      border-color: #0CAD4B;
      color: #065F46;
    }}
  </style>
</head>
<body data-theme="{active_theme}" data-minimal-chrome="{minimal_flag}">
  <div id="root" data-composition-id="main" data-start="0" data-duration="{total_dur:.4f}" data-width="1080" data-height="1920">
    <div id="bg-static-grid"></div>
    <div id="logo-pill"></div>
    <div id="chapter-badge-layer"></div>
    <div id="content-stage"></div>
    <div id="subtitle-band"></div>
    <div id="progress-track"><div id="progress-fill"></div></div>
    <div id="hatakey-outro"></div>
  </div>

  <script>
    window.__timelines = window.__timelines || {{}};
    const DATA = {safe_json};
    const tl = gsap.timeline({{ paused: true }});
    const stage = document.getElementById("content-stage");
    const logoPill = document.getElementById("logo-pill");
    const chapterLayer = document.getElementById("chapter-badge-layer");
    const outroEl = document.getElementById("hatakey-outro");
    const isLightTheme = DATA.theme === "light_editorial";
    function themeAccent(rawCol, fallbackDark) {{
      const c = String(rawCol || fallbackDark || "#00E5FF").trim();
      if (!isLightTheme) return c;
      const up = c.toUpperCase();
      if (up === "#FFD400" || up === "#FACC15") return "#B45309";
      if (up === "#00E5FF" || up === "#22D3EE") return "#0284C7";
      if (up === "#22E58B" || up === "#4ADE80") return "#0CAD4B";
      if (up === "#FF5252") return "#DC2626";
      return c;
    }}

    // 1. Nạp logo màu xanh gốc trên viên nền trắng bo góc (R6 — không filter đổi màu)
    if (DATA.hasLogo && DATA.assets["__logo__"]) {{
      const img = document.createElement("img");
      img.src = DATA.assets["__logo__"];
      logoPill.appendChild(img);
    }} else {{
      const sp = document.createElement("span");
      sp.className = "brand-fallback";
      sp.textContent = "HATAKEY";
      logoPill.appendChild(sp);
    }}

    // 2. Thanh tiến trình dưới đáy
    const progStart = (DATA.segmentStart / DATA.totalVideoDur) * 100;
    const progEnd = ((DATA.segmentStart + DATA.totalDur) / DATA.totalVideoDur) * 100;
    tl.fromTo("#progress-fill", {{ width: progStart + "%" }}, {{
      width: Math.min(100, progEnd) + "%",
      duration: DATA.totalDur,
      ease: "none"
    }}, 0);

    function esc(s) {{
      return String(s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
    }}

    // 3. Dựng từng beat với chuyển động chủ thể thực chất
    DATA.beats.forEach((beat, idx) => {{
      const st = Number(beat.rel_start);
      const dur = Math.max(0.2, Number(beat.dur));
      const params = beat.params || {{}};
      const shotType = beat.shot_type || "kinetic_text";

      const layer = document.createElement("div");
      layer.className = "shot-layer";
      layer.id = "beat_" + idx;
      layer.style.zIndex = String(10 + idx);
      stage.appendChild(layer);

      // V5.2: Chuyển cảnh mượt transition_in (0.20–0.24s): cut | slide_up | zoom_push | wipe_tech (Frame 0 luôn cut)
      const transIn = (idx === 0) ? "cut" : String(beat.transition_in || params.transition_in || "cut").trim().toLowerCase();
      if (transIn === "slide_up") {{
        tl.set(layer, {{ autoAlpha: 1 }}, st);
        tl.fromTo(layer, {{ y: 64, opacity: 0.25 }}, {{ y: 0, opacity: 1, duration: 0.22, ease: "power3.out" }}, st);
      }} else if (transIn === "zoom_push") {{
        tl.set(layer, {{ autoAlpha: 1 }}, st);
        tl.fromTo(layer, {{ scale: 0.93, opacity: 0.30 }}, {{ scale: 1.0, opacity: 1, duration: 0.22, ease: "power2.out" }}, st);
      }} else if (transIn === "wipe_tech") {{
        tl.set(layer, {{ autoAlpha: 1 }}, st);
        tl.fromTo(layer,
          {{ clipPath: "inset(0 100% 0 0)" }},
          {{ clipPath: "inset(0 0% 0 0)", duration: 0.22, ease: "power2.out" }},
          st
        );
        const wipeBar = document.createElement("div");
        wipeBar.className = "tech-wipe-bar";
        stage.appendChild(wipeBar);
        tl.set(wipeBar, {{ autoAlpha: 0.85, x: 0 }}, st);
        tl.to(wipeBar,
          {{ x: 1240, opacity: 0, duration: 0.22, ease: "power2.out" }},
          st
        );
        tl.set(wipeBar, {{ autoAlpha: 0, display: "none" }}, st + 0.22);
      }} else {{
        tl.set(layer, {{ autoAlpha: 1 }}, st);
      }}
      if (idx < DATA.beats.length - 1 || DATA.outro) {{
        tl.set(layer, {{ autoAlpha: 0 }}, st + dur);
      }}

      // R6: chapter_badge (y >= 170, độc lập theo từng beat để tl.seek() bất kỳ luôn chính xác 100%)
      const badgeText = String(beat.chapter_badge || params.chapter_badge || "").trim();
      if (badgeText) {{
        const cb = document.createElement("div");
        cb.className = "chapter-badge";
        cb.textContent = badgeText;
        chapterLayer.appendChild(cb);
        tl.set(cb, {{ autoAlpha: 1 }}, st);
        if (idx < DATA.beats.length - 1 || DATA.outro) {{
          tl.set(cb, {{ autoAlpha: 0 }}, st + dur);
        }}
      }}

      if (shotType === "kinetic_text") {{
        const wrap = document.createElement("div");
        wrap.className = "kt-wrap";

        // Nền lưới dot-grid kỹ thuật parallax cực chậm tạo chiều sâu
        const pGrid = document.createElement("div");
        pGrid.className = "tech-parallax-bg";
        wrap.appendChild(pGrid);
        tl.fromTo(pGrid, {{ x: -16, y: -10 }}, {{ x: 16, y: 10, duration: dur, ease: "none" }}, st);

        // Nền bo mạch/sơ đồ mờ (opacity 0.30-0.40) + scrim tối sau chữ (đặc biệt cho Hook 0-4s)
        const bgKey = String(params.bg_image || beat.image_file || "").trim();
        const bgSrc = bgKey ? (DATA.assets[bgKey] || "") : "";
        if (bgSrc) {{
          const bgImg = document.createElement("img");
          bgImg.className = "kt-bg-img";
          bgImg.src = bgSrc;
          const bgOpacity = Math.min(0.55, Math.max(0.15, Number(params.bg_opacity ?? {DEFAULT_HOOK_BG_OPACITY:.2f})));
          bgImg.style.opacity = String(bgOpacity);
          wrap.appendChild(bgImg);
          const scrim = document.createElement("div");
          scrim.className = "kt-scrim";
          wrap.appendChild(scrim);
          tl.fromTo(
            bgImg,
            {{ scale: 1.03, x: -20, y: -10 }},
            {{ scale: 1.18, x: 20, y: 10, duration: dur, ease: "none" }},
            st
          );
        }}

        const heroIconsRaw = Array.isArray(params.hero_icons) && params.hero_icons.length > 0
          ? params.hero_icons
          : (Array.isArray(beat.icons) ? beat.icons : []);
        const heroIcons = heroIconsRaw
          .map((id) => DATA.icons[String(id || "").trim().toLowerCase()])
          .filter(Boolean)
          .slice(0, 3);

        const phrases = Array.isArray(params.phrases) && params.phrases.length > 0
          ? params.phrases
          : [{{ kicker: params.kicker || "", big: params.big || "CLAUDE CODE + ALTIUM", sub: params.sub || "", accent: "#FFD400" }}];

        const pCount = phrases.length;
        const pDur = dur / pCount;

        phrases.forEach((ph, pi) => {{
          const pEl = document.createElement("div");
          pEl.className = "kt-phrase";
          const accent = themeAccent(ph.accent || (pi % 2 === 0 ? "#FFD400" : "#00E5FF"));
          const bigSize = Math.min(104, Math.max(84, Number(ph.font_size || (idx === 0 && pi === 0 ? 96 : 92))));

          const card = document.createElement("div");
          card.className = "kt-card";
          card.style.borderColor = accent;

          // V5.2/V6: Thanh hero_icons đồng bộ tuyệt đối theo theme (cấm nền tối cứng trên light_editorial)
          let heroHtml = "";
          if (heroIcons.length > 0 && pi === 0) {{
            const parts = [];
            heroIcons.forEach((ic, hi) => {{
              const bCol = themeAccent(ic.brand_color || accent, accent);
              const pillBg = isLightTheme ? "#F1F5F9" : "rgba(10,20,38,0.92)";
              const icoBg = isLightTheme ? "#E2E8F0" : (ic.bg_color || "#10203A");
              parts.push(
                `<div class="hero-badge" style="background:${{pillBg}};border-color:${{esc(bCol)}}">` +
                  `<div class="hero-badge-ico" style="background:${{esc(icoBg)}}"><img src="${{esc(ic.src)}}" alt="${{esc(ic.label)}}" /></div>` +
                  `<div class="hero-badge-lbl">${{esc(ic.label)}}</div>` +
                `</div>`
              );
              if (hi < heroIcons.length - 1) {{
                const linkStroke = isLightTheme ? "rgba(12,173,75,0.35)" : "rgba(0,229,255,0.35)";
                const pktFill = isLightTheme ? "#0CAD4B" : "#00E5FF";
                parts.push(
                  `<div class="hero-link">` +
                    `<svg viewBox="0 0 88 44">` +
                      `<line x1="6" y1="22" x2="82" y2="22" stroke="${{linkStroke}}" stroke-width="4" stroke-linecap="round"/>` +
                      `<circle class="hl-pkt" cx="14" cy="22" r="6" fill="${{pktFill}}"/>` +
                    `</svg>` +
                    `<span class="hero-link-sym">⇄</span>` +
                  `</div>`
                );
              }}
            }});
            heroHtml = `<div class="kt-hero-icons">${{parts.join("")}}</div>`;
          }}

          card.innerHTML =
            heroHtml +
            (ph.kicker ? `<div class="kt-kicker">${{esc(ph.kicker)}}</div>` : "") +
            `<div class="kt-big" style="color:${{accent}};font-size:${{bigSize}}px">${{esc(ph.big)}}</div>` +
            `<div class="kt-bar" style="background:linear-gradient(90deg,${{accent}},#00E5FF)"></div>` +
            (ph.sub ? `<div class="kt-sub">${{esc(ph.sub)}}</div>` : "");
          pEl.appendChild(card);
          wrap.appendChild(pEl);

          const pStart = st + pi * pDur;
          const barEl = card.querySelector(".kt-bar");
          const subEl = card.querySelector(".kt-sub");
          const kickEl = card.querySelector(".kt-kicker");
          const heroRow = card.querySelector(".kt-hero-icons");
          const hlPkts = card.querySelectorAll(".hl-pkt");

          if (heroRow) {{
            if (idx === 0 && pi === 0) {{
              // Frame 0 nhận diện ngay thương hiệu, bật nhẹ spring lên 1.0 trong 0.36s đầu
              tl.fromTo(heroRow, {{ scale: 0.88, opacity: 1 }}, {{ scale: 1.0, opacity: 1, duration: 0.36, ease: "back.out(1.6)" }}, pStart);
            }} else {{
              tl.fromTo(heroRow, {{ scale: 0.78, opacity: 0 }}, {{ scale: 1.0, opacity: 1, duration: 0.36, ease: "back.out(1.6)" }}, pStart + 0.04);
            }}
            hlPkts.forEach((pkt) => {{
              tl.fromTo(pkt,
                {{ attr: {{ cx: 12 }} }},
                {{ attr: {{ cx: 76 }}, duration: 0.52, yoyo: true, repeat: Math.max(2, Math.ceil(pDur / 0.52)), ease: "sine.inOut" }},
                pStart
              );
            }});
          }}

          // Scale giữ <= 1.04 (lề trái/phải luôn >= 82px >> 64px) + nối mượt Hook 1 -> Hook 2 (0 khung tối trống)
          const overlapSec = 0.14;
          if (idx === 0 && pi === 0) {{
            tl.set(pEl, {{ opacity: 1 }}, pStart);
            tl.fromTo(card,
              {{ scale: 0.93, y: 18 }},
              {{ scale: 1.04, y: -12, duration: pDur, ease: "none" }},
              pStart
            );
            tl.fromTo(barEl, {{ scaleX: 0.15 }}, {{ scaleX: 1.0, duration: pDur * 0.72, ease: "power2.out" }}, pStart);
            if (subEl) {{
              tl.fromTo(subEl, {{ opacity: 0.30, y: 20 }}, {{ opacity: 1, y: 0, duration: Math.min(0.50, pDur * 0.35), ease: "power2.out" }}, pStart + 0.16);
            }}
          }} else {{
            const fadeInStart = pi > 0 ? Math.max(st, pStart - overlapSec) : pStart;
            tl.fromTo(pEl, {{ opacity: 0 }}, {{ opacity: 1, duration: 0.18, ease: "power2.out" }}, fadeInStart);
            tl.fromTo(card,
              {{ scale: 0.92, y: 22 }},
              {{ scale: 1.04, y: -10, duration: pDur, ease: "none" }},
              fadeInStart
            );
            tl.fromTo(barEl, {{ scaleX: 0.08 }}, {{ scaleX: 1.0, duration: pDur * 0.72, ease: "power2.out" }}, pStart + 0.06);
            if (subEl) {{
              tl.fromTo(subEl, {{ opacity: 0.20, y: 18 }}, {{ opacity: 1, y: 0, duration: Math.min(0.42, pDur * 0.35), ease: "power2.out" }}, pStart + 0.12);
            }}
          }}
          if (kickEl) {{
            tl.fromTo(kickEl, {{ y: -6 }}, {{ y: 6, duration: pDur, ease: "none" }}, pStart);
          }}
          if (pi < pCount - 1) {{
            tl.to(pEl, {{ opacity: 0, duration: overlapSec, ease: "power1.inOut" }}, pStart + pDur - overlapSec);
          }}
        }});
        layer.appendChild(wrap);
      }} else if (shotType === "focus_zoom") {{
        const fzStage = document.createElement("div");
        fzStage.className = "fz-stage";
        const imgPath = DATA.assets[beat.image_file] || "";
        const imgW = Number(beat.img_width || 1200);
        const imgH = Number(beat.img_height || 800);
        const fb = Array.isArray(params.focus_box) && params.focus_box.length === 4
          ? params.focus_box.map(Number)
          : [0.15, 0.15, 0.70, 0.70];
        const [fx, fy, fw, fh] = fb;
        const accent = themeAccent(params.accent || "#FFD400");

        const stageW = 1080, stageH = 1008;
        const boxW = Math.max(0.12, fw) * imgW;
        const boxH = Math.max(0.12, fh) * imgH;
        const coverScale = Math.max(stageW / imgW, stageH / imgH);
        const fitBoxScale = Math.min((stageW * 0.84) / boxW, (stageH * 0.76) / boxH);

        // Bảo đảm luôn dư biên pan thực chất >= 16% để camera không bao giờ kẹt đứng yên tại (0,0)
        const startScale = Math.max(coverScale * 1.14, Math.min(fitBoxScale * 0.88, coverScale * 1.24));
        const midScale = Math.max(coverScale * 1.24, fitBoxScale);
        const endScale = midScale * 1.20;

        const cx = (fx + fw / 2) * imgW;
        const cy = (fy + fh / 2) * imgH;
        const panDir = (idx % 2 === 0) ? 1 : -1;

        function clampPos(targetCx, targetCy, sc) {{
          let tx = stageW / 2 - targetCx * sc;
          let ty = stageH / 2 - targetCy * sc + 20;
          if (imgW * sc >= stageW) {{
            tx = Math.min(0, Math.max(stageW - imgW * sc, tx));
          }} else {{
            tx = (stageW - imgW * sc) / 2;
          }}
          if (imgH * sc >= stageH) {{
            ty = Math.min(0, Math.max(stageH - imgH * sc, ty));
          }} else {{
            ty = (stageH - imgH * sc) / 2;
          }}
          return {{ x: tx, y: ty }};
        }}

        const panSpanX = Math.max(imgW * 0.09, boxW * 0.16) * panDir;
        const panSpanY = Math.max(imgH * 0.06, boxH * 0.10);
        const pStart = clampPos(cx - panSpanX, cy - panSpanY, startScale);
        const pMid = clampPos(cx, cy, midScale);
        const pEnd = clampPos(cx + panSpanX, cy + panSpanY, endScale);

        const cam = document.createElement("div");
        cam.className = "fz-camera";
        cam.style.width = imgW + "px";
        cam.style.height = imgH + "px";

        const imgEl = document.createElement("img");
        imgEl.src = imgPath;
        imgEl.style.width = imgW + "px";
        imgEl.style.height = imgH + "px";
        cam.appendChild(imgEl);

        const interaction = String(beat.interaction || params.interaction || "none").trim().toLowerCase();
        const interLabel = String(beat.interaction_label || params.interaction_label || "").trim();
        const calloutStyle = String(beat.callout_style || params.callout_style || "rect_zoom").trim().toLowerCase();

        const bx = fx * imgW, by = fy * imgH, bw = fw * imgW, bh = fh * imgH;
        const perim = 2 * (bw + bh);
        const strokeW = Math.max(4, Math.round(7 / Math.max(0.6, midScale)));
        const boxRx = Math.round(14 / Math.max(0.6, midScale));
        const svgNS = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(svgNS, "svg");
        svg.setAttribute("class", "fz-overlay-svg");
        svg.setAttribute("width", String(imgW));
        svg.setAttribute("height", String(imgH));
        svg.setAttribute("viewBox", `0 0 ${{imgW}} ${{imgH}}`);

        // V5.2 spotlight_pulse: Làm tối nhẹ vùng nền ngoài focus_box + quét viền sáng quanh vùng tiêu điểm
        if (interaction === "spotlight_pulse") {{
          const maskId = "spot_mask_" + idx;
          const defs = document.createElementNS(svgNS, "defs");
          const mask = document.createElementNS(svgNS, "mask");
          mask.setAttribute("id", maskId);
          const mBg = document.createElementNS(svgNS, "rect");
          mBg.setAttribute("x", "0");
          mBg.setAttribute("y", "0");
          mBg.setAttribute("width", String(imgW));
          mBg.setAttribute("height", String(imgH));
          mBg.setAttribute("fill", "#FFFFFF");
          const mHole = document.createElementNS(svgNS, "rect");
          mHole.setAttribute("x", String(bx));
          mHole.setAttribute("y", String(by));
          mHole.setAttribute("width", String(bw));
          mHole.setAttribute("height", String(bh));
          mHole.setAttribute("rx", String(boxRx));
          mHole.setAttribute("fill", "#000000");
          mask.appendChild(mBg);
          mask.appendChild(mHole);
          defs.appendChild(mask);
          svg.appendChild(defs);

          const dimRect = document.createElementNS(svgNS, "rect");
          dimRect.setAttribute("x", "0");
          dimRect.setAttribute("y", "0");
          dimRect.setAttribute("width", String(imgW));
          dimRect.setAttribute("height", String(imgH));
          dimRect.setAttribute("fill", isLightTheme ? "rgba(15, 23, 42, 0.14)" : "rgba(4, 10, 22, 0.26)");
          dimRect.setAttribute("mask", `url(#${{maskId}})`);
          dimRect.setAttribute("opacity", "0");
          svg.appendChild(dimRect);
          tl.to(dimRect, {{ attr: {{ opacity: 1 }}, duration: 0.36, ease: "power2.out" }}, st + 0.10);
        }}

        let rectEl = null;
        let arrowPathEl = null;

        if (calloutStyle === "rect_zoom") {{
          const rect = document.createElementNS(svgNS, "rect");
          rect.setAttribute("x", String(bx));
          rect.setAttribute("y", String(by));
          rect.setAttribute("width", String(bw));
          rect.setAttribute("height", String(bh));
          rect.setAttribute("rx", String(boxRx));
          rect.setAttribute("fill", interaction === "spotlight_pulse" ? "rgba(255, 212, 0, 0.04)" : "rgba(255, 212, 0, 0.08)");
          rect.setAttribute("stroke", accent);
          rect.setAttribute("stroke-width", String(strokeW));
          rect.setAttribute("stroke-dasharray", String(perim));
          rect.setAttribute("stroke-dashoffset", String(perim));
          svg.appendChild(rect);
          rectEl = rect;

          if (interaction === "spotlight_pulse") {{
            const pulseLen = Math.max(40, Math.round(perim * 0.24));
            const pulseRect = document.createElementNS(svgNS, "rect");
            pulseRect.setAttribute("x", String(bx));
            pulseRect.setAttribute("y", String(by));
            pulseRect.setAttribute("width", String(bw));
            pulseRect.setAttribute("height", String(bh));
            pulseRect.setAttribute("rx", String(boxRx));
            pulseRect.setAttribute("fill", "none");
            pulseRect.setAttribute("stroke", "#FFFFFF");
            pulseRect.setAttribute("stroke-width", String(Math.round(strokeW * 1.35)));
            pulseRect.setAttribute("stroke-linecap", "round");
            pulseRect.setAttribute("stroke-dasharray", `${{pulseLen}} ${{Math.max(40, Math.round(perim - pulseLen))}}`);
            pulseRect.setAttribute("stroke-dashoffset", String(perim));
            pulseRect.setAttribute("opacity", "0");
            svg.appendChild(pulseRect);
            tl.set(pulseRect, {{ attr: {{ opacity: 0.92 }} }}, st + 0.24);
            tl.fromTo(
              pulseRect,
              {{ attr: {{ "stroke-dashoffset": perim }} }},
              {{ attr: {{ "stroke-dashoffset": -perim }}, duration: Math.max(0.8, dur), ease: "none" }},
              st + 0.24
            );
          }}

          const ax1 = Math.max(20, bx - bw * 0.14);
          const ay1 = Math.max(20, by - bh * 0.22);
          const ax2 = bx + bw * 0.18;
          const ay2 = by;
          const arrowPath = document.createElementNS(svgNS, "path");
          arrowPath.setAttribute("d", `M ${{ax1}} ${{ay1}} Q ${{ax1}} ${{ay2 - 20}} ${{ax2}} ${{ay2}}`);
          arrowPath.setAttribute("fill", "none");
          arrowPath.setAttribute("stroke", accent);
          arrowPath.setAttribute("stroke-width", String(strokeW));
          arrowPath.setAttribute("stroke-linecap", "round");
          arrowPath.setAttribute("stroke-dasharray", "600");
          arrowPath.setAttribute("stroke-dashoffset", "600");
          svg.appendChild(arrowPath);
          arrowPathEl = arrowPath;
        }} else if (calloutStyle === "radar_ring") {{
          // V6 radar_ring: Vòng sáng tròn đồng tâm chỉ vị trí khu vực trên bo mạch
          const baseR = Math.max(36, Math.min(bw, bh) * 0.44);
          const coreRing = document.createElementNS(svgNS, "circle");
          coreRing.setAttribute("cx", String(cx));
          coreRing.setAttribute("cy", String(cy));
          coreRing.setAttribute("r", String(Math.round(baseR * 0.62)));
          coreRing.setAttribute("fill", isLightTheme ? "rgba(12,173,75,0.10)" : "rgba(0,229,255,0.10)");
          coreRing.setAttribute("stroke", accent);
          coreRing.setAttribute("stroke-width", String(strokeW));
          svg.appendChild(coreRing);

          for (let ri = 0; ri < 2; ri++) {{
            const wave = document.createElementNS(svgNS, "circle");
            wave.setAttribute("cx", String(cx));
            wave.setAttribute("cy", String(cy));
            wave.setAttribute("r", String(Math.round(baseR * 0.55)));
            wave.setAttribute("fill", "none");
            wave.setAttribute("stroke", accent);
            wave.setAttribute("stroke-width", String(Math.max(3, Math.round(strokeW * 0.85))));
            wave.setAttribute("opacity", "0");
            svg.appendChild(wave);
            const rDur = Math.min(1.15, Math.max(0.65, dur * 0.52));
            const rRep = Math.max(1, Math.ceil(dur / rDur));
            tl.fromTo(
              wave,
              {{ attr: {{ r: Math.round(baseR * 0.55) }}, opacity: 0.92 }},
              {{ attr: {{ r: Math.round(baseR * 1.48) }}, opacity: 0, duration: rDur, repeat: rRep, ease: "power2.out" }},
              st + 0.12 + ri * (rDur * 0.45)
            );
          }}
        }} else if (calloutStyle === "callout_pin") {{
          // V6 callout_pin: Chấm tròn định vị linh kiện (đường gập khúc & nhãn vẽ trên screen-space SVG)
          const pinHalo = document.createElementNS(svgNS, "circle");
          pinHalo.setAttribute("cx", String(cx));
          pinHalo.setAttribute("cy", String(cy));
          pinHalo.setAttribute("r", String(Math.max(18, Math.round(28 / Math.max(0.7, midScale)))));
          pinHalo.setAttribute("fill", "none");
          pinHalo.setAttribute("stroke", accent);
          pinHalo.setAttribute("stroke-width", String(Math.max(3, Math.round(strokeW * 0.85))));
          svg.appendChild(pinHalo);

          const pinDot = document.createElementNS(svgNS, "circle");
          pinDot.setAttribute("cx", String(cx));
          pinDot.setAttribute("cy", String(cy));
          pinDot.setAttribute("r", String(Math.max(10, Math.round(14 / Math.max(0.7, midScale)))));
          pinDot.setAttribute("fill", accent);
          pinDot.setAttribute("stroke", "#FFFFFF");
          pinDot.setAttribute("stroke-width", String(Math.max(2, Math.round(4 / Math.max(0.7, midScale)))));
          svg.appendChild(pinDot);

          tl.fromTo(
            pinHalo,
            {{ opacity: 0.9, attr: {{ r: Math.max(14, Math.round(20 / Math.max(0.7, midScale))) }} }},
            {{ opacity: 0.15, attr: {{ r: Math.max(32, Math.round(52 / Math.max(0.7, midScale))) }}, duration: 0.85, repeat: Math.max(1, Math.ceil(dur / 0.85)), ease: "power2.out" }},
            st + 0.12
          );
        }}

        cam.appendChild(svg);
        fzStage.appendChild(cam);

        const calloutTxt = params.callout || beat.kpi_badge || beat.overlay_title || "";

        // V6: Tính quỹ đạo camera theo từng callout_style
        let useStartScale = startScale, useMidScale = midScale, useEndScale = endScale;
        let usePStart = pStart, usePMid = pMid, usePEnd = pEnd;
        if (calloutStyle === "full_bleed_pan") {{
          useStartScale = coverScale * 1.12;
          useMidScale = coverScale * 1.18;
          useEndScale = coverScale * 1.24;
          const fbSpanX = imgW * 0.08 * panDir;
          const fbSpanY = imgH * 0.04;
          usePStart = clampPos(imgW * 0.5 - fbSpanX, imgH * 0.5 - fbSpanY, useStartScale);
          usePMid = clampPos(imgW * 0.5, imgH * 0.5, useMidScale);
          usePEnd = clampPos(imgW * 0.5 + fbSpanX, imgH * 0.5 + fbSpanY, useEndScale);
        }} else if (calloutStyle === "magnifier_loupe") {{
          // Giữ thấy toàn cảnh mượt + drift nhẹ, phóng 2x chi tiết trong vòng kính lúp tròn
          useStartScale = coverScale * 1.06;
          useMidScale = coverScale * 1.10;
          useEndScale = coverScale * 1.15;
          usePStart = clampPos(imgW * 0.5 - imgW * 0.03 * panDir, imgH * 0.5, useStartScale);
          usePMid = clampPos(imgW * 0.5, imgH * 0.5, useMidScale);
          usePEnd = clampPos(imgW * 0.5 + imgW * 0.03 * panDir, imgH * 0.5, useEndScale);

          const screenSvg = document.createElementNS(svgNS, "svg");
          screenSvg.setAttribute("class", "fz-screen-svg");
          screenSvg.setAttribute("viewBox", "0 0 1080 1005");

          const tgtScrX = Math.min(980, Math.max(100, usePMid.x + cx * useMidScale));
          const tgtScrY = Math.min(900, Math.max(120, usePMid.y + cy * useMidScale));
          const loupeD = 370;
          const loupeR = loupeD / 2;
          const loupeLeft = tgtScrX > 540 ? 64 : (1080 - 64 - loupeD);
          const loupeTop = tgtScrY > 520 ? 148 : (1005 - 64 - loupeD);
          const loupeCx = loupeLeft + loupeR;
          const loupeCy = loupeTop + loupeR;

          const connLine = document.createElementNS(svgNS, "line");
          connLine.setAttribute("x1", String(Math.round(tgtScrX)));
          connLine.setAttribute("y1", String(Math.round(tgtScrY)));
          connLine.setAttribute("x2", String(Math.round(loupeCx)));
          connLine.setAttribute("y2", String(Math.round(loupeCy)));
          connLine.setAttribute("stroke", accent);
          connLine.setAttribute("stroke-width", "5");
          connLine.setAttribute("stroke-dasharray", "12 8");
          screenSvg.appendChild(connLine);

          const tgtDot = document.createElementNS(svgNS, "circle");
          tgtDot.setAttribute("cx", String(Math.round(tgtScrX)));
          tgtDot.setAttribute("cy", String(Math.round(tgtScrY)));
          tgtDot.setAttribute("r", "12");
          tgtDot.setAttribute("fill", accent);
          tgtDot.setAttribute("stroke", "#FFFFFF");
          tgtDot.setAttribute("stroke-width", "4");
          screenSvg.appendChild(tgtDot);
          fzStage.appendChild(screenSvg);

          const loupe = document.createElement("div");
          loupe.className = "ml-loupe";
          loupe.style.left = loupeLeft + "px";
          loupe.style.top = loupeTop + "px";
          loupe.style.borderColor = accent;
          const loupeImg = document.createElement("img");
          loupeImg.src = imgPath;
          loupeImg.style.width = imgW + "px";
          loupeImg.style.height = imgH + "px";
          const loupeScale = Math.max(useMidScale * 2.0, (loupeD * 0.92) / Math.max(80, Math.min(boxW, boxH)));
          const lx = loupeR - cx * loupeScale;
          const ly = loupeR - cy * loupeScale;
          loupe.appendChild(loupeImg);
          fzStage.appendChild(loupe);

          tl.fromTo(
            loupeImg,
            {{ x: lx - 10 * panDir, y: ly - 6, scale: loupeScale * 0.96 }},
            {{ x: lx + 10 * panDir, y: ly + 6, scale: loupeScale * 1.06, duration: dur, ease: "none" }},
            st
          );
          tl.fromTo(
            loupe,
            {{ opacity: 0, scale: 0.72 }},
            {{ opacity: 1, scale: 1.0, duration: 0.36, ease: "back.out(1.4)" }},
            st + 0.14
          );
          tl.fromTo(screenSvg, {{ opacity: 0 }}, {{ opacity: 1, duration: 0.28 }}, st + 0.16);
        }} else if (calloutStyle === "callout_pin") {{
          // V6 callout_pin: Đường gập khúc 2 đoạn từ chấm linh kiện lên nhãn gọn (khóa y >= 268px)
          const screenSvg = document.createElementNS(svgNS, "svg");
          screenSvg.setAttribute("class", "fz-screen-svg");
          screenSvg.setAttribute("viewBox", "0 0 1080 1005");
          const pinX = Math.min(960, Math.max(120, pMid.x + cx * midScale));
          const pinY = Math.min(860, Math.max(160, pMid.y + cy * midScale));
          const labelTop = fy < 0.30 ? 860 : 48;
          const elbowY = fy < 0.30 ? Math.min(820, pinY + 95) : Math.max(128, pinY - 95);
          const elbowX = pinX > 540 ? Math.max(160, pinX - 110) : Math.min(920, pinX + 110);
          const leader = document.createElementNS(svgNS, "polyline");
          leader.setAttribute("points", `${{Math.round(pinX)}},${{Math.round(pinY)}} ${{Math.round(elbowX)}},${{Math.round(elbowY)}} ${{Math.round(elbowX)}},${{labelTop + 36}}`);
          leader.setAttribute("fill", "none");
          leader.setAttribute("stroke", accent);
          leader.setAttribute("stroke-width", "5");
          leader.setAttribute("stroke-linecap", "round");
          leader.setAttribute("stroke-linejoin", "round");
          leader.setAttribute("stroke-dasharray", "800");
          leader.setAttribute("stroke-dashoffset", "800");
          screenSvg.appendChild(leader);
          fzStage.appendChild(screenSvg);
          tl.to(leader, {{ attr: {{ "stroke-dashoffset": 0 }}, duration: Math.min(0.45, dur * 0.28), ease: "power2.out" }}, st + 0.18);
        }}

        // V5.2/V6 terminal_toast & nhãn Callout (khóa cứng y >= 260px trên màn hình <=> top >= 28px trong #content-stage)
        if (interaction === "terminal_toast") {{
          const toastTxt = interLabel || calloutTxt || "STATUS: OK";
          const toast = document.createElement("div");
          toast.className = "hud-toast" + (fy >= 0.45 ? " top-dock" : "");
          toast.style.borderColor = accent;
          toast.innerHTML =
            `<div class="hud-toast-row">` +
              `<div class="hud-toast-dot" style="background:${{accent}};box-shadow:0 0 12px ${{accent}}"></div>` +
              `<div class="hud-toast-prompt" style="color:${{accent}}">$_</div>` +
              `<div class="hud-toast-txt">${{esc(toastTxt)}}</div>` +
            `</div>` +
            `<div class="hud-toast-track"><div class="hud-toast-fill"></div></div>`;
          fzStage.appendChild(toast);
          const txtEl = toast.querySelector(".hud-toast-txt");
          const fillEl = toast.querySelector(".hud-toast-fill");
          const ySlide = fy >= 0.45 ? -26 : 26;
          tl.fromTo(toast, {{ opacity: 0, y: ySlide }}, {{ opacity: 1, y: 0, duration: 0.28, ease: "power3.out" }}, st + 0.12);
          tl.fromTo(txtEl,
            {{ clipPath: "inset(0 100% 0 0)" }},
            {{ clipPath: "inset(0 0% 0 0)", duration: Math.min(0.68, dur * 0.42), ease: "steps(24)" }},
            st + 0.22
          );
          tl.fromTo(fillEl,
            {{ width: "6%" }},
            {{ width: "100%", duration: Math.max(0.55, dur * 0.72), ease: "power1.inOut" }},
            st + 0.20
          );
        }} else if (calloutTxt) {{
          const co = document.createElement("div");
          const styleClsMap = {{
            callout_pin: "cp-label",
            magnifier_loupe: "ml-label",
            radar_ring: "rr-label",
            full_bleed_pan: "fbp-label",
            rect_zoom: "fz-callout"
          }};
          co.className = styleClsMap[calloutStyle] || "fz-callout";
          co.style.borderColor = accent;
          co.style.left = "64px";
          if (fy < 0.28) {{
            co.style.top = "auto";
            co.style.bottom = "32px";
          }} else {{
            // #content-stage top=240px -> top=30px => y=270px >= 260px (an toàn tuyệt đối dưới Logo R6)
            co.style.top = "30px";
          }}
          co.innerHTML = `<div class="fz-callout-dot" style="background:${{accent}}"></div><div class="fz-callout-txt">${{esc(calloutTxt)}}</div>`;
          fzStage.appendChild(co);
          const yOff = fy < 0.28 ? 26 : -20;
          tl.fromTo(co, {{ opacity: 0, y: yOff, scale: 0.90 }}, {{ opacity: 1, y: 0, scale: 1.0, duration: 0.34, ease: "back.out(1.5)" }}, st + 0.16);
        }}

        // V5.2 cursor_click: Con trỏ vector di chuyển mượt tới tâm focus_box -> nhấn click tạo vòng gợn sáng
        if (interaction === "cursor_click") {{
          const targetX = Math.min(920, Math.max(160, usePMid.x + cx * useMidScale));
          const targetY = Math.min(820, Math.max(180, usePMid.y + cy * useMidScale));
          const startX = Math.min(1010, targetX + 240);
          const startY = Math.min(930, targetY + 210);

          const cWrap = document.createElement("div");
          cWrap.className = "ic-cursor-wrap";
          cWrap.innerHTML =
            `<div class="ic-ripple ic-rip-1" style="border-color:${{accent}}"></div>` +
            `<div class="ic-ripple ic-rip-2" style="border-color:#00E5FF"></div>` +
            `<svg class="ic-cursor-svg" viewBox="0 0 48 48">` +
              `<path d="M8 6 L8 38 L16.5 30.5 L23 43 L28.5 40.2 L22 27.8 L34 27.8 Z" fill="#FFFFFF" stroke="#070D19" stroke-width="3.2" stroke-linejoin="round"/>` +
            `</svg>`;
          fzStage.appendChild(cWrap);

          const cSvg = cWrap.querySelector(".ic-cursor-svg");
          const rip1 = cWrap.querySelector(".ic-rip-1");
          const rip2 = cWrap.querySelector(".ic-rip-2");
          const moveDur = Math.min(0.55, dur * 0.34);
          const clickT = st + 0.12 + moveDur + 0.08;

          tl.fromTo(cWrap,
            {{ x: startX, y: startY, opacity: 0 }},
            {{ x: targetX, y: targetY, opacity: 1, duration: moveDur, ease: "power2.inOut" }},
            st + 0.12
          );
          tl.to(cSvg, {{ scale: 0.80, duration: 0.08, ease: "power2.in" }}, clickT);
          tl.to(cSvg, {{ scale: 1.0, duration: 0.14, ease: "back.out(2.0)" }}, clickT + 0.08);
          tl.fromTo(rip1,
            {{ scale: 0.18, opacity: 0.96 }},
            {{ scale: 2.35, opacity: 0, duration: 0.54, ease: "power2.out" }},
            clickT + 0.04
          );
          tl.fromTo(rip2,
            {{ scale: 0.18, opacity: 0.85 }},
            {{ scale: 2.85, opacity: 0, duration: 0.62, ease: "power2.out" }},
            clickT + 0.16
          );
        }}

        const phaseA = dur * 0.45;
        tl.fromTo(cam,
          {{ x: usePStart.x, y: usePStart.y, scale: useStartScale }},
          {{ x: usePMid.x, y: usePMid.y, scale: useMidScale, duration: phaseA, ease: "power2.out" }},
          st
        );
        tl.to(cam,
          {{ x: usePEnd.x, y: usePEnd.y, scale: useEndScale, duration: dur - phaseA, ease: "none" }},
          st + phaseA
        );
        if (rectEl) {{
          tl.to(rectEl, {{ attr: {{ "stroke-dashoffset": 0 }}, duration: Math.min(0.55, dur * 0.30), ease: "power2.out" }}, st + dur * 0.22);
        }}
        if (arrowPathEl && interaction !== "cursor_click") {{
          tl.to(arrowPathEl, {{ attr: {{ "stroke-dashoffset": 0 }}, duration: Math.min(0.45, dur * 0.25), ease: "power2.out" }}, st + dur * 0.44);
        }}

        layer.appendChild(fzStage);
      }} else if (shotType === "diagram_build") {{
        const wrap = document.createElement("div");
        wrap.className = "dg-wrap";

        // Nền lưới kỹ thuật parallax cực chậm tạo chiều sâu
        const dgGrid = document.createElement("div");
        dgGrid.className = "tech-parallax-bg";
        wrap.appendChild(dgGrid);
        tl.fromTo(dgGrid, {{ x: -14, y: -12 }}, {{ x: 14, y: 12, duration: dur, ease: "none" }}, st);

        const titleEl = document.createElement("div");
        titleEl.className = "dg-title";
        titleEl.textContent = params.title || "SƠ ĐỒ KIẾN TRÚC";
        wrap.appendChild(titleEl);

        const viewport = document.createElement("div");
        viewport.className = "dg-viewport";
        viewport.style.zIndex = "5";
        const camBox = document.createElement("div");
        camBox.className = "dg-camera";
        viewport.appendChild(camBox);
        const svgNS = "http://www.w3.org/2000/svg";
        const svg = document.createElementNS(svgNS, "svg");
        svg.setAttribute("class", "dg-svg");
        svg.setAttribute("viewBox", "0 0 1000 860");
        camBox.appendChild(svg);

        const nodes = Array.isArray(params.nodes) && params.nodes.length > 0
          ? params.nodes
          : [
              {{ title: "CLAUDE CODE", subtitle: "AI Agent lập kế hoạch & gửi lệnh", color: "#FFD400" }},
              {{ title: "EDA-AGENT SERVER", subtitle: "Cầu nối giao thức MCP mã nguồn mở", color: "#00E5FF" }},
              {{ title: "ALTIUM DESIGNER", subtitle: "Thực thi vẽ nguyên lý & layout PCB", color: "#22E58B" }}
            ];
        const beatIcons = Array.isArray(beat.icons) ? beat.icons : [];
        const edges = Array.isArray(params.edges) ? params.edges : [];
        const footerText = String(params.footer || "").trim();

        const n = nodes.length;
        const hasFooter = footerText.length > 0;
        const availH = hasFooter ? 744 : 832;
        const nodeH = n <= 3 ? 156 : 132;
        const gap = n <= 3 ? 108 : 64;
        const totalH = n * nodeH + (n - 1) * gap;
        const topStart = Math.max(10, Math.round((availH - totalH) / 2));

        const totalSteps = n + (hasFooter ? 1 : 0);
        // Phân bổ nhịp xuất hiện đều tới ~80% thời lượng để sơ đồ sống động trọn beat (tránh đứng mềm R1b cuối beat)
        const stepInterval = Math.min(1.02, (dur * 0.78) / Math.max(1, totalSteps));

        tl.fromTo(titleEl, {{ opacity: 0, y: -14 }}, {{ opacity: 1, y: 0, duration: 0.24, ease: "power2.out" }}, st);

        // Camera follow giữ scale <= 1.04 (lề DOM >= 80px >> 40px), chuyển động đều không chựng cuối beat
        tl.fromTo(
          camBox,
          {{ scale: 1.04, y: 24 }},
          {{ scale: 1.02, y: -16, duration: dur * 0.56, ease: "none" }},
          st
        );
        tl.to(
          camBox,
          {{ scale: 0.99, y: 12, duration: dur * 0.44, ease: "none" }},
          st + dur * 0.56
        );

        nodes.forEach((nd, ni) => {{
          const col = themeAccent(nd.color || ["#FFD400", "#00E5FF", "#22E58B", "#FF7043"][ni % 4]);
          const yPos = topStart + ni * (nodeH + gap);
          const box = document.createElement("div");
          box.className = "dg-node";
          box.style.top = yPos + "px";
          box.style.height = nodeH + "px";
          box.style.borderColor = col;

          // V5.2/V6: Gắn icon riêng cho từng node từ catalog.json, nền luôn đồng bộ theo theme
          const rawIconId = String(nd.icon || beatIcons[ni] || "").trim().toLowerCase();
          const iconMeta = rawIconId ? DATA.icons[rawIconId] : null;
          const dgIconBg = isLightTheme ? "#EFF6FF" : (iconMeta && iconMeta.bg_color ? iconMeta.bg_color : "#0B1B30");
          const iconHtml = iconMeta
            ? `<div class="dg-node-icon" style="background:${{esc(dgIconBg)}};border-color:${{esc(col)}}"><img src="${{esc(iconMeta.src)}}" alt="${{esc(iconMeta.label)}}" /></div>`
            : "";

          box.innerHTML =
            iconHtml +
            `<div class="dg-node-body">` +
              `<div class="dg-node-title">${{esc(nd.title)}}</div>` +
              (nd.subtitle ? `<div class="dg-node-sub">${{esc(nd.subtitle)}}</div>` : "") +
            `</div>`;
          camBox.appendChild(box);

          const tNode = st + ni * stepInterval;
          if (ni === 0) {{
            tl.fromTo(box,
              {{ opacity: 0.30, scale: 0.90, y: 16 }},
              {{ opacity: 1, scale: 1.0, y: 0, duration: 0.42, ease: "back.out(1.4)" }},
              tNode
            );
          }} else {{
            tl.set(box, {{ opacity: 0.20, scale: 0.94, y: 0 }}, st);
            tl.to(box,
              {{ opacity: 1, scale: 1.02, y: 0, duration: 0.38, ease: "back.out(1.5)" }},
              tNode
            );
            tl.to(box, {{ scale: 1.0, duration: 0.22 }}, tNode + 0.38);
          }}
          // Nhịp sáng tuần tự khi luồng dữ liệu chạy qua từng khối ở nửa sau beat
          const tFlow = st + dur * 0.68 + ni * Math.min(0.32, (dur * 0.28) / Math.max(1, n));
          if (tFlow + 0.34 < st + dur) {{
            tl.to(box, {{
              scale: 1.025,
              boxShadow: `0 0 36px ${{col}}`,
              duration: 0.18,
              yoyo: true,
              repeat: 1,
              ease: "sine.inOut"
            }}, tFlow);
          }}

          if (ni < n - 1) {{
            const y1 = yPos + nodeH + 4;
            const y2 = yPos + nodeH + gap - 8;
            const lineLen = Math.max(20, y2 - y1);

            // Rãnh nối nền + tia sáng chính
            const rail = document.createElementNS(svgNS, "line");
            rail.setAttribute("x1", "500");
            rail.setAttribute("y1", String(y1));
            rail.setAttribute("x2", "500");
            rail.setAttribute("y2", String(y2));
            rail.setAttribute("stroke", "rgba(0, 229, 255, 0.22)");
            rail.setAttribute("stroke-width", "8");
            rail.setAttribute("stroke-linecap", "round");
            svg.appendChild(rail);

            const path = document.createElementNS(svgNS, "line");
            path.setAttribute("x1", "500");
            path.setAttribute("y1", String(y1));
            path.setAttribute("x2", "500");
            path.setAttribute("y2", String(y2));
            path.setAttribute("stroke", col);
            path.setAttribute("stroke-width", "6");
            path.setAttribute("stroke-linecap", "round");
            path.setAttribute("stroke-dasharray", String(lineLen));
            path.setAttribute("stroke-dashoffset", String(lineLen));
            svg.appendChild(path);

            // V5.2: Hiệu ứng xung dữ liệu phát sáng (animated glowing packet) chạy liên tục dọc đường nối
            const pktHalo = document.createElementNS(svgNS, "circle");
            pktHalo.setAttribute("cx", "500");
            pktHalo.setAttribute("cy", String(y1));
            pktHalo.setAttribute("r", "18");
            pktHalo.setAttribute("fill", col);
            pktHalo.setAttribute("opacity", "0");
            svg.appendChild(pktHalo);

            const pktCore = document.createElementNS(svgNS, "circle");
            pktCore.setAttribute("cx", "500");
            pktCore.setAttribute("cy", String(y1));
            pktCore.setAttribute("r", "9");
            pktCore.setAttribute("fill", "#FFFFFF");
            pktCore.setAttribute("opacity", "0");
            svg.appendChild(pktCore);

            const pktTrail = document.createElementNS(svgNS, "line");
            pktTrail.setAttribute("x1", "500");
            pktTrail.setAttribute("y1", String(y1));
            pktTrail.setAttribute("x2", "500");
            pktTrail.setAttribute("y2", String(y2));
            pktTrail.setAttribute("stroke", "#FFFFFF");
            pktTrail.setAttribute("stroke-width", "6");
            pktTrail.setAttribute("stroke-linecap", "round");
            pktTrail.setAttribute("stroke-dasharray", `26 ${{Math.max(40, lineLen + 20)}}`);
            pktTrail.setAttribute("stroke-dashoffset", "26");
            pktTrail.setAttribute("opacity", "0");
            svg.appendChild(pktTrail);

            const tEdge = tNode + Math.min(0.35, stepInterval * 0.42);
            const pktDur = 0.54;
            const pktReps = Math.max(1, Math.ceil(dur / pktDur));
            tl.to(path, {{ attr: {{ "stroke-dashoffset": 0 }}, duration: 0.36, ease: "power2.out" }}, tEdge);
            tl.set(pktHalo, {{ opacity: 0.38 }}, tEdge + 0.08);
            tl.set(pktCore, {{ opacity: 1 }}, tEdge + 0.08);
            tl.set(pktTrail, {{ opacity: 0.72 }}, tEdge + 0.08);
            tl.fromTo(pktHalo,
              {{ attr: {{ cy: y1 }} }},
              {{ attr: {{ cy: y2 }}, duration: pktDur, repeat: pktReps, ease: "none" }},
              tEdge + 0.08
            );
            tl.fromTo(pktCore,
              {{ attr: {{ cy: y1 }} }},
              {{ attr: {{ cy: y2 }}, duration: pktDur, repeat: pktReps, ease: "none" }},
              tEdge + 0.08
            );
            tl.fromTo(pktTrail,
              {{ attr: {{ "stroke-dashoffset": 26 }} }},
              {{ attr: {{ "stroke-dashoffset": -(lineLen + 26) }}, duration: pktDur, repeat: pktReps, ease: "none" }},
              tEdge + 0.08
            );

            const edgeObj = edges[ni];
            if (edgeObj && edgeObj.label) {{
              const lbl = document.createElement("div");
              lbl.className = "dg-edge-lbl";
              lbl.style.top = Math.round((y1 + y2) / 2 - 26) + "px";
              lbl.style.border = `2px solid ${{col}}`;
              lbl.style.color = col;
              lbl.textContent = edgeObj.label;
              camBox.appendChild(lbl);
              tl.to(lbl, {{ opacity: 1, x: 8, duration: 0.30 }}, tEdge + 0.12);
            }}
          }}
        }});

        if (hasFooter) {{
          const footEl = document.createElement("div");
          footEl.className = "dg-footer";
          footEl.textContent = footerText;
          camBox.appendChild(footEl);
          const tFoot = st + n * stepInterval;
          tl.fromTo(
            footEl,
            {{ opacity: 0, y: 24, scale: 0.94 }},
            {{ opacity: 1, y: 0, scale: 1.0, duration: 0.40, ease: "back.out(1.4)" }},
            tFoot
          );
        }}

        wrap.appendChild(viewport);
        layer.appendChild(wrap);
      }} else if (shotType === "split_compare") {{
        const wrap = document.createElement("div");
        wrap.className = "sc-wrap";

        const topPanel = document.createElement("div");
        topPanel.className = "sc-panel";
        const imgTop = document.createElement("img");
        imgTop.src = DATA.assets[beat.image_file] || "";
        if (params.object_position_top) {{
          imgTop.style.objectPosition = params.object_position_top;
        }}
        const bTop = document.createElement("div");
        bTop.className = "sc-badge top";
        bTop.textContent = params.label_top || beat.label_top || "TRƯỚC";
        const scanTop = document.createElement("div");
        scanTop.className = "sc-scanbar";
        topPanel.append(imgTop, bTop, scanTop);

        const divBar = document.createElement("div");
        divBar.className = "sc-divider";
        divBar.innerHTML = `<div class="sc-divider-line"></div>`;

        const botPanel = document.createElement("div");
        botPanel.className = "sc-panel";
        const imgBot = document.createElement("img");
        imgBot.src = DATA.assets[beat.image_file_2 || params.image_file_2] || DATA.assets[beat.image_file] || "";
        if (params.object_position_bottom) {{
          imgBot.style.objectPosition = params.object_position_bottom;
        }}
        const bBot = document.createElement("div");
        bBot.className = "sc-badge bottom";
        bBot.textContent = params.label_bottom || beat.label_bottom || "SAU";
        const scanBot = document.createElement("div");
        scanBot.className = "sc-scanbar";
        botPanel.append(imgBot, bBot, scanBot);

        wrap.append(topPanel, divBar, botPanel);
        layer.appendChild(wrap);

        const isTopAnchor = Boolean(params.object_position_top || params.object_position_bottom);
        if (isTopAnchor) {{
          imgTop.style.transformOrigin = "18% 12%";
          imgBot.style.transformOrigin = "18% 12%";
          tl.fromTo(imgTop, {{ scale: 1.04, x: 0, y: 0 }}, {{ scale: 1.48, x: -72, y: -18, duration: dur, ease: "none" }}, st);
          tl.fromTo(imgBot, {{ scale: 1.44, x: -64, y: -16 }}, {{ scale: 1.04, x: 0, y: 0, duration: dur, ease: "none" }}, st);
        }} else {{
          tl.fromTo(imgTop, {{ scale: 1.10, x: -58, y: -12 }}, {{ scale: 1.34, x: 58, y: 12, duration: dur, ease: "none" }}, st);
          tl.fromTo(imgBot, {{ scale: 1.34, x: 58, y: 12 }}, {{ scale: 1.10, x: -58, y: -12, duration: dur, ease: "none" }}, st);
        }}
        tl.fromTo(bTop, {{ opacity: 0.9, x: -16 }}, {{ opacity: 1, x: 0, duration: 0.22, ease: "power2.out" }}, st);
        tl.fromTo(scanTop, {{ x: 0 }}, {{ x: 1260, duration: dur * 0.65, ease: "power1.inOut" }}, st + 0.12);

        const botReveal = Math.min(0.28, dur * 0.14);
        tl.fromTo(botPanel,
          {{ clipPath: "inset(0 100% 0 0)" }},
          {{ clipPath: "inset(0 0% 0 0)", duration: 0.56, ease: "power3.out" }},
          st + botReveal
        );
        tl.fromTo(bBot, {{ opacity: 0, x: -24 }}, {{ opacity: 1, x: 0, duration: 0.24, ease: "back.out(1.5)" }}, st + botReveal + 0.28);
        tl.fromTo(scanBot, {{ x: 0 }}, {{ x: 1260, duration: dur * 0.68, ease: "power1.inOut" }}, st + botReveal + 0.35);
      }} else if (shotType === "counter_card") {{
        const wrap = document.createElement("div");
        wrap.className = "cc-wrap";
        const titleEl = document.createElement("div");
        titleEl.className = "cc-title";
        titleEl.textContent = params.title || beat.kpi_title || "KẾT QUẢ KIỂM CHỨNG";
        wrap.appendChild(titleEl);

        const listEl = document.createElement("div");
        listEl.className = "cc-list";
        const items = Array.isArray(params.items) && params.items.length > 0
          ? params.items
          : (Array.isArray(beat.kpi_items) ? beat.kpi_items : [{{ value: 100, label: "HOÀN TẤT", suffix: "%" }}]);
        const palette = ["#FFD400", "#00E5FF", "#22E58B"];

        const holdSec = Math.min(1.10, Math.max(0.55, dur * 0.34));
        const activeDur = Math.max(0.95, dur - holdSec);

        tl.fromTo(titleEl, {{ opacity: 0, y: -20 }}, {{ opacity: 1, y: 0, duration: 0.26 }}, st);
        tl.fromTo(listEl, {{ scale: 0.94, y: 20 }}, {{ scale: 1.02, y: 0, duration: activeDur, ease: "none" }}, st);

        const stagger = Math.min(0.48, activeDur / Math.max(1, items.length * 1.25));

        const beatWords = Array.isArray(beat.words) ? beat.words : [];
        const beatAbsStart = Number(beat.start_time || 0);
        const directThresh = Number(DATA.counterDirectThreshold || 20);

        items.slice(0, 3).forEach((it, ii) => {{
          const col = themeAccent(it.color || palette[ii % palette.length]);
          const rawVal = String(it.value ?? "0").trim();
          const numTarget = parseFloat(rawVal.replace(/[^0-9.]/g, "")) || 0;
          const suffix = String(it.suffix ?? rawVal.replace(/[0-9.,]/g, ""));
          const hasDecimal = rawVal.includes(".");
          const fmtFinal = (hasDecimal ? String(numTarget) : String(Math.round(numTarget))) + suffix;
          const isDirectShow = numTarget < directThresh;

          const card = document.createElement("div");
          card.className = "cc-card";
          card.style.borderColor = col;
          card.innerHTML =
            `<div class="cc-row">` +
              `<div class="cc-val" style="color:${{col}}">${{isDirectShow ? esc(fmtFinal) : ("0" + esc(suffix))}}</div>` +
              `<div class="cc-lbl">${{esc(it.label || "")}}</div>` +
            `</div>` +
            `<div class="cc-bar-track"><div class="cc-bar-fill" style="background:${{col}}"></div></div>`;
          listEl.appendChild(card);

          const valEl = card.querySelector(".cc-val");
          const barEl = card.querySelector(".cc-bar-fill");
          const tCard = st + ii * stagger;

          tl.fromTo(card,
            {{ opacity: 0, scale: 0.78, y: 34 }},
            {{ opacity: 1, scale: 1.0, y: 0, duration: 0.30, ease: "back.out(1.5)" }},
            tCard
          );

          if (isDirectShow) {{
            // V6.1 R7: Số < 20 hiện thẳng không chạy đếm
            tl.set(valEl, {{ textContent: fmtFinal }}, tCard);
            tl.fromTo(barEl, {{ width: "12%" }}, {{ width: "94%", duration: Math.min(0.45, dur * 0.38), ease: "power2.out" }}, tCard + 0.04);
          }} else {{
            // V6.1 R7: Số >= 20 chạy đếm XONG TRƯỚC khi giọng đọc chạm tới con số đó
            let targetReachRel = null;
            if (it.target_reach_sec !== undefined && it.target_reach_sec !== null) {{
              targetReachRel = Number(it.target_reach_sec);
            }} else if (params.target_reach_sec !== undefined && params.target_reach_sec !== null) {{
              targetReachRel = Number(params.target_reach_sec);
            }} else if (beatWords.length > 0) {{
              const numStr = String(Math.round(numTarget));
              for (const w of beatWords) {{
                const wt = String(w.word || "");
                if (wt.includes(numStr) || /[0-9]/.test(wt)) {{
                  const rel = Number(w.start || 0) - beatAbsStart;
                  if (rel > 0.25) {{
                    targetReachRel = rel;
                    break;
                  }}
                }}
              }}
            }}
            const maxAllowedDur = Math.max(0.28, Math.min(0.75, activeDur * 0.55));
            const finishOffset = targetReachRel !== null
              ? Math.max(0.26, Math.min(activeDur * 0.85, targetReachRel - 0.08 - (ii * stagger)))
              : maxAllowedDur;
            const cDur = Math.max(0.24, finishOffset);
            const proxy = {{ v: 0 }};
            tl.to(proxy, {{
              v: numTarget,
              duration: cDur,
              ease: "power2.out",
              onUpdate: () => {{
                valEl.textContent = (hasDecimal ? proxy.v.toFixed(1) : String(Math.round(proxy.v))) + suffix;
              }},
              onComplete: () => {{
                valEl.textContent = fmtFinal;
              }}
            }}, tCard + 0.04);
            tl.fromTo(barEl, {{ width: "4%" }}, {{ width: "94%", duration: cDur, ease: "power2.out" }}, tCard + 0.04);
          }}
        }});

        wrap.appendChild(listEl);
        layer.appendChild(wrap);
      }} else if (shotType === "stage_morph") {{
        // V6.1 SHOT 8: STAGE MORPH (Sân khấu vô cực 6-12s không cắt slide)
        const wrap = document.createElement("div");
        wrap.className = "sm-wrap";
        const smGrid = document.createElement("div");
        smGrid.className = "tech-parallax-bg";
        wrap.appendChild(smGrid);
        tl.fromTo(smGrid, {{ x: -24, y: -14 }}, {{ x: 24, y: 14, duration: dur, ease: "none" }}, st);

        const svgNS = "http://www.w3.org/2000/svg";
        const smSvg = document.createElementNS(svgNS, "svg");
        smSvg.setAttribute("class", "sm-svg");
        smSvg.setAttribute("viewBox", "0 0 1080 1008");
        wrap.appendChild(smSvg);

        const accent = themeAccent(params.accent || "#0CAD4B", "#0CAD4B");
        const cyanCol = themeAccent("#00E5FF", "#00E5FF");
        const goldCol = themeAccent("#FFD400", "#FFD400");

        if (params.title) {{
          const tEl = document.createElement("div");
          tEl.className = "sm-title";
          tEl.textContent = params.title;
          wrap.appendChild(tEl);
          tl.fromTo(tEl, {{ opacity: 0, y: -16 }}, {{ opacity: 1, y: 0, duration: 0.30, ease: "power2.out" }}, st);
        }}

        // 1. Chủ thể SVG trung tâm cố định (chip / PCB / GaN / tụ)
        const centerObj = (params.center_object && typeof params.center_object === "object") ? params.center_object : {{}};
        const centerKind = String(centerObj.kind || "pcb_board").toLowerCase();
        const centerCol = themeAccent(centerObj.color || accent, accent);
        const centerBox = document.createElement("div");
        centerBox.className = "sm-center-stage";

        let centerSvgInner = "";
        if (centerKind === "gan_chip" || centerKind === "ic_package") {{
          centerSvgInner =
            `<svg class="sm-center-svg" viewBox="0 0 220 220">` +
              `<rect x="52" y="52" width="116" height="116" rx="18" fill="${{isLightTheme ? "#FFFFFF" : "#102442"}}" stroke="${{centerCol}}" stroke-width="6"/>` +
              `<rect x="76" y="76" width="68" height="68" rx="10" fill="${{isLightTheme ? "#ECFDF5" : "rgba(12,173,75,0.22)"}}" stroke="${{cyanCol}}" stroke-width="3.5"/>` +
              `<circle cx="72" cy="72" r="5" fill="${{goldCol}}"/>` +
              `<g stroke="${{cyanCol}}" stroke-width="6" stroke-linecap="round">` +
                `<line x1="78" y1="22" x2="78" y2="50"/><line x1="110" y1="22" x2="110" y2="50"/><line x1="142" y1="22" x2="142" y2="50"/>` +
                `<line x1="78" y1="170" x2="78" y2="198"/><line x1="110" y1="170" x2="110" y2="198"/><line x1="142" y1="170" x2="142" y2="198"/>` +
                `<line x1="22" y1="78" x2="50" y2="78"/><line x1="22" y1="110" x2="50" y2="110"/><line x1="22" y1="142" x2="50" y2="142"/>` +
                `<line x1="170" y1="78" x2="198" y2="78"/><line x1="170" y1="110" x2="198" y2="110"/><line x1="170" y1="142" x2="198" y2="142"/>` +
              `</g>` +
              `<text x="110" y="118" text-anchor="middle" fill="${{isLightTheme ? "#0F172A" : "#FFFFFF"}}" font-size="28" font-weight="900">GaN</text>` +
            `</svg>`;
        }} else {{
          centerSvgInner =
            `<svg class="sm-center-svg" viewBox="0 0 220 220">` +
              `<rect x="28" y="36" width="164" height="148" rx="20" fill="${{isLightTheme ? "#ECFDF5" : "#0D2B24"}}" stroke="${{centerCol}}" stroke-width="6"/>` +
              `<rect x="76" y="76" width="68" height="68" rx="10" fill="${{isLightTheme ? "#FFFFFF" : "#102442"}}" stroke="${{cyanCol}}" stroke-width="4"/>` +
              `<path d="M44 74 H74 M44 110 H74 M44 146 H74 M146 74 H176 M146 110 H176 M146 146 H176 M110 50 V74 M110 146 V170" stroke="${{goldCol}}" stroke-width="4.5" stroke-linecap="round"/>` +
              `<circle cx="44" cy="74" r="5" fill="${{goldCol}}"/><circle cx="176" cy="74" r="5" fill="${{goldCol}}"/>` +
              `<circle cx="44" cy="146" r="5" fill="${{goldCol}}"/><circle cx="176" cy="146" r="5" fill="${{goldCol}}"/>` +
              `<circle cx="110" cy="110" r="14" fill="${{centerCol}}"/>` +
            `</svg>`;
        }}
        centerBox.innerHTML =
          centerSvgInner +
          `<div class="sm-center-lbl">${{esc(centerObj.label || "BO MẠCH PCB")}}</div>`;
        wrap.appendChild(centerBox);

        tl.fromTo(centerBox, {{ scale: 0.86, opacity: 0.25 }}, {{ scale: 1.0, opacity: 1, duration: 0.42, ease: "back.out(1.4)" }}, st);
        tl.to(centerBox, {{ y: -12, scale: 1.04, duration: dur * 0.48, yoyo: true, repeat: 1, ease: "sine.inOut" }}, st + 0.42);

        // 2. Đường cong Bezier tự vẽ nối tới 3-5 node vệ tinh (tọa độ khóa lề >= 64px)
        const branches = Array.isArray(params.bezier_branches) && params.bezier_branches.length > 0
          ? params.bezier_branches.slice(0, 5)
          : [
              {{ label: "Lớp đồng 2oz", color: "#FFD400" }},
              {{ label: "Via tản nhiệt", color: "#00E5FF" }},
              {{ label: "Mạch lọc nhiễu", color: "#22E58B" }}
            ];
        const slotCoords = [
          {{ side: "left", x: 76, y: 170, anchorX: 256, anchorY: 224, ctrlX: 340, ctrlY: 290 }},
          {{ side: "right", right: 76, y: 170, anchorX: 824, anchorY: 224, ctrlX: 740, ctrlY: 290 }},
          {{ side: "left", x: 76, y: 742, anchorX: 256, anchorY: 774, ctrlX: 340, ctrlY: 700 }},
          {{ side: "right", right: 76, y: 742, anchorX: 824, anchorY: 774, ctrlX: 740, ctrlY: 700 }},
          {{ side: "left", x: 350, y: 790, anchorX: 540, anchorY: 820, ctrlX: 540, ctrlY: 700 }}
        ];
        const bInterval = Math.min(1.6, (dur * 0.52) / Math.max(1, branches.length));
        branches.forEach((br, bi) => {{
          const slot = slotCoords[bi % slotCoords.length];
          const bCol = themeAccent(br.color || ["#FFD400", "#00E5FF", "#22E58B", "#F97316", "#A78BFA"][bi % 5]);
          const tBr = st + (br.at_sec !== undefined ? Number(br.at_sec) : (0.35 + bi * bInterval));

          const path = document.createElementNS(svgNS, "path");
          const dStr = `M 540 480 Q ${{slot.ctrlX}} ${{slot.ctrlY}} ${{slot.anchorX}} ${{slot.anchorY}}`;
          path.setAttribute("d", dStr);
          path.setAttribute("fill", "none");
          path.setAttribute("stroke", bCol);
          path.setAttribute("stroke-width", "5.5");
          path.setAttribute("stroke-linecap", "round");
          path.setAttribute("stroke-dasharray", "640");
          path.setAttribute("stroke-dashoffset", "640");
          smSvg.appendChild(path);

          const dot = document.createElementNS(svgNS, "circle");
          dot.setAttribute("cx", String(slot.anchorX));
          dot.setAttribute("cy", String(slot.anchorY));
          dot.setAttribute("r", "9");
          dot.setAttribute("fill", bCol);
          dot.setAttribute("opacity", "0");
          smSvg.appendChild(dot);

          const node = document.createElement("div");
          node.className = "sm-node";
          if (slot.side === "right") {{
            node.style.right = slot.right + "px";
          }} else {{
            node.style.left = slot.x + "px";
          }}
          node.style.top = slot.y + "px";
          node.style.borderColor = bCol;
          node.innerHTML = `<div class="sm-node-lbl">${{esc(br.label || "")}}</div>`;
          wrap.appendChild(node);

          tl.to(path, {{ attr: {{ "stroke-dashoffset": 0 }}, duration: 0.48, ease: "power2.out" }}, tBr);
          tl.to(dot, {{ attr: {{ opacity: 1 }}, duration: 0.20 }}, tBr + 0.34);
          tl.fromTo(node,
            {{ opacity: 0, scale: 0.78, y: 16 }},
            {{ opacity: 1, scale: 1.0, y: 0, duration: 0.38, ease: "back.out(1.6)" }},
            tBr + 0.24
          );
        }});

        // 3. Các pha context trượt đổi trên/dưới liên tục
        const ctxPhases = Array.isArray(params.context_phases) ? params.context_phases : [];
        if (ctxPhases.length > 0) {{
          const cStep = dur / ctxPhases.length;
          ctxPhases.forEach((cp, ci) => {{
            const posCls = String(cp.position || (ci % 2 === 0 ? "top" : "bottom")).toLowerCase() === "bottom" ? "bot-pos" : "top-pos";
            const cCol = themeAccent(cp.color || cyanCol, cyanCol);
            const pill = document.createElement("div");
            pill.className = "sm-ctx-pill " + posCls;
            pill.style.borderColor = cCol;
            pill.textContent = cp.text || "";
            wrap.appendChild(pill);
            const tIn = st + (cp.at_sec !== undefined ? Number(cp.at_sec) : ci * cStep);
            const tOut = Math.min(st + dur - 0.15, tIn + cStep - 0.12);
            tl.fromTo(pill, {{ opacity: 0, y: posCls === "top-pos" ? -24 : 24 }}, {{ opacity: 1, y: 0, duration: 0.32, ease: "power2.out" }}, tIn);
            if (ci < ctxPhases.length - 1) {{
              tl.to(pill, {{ opacity: 0, y: posCls === "top-pos" ? -18 : 18, duration: 0.22 }}, tOut);
            }}
          }});
        }}

        // 4. Bong bóng nhãn bật spring (pop_bubbles) khớp word_timestamps hoặc mốc đều
        const bubbles = Array.isArray(params.pop_bubbles) ? params.pop_bubbles.slice(0, 4) : [];
        const bPos = [
          {{ side: "left", left: 76, top: 472 }},
          {{ side: "right", right: 76, top: 472 }},
          {{ side: "left", left: 76, top: 616 }},
          {{ side: "right", right: 76, top: 616 }}
        ];
        const beatWordsSm = Array.isArray(beat.words) ? beat.words : [];
        const beatAbsSm = Number(beat.start_time || 0);
        bubbles.forEach((bb, bi) => {{
          const pos = bPos[bi % bPos.length];
          const bEl = document.createElement("div");
          bEl.className = "sm-bubble";
          if (pos.side === "right") {{
            bEl.style.right = pos.right + "px";
          }} else {{
            bEl.style.left = pos.left + "px";
          }}
          bEl.style.top = pos.top + "px";
          if (bb.color) bEl.style.background = themeAccent(bb.color, accent);
          bEl.textContent = bb.text || "";
          wrap.appendChild(bEl);

          let tPop = st + dur * (0.28 + bi * 0.18);
          if (bb.at_sec !== undefined) {{
            tPop = st + Number(bb.at_sec);
          }} else if (bb.word_hint && beatWordsSm.length > 0) {{
            const hint = String(bb.word_hint).toLowerCase();
            const foundW = beatWordsSm.find((w) => String(w.word || "").toLowerCase().includes(hint));
            if (foundW) tPop = st + Math.max(0.1, Number(foundW.start || 0) - beatAbsSm);
          }}
          tl.fromTo(bEl,
            {{ opacity: 0, scale: 0.42 }},
            {{ opacity: 1, scale: 1.0, duration: 0.36, ease: "back.out(2.0)" }},
            Math.min(st + dur - 0.40, tPop)
          );
        }});

        // 5. Viền nét phát sáng tự vẽ quanh chủ thể chốt ý (outline_wrap)
        const wrapCfg = params.outline_wrap;
        if (wrapCfg !== false) {{
          const owCol = themeAccent((wrapCfg && wrapCfg.color) || "#22E58B", "#22E58B");
          const owRect = document.createElementNS(svgNS, "rect");
          owRect.setAttribute("x", "356");
          owRect.setAttribute("y", "324");
          owRect.setAttribute("width", "368");
          owRect.setAttribute("height", "360");
          owRect.setAttribute("rx", "44");
          owRect.setAttribute("fill", "none");
          owRect.setAttribute("stroke", owCol);
          owRect.setAttribute("stroke-width", "6");
          owRect.setAttribute("stroke-dasharray", "1460");
          owRect.setAttribute("stroke-dashoffset", "1460");
          smSvg.appendChild(owRect);
          const tWrap = st + ((wrapCfg && wrapCfg.at_sec !== undefined) ? Number(wrapCfg.at_sec) : dur * 0.66);
          tl.to(owRect, {{ attr: {{ "stroke-dashoffset": 0 }}, duration: 0.72, ease: "power2.out" }}, Math.min(st + dur - 0.75, tWrap));
        }}

        layer.appendChild(wrap);
      }} else if (shotType === "borderless_kinetic") {{
        // V6.1 SHOT 9: BORDERLESS KINETIC (Chữ lớn không hộp cứng + word_synced_reveal + pinned_context_card)
        const wrap = document.createElement("div");
        wrap.className = "bk-wrap";
        const bkGrid = document.createElement("div");
        bkGrid.className = "tech-parallax-bg";
        wrap.appendChild(bkGrid);
        tl.fromTo(bkGrid, {{ x: -18, y: -12 }}, {{ x: 18, y: 12, duration: dur, ease: "none" }}, st);

        const accent = themeAccent(params.accent || "#FFD400", "#FFD400");
        const kickerTxt = String(params.kicker || "").trim();
        if (kickerTxt) {{
          const kEl = document.createElement("div");
          kEl.className = "bk-kicker";
          kEl.textContent = kickerTxt;
          wrap.appendChild(kEl);
          tl.fromTo(kEl, {{ opacity: 0, y: -16 }}, {{ opacity: 1, y: 0, duration: 0.28, ease: "power2.out" }}, st);
        }}

        // Word-synced reveal
        const textBox = document.createElement("div");
        textBox.className = "bk-text";
        let chunks = [];
        if (Array.isArray(params.word_synced_reveal) && params.word_synced_reveal.length > 0) {{
          chunks = params.word_synced_reveal.map((it) => (
            typeof it === "string" ? {{ text: it, highlight: false }} : it
          ));
        }} else {{
          const rawLine = String(params.headline || params.text || params.big || "THIẾT KẾ MẠCH CHUẨN XƯỞNG").trim();
          const hiSet = new Set((params.highlight_words || []).map((w) => String(w).toLowerCase()));
          chunks = rawLine.split(/\\s+/).filter(Boolean).map((w) => ({{
            text: w,
            highlight: hiSet.has(w.toLowerCase().replace(/[.,!?]/g, ""))
          }}));
        }}

        const wStep = Math.min(0.22, (dur * 0.56) / Math.max(1, chunks.length));
        chunks.forEach((ch, ci) => {{
          const sp = document.createElement("span");
          sp.className = "bk-word" + (ch.highlight ? " hi" : "");
          if (ch.accent) sp.style.color = themeAccent(ch.accent, accent);
          sp.textContent = ch.text || "";
          textBox.appendChild(sp);
          const tW = st + (idx === 0 && ci < 2 ? 0 : ci * wStep);
          if (idx === 0 && ci < 2) {{
            tl.set(sp, {{ opacity: 1, y: 0 }}, st);
          }} else {{
            tl.fromTo(sp, {{ opacity: 0.12, y: 22 }}, {{ opacity: 1, y: 0, duration: 0.26, ease: "power3.out" }}, tW);
          }}
        }});
        wrap.appendChild(textBox);
        tl.fromTo(textBox, {{ scale: 0.96, y: 10 }}, {{ scale: 1.03, y: -10, duration: dur, ease: "none" }}, st);

        if (params.sub) {{
          const subEl = document.createElement("div");
          subEl.className = "bk-sub";
          subEl.textContent = params.sub;
          wrap.appendChild(subEl);
          tl.fromTo(subEl, {{ opacity: 0, y: 18 }}, {{ opacity: 1, y: 0, duration: 0.34, ease: "power2.out" }}, st + Math.min(0.45, dur * 0.28));
        }}

        if (params.closing_badge || params.closing_icon) {{
          const iRow = document.createElement("div");
          iRow.className = "bk-icon-row";
          const iLbl = String(params.closing_badge || "ĐIỆN TỬ HATAKEY");
          iRow.innerHTML =
            `<svg width="40" height="40" viewBox="0 0 40 40"><circle cx="20" cy="20" r="16" fill="none" stroke="${{accent}}" stroke-width="4"/><path d="M12 20 L18 26 L29 14" fill="none" stroke="${{accent}}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></svg>` +
            `<span class="bk-icon-lbl">${{esc(iLbl)}}</span>`;
          wrap.appendChild(iRow);
          tl.fromTo(iRow, {{ opacity: 0, scale: 0.72, y: 16 }}, {{ opacity: 1, scale: 1.0, y: 0, duration: 0.36, ease: "back.out(1.7)" }}, st + dur * 0.56);
        }}

        // Tùy chọn pinned_context_card: mở lớn giây đầu rồi thu nhỏ mượt lên góc trên phải (y >= 260px, tránh logo & không đè chữ)
        const pinCfg = (params.pinned_context_card && typeof params.pinned_context_card === "object")
          ? params.pinned_context_card : null;
        if (pinCfg && (pinCfg.label || pinCfg.image_file)) {{
          wrap.classList.add("has-pin");
          const pinCard = document.createElement("div");
          pinCard.className = "bk-pin-card";
          const pinImgSrc = pinCfg.image_file ? (DATA.assets[pinCfg.image_file] || "") : "";
          pinCard.innerHTML =
            (pinImgSrc ? `<img src="${{esc(pinImgSrc)}}" alt="${{esc(pinCfg.label || "")}}" />` : "") +
            `<div class="bk-pin-lbl">${{esc(pinCfg.label || "PCB THỰC TẾ")}}</div>`;
          wrap.appendChild(pinCard);
          const dockT = st + Math.min(dur * 0.42, Number(pinCfg.dock_at_sec ?? 0.65));
          tl.fromTo(pinCard,
            {{ x: -240, y: 12, scale: 1.24, opacity: 0.98 }},
            {{ x: 0, y: 0, scale: 1.0, opacity: 1.0, duration: 0.56, ease: "power3.inOut" }},
            dockT
          );
        }}

        layer.appendChild(wrap);
      }} else if (shotType === "scrolling_ui_card") {{
        // V6.1 SHOT 10: SCROLLING UI CARD (Danh sách UI sạch >= 36px tự cuộn mượt, thay thế ảnh chụp log chữ nhỏ)
        const wrap = document.createElement("div");
        wrap.className = "su-wrap";
        const frame = document.createElement("div");
        frame.className = "su-frame";

        const hdr = document.createElement("div");
        hdr.className = "su-header";
        hdr.innerHTML =
          `<div class="su-dots">` +
            `<div class="su-dot" style="background:#EF4444"></div>` +
            `<div class="su-dot" style="background:#F59E0B"></div>` +
            `<div class="su-dot" style="background:#10B981"></div>` +
          `</div>` +
          `<div class="su-title">${{esc(params.title || "THÔNG SỐ KIỂM TRA PCB")}}</div>`;
        frame.appendChild(hdr);

        const vp = document.createElement("div");
        vp.className = "su-scroll-viewport";
        const listEl = document.createElement("div");
        listEl.className = "su-list";

        const rows = Array.isArray(params.items) && params.items.length > 0
          ? params.items
          : [
              {{ title: "Kiểm tra DRC khoảng cách", sub: "Clearance đồng 0.15 mm", value: "ĐẠT", active: true }},
              {{ title: "Độ dày đồng lớp ngoài", sub: "Mạch nguồn công suất", value: "2 oz" }},
              {{ title: "Via khâu tản nhiệt", sub: "Mạng lưới GND 2 mặt", value: "OK" }},
              {{ title: "Kiểm tra AOI mối hàn", sub: "Dây chuyền SMT tự động", value: "99.8%" }},
              {{ title: "Đo nội trở đường nguồn", sub: "Sụt áp toàn tải", value: "THẤP" }}
            ];

        rows.forEach((rw, ri) => {{
          const rEl = document.createElement("div");
          rEl.className = "su-row" + (rw.active ? " active" : "");
          rEl.innerHTML =
            `<div class="su-row-main">` +
              `<div class="su-row-title">${{esc(rw.title || "")}}</div>` +
              (rw.sub ? `<div class="su-row-sub">${{esc(rw.sub)}}</div>` : "") +
            `</div>` +
            (rw.value ? `<div class="su-row-val">${{esc(rw.value)}}</div>` : "");
          listEl.appendChild(rEl);
        }});

        vp.appendChild(listEl);
        frame.appendChild(vp);
        wrap.appendChild(frame);
        layer.appendChild(wrap);

        const scrollDist = Math.max(96, (rows.length - 4) * 142 + 72);
        tl.fromTo(frame, {{ opacity: 0.35, y: 24 }}, {{ opacity: 1, y: 0, duration: 0.28, ease: "power2.out" }}, st);
        tl.fromTo(listEl,
          {{ y: 0 }},
          {{ y: -scrollDist, duration: Math.max(0.8, dur * 0.84), ease: "power1.inOut" }},
          st + 0.20
        );
      }}

      // V5.5a: Gắn nhãn góc nhỏ 'Minh họa' bắt buộc nếu beat sử dụng ảnh/tư liệu ai_generated
      const isAiBeat = Boolean(beat.is_ai_generated)
        || String(beat.source_type || params.source_type || "").trim().toLowerCase() === "ai_generated";
      if (isAiBeat && (shotType === "focus_zoom" || shotType === "split_compare" || shotType === "broll" || shotType === "screen_rec")) {{
        const aiTag = document.createElement("div");
        aiTag.className = "ai-illust-badge";
        aiTag.textContent = "Minh họa";
        layer.appendChild(aiTag);
      }}

      // V5.3: Lớp Motion Graphics LottieOverlay đồng bộ từng frame (goToAndStop theo GSAP timeline)
      const lottieCfg = (beat.lottie && typeof beat.lottie === "object")
        ? beat.lottie
        : ((params.lottie && typeof params.lottie === "object") ? params.lottie : null);
      if (lottieCfg && lottieCfg.name && typeof window.mountLottieOverlay === "function") {{
        const lName = String(lottieCfg.name).trim().toLowerCase();
        const lEntry = DATA.lottie ? DATA.lottie[lName] : null;
        if (lEntry && lEntry.data) {{
          window.mountLottieOverlay(layer, tl, {{
            name: lName,
            animationData: lEntry.data,
            loop: lEntry.loop,
            startSec: st,
            durationSec: dur,
            position: lottieCfg.position || "top_right",
            scale: lottieCfg.scale ?? 1.0,
          }});
        }}
      }}
    }});

    // 4. Module dùng chung HatakeyOutro V6.1 (2.5s — crossfade mượt từ beat cuối, 0 khoảng tối/chết)
    if (DATA.outro && typeof window.mountHatakeyOutro === "function") {{
      const oSt = Number(DATA.outro.rel_start);
      const oDur = Number(DATA.outro.dur || 2.5);
      tl.to([logoPill, chapterLayer, stage, "#subtitle-band", "#progress-track"], {{
        autoAlpha: 0,
        duration: 0.22,
        ease: "power2.out"
      }}, oSt);
      window.mountHatakeyOutro(outroEl, tl, {{
        startSec: oSt,
        durationSec: oDur,
        logoSrc: (DATA.hasLogo && DATA.assets["__logo__"]) ? DATA.assets["__logo__"] : "",
        logoSvgMarkup: DATA.logoSvgMarkup || "",
        brandText: DATA.outro.brand || "ĐIỆN TỬ HATAKEY",
        domainText: DATA.outro.tagline || "hatakey.com.vn",
        servicesText: DATA.outro.services || "PCB · PCBA · Linh kiện chính hãng"
      }});
    }}

    window.__timelines["main"] = tl;
    tl.seek(DATA.seekOverride !== null && DATA.seekOverride !== undefined ? Number(DATA.seekOverride) : 0);
  </script>
</body>
</html>
"""


def _prepare_hyperframes_project(
    proj_dir: Path,
    segment_beats: list[dict[str, Any]],
    total_dur: float,
    total_video_dur: float,
    segment_start_offset: float,
    outro_segment: dict[str, Any] | None = None,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    theme: str = "dark",
    minimal_chrome: bool = False,
) -> Path:
    """Chuẩn bị thư mục tạm cho HyperFrames gồm gsap, HatakeyOutro, logo màu gốc và ảnh tư liệu."""
    assets_dir = proj_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(GSAP_LOCAL_JS, proj_dir / "gsap.min.js")
    shutil.copy2(HATAKEY_OUTRO_CSS, proj_dir / "outro.css")
    shutil.copy2(HATAKEY_OUTRO_JS, proj_dir / "outro.js")
    if LOTTIE_LOCAL_JS.is_file():
        shutil.copy2(LOTTIE_LOCAL_JS, proj_dir / "lottie.min.js")
    else:
        (proj_dir / "lottie.min.js").write_text("/* lottie-web not installed */\n", encoding="utf-8")
    if LOTTIE_OVERLAY_CSS.is_file():
        shutil.copy2(LOTTIE_OVERLAY_CSS, proj_dir / "lottie_overlay.css")
    else:
        (proj_dir / "lottie_overlay.css").write_text("", encoding="utf-8")
    if LOTTIE_OVERLAY_JS.is_file():
        shutil.copy2(LOTTIE_OVERLAY_JS, proj_dir / "lottie_overlay.js")
    else:
        (proj_dir / "lottie_overlay.js").write_text("", encoding="utf-8")

    assets_map: dict[str, str] = {}
    has_logo = False
    logo_src = ASSETS_DIR / "hatakey_logo.png"
    if logo_src.is_file():
        # Giữ nguyên tuyệt đối kênh RGBA màu xanh gốc của hatakey_logo.png
        shutil.copy2(logo_src, assets_dir / "logo.png")
        assets_map["__logo__"] = "./assets/logo.png"
        has_logo = True

    logo_svg_markup = ""
    logo_svg_src = ASSETS_DIR / "hatakey_logo.svg"
    if logo_svg_src.is_file():
        logo_svg_markup = logo_svg_src.read_text(encoding="utf-8")

    catalog = load_icon_catalog()
    icons_map: dict[str, dict[str, Any]] = {}
    lottie_catalog = load_lottie_catalog()
    lottie_map: dict[str, dict[str, Any]] = {}

    def _register_lottie(raw_cfg: Any) -> None:
        if not isinstance(raw_cfg, dict):
            return
        lname = str(raw_cfg.get("name") or "").strip().lower()
        if not lname or lname in lottie_map:
            return
        meta = lottie_catalog.get(lname)
        if not isinstance(meta, dict):
            return
        src_p = _resolve_lottie_file(lname, lottie_catalog)
        if not src_p or not src_p.is_file():
            return
        anim_data = json.loads(src_p.read_text(encoding="utf-8"))
        lottie_map[lname] = {
            "name": lname,
            "loop": bool(meta.get("loop", True)),
            "data": anim_data,
        }

    def _register_icon(raw_icon_id: Any) -> None:
        icon_id = str(raw_icon_id or "").strip().lower()
        if not icon_id or icon_id in icons_map:
            return
        meta = catalog.get(icon_id)
        if not isinstance(meta, dict):
            return
        src_path = _resolve_icon_file(icon_id, catalog)
        if not src_path or not src_path.is_file():
            return
        ext = src_path.suffix.lower() or ".svg"
        dst_name = f"icon_{icon_id}{ext}"
        shutil.copy2(src_path, assets_dir / dst_name)
        icons_map[icon_id] = {
            "src": f"./assets/{dst_name}",
            "label": str(meta.get("label") or icon_id.upper()),
            "brand_color": str(meta.get("brand_color") or "#00E5FF"),
            "bg_color": str(meta.get("bg_color") or "#0F1D36"),
            "category": str(meta.get("category") or "tech"),
        }

    prepared_beats: list[dict[str, Any]] = []
    img_counter = 0
    for b in segment_beats:
        bc = dict(b)
        params = dict(bc.get("params") or {})
        for raw_ic in (bc.get("icons") or []):
            _register_icon(raw_ic)
        for raw_ic in (params.get("hero_icons") or []):
            _register_icon(raw_ic)
        for nd in (params.get("nodes") or []):
            if isinstance(nd, dict) and nd.get("icon"):
                _register_icon(nd.get("icon"))
        _register_lottie(bc.get("lottie") or params.get("lottie"))
        extra_img_refs: list[tuple[str, str]] = []
        pin_cfg = params.get("pinned_context_card")
        if isinstance(pin_cfg, dict) and pin_cfg.get("image_file"):
            extra_img_refs.append(("pinned_context_card", str(pin_cfg.get("image_file")).strip()))
        co_cfg = params.get("center_object")
        if isinstance(co_cfg, dict) and co_cfg.get("image_file"):
            extra_img_refs.append(("center_object", str(co_cfg.get("image_file")).strip()))

        for key_name in ("image_file", "image_file_2", "bg_image"):
            raw_img = str(bc.get(key_name) or params.get(key_name) or "").strip()
            if raw_img:
                extra_img_refs.append((key_name, raw_img))

        for key_name, raw_img in extra_img_refs:
            if not raw_img:
                continue
            if raw_img not in assets_map:
                resolved = _resolve_asset_file(raw_img)
                if resolved and resolved.is_file():
                    img_counter += 1
                    dst_name = f"img_{img_counter:02d}.png"
                    with Image.open(resolved) as raw_im:
                        norm = ImageOps.exif_transpose(raw_im).convert("RGB")
                        norm.save(assets_dir / dst_name, format="PNG")
                        iw, ih = norm.size
                    assets_map[raw_img] = f"./assets/{dst_name}"
                    assets_map[f"__dim__{raw_img}"] = f"{iw}x{ih}"
            dim_str = assets_map.get(f"__dim__{raw_img}")
            if dim_str and key_name == "image_file":
                iw_s, ih_s = dim_str.split("x")
                bc["img_width"] = int(iw_s)
                bc["img_height"] = int(ih_s)
        prepared_beats.append(bc)

    html_content = _build_hyperframes_html(
        segment_beats=prepared_beats,
        total_dur=total_dur,
        total_video_dur=total_video_dur,
        segment_start_offset=segment_start_offset,
        assets_map=assets_map,
        has_logo=has_logo,
        outro_segment=outro_segment,
        logo_pill_width=logo_pill_width,
        logo_svg_markup=logo_svg_markup,
        icons_map=icons_map,
        lottie_map=lottie_map,
        theme=theme,
        minimal_chrome=minimal_chrome,
    )
    index_path = proj_dir / "index.html"
    index_path.write_text(html_content, encoding="utf-8")
    return index_path


def _render_hyperframes_segment(
    segment_beats: list[dict[str, Any]],
    expected_frames: int,
    total_video_dur: float,
    segment_start_offset: float,
    out_mp4: Path,
    fps: int = 30,
    outro_segment: dict[str, Any] | None = None,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    theme: str = "dark",
    minimal_chrome: bool = False,
) -> Path:
    """Dựng 1 đoạn đồ họa liên tục bằng HyperFrames CLI + Chrome -> chuẩn hóa đúng expected_frames."""
    ready, info = is_hyperframes_ready()
    if not ready:
        raise RuntimeError(f"HyperFrames chưa sẵn sàng: {info}")
    chrome_path = info

    ff = Path(find_ffmpeg())
    env = os.environ.copy()
    env["PATH"] = str(ff.parent) + os.pathsep + env.get("PATH", "")
    env["HYPERFRAMES_TELEMETRY_DISABLED"] = "1"
    env["HYPERFRAMES_BROWSER_PATH"] = chrome_path

    total_dur = expected_frames / float(fps)

    with tempfile.TemporaryDirectory(prefix="hatakey_hf_seg_") as td:
        proj_dir = Path(td)
        _prepare_hyperframes_project(
            proj_dir=proj_dir,
            segment_beats=segment_beats,
            total_dur=total_dur,
            total_video_dur=total_video_dur,
            segment_start_offset=segment_start_offset,
            outro_segment=outro_segment,
            logo_pill_width=logo_pill_width,
            theme=theme,
            minimal_chrome=minimal_chrome,
        )

        raw_mp4 = proj_dir / "hf_raw.mp4"
        cmd = [
            str(HYPERFRAMES_BIN.resolve()),
            "render",
            str(proj_dir),
            "-o",
            str(raw_mp4),
            "-f",
            str(fps),
            "--low-memory-mode",
            "--frames-cache-dir",
            "off",
        ]
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0 or not raw_mp4.is_file():
            err_snippet = (proc.stderr or proc.stdout or "").strip()[-700:]
            raise RuntimeError(f"HyperFrames render thất bại (rc={proc.returncode}): {err_snippet}")

        return _normalize_exact_mp4(raw_mp4, out_mp4, num_frames=expected_frames, fps=fps)


def export_logo_pill_test_frames(
    timeline_data: dict[str, Any],
    qa_dir: Path,
    widths: tuple[int, ...] = (140, 110),
) -> list[Path]:
    """Xuất các khung hình Hook thực tế với bề rộng viên trắng logo khác nhau (vd 140px & 110px) vào qa/."""
    qa_dir.mkdir(parents=True, exist_ok=True)
    scenes = timeline_data.get("scenes") or []
    if not scenes or not (scenes[0].get("beats")):
        return []

    first_beat = dict(scenes[0]["beats"][0])
    sample_dur = min(1.0, max(0.5, float(first_beat.get("end_time", 1.0)) - float(first_beat.get("start_time", 0.0))))
    first_beat["rel_start"] = 0.0
    first_beat["dur"] = sample_dur
    fps = 10
    expected_frames = max(6, int(round(sample_dur * fps)))

    ready, _ = is_hyperframes_ready()
    ffmpeg = find_ffmpeg()
    exported: list[Path] = []

    for w_px in widths:
        out_png = qa_dir / f"logo_test_{int(w_px)}px.png"
        rendered_ok = False
        if ready:
            try:
                with tempfile.TemporaryDirectory(prefix=f"hatakey_logotest_{w_px}_") as td:
                    tmp_mp4 = Path(td) / "hook_sample.mp4"
                    _render_hyperframes_segment(
                        segment_beats=[first_beat],
                        expected_frames=expected_frames,
                        total_video_dur=float(timeline_data.get("total_duration") or sample_dur),
                        segment_start_offset=0.0,
                        out_mp4=tmp_mp4,
                        fps=fps,
                        outro_segment=None,
                        logo_pill_width=int(w_px),
                    )
                    run_subprocess(
                        [
                            ffmpeg,
                            "-y",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-ss",
                            f"{min(0.4, sample_dur * 0.5):.2f}",
                            "-i",
                            str(tmp_mp4),
                            "-frames:v",
                            "1",
                            str(out_png),
                        ],
                        check=False,
                    )
                    rendered_ok = out_png.is_file()
            except Exception:
                rendered_ok = False

        if not rendered_ok:
            # Fallback vẽ khung Hook 1080x1920 bằng Pillow đúng bố cục viên trắng (x=40, y=170)
            im = Image.new("RGBA", (1080, 1920), (7, 13, 25, 255))
            dr = ImageDraw.Draw(im)
            dr.rectangle([0, 240, 1080, 1245], fill=(10, 20, 38, 255))
            _draw_white_logo_pill_pil(im, ASSETS_DIR / "hatakey_logo.png", pill_width=int(w_px), x=40, y=170)
            params = first_beat.get("params") or {}
            ph0 = (params.get("phrases") or [{}])[0]
            f_big = _load_font(96, bold=True)
            f_sub = _load_font(46, bold=True)
            dr.rounded_rectangle([54, 310, 1026, 1160], radius=36, fill=(14, 28, 52, 245), outline=(255, 212, 0, 220), width=3)
            dr.text((96, 560), str(ph0.get("big") or "CLAUDE CODE + ALTIUM"), font=f_big, fill=(255, 212, 0, 255))
            dr.text((96, 720), str(ph0.get("sub") or ""), font=f_sub, fill=(255, 255, 255, 255))
            im.convert("RGB").save(out_png, format="PNG")

        if out_png.is_file():
            exported.append(out_png)

    return exported


def export_hook_bg_test_frames(
    timeline_data: dict[str, Any],
    qa_dir: Path,
    opacities: tuple[float, ...] = (0.30, 0.40),
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
) -> list[Path]:
    """Xuất 2 khung hình Hook với nền bo mạch mờ opacity 0.30 và 0.40 (qa/hook_bg_030.png, qa/hook_bg_040.png)."""
    qa_dir.mkdir(parents=True, exist_ok=True)
    scenes = timeline_data.get("scenes") or []
    if not scenes or not (scenes[0].get("beats")):
        return []

    base_beat = dict(scenes[0]["beats"][0])
    sample_dur = 2.0
    fps = 10
    expected_frames = int(round(sample_dur * fps))

    ready, _ = is_hyperframes_ready()
    ffmpeg = find_ffmpeg()
    exported: list[Path] = []

    for op in opacities:
        op_tag = f"{int(round(op * 100)):03d}"
        out_png = qa_dir / f"hook_bg_{op_tag}.png"
        test_beat = dict(base_beat)
        params = dict(test_beat.get("params") or {})
        # Giữ riêng màn 1 của Hook trong mẫu 2.0s để khung chụp luôn hiển thị rõ cả thẻ chữ và nền bo mạch mờ
        phrases = params.get("phrases")
        if isinstance(phrases, list) and len(phrases) > 1:
            params["phrases"] = [phrases[0]]
        params["bg_opacity"] = float(op)
        test_beat["params"] = params
        test_beat["rel_start"] = 0.0
        test_beat["dur"] = sample_dur

        rendered_ok = False
        if ready:
            try:
                with tempfile.TemporaryDirectory(prefix=f"hatakey_hookbg_{op_tag}_") as td:
                    tmp_mp4 = Path(td) / "hook_bg_sample.mp4"
                    _render_hyperframes_segment(
                        segment_beats=[test_beat],
                        expected_frames=expected_frames,
                        total_video_dur=float(timeline_data.get("total_duration") or sample_dur),
                        segment_start_offset=0.0,
                        out_mp4=tmp_mp4,
                        fps=fps,
                        outro_segment=None,
                        logo_pill_width=logo_pill_width,
                    )
                    run_subprocess(
                        [
                            ffmpeg,
                            "-y",
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-ss",
                            "0.80",
                            "-i",
                            str(tmp_mp4),
                            "-frames:v",
                            "1",
                            str(out_png),
                        ],
                        check=False,
                    )
                    rendered_ok = out_png.is_file()
            except Exception:
                rendered_ok = False

        if not rendered_ok:
            # Fallback Pillow chỉ dùng khi Chrome không khả dụng
            im = Image.new("RGBA", (1080, 1920), (7, 13, 25, 255))
            dr = ImageDraw.Draw(im)
            bg_key = str(params.get("bg_image") or test_beat.get("image_file") or "")
            bg_p = _resolve_asset_file(bg_key)
            if bg_p and bg_p.is_file():
                with Image.open(bg_p) as raw:
                    bg_fit = ImageOps.fit(ImageOps.exif_transpose(raw).convert("RGBA"), (1080, 1005))
                    alpha = bg_fit.split()[3].point(lambda a: int(a * op))
                    bg_fit.putalpha(alpha)
                    im.alpha_composite(bg_fit, (0, 240))
            _draw_white_logo_pill_pil(im, ASSETS_DIR / "hatakey_logo.png", pill_width=logo_pill_width, x=40, y=170)
            im.convert("RGB").save(out_png, format="PNG")

        if out_png.is_file():
            exported.append(out_png)

    return exported


def run_dom_bounds_check(
    timeline_data: dict[str, Any],
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
) -> dict[str, Any]:
    """Đo hộp bao DOM thực (getBoundingClientRect) qua Chrome tại đầu/giữa/cuối mọi beat + HatakeyOutro."""
    ready, info = is_hyperframes_ready()
    if not ready:
        return {
            "pass": False,
            "skipped": False,
            "checked_samples": 0,
            "checked_elements": 0,
            "violations": [
                {
                    "beat_id": "global",
                    "phase": "init",
                    "time_s": 0.0,
                    "element": "chrome",
                    "text": "",
                    "issues": [f"HyperFrames/Chrome chưa sẵn sàng: {info}"],
                }
            ],
        }
    if not CHECK_DOM_BOUNDS_MJS.is_file():
        return {
            "pass": False,
            "skipped": False,
            "checked_samples": 0,
            "checked_elements": 0,
            "violations": [
                {
                    "beat_id": "global",
                    "phase": "init",
                    "time_s": 0.0,
                    "element": "script",
                    "text": "",
                    "issues": [f"Thiếu script kiểm tra DOM: {CHECK_DOM_BOUNDS_MJS}"],
                }
            ],
        }

    chrome_path = info
    fps = int(timeline_data.get("fps", 30))
    total_dur = float(timeline_data.get("total_duration") or 0.0)

    rel_beats: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    cursor_s = 0.0

    for s in timeline_data.get("scenes") or []:
        for b in s.get("beats") or []:
            st_type = str(b.get("shot_type") or "").strip().lower()
            nf = int(b.get("num_frames") or 0)
            dur = round(nf / float(fps), 4) if nf > 0 else max(0.3, float(b.get("end_time", 0.0)) - float(b.get("start_time", 0.0)))
            bid = str(b.get("beat_id") or f"B{len(rel_beats)+1}")
            abs_st = float(b.get("start_time", cursor_s))
            if st_type not in ("broll", "screen_rec"):
                rel_beats.append({**b, "rel_start": round(cursor_s, 4), "dur": dur})
                t_start = round(cursor_s + min(0.28, dur * 0.20), 4)
                t_mid = round(cursor_s + dur * 0.50, 4)
                t_end = round(cursor_s + max(dur - 0.12, dur * 0.85), 4)
                samples.append({"beat_id": bid, "phase": "start", "t": t_start, "abs_t": round(abs_st + (t_start - cursor_s), 2)})
                samples.append({"beat_id": bid, "phase": "mid", "t": t_mid, "abs_t": round(abs_st + (t_mid - cursor_s), 2)})
                samples.append({"beat_id": bid, "phase": "end", "t": t_end, "abs_t": round(abs_st + (t_end - cursor_s), 2)})
            cursor_s += dur

    outro_raw = timeline_data.get("outro") or {}
    rel_outro: dict[str, Any] | None = None
    if outro_raw.get("enabled"):
        onf = int(outro_raw.get("num_frames") or int(round(2.5 * fps)))
        odur = round(onf / float(fps), 4)
        o_abs = float(outro_raw.get("start_time", cursor_s))
        rel_outro = {**outro_raw, "rel_start": round(cursor_s, 4), "dur": odur}
        for ph, frac in (("start", 0.25), ("mid", 0.56), ("end", 0.90)):
            ts = round(cursor_s + odur * frac, 4)
            samples.append({"beat_id": "HatakeyOutro", "phase": ph, "t": ts, "abs_t": round(o_abs + odur * frac, 2)})
        cursor_s += odur

    node_bin = shutil.which("node") or "node"
    active_theme = normalize_theme(timeline_data.get("theme"))
    minimal_chrome = bool(timeline_data.get("minimal_chrome", False))
    with tempfile.TemporaryDirectory(prefix="hatakey_dom_qa_") as td:
        proj_dir = Path(td)
        _prepare_hyperframes_project(
            proj_dir=proj_dir,
            segment_beats=rel_beats,
            total_dur=max(0.5, cursor_s),
            total_video_dur=max(total_dur, cursor_s),
            segment_start_offset=0.0,
            outro_segment=rel_outro,
            logo_pill_width=logo_pill_width,
            theme=active_theme,
            minimal_chrome=minimal_chrome,
        )
        samples_path = proj_dir / "samples.json"
        samples_path.write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding="utf-8")

        env = os.environ.copy()
        env["HYPERFRAMES_BROWSER_PATH"] = chrome_path
        proc = subprocess.run(
            [
                node_bin,
                str(CHECK_DOM_BOUNDS_MJS),
                str(proj_dir),
                str(samples_path),
                chrome_path,
                str(DOM_SAFE_MARGIN_PX),
                str(MIN_SECONDARY_TEXT_PX),
                str(CHAPTER_BADGE_MIN_Y_PX),
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "").strip()[-500:]
            return {
                "pass": False,
                "skipped": False,
                "checked_samples": len(samples),
                "checked_elements": 0,
                "violations": [
                    {
                        "beat_id": "global",
                        "phase": "node",
                        "time_s": 0.0,
                        "element": "check_dom_bounds",
                        "text": "",
                        "issues": [f"DOM checker thất bại (rc={proc.returncode}): {err_msg}"],
                    }
                ],
            }
        try:
            data = json.loads(proc.stdout)
            data["skipped"] = False
            return data
        except json.JSONDecodeError as exc:
            return {
                "pass": False,
                "skipped": False,
                "checked_samples": len(samples),
                "checked_elements": 0,
                "violations": [
                    {
                        "beat_id": "global",
                        "phase": "parse",
                        "time_s": 0.0,
                        "element": "check_dom_bounds",
                        "text": "",
                        "issues": [f"Không đọc được JSON từ DOM checker: {exc}"],
                    }
                ],
                "elements": [],
            }


def export_layout_report(
    timeline_data: dict[str, Any],
    out_json: Path,
    subtitle_meta: dict[str, Any] | None = None,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
) -> dict[str, Any]:
    """V6.1: Xuất qa/layout_report.json ghi lại font_size_px & bbox mọi lớp chữ (gồm phụ đề) tại đầu/giữa/cuối từng beat."""
    dom_res = run_dom_bounds_check(timeline_data=timeline_data, logo_pill_width=logo_pill_width)
    elements = list(dom_res.get("elements") or [])
    violations = list(dom_res.get("violations") or [])
    min_font = dom_res.get("min_observed_font_px")
    min_margin = dom_res.get("min_observed_margin_px")

    # Bổ sung bản ghi lớp phụ đề ASS để qa_video.py assert đồng nhất (>= 36px & lề >= 64px)
    sub = dict(subtitle_meta or {})
    if sub:
        sub_font = float(sub.get("font_size_px", 58))
        sub_l = float(sub.get("margin_l_px", 80))
        sub_r = float(sub.get("margin_r_px", 120))
        sub_top = float(sub.get("zone_top_px", get_rule("layout_9x16.subtitle_zone_top_px", 1306)))
        sub_bot = float(sub.get("zone_bottom_px", get_rule("layout_9x16.subtitle_zone_bottom_px", 1460)))
        sub_min_margin = min(sub_l, sub_r, sub_top, 1920.0 - sub_bot)
        sub_issues: list[str] = []
        if sub_font < MIN_SECONDARY_TEXT_PX - 0.5:
            sub_issues.append(f"subtitle font_size={sub_font:.1f}px < {MIN_SECONDARY_TEXT_PX}px (R4)")
        if sub_min_margin < DOM_SAFE_MARGIN_PX - 1:
            sub_issues.append(f"subtitle margin={sub_min_margin:.1f}px < {DOM_SAFE_MARGIN_PX}px (R5)")
        sub_rec = {
            "beat_id": "subtitles",
            "phase": "all",
            "time_s": 0.0,
            "element": ".ass-subtitle",
            "is_text": True,
            "text": "Phụ đề ASS",
            "font_size_px": round(sub_font, 1),
            "minimal_chrome": bool(sub.get("minimal_chrome", False)),
            "bbox": {
                "left": round(sub_l, 1),
                "top": round(sub_top, 1),
                "right": round(1080.0 - sub_r, 1),
                "bottom": round(sub_bot, 1),
                "width": round(1080.0 - sub_l - sub_r, 1),
                "height": round(sub_bot - sub_top, 1),
            },
            "min_edge_margin_px": round(sub_min_margin, 1),
            "pass": len(sub_issues) == 0,
            "issues": sub_issues,
        }
        elements.append(sub_rec)
        if min_font is None or sub_font < min_font:
            min_font = round(sub_font, 1)
        if min_margin is None or sub_min_margin < min_margin:
            min_margin = round(sub_min_margin, 1)
        if sub_issues:
            violations.append(
                {
                    "beat_id": "subtitles",
                    "phase": "all",
                    "time_s": 0.0,
                    "element": ".ass-subtitle",
                    "text": "Phụ đề ASS",
                    "font_size_px": round(sub_font, 1),
                    "issues": sub_issues,
                }
            )

    report = {
        "schema_version": "6.1",
        "pass": len(violations) == 0 and bool(dom_res.get("pass", False)),
        "thresholds": {
            "min_font_size_px": MIN_SECONDARY_TEXT_PX,
            "dom_safe_margin_px": DOM_SAFE_MARGIN_PX,
            "chapter_badge_min_y_px": CHAPTER_BADGE_MIN_Y_PX,
            "logo_clearance_px": int(get_rule("layout_9x16.logo_clearance_px", 24)),
            "top_label_min_y_px": int(get_rule("layout_9x16.top_label_min_y_px", 260)),
        },
        "theme": normalize_theme(timeline_data.get("theme")),
        "minimal_chrome": bool(timeline_data.get("minimal_chrome", False)),
        "checked_samples": int(dom_res.get("checked_samples", 0)),
        "checked_elements": len(elements),
        "min_observed_font_px": min_font,
        "min_observed_margin_px": min_margin,
        "violations": violations,
        "elements": elements,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def render_outro_preview(
    out_mp4: Path,
    fps: int = 30,
    duration: float = 2.5,
    theme: str | None = None,
) -> Path:
    """Xuất clip kiểm chứng riêng HatakeyOutro 2.5s (vector stroke reveal + cross-fade PNG + 1 ding + BGM fade-out)."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    active_theme = normalize_theme(theme)
    num_frames = int(round(duration * fps))
    outro_seg = {
        "enabled": True,
        "rel_start": 0.0,
        "dur": round(num_frames / float(fps), 4),
        "num_frames": num_frames,
        "brand": "ĐIỆN TỬ HATAKEY",
        "tagline": "hatakey.com.vn",
        "services": "PCB · PCBA · Linh kiện chính hãng",
    }

    ffmpeg = find_ffmpeg()
    with tempfile.TemporaryDirectory(prefix="hatakey_outro_prev_") as td:
        td_path = Path(td)
        silent_mp4 = td_path / "outro_silent.mp4"
        _render_hyperframes_segment(
            segment_beats=[],
            expected_frames=num_frames,
            total_video_dur=duration,
            segment_start_offset=0.0,
            out_mp4=silent_mp4,
            fps=fps,
            outro_segment=outro_seg,
            theme=active_theme,
        )

        # Trộn đúng 1 tiếng ding sạch ở +0.55s + nền BGM fade-out mượt (nếu có) và chuẩn hóa -14 LUFS
        sfx_ding = ASSETS_DIR / "sfx" / "ding.wav"
        bgm_path = ASSETS_DIR / "bgm" / "tech_loop.wav"
        if not sfx_ding.is_file():
            try:
                from video_studio.audio_mixer import ensure_sound_assets
            except ImportError:
                from audio_mixer import ensure_sound_assets
            ensure_sound_assets()

        inputs: list[str] = ["-i", str(silent_mp4)]
        filter_parts: list[str] = []
        mix_tags: list[str] = []
        in_idx = 1

        if sfx_ding.is_file():
            inputs += ["-i", str(sfx_ding)]
            filter_parts.append(
                f"[{in_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                f"volume=0.55,adelay=550|550,apad=whole_dur={duration:.3f}[sding]"
            )
            mix_tags.append("[sding]")
            in_idx += 1

        if bgm_path.is_file():
            inputs += ["-stream_loop", "-1", "-i", str(bgm_path)]
            filter_parts.append(
                f"[{in_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
                f"atrim=0:{duration:.3f},volume=0.22,"
                f"afade=t=in:st=0:d=0.25,afade=t=out:st={max(0.5, duration - 1.1):.3f}:d=1.1[sbgm]"
            )
            mix_tags.append("[sbgm]")
            in_idx += 1

        if mix_tags:
            amix = (
                f"{''.join(mix_tags)}amix=inputs={len(mix_tags)}:duration=first:dropout_transition=0:normalize=0,"
                f"loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )
            filter_parts.append(amix)
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *inputs,
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ]
        else:
            cmd = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(silent_mp4),
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=r=48000:cl=stereo:d={duration:.3f}",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_mp4),
            ]

        proc = run_subprocess(cmd, check=False)
        if proc.returncode != 0 or not out_mp4.is_file():
            raise RuntimeError(f"Xuất outro_preview.mp4 thất bại: {proc.stderr.strip()}")
    return out_mp4


# ==============================================================================
# NHÁNH DỰ PHÒNG PILLOW + FFMPEG CHO CÁC SHOT V4.1 (NẾU CHROME BỊ CHẶN)
# ==============================================================================


def _render_v4_beat_pillow_fallback(
    beat: dict[str, Any],
    out_clip: Path,
    num_frames: int,
    fps: int = 30,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
) -> Path:
    """Nhánh dự phòng Pillow + FFmpeg cho 5 shot đồ họa khi HyperFrames/Chrome không chạy được."""
    ffmpeg = find_ffmpeg()
    width, height = 1080, 1920
    shot_type = str(beat.get("shot_type") or "kinetic_text")
    params = beat.get("params") or {}

    f_big = _load_font(96, bold=True)
    f_med = _load_font(44, bold=True)
    logo_p = ASSETS_DIR / "hatakey_logo.png"

    src_img: Image.Image | None = None
    src_p = _resolve_asset_file(str(beat.get("image_file") or ""))
    if src_p:
        with Image.open(src_p) as raw:
            src_img = ImageOps.exif_transpose(raw).convert("RGB")

    out_clip.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-frames:v",
        str(num_frames),
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(out_clip),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for fi in range(num_frames):
            p = fi / float(max(1, num_frames - 1))
            im = Image.new("RGBA", (width, height), (7, 13, 25, 255))
            dr = ImageDraw.Draw(im)

            if shot_type == "focus_zoom" and src_img is not None:
                fb = params.get("focus_box") or [0.1, 0.1, 0.8, 0.8]
                fx, fy, fw, fh = [float(x) for x in fb]
                zoom_mult = 1.0 + 0.22 * p
                cw = max(100, int(src_img.width * fw / zoom_mult))
                ch = max(100, int(src_img.height * fh / zoom_mult))
                cx = int((fx + fw / 2 + 0.08 * (p - 0.5)) * src_img.width)
                cy = int((fy + fh / 2) * src_img.height)
                x0 = max(0, min(src_img.width - cw, cx - cw // 2))
                y0 = max(0, min(src_img.height - ch, cy - ch // 2))
                crop = src_img.crop((x0, y0, x0 + cw, y0 + ch))
                fitted = ImageOps.fit(crop, (1080, 1005), method=Image.Resampling.LANCZOS)
                im.paste(fitted, (0, 240))
                dr.rectangle([40, 280, 1040, 1205], outline=(255, 212, 0, 230), width=6)
            else:
                headline = str(
                    (params.get("phrases") or [{}])[0].get("big")
                    or params.get("title")
                    or beat.get("kpi_badge")
                    or shot_type.upper()
                )
                y_shift = int(24 * (0.5 - p))
                dr.rounded_rectangle(
                    [72, 420 + y_shift, 1008, 1040 + y_shift],
                    radius=28,
                    fill=(14, 26, 46, 242),
                    outline=(0, 229, 255, 220),
                    width=4,
                )
                dr.text((120, 540 + y_shift), headline[:22], font=f_big, fill=(255, 212, 0, 255))
                dr.text((120, 710 + y_shift), f"{int(p * 100)}%", font=f_med, fill=(34, 229, 139, 255))

            dr.rectangle([0, 1248, 1080, 1510], fill=(7, 13, 25, 244))
            dr.rectangle([0, 1246, 1080, 1249], fill=(0, 229, 255, 110))
            _draw_white_logo_pill_pil(im, logo_p, pill_width=logo_pill_width, x=40, y=170)

            proc.stdin.write(im.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
    stderr_b = proc.stderr.read() if proc.stderr else b""
    if proc.wait() != 0:
        raise RuntimeError(
            f"Pillow V4.1 fallback thất bại: {stderr_b.decode('utf-8', errors='replace').strip()}"
        )
    return out_clip


# ==============================================================================
# ĐIỀU PHỐI RENDER TOÀN BỘ TRACK HÌNH CÂM V4.1 TỪ TIMELINE.JSON
# ==============================================================================


def render_v4_visual_track(
    timeline_data: dict[str, Any],
    clips_dir: Path,
    engine: str = "auto",
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    theme: str | None = None,
) -> dict[str, Any]:
    """Dựng toàn bộ track hình câm V4.1 đọc từ timeline.json (HyperFrames + HatakeyOutro + FFmpeg broll)."""
    fps = int(timeline_data.get("fps", 30))
    total_dur = float(timeline_data["total_duration"])
    total_frames = int(timeline_data["total_frames"])
    folder_slug = str(timeline_data.get("folder_slug") or "video")
    active_theme = normalize_theme(theme or timeline_data.get("theme"))
    clips_dir.mkdir(parents=True, exist_ok=True)

    flat_beats: list[tuple[int, dict[str, Any]]] = []
    b_global = 0
    for s in timeline_data.get("scenes") or []:
        for b in s.get("beats") or []:
            b_global += 1
            flat_beats.append((b_global, b))

    outro_raw = timeline_data.get("outro") or {}
    has_outro = bool(outro_raw.get("enabled"))

    items: list[dict[str, Any]] = []
    for g_idx, b in flat_beats:
        st = str(b.get("shot_type") or "").strip().lower()
        if st in ("broll", "screen_rec"):
            src_vid = _resolve_broll_or_screenrec_video(b, folder_slug, g_idx)
            if src_vid is not None:
                items.append({"kind": "ffmpeg_video", "beat": b, "src_video": src_vid})
                continue
            print(
                f"[CẢNH BÁO] Beat {g_idx} ({st}): Không có video B-roll khả dụng -> fallback sang focus_zoom.",
                file=sys.stderr,
            )
            b["shot_type"] = "focus_zoom"
            b["layout_type"] = "focus_zoom"
            b["layout_fallback_from"] = st
        items.append({"kind": "graphic", "beat": b})

    segments: list[dict[str, Any]] = []
    for item in items:
        if item["kind"] == "graphic":
            if segments and segments[-1]["kind"] == "graphic":
                segments[-1]["beats"].append(item["beat"])
            else:
                segments.append({"kind": "graphic", "beats": [item["beat"]], "outro": None})
        else:
            segments.append(item)

    if has_outro:
        if segments and segments[-1]["kind"] == "graphic":
            segments[-1]["outro"] = outro_raw
        else:
            segments.append({"kind": "graphic", "beats": [], "outro": outro_raw})

    use_hyperframes = engine in ("auto", "hyperframes")
    if use_hyperframes:
        ok_hf, msg_hf = is_hyperframes_ready()
        if not ok_hf:
            print(f"[CẢNH BÁO] {msg_hf} -> chuyển nhánh dự phòng Pillow.", file=sys.stderr)
            use_hyperframes = False

    rendered_engine = "hyperframes" if use_hyperframes else "pillow_fallback"
    segment_clips: list[Path] = []

    for seg_idx, seg in enumerate(segments, start=1):
        seg_mp4 = clips_dir / f"v4_seg_{seg_idx:02d}.mp4"
        if seg["kind"] == "ffmpeg_video":
            b = seg["beat"]
            params = b.get("params") or {}
            spd = float(params.get("speed", 2.5 if b.get("shot_type") == "screen_rec" else 1.0))
            render_video_shot_ffmpeg(
                src_video=seg["src_video"],
                out_clip=seg_mp4,
                num_frames=int(b["num_frames"]),
                fps=fps,
                speed=spd,
                callout=str(params.get("callout") or ""),
                logo_pill_width=logo_pill_width,
                theme=active_theme,
                is_ai_generated=bool(b.get("is_ai_generated")),
            )
            segment_clips.append(seg_mp4)
            continue

        g_beats = seg["beats"]
        g_outro = seg.get("outro")
        seg_frames = sum(int(b["num_frames"]) for b in g_beats) + (
            int(g_outro["num_frames"]) if g_outro else 0
        )
        seg_start_t = (
            float(g_beats[0]["start_time"])
            if g_beats
            else float(g_outro["start_time"])
        )

        rel_f_cursor = 0
        rel_beats: list[dict[str, Any]] = []
        for b in g_beats:
            nf = int(b["num_frames"])
            rel_beats.append(
                {
                    **b,
                    "rel_start": round(rel_f_cursor / float(fps), 4),
                    "dur": round(nf / float(fps), 4),
                }
            )
            rel_f_cursor += nf

        rel_outro: dict[str, Any] | None = None
        if g_outro:
            onf = int(g_outro["num_frames"])
            rel_outro = {
                **g_outro,
                "rel_start": round(rel_f_cursor / float(fps), 4),
                "dur": round(onf / float(fps), 4),
            }

        if use_hyperframes:
            try:
                _render_hyperframes_segment(
                    segment_beats=rel_beats,
                    expected_frames=seg_frames,
                    total_video_dur=total_dur,
                    segment_start_offset=seg_start_t,
                    out_mp4=seg_mp4,
                    fps=fps,
                    outro_segment=rel_outro,
                    logo_pill_width=logo_pill_width,
                    theme=active_theme,
                    minimal_chrome=bool(timeline_data.get("minimal_chrome", False)),
                )
                segment_clips.append(seg_mp4)
                continue
            except Exception as exc:
                print(
                    f"[CẢNH BÁO] HyperFrames gặp lỗi trên Windows ({exc}) "
                    f"-> kích hoạt nhánh dự phòng Pillow/FFmpeg.",
                    file=sys.stderr,
                )
                use_hyperframes = False
                rendered_engine = "pillow_fallback"

        for bi, b in enumerate(g_beats, start=1):
            fb_clip = clips_dir / f"v4_fb_{seg_idx:02d}_{bi:02d}.mp4"
            _render_v4_beat_pillow_fallback(
                b, fb_clip, int(b["num_frames"]), fps=fps, logo_pill_width=logo_pill_width
            )
            segment_clips.append(fb_clip)
        if g_outro:
            try:
                from video_studio.media_prep import render_outro_clip
            except ImportError:
                from media_prep import render_outro_clip

            outro_clip = clips_dir / "v4_fb_outro.mp4"
            render_outro_clip(
                out_clip=outro_clip,
                num_frames=int(g_outro["num_frames"]),
                config={"width": 1080, "height": 1920, "fps": fps},
                tagline=str(g_outro.get("tagline") or "hatakey.com.vn"),
                subtitle=str(g_outro.get("services") or "PCB · PCBA · Linh kiện chính hãng"),
            )
            segment_clips.append(outro_clip)

    concat_out = clips_dir / "concat_silent.mp4"
    if len(segment_clips) == 1:
        shutil.copy2(segment_clips[0], concat_out)
    else:
        ffmpeg = find_ffmpeg()
        list_file = clips_dir / "v4_concat_list.txt"
        list_file.write_text(
            "\n".join(f"file '{p.name}'" for p in segment_clips) + "\n",
            encoding="utf-8",
        )
        proc = run_subprocess(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_file.name,
                "-c",
                "copy",
                concat_out.name,
            ],
            cwd=clips_dir,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg nối segment V4.1 thất bại: {proc.stderr.strip()}")

    actual_total = _count_frames(concat_out)
    if actual_total != total_frames:
        _normalize_exact_mp4(concat_out, clips_dir / "concat_fixed.mp4", num_frames=total_frames, fps=fps)
        shutil.move(str(clips_dir / "concat_fixed.mp4"), str(concat_out))

    return {
        "concat_video": concat_out,
        "engine_used": rendered_engine,
        "total_frames": _count_frames(concat_out),
    }


def export_openmotion_zip(
    timeline_data: dict[str, Any],
    out_zip: Path,
    audio_wav: Path | None = None,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    theme: str | None = None,
) -> dict[str, Any]:
    """Đóng gói gói dự án HyperFrames chuẩn nhập vào OpenMotion Studio (nexu-io/openmotion), 100% đường dẫn tương đối.

    Cấu trúc xác minh theo nexu-io/openmotion & hyperframes v0.9.93:
    - hyperframes.json ($schema, paths: blocks/components/assets, media.autoProxy)
    - index.html (composition gốc với data-composition-id="main", 100% đường dẫn tương đối ./assets/...)
    - compositions/components/.gitkeep
    - assets/ (ảnh chuẩn hóa, logo, icon, audio WAV nếu có, timeline.json)
    - gsap.min.js, lottie.min.js, outro.css, outro.js, lottie_overlay.css, lottie_overlay.js
    """
    fps = int(timeline_data.get("fps", 30))
    total_dur = float(timeline_data.get("total_duration") or 0.0)
    active_theme = normalize_theme(theme or timeline_data.get("theme"))

    rel_beats: list[dict[str, Any]] = []
    cursor_s = 0.0
    for s in timeline_data.get("scenes") or []:
        for b in s.get("beats") or []:
            nf = int(b.get("num_frames") or 0)
            dur = round(nf / float(fps), 4) if nf > 0 else max(0.3, float(b.get("end_time", 0.0)) - float(b.get("start_time", 0.0)))
            st_type = str(b.get("shot_type") or "kinetic_text").strip().lower()
            bc = {**b, "rel_start": round(cursor_s, 4), "dur": dur}
            if st_type in ("broll", "screen_rec"):
                bc["shot_type"] = "focus_zoom" if bc.get("image_file") else "kinetic_text"
            rel_beats.append(bc)
            cursor_s += dur

    outro_raw = timeline_data.get("outro") or {}
    rel_outro: dict[str, Any] | None = None
    if outro_raw.get("enabled"):
        onf = int(outro_raw.get("num_frames") or int(round(HATAKEY_OUTRO_DURATION_SEC * fps)))
        odur = round(onf / float(fps), 4)
        rel_outro = {**outro_raw, "rel_start": round(cursor_s, 4), "dur": odur}
        cursor_s += odur

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hatakey_openmotion_") as td:
        proj_dir = Path(td)
        _prepare_hyperframes_project(
            proj_dir=proj_dir,
            segment_beats=rel_beats,
            total_dur=max(0.5, cursor_s),
            total_video_dur=max(total_dur, cursor_s),
            segment_start_offset=0.0,
            outro_segment=rel_outro,
            logo_pill_width=logo_pill_width,
            theme=active_theme,
            minimal_chrome=bool(timeline_data.get("minimal_chrome", False)),
        )

        # Tạo cấu trúc chuẩn hyperframes.json & compositions/ theo nexu-io/openmotion
        (proj_dir / "compositions" / "components").mkdir(parents=True, exist_ok=True)
        (proj_dir / "compositions" / "components" / ".gitkeep").write_text("", encoding="utf-8")

        hf_config = {
            "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
            "paths": {
                "blocks": "compositions",
                "components": "compositions/components",
                "assets": "assets",
            },
            "media": {
                "autoProxy": True,
            },
        }
        (proj_dir / "hyperframes.json").write_text(
            json.dumps(hf_config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        if audio_wav and audio_wav.is_file():
            shutil.copy2(audio_wav, proj_dir / "assets" / audio_wav.name)

        # Kiểm chứng 100% đường dẫn tương đối trong index.html (cấm ổ đĩa tuyệt đối hoặc file://)
        idx_html = (proj_dir / "index.html").read_text(encoding="utf-8")
        # Làm sạch khóa đường dẫn gốc trong DATA.assets nếu có ký tự tuyệt đối
        if re.search(r"(?:[A-Za-z]:\\\\|file://)", idx_html):
            raise ValueError("Phát hiện đường dẫn tuyệt đối trong index.html khi xuất OpenMotion ZIP.")

        archived_files: list[str] = []
        with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in sorted(proj_dir.rglob("*")):
                if fp.is_file():
                    arcname = fp.relative_to(proj_dir).as_posix()
                    zf.write(fp, arcname=arcname)
                    archived_files.append(arcname)

    return {
        "zip_path": str(out_zip.resolve()),
        "file_count": len(archived_files),
        "files": archived_files,
        "relative_paths_only": True,
    }
