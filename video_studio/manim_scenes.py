"""Module đồ họa động V3 (Manim Community MIT + nhánh dự phòng Pillow tương đương).

Cung cấp 2 cảnh đồ họa động 1080x1920 @ 30fps qua cùng 1 giao diện gọi:
- render_kpi_card(...)    : nền tối kỹ thuật + tiêu đề nhỏ + 2–3 thẻ số lớn bật nảy (0.6 -> 1.08 -> 1.0)
- render_hook_banner(...) : overlay 0–2.5s có kênh alpha (.mov qtrle) với dải tối mờ,
                            chữ nhấn #FFD400 / #00E5FF, phóng to 0.92 -> 1.0 + gạch chân quét trái -> phải.

Quy tắc bắt buộc:
- Chỉ dùng manim.Text (Pango) font "Segoe UI", CẤM MathTex/Tex.
- Cache theo sha256(layout, nội dung, num_frames, backend).
- Luôn chuẩn hóa FFmpeg (trim/tpad clone frame cuối) cho khớp ĐÚNG num_frames và assert bằng ffprobe.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

try:
    from video_studio.ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )
except ImportError:
    from ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )

configure_stdio()

VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
DEFAULT_GFX_CACHE_DIR = VIDEO_STUDIO_DIR / "output" / "_gfx_cache"


def is_manim_available() -> bool:
    """Kiểm tra xem Manim Community có import được trong môi trường hiện tại không."""
    try:
        import manim  # noqa: F401

        return True
    except Exception:
        return False


def detect_gfx_backend(requested: str = "auto") -> str:
    """Chọn backend đồ họa động: auto -> manim (nếu có) hoặc pillow; cho phép ép pillow|manim."""
    req = str(requested or "auto").strip().lower()
    if req == "pillow":
        return "pillow"
    if req == "manim":
        if not is_manim_available():
            raise RuntimeError(
                "Đã yêu cầu --gfx-backend manim nhưng không import được manim trong .venv."
            )
        return "manim"
    if req == "auto":
        return "manim" if is_manim_available() else "pillow"
    raise ValueError(
        f"gfx_backend không hợp lệ: '{requested}'. Chỉ chấp nhận: auto | manim | pillow."
    )


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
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


def _ensure_ffmpeg_in_path() -> str:
    """Đảm bảo thư mục chứa ffmpeg nằm trong PATH để Manim gọi được ffmpeg nội bộ."""
    ffmpeg = find_ffmpeg()
    ff_dir = str(Path(ffmpeg).parent)
    cur_path = os.environ.get("PATH", "")
    if ff_dir.lower() not in cur_path.lower():
        os.environ["PATH"] = ff_dir + os.pathsep + cur_path
    return ffmpeg


def _assert_exact_frames(video_path: Path, expected_frames: int) -> None:
    """Kiểm chứng bằng ffprobe rằng clip xuất ra có chính xác expected_frames khung hình."""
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
            "stream=width,height,nb_read_frames",
            "-of",
            "json",
            str(video_path),
        ],
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe kiểm tra {video_path} thất bại: {proc.stderr.strip()}")
    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    if not streams:
        raise AssertionError(f"Không tìm thấy luồng video trong {video_path}")
    actual = int(streams[0].get("nb_read_frames") or 0)
    w = int(streams[0].get("width") or 0)
    h = int(streams[0].get("height") or 0)
    if actual != expected_frames:
        raise AssertionError(
            f"Clip đồ họa {video_path.name} lệch số frame: kỳ vọng {expected_frames}, thực tế {actual}."
        )
    if (w, h) != (1080, 1920):
        raise AssertionError(
            f"Clip đồ họa {video_path.name} sai độ phân giải: kỳ vọng 1080x1920, thực tế {w}x{h}."
        )


def _normalize_video_exact_frames(
    src_video: Path,
    dst_video: Path,
    num_frames: int,
    fps: int = 30,
    with_alpha: bool = False,
) -> Path:
    """Chuẩn hóa clip (trim/tpad clone frame cuối) cho khớp ĐÚNG num_frames và assert ffprobe."""
    ffmpeg = find_ffmpeg()
    dst_video.parent.mkdir(parents=True, exist_ok=True)
    target_sec = num_frames / float(fps)
    pad_sec = max(1.0, target_sec + 1.0)

    if with_alpha:
        vf = (
            f"scale=1080:1920,fps={fps},"
            f"tpad=stop_mode=clone:stop_duration={pad_sec:.3f},"
            f"setpts=PTS-STARTPTS,format=argb"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_video),
            "-vf",
            vf,
            "-frames:v",
            str(num_frames),
            "-r",
            str(fps),
            "-c:v",
            "qtrle",
            "-pix_fmt",
            "argb",
            "-an",
            str(dst_video),
        ]
    else:
        vf = (
            f"scale=1080:1920,fps={fps},"
            f"tpad=stop_mode=clone:stop_duration={pad_sec:.3f},"
            f"setpts=PTS-STARTPTS,setsar=1,format=yuv420p"
        )
        cmd = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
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
            "-profile:v",
            "high",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(dst_video),
        ]

    proc = run_subprocess(cmd, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"FFmpeg chuẩn hóa frame đồ họa thất bại: {proc.stderr.strip()}"
        )
    _assert_exact_frames(dst_video, num_frames)
    return dst_video


def _compute_gfx_cache_key(
    layout: str,
    content: dict[str, Any],
    num_frames: int,
    backend: str,
) -> str:
    payload = json.dumps(
        {
            "v": "3.1",
            "layout": layout,
            "content": content,
            "num_frames": int(num_frames),
            "backend": backend,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _bounce_scale(progress: float) -> float:
    """Đường cong bật nảy mượt: 0.6 -> 1.08 -> 1.0 trong [0, 1]."""
    p = max(0.0, min(1.0, progress))
    if p <= 0.65:
        u = p / 0.65
        eased = 1.0 - (1.0 - u) ** 3
        return 0.60 + (1.08 - 0.60) * eased
    u = (p - 0.65) / 0.35
    eased = 1.0 - (1.0 - u) ** 2
    return 1.08 - (1.08 - 1.00) * eased


def _ease_out_cubic(p: float) -> float:
    u = max(0.0, min(1.0, p))
    return 1.0 - (1.0 - u) ** 3


def _wrap_text_for_width(
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 2,
) -> list[str]:
    """Ngắt dòng tự động theo pixel thực tế để không bao giờ tràn mép."""
    words = text.strip().split()
    if not words:
        return []
    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        bb = dummy.textbbox((0, 0), cand, font=font)
        if not cur or (bb[2] - bb[0]) <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    elif cur and len(lines) == max_lines:
        lines[-1] = f"{lines[-1]} {cur}"
    return lines[:max_lines]


# ==============================================================================
# 1. KPI CARD (NỀN TỐI KỸ THUẬT + 2–3 THẺ SỐ LỚN BẬT NẢY 0.6 -> 1.08 -> 1.0)
# ==============================================================================


def _render_kpi_card_pillow(
    kpi_title: str,
    kpi_items: list[dict[str, str]],
    dst_mp4: Path,
    num_frames: int,
    fps: int = 30,
) -> Path:
    """Nhánh Pillow + FFmpeg cho kpi_card (1080x1920, 30fps, đúng num_frames)."""
    ffmpeg = find_ffmpeg()
    width, height = 1080, 1920
    items = kpi_items[:3] if kpi_items else [{"value": "100%", "label": "HOÀN TẤT"}]
    n_items = len(items)

    # Vẽ sẵn nền tối kỹ thuật tĩnh 1 lần
    base_bg = Image.new("RGBA", (width, height), (10, 16, 28, 255))
    bg_draw = ImageDraw.Draw(base_bg)
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(8 + 7 * math.sin(t * math.pi))
        g = int(14 + 14 * (1.0 - abs(t - 0.45)))
        b = int(26 + 24 * (1.0 - abs(t - 0.50)))
        bg_draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

    # Lưới mạch PCB mảnh
    for x in range(0, width, 54):
        bg_draw.line([(x, 0), (x, height)], fill=(20, 38, 62, 255), width=1)
    for y in range(0, height, 54):
        bg_draw.line([(0, y), (width, y)], fill=(20, 38, 62, 255), width=1)

    # Đường mạch trang trí góc trên & dưới
    for y_tr in (290, 1215):
        bg_draw.line([(90, y_tr), (width - 90, y_tr)], fill=(24, 68, 92, 255), width=2)
        bg_draw.ellipse([82, y_tr - 8, 98, y_tr + 8], outline=(0, 229, 255, 255), width=2)
        bg_draw.ellipse([width - 98, y_tr - 8, width - 82, y_tr + 8], outline=(11, 172, 75, 255), width=2)

    # Tiêu đề nhỏ phía trên (vùng y=325..400, tránh logo x=40..180 y=170..245)
    f_title = _load_font(42, bold=True)
    if kpi_title.strip():
        t_lines = _wrap_text_for_width(kpi_title.upper(), f_title, max_width=880, max_lines=2)
        ty = 325
        for tl in t_lines:
            tbb = bg_draw.textbbox((0, 0), tl, font=f_title)
            tw = tbb[2] - tbb[0]
            bg_draw.text(((width - tw) // 2, ty), tl, font=f_title, fill=(0, 229, 255, 255))
            ty += 52

    # Dựng sẵn ảnh từng thẻ số lớn ở kích thước chuẩn (sau đó chỉ cần scale theo đường cong bật nảy)
    accent_palette = [
        (255, 212, 0, 255),   # #FFD400 Vàng nổi bật
        (0, 229, 255, 255),   # #00E5FF Xanh cyan kỹ thuật
        (34, 229, 139, 255),  # #22E58B Xanh lá Hatakey sáng
    ]
    card_w = 880
    card_h = 215 if n_items == 3 else 255
    gap_y = 34 if n_items == 3 else 46
    total_cards_h = n_items * card_h + (n_items - 1) * gap_y
    stage_top = 445
    stage_h = 740
    start_y = stage_top + max(0, (stage_h - total_cards_h) // 2)

    card_sprites: list[tuple[Image.Image, int, int]] = []
    f_val = _load_font(96 if n_items == 3 else 112, bold=True)
    f_lbl = _load_font(42 if n_items == 3 else 46, bold=True)

    for idx, item in enumerate(items):
        val_txt = str(item.get("value") or "").strip()
        lbl_txt = str(item.get("label") or "").strip().upper()
        acc = accent_palette[idx % len(accent_palette)]

        sprite = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sprite)
        sd.rounded_rectangle(
            [0, 0, card_w - 1, card_h - 1],
            radius=28,
            fill=(16, 28, 48, 240),
            outline=(acc[0], acc[1], acc[2], 185),
            width=4,
        )
        # Vạch nhấn dọc bên trái
        sd.rounded_rectangle([18, 26, 34, card_h - 26], radius=8, fill=acc)

        # Auto-fit value font nếu chuỗi số dài
        cur_f_val = f_val
        vbb = sd.textbbox((0, 0), val_txt, font=cur_f_val)
        vw = vbb[2] - vbb[0]
        if vw > 330:
            cur_f_val = _load_font(int((96 if n_items == 3 else 112) * 320 / max(1, vw)), bold=True)
            vbb = sd.textbbox((0, 0), val_txt, font=cur_f_val)
            vw = vbb[2] - vbb[0]
        vh = vbb[3] - vbb[1]
        val_x = 68
        val_y = (card_h - vh) // 2 - vbb[1]
        sd.text((val_x, val_y), val_txt, font=cur_f_val, fill=acc)

        # Nhãn mô tả bên phải
        lbl_x = max(val_x + vw + 38, 360)
        lbl_max_w = card_w - lbl_x - 36
        lbl_lines = _wrap_text_for_width(lbl_txt, f_lbl, max_width=lbl_max_w, max_lines=2)
        line_h = 52
        total_lh = len(lbl_lines) * line_h
        ly = (card_h - total_lh) // 2
        for ln in lbl_lines:
            sd.text((lbl_x, ly), ln, font=f_lbl, fill=(242, 248, 255, 255))
            ly += line_h

        cy = start_y + idx * (card_h + gap_y) + card_h // 2
        card_sprites.append((sprite, width // 2, cy))

    # Chia đều thời điểm xuất hiện trong 70% đầu thời lượng beat
    active_frames = max(12, int(round(num_frames * 0.70)))
    slot = active_frames / float(max(1, n_items))
    anim_frames = max(8, min(16, int(round(slot * 0.85))))

    dst_mp4.parent.mkdir(parents=True, exist_ok=True)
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
        str(dst_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for f_idx in range(num_frames):
            frame = base_bg.copy()
            for idx, (sprite, cx, cy) in enumerate(card_sprites):
                start_f = int(round(idx * slot))
                if f_idx < start_f:
                    continue
                prog = min(1.0, (f_idx - start_f) / float(max(1, anim_frames)))
                sc = _bounce_scale(prog)
                alpha_mult = min(1.0, prog / 0.35)
                nw = max(2, int(round(sprite.width * sc)))
                nh = max(2, int(round(sprite.height * sc)))
                scaled = sprite.resize((nw, nh), Image.Resampling.LANCZOS)
                if alpha_mult < 0.999:
                    r_ch, g_ch, b_ch, a_ch = scaled.split()
                    a_ch = a_ch.point(lambda p: int(p * alpha_mult))
                    scaled = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
                px = cx - nw // 2
                py = cy - nh // 2
                frame.alpha_composite(scaled, dest=(px, py))
            proc.stdin.write(frame.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
    stderr_bytes = proc.stderr.read() if proc.stderr else b""
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(
            f"FFmpeg pipe render kpi_card (Pillow) thất bại: "
            f"{stderr_bytes.decode('utf-8', errors='replace').strip()}"
        )
    _assert_exact_frames(dst_mp4, num_frames)
    return dst_mp4


def _render_kpi_card_manim(
    kpi_title: str,
    kpi_items: list[dict[str, str]],
    dst_mp4: Path,
    num_frames: int,
    fps: int = 30,
) -> Path:
    """Nhánh Manim Community (chỉ dùng manim.Text Pango font Segoe UI, CẤM MathTex/Tex)."""
    _ensure_ffmpeg_in_path()
    from manim import (
        DOWN,
        LEFT,
        RIGHT,
        UP,
        FadeIn,
        Line,
        RoundedRectangle,
        Scene,
        Text,
        UpdateFromAlphaFunc,
        VGroup,
        tempconfig,
    )

    items = kpi_items[:3] if kpi_items else [{"value": "100%", "label": "HOÀN TẤT"}]
    n_items = len(items)
    total_sec = num_frames / float(fps)
    active_sec = max(0.6, total_sec * 0.70)
    per_card_sec = active_sec / float(max(1, n_items))
    anim_sec = max(0.28, min(0.55, per_card_sec * 0.85))
    pause_between = max(0.0, per_card_sec - anim_sec)

    accent_hex = ["#FFD400", "#00E5FF", "#22E58B"]

    class KPICardScene(Scene):
        def construct(self) -> None:
            # 1. Nền lưới PCB kỹ thuật mảnh (frame 9.0 x 16.0 tương ứng 1080 x 1920)
            grid = VGroup()
            for x in [i * 0.45 for i in range(-10, 11)]:
                grid.add(
                    Line(
                        [x, -8.0, 0],
                        [x, 8.0, 0],
                        color="#162842",
                        stroke_width=1.0,
                        stroke_opacity=0.65,
                    )
                )
            for y in [i * 0.45 for i in range(-18, 19)]:
                grid.add(
                    Line(
                        [-4.5, y, 0],
                        [4.5, y, 0],
                        color="#162842",
                        stroke_width=1.0,
                        stroke_opacity=0.65,
                    )
                )
            # 2 đường viền mạch trên & dưới vùng thẻ
            bar_top = Line([-3.8, 5.45, 0], [3.8, 5.45, 0], color="#1A5876", stroke_width=2.5)
            bar_bot = Line([-3.8, -2.15, 0], [3.8, -2.15, 0], color="#1A5876", stroke_width=2.5)
            self.add(grid, bar_top, bar_bot)

            # 2. Tiêu đề nhỏ phía trên (y ≈ +4.9 -> ~y_px=370, dưới logo)
            if kpi_title.strip():
                title_m = Text(
                    kpi_title.strip().upper(),
                    font="Segoe UI",
                    weight="BOLD",
                    font_size=34,
                    color="#00E5FF",
                )
                if title_m.width > 7.6:
                    title_m.scale_to_fit_width(7.6)
                title_m.move_to([0, 4.85, 0])
                self.add(title_m)

            # 3. Dựng 2–3 thẻ số lớn trong vùng an toàn y ∈ [-1.7, +4.1] (trên phụ đề)
            card_w = 7.6
            card_h = 1.72 if n_items == 3 else 2.05
            gap_y = 0.30 if n_items == 3 else 0.42
            total_h = n_items * card_h + (n_items - 1) * gap_y
            center_y = 1.35
            top_y = center_y + total_h / 2.0 - card_h / 2.0

            cards: list[VGroup] = []
            for idx, item in enumerate(items):
                val_txt = str(item.get("value") or "").strip()
                lbl_txt = str(item.get("label") or "").strip().upper()
                acc = accent_hex[idx % len(accent_hex)]

                rect = RoundedRectangle(
                    width=card_w,
                    height=card_h,
                    corner_radius=0.24,
                    fill_color="#101C30",
                    fill_opacity=0.95,
                    stroke_color=acc,
                    stroke_width=3.5,
                )
                stripe = RoundedRectangle(
                    width=0.14,
                    height=card_h - 0.40,
                    corner_radius=0.06,
                    fill_color=acc,
                    fill_opacity=1.0,
                    stroke_width=0,
                )
                stripe.move_to(rect.get_left() + RIGHT * 0.24)

                val_m = Text(
                    val_txt,
                    font="Segoe UI",
                    weight="BOLD",
                    font_size=70 if n_items == 3 else 82,
                    color=acc,
                )
                if val_m.width > 2.75:
                    val_m.scale_to_fit_width(2.75)
                val_m.move_to(rect.get_left() + RIGHT * (0.55 + val_m.width / 2.0))

                lbl_m = Text(
                    lbl_txt,
                    font="Segoe UI",
                    weight="BOLD",
                    font_size=34 if n_items == 3 else 38,
                    color="#F2F8FF",
                )
                lbl_x = max(val_m.get_right()[0] + 0.35, rect.get_left()[0] + 3.0)
                max_lbl_w = rect.get_right()[0] - lbl_x - 0.38
                if lbl_m.width > max_lbl_w:
                    lbl_m.scale_to_fit_width(max(1.5, max_lbl_w))
                lbl_m.move_to([lbl_x + lbl_m.width / 2.0, rect.get_center()[1], 0])

                card = VGroup(rect, stripe, val_m, lbl_m)
                card.move_to([0, top_y - idx * (card_h + gap_y), 0])
                cards.append(card)

            # 4. Bật nảy từng thẻ theo đường cong 0.6 -> 1.08 -> 1.0 trong 70% đầu
            elapsed = 0.0
            for idx, card in enumerate(cards):
                orig = card.copy()
                center = card.get_center().copy()

                def _make_updater(template_mobj: VGroup, pos: Any):
                    def _upd(mob: VGroup, alpha: float) -> None:
                        sc = _bounce_scale(alpha)
                        mob.become(template_mobj.copy().scale(sc).move_to(pos))
                        mob.set_opacity(min(1.0, alpha / 0.35))

                    return _upd

                card.scale(0.6).move_to(center).set_opacity(0.0)
                self.add(card)
                self.play(
                    UpdateFromAlphaFunc(card, _make_updater(orig, center)),
                    run_time=anim_sec,
                )
                card.become(orig)
                elapsed += anim_sec
                if idx < n_items - 1 and pause_between >= 0.04:
                    self.wait(pause_between)
                    elapsed += pause_between

            rem = max(0.05, total_sec - elapsed)
            self.wait(rem)

    with tempfile.TemporaryDirectory(prefix="hatakey_manim_kpi_") as tmpdir:
        tmp_path = Path(tmpdir)
        with tempconfig(
            {
                "pixel_width": 1080,
                "pixel_height": 1920,
                "frame_width": 9.0,
                "frame_height": 16.0,
                "frame_rate": fps,
                "media_dir": str(tmp_path),
                "output_file": "kpi_raw",
                "background_color": "#0A101C",
                "write_to_movie": True,
                "disable_caching": True,
                "verbosity": "ERROR",
                "progress_bar": "none",
            }
        ):
            KPICardScene().render()

        rendered_mp4s = list(tmp_path.rglob("kpi_raw.mp4"))
        if not rendered_mp4s:
            raise RuntimeError("Manim không xuất được tệp kpi_raw.mp4.")
        return _normalize_video_exact_frames(
            rendered_mp4s[0], dst_mp4, num_frames=num_frames, fps=fps, with_alpha=False
        )


def render_kpi_card(
    kpi_title: str,
    kpi_items: list[dict[str, Any]],
    out_clip: Path,
    num_frames: int,
    config: dict[str, Any],
    cache_dir: Path = DEFAULT_GFX_CACHE_DIR,
    backend: str = "auto",
) -> tuple[Path, str]:
    """Hàm gọi thống nhất cho kpi_card (hỗ trợ cache sha256 + tự chọn manim/pillow)."""
    resolved_backend = detect_gfx_backend(backend)
    fps = int(config.get("fps", 30))
    norm_items = [
        {"value": str(it.get("value") or ""), "label": str(it.get("label") or "")}
        for it in (kpi_items or [])
    ]
    key = _compute_gfx_cache_key(
        layout="kpi_card",
        content={"kpi_title": str(kpi_title or ""), "kpi_items": norm_items},
        num_frames=num_frames,
        backend=resolved_backend,
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_mp4 = cache_dir / f"kpi_{key}.mp4"

    if not cached_mp4.is_file():
        if resolved_backend == "manim":
            try:
                _render_kpi_card_manim(
                    kpi_title=str(kpi_title or ""),
                    kpi_items=norm_items,
                    dst_mp4=cached_mp4,
                    num_frames=num_frames,
                    fps=fps,
                )
            except Exception as exc:
                print(
                    f"[CẢNH BÁO] Manim render kpi_card lỗi ({exc}) -> tự chuyển nhánh Pillow.",
                    file=sys.stderr,
                )
                resolved_backend = "pillow"
                key = _compute_gfx_cache_key(
                    layout="kpi_card",
                    content={"kpi_title": str(kpi_title or ""), "kpi_items": norm_items},
                    num_frames=num_frames,
                    backend=resolved_backend,
                )
                cached_mp4 = cache_dir / f"kpi_{key}.mp4"
                if not cached_mp4.is_file():
                    _render_kpi_card_pillow(
                        kpi_title=str(kpi_title or ""),
                        kpi_items=norm_items,
                        dst_mp4=cached_mp4,
                        num_frames=num_frames,
                        fps=fps,
                    )
        else:
            _render_kpi_card_pillow(
                kpi_title=str(kpi_title or ""),
                kpi_items=norm_items,
                dst_mp4=cached_mp4,
                num_frames=num_frames,
                fps=fps,
            )

    out_clip.parent.mkdir(parents=True, exist_ok=True)
    if out_clip.resolve() != cached_mp4.resolve():
        shutil.copy2(cached_mp4, out_clip)
    return out_clip, resolved_backend


# ==============================================================================
# 2. HOOK BANNER (OVERLAY 0–2.5s CÓ KÊNH ALPHA .MOV QTRLE)
# ==============================================================================


def _render_hook_banner_pillow(
    text: str,
    highlight: str,
    dst_mov: Path,
    num_frames: int,
    fps: int = 30,
) -> Path:
    """Nhánh Pillow + FFmpeg cho hook_banner có kênh alpha (0.92 -> 1.0 + gạch chân trái -> phải)."""
    ffmpeg = find_ffmpeg()
    width, height = 1080, 1920
    banner_w, banner_h = 940, 270
    banner_cx, banner_cy = width // 2, 415  # Đặt dưới logo (y=170..245), tránh UI trên

    # Dựng sẵn sprite nền & chữ banner ở độ phân giải gốc để phóng to 0.92 -> 1.0 cực mượt
    base_banner = Image.new("RGBA", (banner_w, banner_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(base_banner)
    bd.rounded_rectangle(
        [0, 0, banner_w - 1, banner_h - 1],
        radius=26,
        fill=(8, 16, 30, 224),
        outline=(0, 229, 255, 190),
        width=3,
    )

    f_hl = _load_font(66, bold=True)
    f_txt = _load_font(42, bold=True)
    hl_str = highlight.strip().upper()
    txt_str = text.strip()

    if hl_str:
        hl_bb = bd.textbbox((0, 0), hl_str, font=f_hl)
        hl_w = hl_bb[2] - hl_bb[0]
        if hl_w > banner_w - 80:
            f_hl = _load_font(int(66 * (banner_w - 90) / max(1, hl_w)), bold=True)
            hl_bb = bd.textbbox((0, 0), hl_str, font=f_hl)
            hl_w = hl_bb[2] - hl_bb[0]
        bd.text(
            ((banner_w - hl_w) // 2, 26),
            hl_str,
            font=f_hl,
            fill=(255, 212, 0, 255),  # #FFD400
        )

    if txt_str:
        t_lines = _wrap_text_for_width(txt_str, f_txt, max_width=banner_w - 80, max_lines=2)
        ty = 114 if hl_str else 68
        for ln in t_lines:
            tbb = bd.textbbox((0, 0), ln, font=f_txt)
            tw = tbb[2] - tbb[0]
            bd.text(
                ((banner_w - tw) // 2, ty),
                ln,
                font=f_txt,
                fill=(0, 229, 255, 255),  # #00E5FF
            )
            ty += 52

    scale_frames = max(6, int(round(0.35 * fps)))
    underline_start = max(2, int(round(0.12 * fps)))
    underline_dur = max(8, int(round(0.60 * fps)))
    fade_out_frames = max(5, int(round(0.25 * fps)))

    dst_mov.parent.mkdir(parents=True, exist_ok=True)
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
        "rgba",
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
        "qtrle",
        "-pix_fmt",
        "argb",
        "-an",
        str(dst_mov),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for f_idx in range(num_frames):
            frame = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            sc_p = _ease_out_cubic(f_idx / float(max(1, scale_frames)))
            sc = 0.92 + 0.08 * sc_p

            # Độ mờ vào & ra êm
            alpha_in = min(1.0, f_idx / float(max(1, int(0.18 * fps))))
            rem_f = num_frames - 1 - f_idx
            alpha_out = min(1.0, rem_f / float(max(1, fade_out_frames)))
            alpha_mult = max(0.0, min(alpha_in, alpha_out))

            banner_cur = base_banner.copy()
            # Gạch chân vàng/xanh chạy từ trái -> phải
            if f_idx >= underline_start:
                u_p = _ease_out_cubic((f_idx - underline_start) / float(max(1, underline_dur)))
                ul_draw = ImageDraw.Draw(banner_cur)
                x0 = 48
                max_len = banner_w - 96
                cur_len = max(8, int(round(max_len * u_p)))
                ul_draw.rounded_rectangle(
                    [x0, banner_h - 24, x0 + cur_len, banner_h - 14],
                    radius=5,
                    fill=(255, 212, 0, 255),
                )

            nw = max(2, int(round(banner_w * sc)))
            nh = max(2, int(round(banner_h * sc)))
            scaled = banner_cur.resize((nw, nh), Image.Resampling.LANCZOS)
            if alpha_mult < 0.999:
                r_ch, g_ch, b_ch, a_ch = scaled.split()
                a_ch = a_ch.point(lambda p: int(p * alpha_mult))
                scaled = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
            frame.alpha_composite(scaled, dest=(banner_cx - nw // 2, banner_cy - nh // 2))
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
    stderr_bytes = proc.stderr.read() if proc.stderr else b""
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(
            f"FFmpeg pipe render hook_banner (Pillow) thất bại: "
            f"{stderr_bytes.decode('utf-8', errors='replace').strip()}"
        )
    _assert_exact_frames(dst_mov, num_frames)
    return dst_mov


def _render_hook_banner_manim(
    text: str,
    highlight: str,
    dst_mov: Path,
    num_frames: int,
    fps: int = 30,
) -> Path:
    """Nhánh Manim Community (transparent=True -> .mov qtrle, chỉ dùng manim.Text font Segoe UI)."""
    _ensure_ffmpeg_in_path()
    from manim import (
        DOWN,
        LEFT,
        RIGHT,
        Create,
        FadeIn,
        FadeOut,
        Line,
        RoundedRectangle,
        Scene,
        Text,
        VGroup,
        tempconfig,
    )

    total_sec = num_frames / float(fps)
    hl_str = highlight.strip().upper()
    txt_str = text.strip()

    class HookBannerScene(Scene):
        def construct(self) -> None:
            banner_w = 7.9
            banner_h = 2.30
            banner_y = 4.55  # Tương ứng y_px ≈ 415 (dưới logo góc trên trái)

            bg = RoundedRectangle(
                width=banner_w,
                height=banner_h,
                corner_radius=0.22,
                fill_color="#08101E",
                fill_opacity=0.88,
                stroke_color="#00E5FF",
                stroke_width=2.8,
            )
            bg.move_to([0, banner_y, 0])

            elems = VGroup(bg)
            if hl_str:
                hl_m = Text(
                    hl_str,
                    font="Segoe UI",
                    weight="BOLD",
                    font_size=54,
                    color="#FFD400",
                )
                if hl_m.width > banner_w - 0.7:
                    hl_m.scale_to_fit_width(banner_w - 0.7)
                hl_m.move_to([0, banner_y + (0.48 if txt_str else 0.08), 0])
                elems.add(hl_m)

            if txt_str:
                # Ngắt 2 dòng gọn nếu câu hook dài
                words = txt_str.split()
                if len(txt_str) > 30 and len(words) >= 4:
                    mid = len(words) // 2
                    display_txt = " ".join(words[:mid]) + "\n" + " ".join(words[mid:])
                else:
                    display_txt = txt_str
                txt_m = Text(
                    display_txt,
                    font="Segoe UI",
                    weight="BOLD",
                    font_size=33,
                    color="#00E5FF",
                    line_spacing=0.9,
                )
                if txt_m.width > banner_w - 0.7:
                    txt_m.scale_to_fit_width(banner_w - 0.7)
                if txt_m.height > 1.05:
                    txt_m.scale_to_fit_height(1.05)
                txt_m.move_to([0, banner_y - (0.34 if hl_str else 0.0), 0])
                elems.add(txt_m)

            # Gạch chân quét trái -> phải
            ul_y = banner_y - banner_h / 2.0 + 0.16
            underline = Line(
                [-banner_w / 2.0 + 0.40, ul_y, 0],
                [banner_w / 2.0 - 0.40, ul_y, 0],
                color="#FFD400",
                stroke_width=7.0,
            )

            # Phóng to mượt 0.92 -> 1.0 + gạch chân chạy trái -> phải
            t_in = min(0.35, total_sec * 0.20)
            t_ul = min(0.60, total_sec * 0.30)
            t_out = min(0.25, total_sec * 0.15)
            t_hold = max(0.05, total_sec - t_in - t_ul - t_out)

            self.play(FadeIn(elems, scale=0.92), run_time=t_in)
            self.play(Create(underline), run_time=t_ul)
            self.wait(t_hold)
            self.play(FadeOut(VGroup(elems, underline)), run_time=t_out)

    with tempfile.TemporaryDirectory(prefix="hatakey_manim_hook_") as tmpdir:
        tmp_path = Path(tmpdir)
        with tempconfig(
            {
                "pixel_width": 1080,
                "pixel_height": 1920,
                "frame_width": 9.0,
                "frame_height": 16.0,
                "frame_rate": fps,
                "media_dir": str(tmp_path),
                "output_file": "hook_raw",
                "transparent": True,
                "movie_file_extension": ".mov",
                "write_to_movie": True,
                "disable_caching": True,
                "verbosity": "ERROR",
                "progress_bar": "none",
            }
        ):
            HookBannerScene().render()

        rendered_movs = list(tmp_path.rglob("hook_raw.mov"))
        if not rendered_movs:
            raise RuntimeError("Manim không xuất được tệp hook_raw.mov có kênh alpha.")
        return _normalize_video_exact_frames(
            rendered_movs[0], dst_mov, num_frames=num_frames, fps=fps, with_alpha=True
        )


def render_hook_banner(
    text: str,
    highlight: str,
    out_overlay: Path,
    num_frames: int,
    config: dict[str, Any],
    cache_dir: Path = DEFAULT_GFX_CACHE_DIR,
    backend: str = "auto",
) -> tuple[Path, str]:
    """Hàm gọi thống nhất cho hook_banner (xuất .mov qtrle có alpha, cache sha256)."""
    resolved_backend = detect_gfx_backend(backend)
    fps = int(config.get("fps", 30))
    key = _compute_gfx_cache_key(
        layout="hook_banner",
        content={"text": str(text or ""), "highlight": str(highlight or "")},
        num_frames=num_frames,
        backend=resolved_backend,
    )
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_mov = cache_dir / f"hook_{key}.mov"

    if not cached_mov.is_file():
        if resolved_backend == "manim":
            try:
                _render_hook_banner_manim(
                    text=str(text or ""),
                    highlight=str(highlight or ""),
                    dst_mov=cached_mov,
                    num_frames=num_frames,
                    fps=fps,
                )
            except Exception as exc:
                print(
                    f"[CẢNH BÁO] Manim render hook_banner lỗi ({exc}) -> tự chuyển nhánh Pillow.",
                    file=sys.stderr,
                )
                resolved_backend = "pillow"
                key = _compute_gfx_cache_key(
                    layout="hook_banner",
                    content={"text": str(text or ""), "highlight": str(highlight or "")},
                    num_frames=num_frames,
                    backend=resolved_backend,
                )
                cached_mov = cache_dir / f"hook_{key}.mov"
                if not cached_mov.is_file():
                    _render_hook_banner_pillow(
                        text=str(text or ""),
                        highlight=str(highlight or ""),
                        dst_mov=cached_mov,
                        num_frames=num_frames,
                        fps=fps,
                    )
        else:
            _render_hook_banner_pillow(
                text=str(text or ""),
                highlight=str(highlight or ""),
                dst_mov=cached_mov,
                num_frames=num_frames,
                fps=fps,
            )

    out_overlay.parent.mkdir(parents=True, exist_ok=True)
    if out_overlay.resolve() != cached_mov.resolve():
        shutil.copy2(cached_mov, out_overlay)
    return out_overlay, resolved_backend
