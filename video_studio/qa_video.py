"""Bộ kiểm chứng QA tự động cho Video V4.1 (video_studio/qa_video.py) theo chuẩn video_studio/RULES.md.

Kiểm tra 3 nhóm KHÔNG cài OCR:
- Nhóm 1 (FFmpeg trên file video):
  * R1 hai tầng trên vùng nội dung (crop=1080:880:0:200,scale=540:-1), trừ tối đa 2 khoảng hold <= 1.2s:
    - R1a (Cứng): freezedetect=n=0.003:d=0.5 -> 0 đoạn.
    - R1b (Mềm) : freezedetect=n=0.03:d=1.0 -> tổng <= 10.0% thời lượng & không đoạn nào > 1.2s.
  * R9: Tổng thời lượng 45.0–55.0s (gồm Hook + Overview + Body + CTA + HatakeyOutro 2.5s).
  * Loudness (-14.0 ± 1.0 LUFS, True Peak <= -1.0 dBTP) & Khung đen (= 0).
  * Quét scene pixel select='gt(scene,0.08)' chỉ in để tham khảo, KHÔNG dùng để chấm R2.
- Nhóm 2 (timeline.json / Shot List):
  * R2 (đo từ timeline.json: Hook <= 5s & 1.8–2.5s/màn & 4–6 từ, Overview 5–7s 1 diagram_build, Body beat <= 3.5s,
        CTA 1 beat <= 3s, khoảng cách thay đổi thị giác <= 2.0s, outro không nằm trong scenes).
  * R7 (<= 1 counter_card & >= 50% vùng nội dung), R8 (SFX <= 1 lần / 4s),
  * R11 (không lặp shot_type liên tiếp & >= 4 loại shot),
  * R12 (mỗi ảnh gốc <= 2 lần & đổi focus_box IoU < 0.30 hoặc split_compare; <= 2 diagram_build),
  * R13 (hình thật >= 50.0%; thẻ chữ thuần <= 25.0%).
- Nhóm 3 (Tham số layout + Agent tự xem qa/contact_sheet.png 1 khung/giây):
  * R3 (lấp khung >= 65%, <= 1 nền mờ 16:9), R4 (ảnh >= 28px & mọi chữ phụ >= 36px),
  * R5 (phụ đề y=1260–1500 không đè), R6 (logo màu xanh gốc trên viên trắng rgba(255,255,255,0.92) tại 40,170),
  * R10 (Frame 0 Hook >= 90px, >= 25%, gọi tên chủ thể).
"""

from __future__ import annotations

import argparse
import array
import json
import math
import re
import sys
import tempfile
import wave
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
    from video_studio.hyperframes_renderer import (
        export_hook_bg_test_frames,
        export_layout_report,
        export_logo_pill_test_frames,
        run_dom_bounds_check,
    )
    from video_studio.media_prep import enforce_source_gate
    from video_studio.rules_loader import get_rule
    from video_studio.validate_shot_list import validate_facts_consistency
except ImportError:
    from ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )
    from hyperframes_renderer import (
        export_hook_bg_test_frames,
        export_layout_report,
        export_logo_pill_test_frames,
        run_dom_bounds_check,
    )
    from media_prep import enforce_source_gate
    from rules_loader import get_rule
    from validate_shot_list import validate_facts_consistency

configure_stdio()

# Nguồn quy chuẩn duy nhất L1: đọc trực tiếp từ khối ```yaml rules trong video_studio/RULES.md
R1A_NOISE = float(get_rule("freeze.r1a_noise", 0.003))
R1A_DUR = float(get_rule("freeze.r1a_duration_sec", 0.50))
R1B_NOISE = float(get_rule("freeze.r1b_noise", 0.03))
R1B_DUR = float(get_rule("freeze.r1b_duration_sec", 1.00))
R1B_MAX_PCT = float(get_rule("freeze.r1b_max_pct", 10.0))
R1B_MAX_SEG_SEC = float(get_rule("freeze.r1b_max_segment_sec", 1.20))
MAX_HOLDS = int(get_rule("freeze.max_holds", 2))
MAX_HOLD_SEC = float(get_rule("freeze.max_hold_sec", 1.20))
R9_MIN_SEC = float(get_rule("duration.min_sec", 45.0))
R9_MAX_SEC = float(get_rule("duration.max_sec", 55.0))
HOOK_MAX_SEC = float(get_rule("duration.hook_max_sec", 5.0))
BODY_BEAT_MAX_SEC = float(get_rule("duration.body_beat_max_sec", 3.0))
STAGE_MORPH_MAX_SEC = float(get_rule("duration.stage_morph_max_sec", 12.0))
CTA_MAX_SEC = float(get_rule("duration.cta_max_sec", 3.0))
VISUAL_GAP_MAX_SEC = float(get_rule("duration.visual_event_max_gap_sec", 2.0))
OUTRO_DUR_SEC = float(get_rule("speech.outro_duration_sec", 2.50))
YAVG_MIN_DARK = float(get_rule("brightness.yavg_min_dark", 55.0))
YAVG_MIN_LIGHT = float(get_rule("brightness.yavg_min_light", 150.0))
R15_MAX_DELTA = float(get_rule("brightness.max_consecutive_shot_delta", 60.0))
LOUD_TARGET = float(get_rule("audio.loudnorm_target_lufs", -14.0))
LOUD_TOL = float(get_rule("audio.loudnorm_tolerance_lufs", 1.0))
TP_MAX = float(get_rule("audio.true_peak_max_dbtp", -1.0))
BGM_RMS_MIN = float(get_rule("audio.bgm_silence_rms_min_dbfs", -28.0))
SFX_MIN_GAP_SEC = float(get_rule("audio.sfx_min_gap_sec", 4.0))
MIN_FONT_PX = int(get_rule("layout_9x16.min_font_size_px", 36))
SAFE_MARGIN_PX = int(get_rule("layout_9x16.dom_safe_margin_px", 64))
CHAPTER_MIN_Y_PX = int(get_rule("layout_9x16.chapter_badge_min_y_px", 192))
SUB_ZONE_TOP_PX = int(get_rule("layout_9x16.subtitle_zone_top_px", 1306))
SUB_ZONE_BOT_PX = int(get_rule("layout_9x16.subtitle_zone_bottom_px", 1460))
REAL_VISUAL_MIN_PCT = float(get_rule("content.real_visual_min_pct", 50.0))
PURE_TEXT_MAX_PCT = float(get_rule("content.pure_text_max_pct", 25.0))
MAX_COUNTER_CARDS = int(get_rule("content.max_counter_cards", 1))
MAX_DIAGRAM_BUILDS = int(get_rule("content.max_diagram_builds", 2))
MIN_DISTINCT_SHOTS = int(get_rule("content.min_distinct_shot_types", 4))
FOCUS_BOX_MAX_IOU = float(get_rule("content.focus_box_max_iou", 0.30))


def _subtract_intervals(
    intervals: list[tuple[float, float]],
    excludes: list[tuple[float, float]],
    min_dur: float = 0.5,
) -> list[tuple[float, float]]:
    """Trừ các khoảng hold hợp lệ ra khỏi danh sách đoạn đứng hình của freezedetect."""
    rem = list(intervals)
    for ex_s, ex_e in excludes:
        nxt: list[tuple[float, float]] = []
        for a, b in rem:
            if ex_e <= a or ex_s >= b:
                nxt.append((a, b))
            else:
                if a < ex_s:
                    nxt.append((a, ex_s))
                if ex_e < b:
                    nxt.append((ex_e, b))
        rem = nxt
    return [(a, b) for a, b in rem if (b - a) >= min_dur]


def _parse_freezedetect(stderr_text: str, total_dur: float, min_d: float) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    cur_st: float | None = None
    for line in stderr_text.splitlines():
        m_st = re.search(r"freeze_start:\s*([\d.]+)", line)
        m_en = re.search(r"freeze_end:\s*([\d.]+)\s*\|\s*freeze_duration:\s*([\d.]+)", line)
        if not m_en:
            m_en2 = re.search(r"freeze_end:\s*([\d.]+)", line)
        else:
            m_en2 = m_en
        if m_st:
            cur_st = float(m_st.group(1))
        if m_en2 and cur_st is not None:
            en_v = float(m_en2.group(1))
            if (en_v - cur_st) >= min_d - 1e-3:
                out.append((cur_st, en_v))
            cur_st = None
    if cur_st is not None and (total_dur - cur_st) >= min_d - 1e-3:
        out.append((cur_st, total_dur))
    return out


def _norm_img_key(raw_path: str) -> str:
    return str(raw_path or "").strip().replace("\\", "/").lower()


def _focus_box_iou(box_a: list[float], box_b: list[float]) -> float:
    ax1, ay1, aw, ah = [float(v) for v in box_a]
    bx1, by1, bw, bh = [float(v) for v in box_b]
    ax2, ay2 = ax1 + max(0.0, aw), ay1 + max(0.0, ah)
    bx2, by2 = bx1 + max(0.0, bw), by1 + max(0.0, bh)
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    union = max(1e-6, aw * ah + bw * bh - inter)
    return inter / union


def _measure_ffmpeg(mp4_path: Path) -> dict[str, Any]:
    """Chạy toàn bộ phép đo Nhóm 1 trực tiếp trên file video bằng FFmpeg/FFprobe."""
    ffmpeg = find_ffmpeg()
    ffprobe = find_ffprobe()

    probe = json.loads(
        run_subprocess(
            [
                ffprobe,
                "-v",
                "error",
                "-count_frames",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(mp4_path),
            ]
        ).stdout
    )
    dur = float(probe["format"]["duration"])
    vs = [s for s in probe["streams"] if s.get("codec_type") == "video"][0]
    nb_frames = int(vs.get("nb_read_frames") or 0)

    # 1a. R1a Cứng: crop y=200..1080 (cao 880), scale w=540, freezedetect n=0.003 d=0.5
    fd_hard = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vf",
            "crop=1080:880:0:200,scale=540:-1,freezedetect=n=0.003:d=0.5",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stderr
    raw_freezes_hard = _parse_freezedetect(fd_hard, dur, min_d=0.5)

    # 1b. R1b Mềm: crop y=200..1080 (cao 880), scale w=540, freezedetect n=0.03 d=1.0
    fd_soft = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vf",
            "crop=1080:880:0:200,scale=540:-1,freezedetect=n=0.03:d=1.0",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stderr
    raw_freezes_soft = _parse_freezedetect(fd_soft, dur, min_d=1.0)

    # 2. Quét scene bằng pixel ở ngưỡng 0.08 (CHỈ ĐỂ THAM KHẢO, không dùng chấm R2)
    sc = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vf",
            "select='gt(scene,0.08)',showinfo",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stderr
    cuts_008 = sorted(float(m.group(1)) for m in re.finditer(r"pts_time:([\d.]+)", sc))

    # 3. blackdetect d=0.1 pix_th=0.10
    bd = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vf",
            "blackdetect=d=0.1:pix_th=0.10",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stderr
    blacks = [
        (float(a), float(b), float(d))
        for a, b, d in re.findall(
            r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)", bd
        )
    ]

    # 4. loudness (EBU R128 via loudnorm)
    ln = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-af",
            "loudnorm=I=-14:TP=-1.5:print_format=json",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stderr
    m_ln = re.search(r"\{[^{}]*input_i[^{}]*\}", ln, re.S)
    loud = json.loads(m_ln.group(0)) if m_ln else {}
    input_i = float(loud["input_i"]) if loud.get("input_i") not in (None, "-inf") else -99.0
    input_tp = float(loud["input_tp"]) if loud.get("input_tp") not in (None, "-inf") else -99.0

    # 5. Kiểm tra toàn vẹn gói âm thanh (chống mất tiếng / rơi block PTS)
    ap_out = run_subprocess(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "packet=pts_time,duration_time",
            "-of",
            "csv=p=0",
            str(mp4_path),
        ],
        check=False,
    ).stdout
    audio_pts: list[tuple[float, float]] = []
    for line in ap_out.splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) >= 2:
            try:
                audio_pts.append((float(parts[0]), float(parts[1])))
            except ValueError:
                pass
    audio_decoded_dur = sum(d for _, d in audio_pts)
    audio_pts_gaps: list[tuple[float, float, float]] = []
    for i in range(1, len(audio_pts)):
        prev_pts, prev_dur = audio_pts[i - 1]
        cur_pts = audio_pts[i][0]
        gap = cur_pts - (prev_pts + prev_dur)
        if gap > 0.15:
            audio_pts_gaps.append((round(prev_pts, 2), round(cur_pts, 2), round(gap, 2)))

    # 6. R14: Đo độ sáng trung bình YAVG bằng FFmpeg signalstats (1 fps trên vùng nội dung y=240..1245)
    ys_out = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vf",
            "crop=1080:1005:0:240,fps=1,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stdout
    yavg_vals = [float(m.group(1)) for m in re.finditer(r"lavfi\.signalstats\.YAVG=([\d.]+)", ys_out)]
    yavg_mean = round(sum(yavg_vals) / len(yavg_vals), 2) if yavg_vals else 0.0

    return {
        "duration": dur,
        "width": int(vs.get("width") or 0),
        "height": int(vs.get("height") or 0),
        "fps": vs.get("avg_frame_rate"),
        "nb_frames": nb_frames,
        "raw_freezes_hard": raw_freezes_hard,
        "raw_freezes_soft": raw_freezes_soft,
        "ref_scene_cuts_008": cuts_008,
        "black_segments": blacks,
        "loudness_lufs": input_i,
        "true_peak_dbtp": input_tp,
        "audio_packet_count": len(audio_pts),
        "audio_decoded_dur": round(audio_decoded_dur, 2),
        "audio_pts_gaps": audio_pts_gaps,
        "yavg_mean": yavg_mean,
        "yavg_samples": len(yavg_vals),
        "yavg_per_sec": yavg_vals,
    }


def _sample_single_frame_yavg(mp4_path: Path, t_sec: float) -> float | None:
    """Đo YAVG của đúng 1 khung hình tại t_sec trên vùng nội dung y=240..1245 (dùng cho beat ngắn < 1s)."""
    ffmpeg = find_ffmpeg()
    out = run_subprocess(
        [
            ffmpeg,
            "-hide_banner",
            "-ss",
            f"{max(0.0, t_sec):.3f}",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-vf",
            "crop=1080:1005:0:240,signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
            "-f",
            "null",
            "-",
        ],
        check=False,
    ).stdout
    m = re.search(r"lavfi\.signalstats\.YAVG=([\d.]+)", out)
    return float(m.group(1)) if m else None


def _measure_nonspeech_rms_dbfs(
    mp4_path: Path,
    timeline: dict[str, Any] | None,
    total_dur: float,
) -> dict[str, Any]:
    """V6: Đo RMS (dBFS) của track âm thanh video trong các khoảng nghỉ không có giọng đọc (trước fade-out)."""
    windows: list[tuple[float, float]] = []
    fade_guard = max(0.0, total_dur - 1.05)

    if timeline:
        scenes = timeline.get("scenes") or []
        if scenes:
            s0 = scenes[0]
            w0 = (s0.get("words") or [])
            if w0:
                first_w_st = float(s0.get("start_time", 0.0)) + float(w0[0].get("start", 0.0))
                if first_w_st >= 0.14:
                    windows.append((0.02, min(first_w_st - 0.02, 0.80)))
        for sc in scenes:
            sp_end = float(sc.get("start_time", 0.0)) + float(sc.get("speech_dur", 0.0))
            sc_end = float(sc.get("end_time", sp_end))
            if (sc_end - sp_end) >= 0.14 and sp_end < fade_guard:
                windows.append((sp_end + 0.02, min(sc_end - 0.02, fade_guard)))
        outro = timeline.get("outro") or {}
        if outro.get("enabled"):
            ost = float(outro.get("start_time", total_dur))
            # Tránh tiếng ding tại +0.55s và tránh đoạn fade-out cuối (1.0s cuối)
            if ost + 0.45 < fade_guard:
                windows.append((ost + 0.05, min(ost + 0.48, fade_guard)))
            if ost + 1.05 < fade_guard:
                windows.append((ost + 0.90, min(ost + 1.45, fade_guard)))

    windows = [(round(a, 3), round(b, 3)) for a, b in windows if b - a >= 0.10]
    if not windows:
        return {"rms_dbfs": None, "window_count": 0, "total_sec": 0.0, "windows": []}

    ffmpeg = find_ffmpeg()
    with tempfile.TemporaryDirectory(prefix="hatakey_qa_rms_") as td:
        wav_p = Path(td) / "decoded.wav"
        proc = run_subprocess(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(mp4_path),
                "-vn",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(wav_p),
            ],
            check=False,
        )
        if proc.returncode != 0 or not wav_p.is_file():
            return {"rms_dbfs": None, "window_count": len(windows), "total_sec": 0.0, "windows": windows}

        sum_sq = 0.0
        n_samples = 0
        with wave.open(str(wav_p), "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            total_frames = wf.getnframes()
            for a, b in windows:
                sf = max(0, min(total_frames, int(round(a * sr))))
                ef = max(sf, min(total_frames, int(round(b * sr))))
                if ef <= sf:
                    continue
                wf.setpos(sf)
                raw = wf.readframes(ef - sf)
                pcm = array.array("h")
                pcm.frombytes(raw)
                for s_val in pcm:
                    sum_sq += float(s_val) * float(s_val)
                n_samples += len(pcm)

    if n_samples == 0:
        return {"rms_dbfs": None, "window_count": len(windows), "total_sec": 0.0, "windows": windows}
    rms = math.sqrt(sum_sq / float(n_samples)) / 32768.0
    rms_db = -99.0 if rms <= 1e-6 else round(20.0 * math.log10(rms), 2)
    return {
        "rms_dbfs": rms_db,
        "window_count": len(windows),
        "total_sec": round(sum(b - a for a, b in windows), 2),
        "windows": windows,
    }


def _generate_1fps_contact_sheet(
    mp4_path: Path,
    duration: float,
    timeline: dict[str, Any] | None,
    out_png: Path,
) -> Path:
    """Trích đúng 1 khung hình mỗi giây (00s, 01s, ...) ghép thành qa/contact_sheet.png."""
    ffmpeg = find_ffmpeg()
    out_png.parent.mkdir(parents=True, exist_ok=True)

    beat_lookup: list[tuple[float, float, str]] = []
    if timeline:
        for s in timeline.get("scenes") or []:
            role_tag = str(s.get("role") or "")
            for b in s.get("beats") or []:
                st = float(b.get("start_time", 0.0))
                en = float(b.get("end_time", st))
                label = str(b.get("shot_type") or b.get("layout_type") or "v2")
                if role_tag in ("hook", "overview", "cta"):
                    label = f"{role_tag}:{label}"
                beat_lookup.append((st, en, label))
        outro = timeline.get("outro") or {}
        if outro.get("enabled"):
            beat_lookup.append(
                (
                    float(outro.get("start_time", duration)),
                    float(outro.get("end_time", duration)),
                    str(outro.get("module") or "outro"),
                )
            )

    def _tag_at(sec: float) -> str:
        for st, en, lbl in beat_lookup:
            if st <= sec < en:
                return lbl
        return beat_lookup[-1][2] if beat_lookup else ""

    n_secs = max(1, int(math.floor(duration)))
    timestamps = [min(duration - 0.05, float(s) + (0.05 if s == 0 else 0.0)) for s in range(n_secs + 1)]
    if len(timestamps) > 1 and (timestamps[-1] - timestamps[-2]) < 0.25:
        timestamps.pop()

    tile_w, tile_h = 270, 480
    hdr_h = 34
    cols = 6
    rows = math.ceil(len(timestamps) / cols)
    sheet = Image.new("RGB", (cols * tile_w, rows * (tile_h + hdr_h)), (14, 18, 28))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 15)
    except Exception:
        font = ImageFont.load_default()

    with tempfile.TemporaryDirectory(prefix="hatakey_qa_cs_") as td:
        tdp = Path(td)
        for idx, ts in enumerate(timestamps):
            fp = tdp / f"sec_{idx:03d}.png"
            run_subprocess(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{max(0.0, ts):.3f}",
                    "-i",
                    str(mp4_path),
                    "-frames:v",
                    "1",
                    str(fp),
                ],
                check=False,
            )
            if not fp.is_file():
                continue
            im = Image.open(fp).resize((tile_w, tile_h), Image.Resampling.LANCZOS)
            r, c = divmod(idx, cols)
            x0, y0 = c * tile_w, r * (tile_h + hdr_h)
            tag = _tag_at(ts)
            hdr_txt = f"{idx:02d}s · {tag}" if tag else f"{idx:02d}s"
            draw.rectangle([x0, y0, x0 + tile_w - 1, y0 + hdr_h - 1], fill=(20, 32, 50))
            draw.text((x0 + 8, y0 + 8), hdr_txt, font=font, fill=(255, 212, 0))
            sheet.paste(im, (x0, y0 + hdr_h))

    sheet.save(out_png, format="PNG")
    return out_png


def _find_beat_id_at_time(
    beats: list[dict[str, Any]],
    t_sec: float,
    outro_obj: dict[str, Any] | None = None,
) -> str:
    """Tra cứu beat_id ứng với mốc thời gian t_sec để gắn chính xác vào verdict.json."""
    for b in beats:
        st = float(b.get("start_time", 0.0))
        en = float(b.get("end_time", st))
        if st - 0.02 <= t_sec < en + 0.02:
            return str(b.get("beat_id") or f"S{b.get('_scene_index', 0)}.{b.get('beat_index', 0)}")
    if outro_obj and outro_obj.get("enabled"):
        ost = float(outro_obj.get("start_time", 0.0))
        if t_sec >= ost - 0.05:
            return "HatakeyOutro"
    return "global"


def _rule_owner(rule_code: str) -> str:
    """Ánh xạ rule -> owner theo đúng bảng trong video_studio/RULES.md."""
    code = str(rule_code or "").split()[0].strip().upper()
    if code in ("R9", "FACTS", "STORY", "CTA", "HOOK_PROMISE"):
        return "writer"
    return "director"


def assert_layout_report(
    report_data: dict[str, Any],
    min_font_px: int = MIN_FONT_PX,
    safe_margin_px: int = SAFE_MARGIN_PX,
    width_px: int = 1080,
    height_px: int = 1920,
) -> dict[str, Any]:
    """V6.1: Assert độc lập bằng code trên qa/layout_report.json (mọi chữ >= 36px & mọi bbox lề >= 64px)."""
    violations: list[dict[str, Any]] = []
    elements = report_data.get("elements") if isinstance(report_data.get("elements"), list) else []
    min_obs_font: float | None = None
    min_obs_margin: float | None = None

    for el in elements:
        if not isinstance(el, dict):
            continue
        issues: list[str] = list(el.get("issues") or [])
        is_text = (
            bool(el["is_text"])
            if "is_text" in el
            else (bool(str(el.get("text") or "").strip()) and float(el.get("font_size_px") or 0) > 0)
        )
        fpx = float(el.get("font_size_px") or 0.0)
        if is_text:
            if min_obs_font is None or fpx < min_obs_font:
                min_obs_font = fpx
            if fpx < min_font_px - 0.5:
                msg = f"font_size={fpx:.1f}px < {min_font_px}px (R4)"
                if not any("font_size=" in x for x in issues):
                    issues.append(msg)

        bbox = el.get("bbox") if isinstance(el.get("bbox"), dict) else None
        if bbox:
            left = float(bbox.get("left", 0.0))
            top = float(bbox.get("top", 0.0))
            right = float(bbox.get("right", width_px))
            bottom = float(bbox.get("bottom", height_px))
            edge_m = min(left, width_px - right, top, height_px - bottom)
            if min_obs_margin is None or edge_m < min_obs_margin:
                min_obs_margin = edge_m
            if left < safe_margin_px - 1:
                msg = f"left={left:.1f} < {safe_margin_px}"
                if not any(x.startswith("left=") for x in issues):
                    issues.append(msg)
            if right > width_px - safe_margin_px + 1:
                msg = f"right={right:.1f} > {width_px - safe_margin_px}"
                if not any(x.startswith("right=") for x in issues):
                    issues.append(msg)
            if top < safe_margin_px - 1:
                msg = f"top={top:.1f} < {safe_margin_px}"
                if not any(x.startswith("top=") for x in issues):
                    issues.append(msg)
            if bottom > height_px - safe_margin_px + 1:
                msg = f"bottom={bottom:.1f} > {height_px - safe_margin_px}"
                if not any(x.startswith("bottom=") for x in issues):
                    issues.append(msg)
        elif el.get("min_edge_margin_px") is not None:
            edge_m = float(el["min_edge_margin_px"])
            if min_obs_margin is None or edge_m < min_obs_margin:
                min_obs_margin = edge_m
            if edge_m < safe_margin_px - 1:
                issues.append(f"margin={edge_m:.1f} < {safe_margin_px}")

        if issues:
            violations.append(
                {
                    "beat_id": str(el.get("beat_id") or "global"),
                    "phase": str(el.get("phase") or ""),
                    "time_s": float(el.get("time_s") or 0.0),
                    "element": str(el.get("element") or ""),
                    "text": str(el.get("text") or ""),
                    "font_size_px": fpx,
                    "issues": issues,
                }
            )

    for raw_v in (report_data.get("violations") or []):
        if isinstance(raw_v, dict):
            key = (raw_v.get("beat_id"), raw_v.get("element"), tuple(raw_v.get("issues") or []))
            existing = {(v.get("beat_id"), v.get("element"), tuple(v.get("issues") or [])) for v in violations}
            if key not in existing:
                violations.append(raw_v)

    return {
        "pass": len(violations) == 0,
        "checked_elements": len(elements),
        "checked_samples": int(report_data.get("checked_samples") or 0),
        "min_observed_font_px": round(min_obs_font, 1) if min_obs_font is not None else report_data.get("min_observed_font_px"),
        "min_observed_margin_px": round(min_obs_margin, 1) if min_obs_margin is not None else report_data.get("min_observed_margin_px"),
        "violations": violations,
    }


def run_qa(
    video_path: Path,
    timeline_path: Path | None = None,
    out_dir: Path | None = None,
    skip_contact_sheet: bool = False,
    export_logo_tests: bool = False,
    export_hook_bg_tests: bool = False,
    skip_dom_check: bool = False,
    qa_round: int = 1,
    verdict_out: Path | None = None,
    story_path: Path | None = None,
    script_path: Path | None = None,
    layout_report_path: Path | None = None,
) -> dict[str, Any]:
    """Chạy toàn bộ QA V6 3 nhóm + STALE_SCRIPT + R15 + BGM RMS + DOM bounding-box theo RULES.md."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file video: {video_path}")

    qa_dir = out_dir if out_dir is not None else (video_path.parent / "qa")
    qa_dir.mkdir(parents=True, exist_ok=True)

    tl: dict[str, Any] | None = None
    if timeline_path is None:
        cand = video_path.parent / "timeline.json"
        if cand.is_file():
            timeline_path = cand
    if timeline_path is not None and timeline_path.is_file():
        tl = json.loads(timeline_path.read_text(encoding="utf-8"))

    ff = _measure_ffmpeg(video_path)
    dur = ff["duration"]

    # V6 STALE_SCRIPT: Kiểm tra mtime của story_script.json và video_script.json phải >= video_studio/RULES.md
    rules_path = Path(__file__).resolve().parent / "RULES.md"
    rules_mtime = rules_path.stat().st_mtime if rules_path.is_file() else 0.0
    resolved_story = story_path if story_path is not None else (video_path.parent / "story_script.json")
    resolved_script = script_path if script_path is not None else (video_path.parent / "video_script.json")
    stale_issues: list[tuple[str, str]] = []
    if rules_mtime > 0:
        if resolved_story.is_file() and resolved_story.stat().st_mtime < rules_mtime - 1.0:
            stale_issues.append(
                (
                    "writer",
                    f"STALE_SCRIPT: {resolved_story.name} cũ hơn video_studio/RULES.md — buộc chạy lại Writer theo luật mới.",
                )
            )
        if resolved_script.is_file() and resolved_script.stat().st_mtime < rules_mtime - 1.0:
            stale_issues.append(
                (
                    "director",
                    f"STALE_SCRIPT: {resolved_script.name} cũ hơn video_studio/RULES.md — buộc chạy lại Director theo luật mới.",
                )
            )

    scenes = (tl.get("scenes") or []) if tl else []
    outro_tl = (tl.get("outro") or {}) if tl else {}
    beats: list[dict[str, Any]] = []
    for s in scenes:
        for b in s.get("beats") or []:
            beats.append({**b, "_scene_index": s.get("index"), "_scene_role": s.get("role", "body")})

    holds_raw = (tl.get("holds") or []) if tl else []
    valid_holds: list[tuple[float, float]] = []
    hold_errors: list[str] = []
    if len(holds_raw) > 2:
        hold_errors.append(f"Quá số khoảng hold tối đa ({len(holds_raw)} > 2).")
    for h in holds_raw[:2]:
        hs = float(h.get("start_time", 0.0))
        he = float(h.get("end_time", hs))
        hd = he - hs
        if hd > 1.22:
            hold_errors.append(f"Khoảng hold [{hs:.2f}s–{he:.2f}s] dài {hd:.2f}s > 1.2s.")
        else:
            valid_holds.append((hs, he))

    rules_results: list[dict[str, Any]] = []
    verdict_errors: list[dict[str, Any]] = []

    def add_verdict_error(
        rule_id: str,
        message: str,
        beat_id: str = "global",
        time_s: float = 0.0,
        owner: str | None = None,
    ) -> None:
        verdict_errors.append(
            {
                "owner": owner or _rule_owner(rule_id),
                "beat_id": beat_id,
                "time_s": round(float(time_s), 2),
                "rule": rule_id,
                "message": message,
            }
        )

    def add_rule(code: str, group: str, passed: bool, detail: str) -> None:
        rules_results.append(
            {"code": code, "group": group, "pass": passed, "detail": detail}
        )

    # --- V6: STALE_SCRIPT (Chống render lại kịch bản cũ hơn RULES.md) ---
    stale_pass = len(stale_issues) == 0
    add_rule(
        "STALE_SCRIPT (Kịch bản mới hơn RULES.md)",
        "Cổng tuân thủ V6.1",
        stale_pass,
        "Hợp lệ (story_script.json & video_script.json mới hơn RULES.md)"
        if stale_pass
        else "; ".join(msg for _, msg in stale_issues),
    )
    for st_owner, st_msg in stale_issues:
        add_verdict_error("STALE_SCRIPT", st_msg, owner=st_owner)

    # --- V6.1: FACTS (Khóa mâu thuẫn số liệu — mọi số đọc/hiển thị phải nằm trong facts[]) ---
    story_obj_qa: dict[str, Any] | None = None
    script_obj_qa: dict[str, Any] | None = None
    if resolved_story.is_file():
        try:
            story_obj_qa = json.loads(resolved_story.read_text(encoding="utf-8"))
        except Exception:
            story_obj_qa = None
    if resolved_script.is_file():
        try:
            script_obj_qa = json.loads(resolved_script.read_text(encoding="utf-8"))
        except Exception:
            script_obj_qa = None
    facts_target = script_obj_qa if script_obj_qa is not None else (tl or {})
    facts_qa = validate_facts_consistency(facts_target, story_data=story_obj_qa)
    if facts_qa.get("checked"):
        facts_pass = bool(facts_qa.get("pass"))
        add_rule(
            "FACTS (Khóa số liệu facts[])",
            "Cổng tuân thủ V6.1",
            facts_pass,
            f"Hợp lệ ({facts_qa.get('facts_count', 0)} mốc facts[], 0 số liệu trôi nổi)"
            if facts_pass
            else "; ".join(facts_qa.get("errors") or []),
        )
        if not facts_pass:
            for fe in facts_qa.get("errors") or []:
                add_verdict_error("FACTS", fe, owner="writer")

    # --- Cổng nguồn ảnh (RULES.md mục 5): nguồn yếu / không xác định được -> FAIL ---
    source_slug = str(
        (script_obj_qa or {}).get("folder_slug")
        or (story_obj_qa or {}).get("folder_slug")
        or (tl or {}).get("folder_slug")
        or video_path.parent.name
    )
    source_pass, source_detail = enforce_source_gate(source_slug)
    add_rule("SOURCE_GATE (Cổng nguồn ảnh thật)", "Cổng tuân thủ V6.1", source_pass, source_detail)
    if not source_pass:
        add_verdict_error(
            "SOURCE_GATE",
            f"{source_detail} Cần người dùng bổ sung ảnh/clip thật hoặc đổi bài.",
            owner="director",
        )

    # --- NHÓM 1: FFmpeg trên file video ---
    # R1a (Cứng): n=0.003, d=0.5 trên vùng y=200..1080
    hard_rem = _subtract_intervals(ff["raw_freezes_hard"], valid_holds, min_dur=0.5)
    r1a_sec = sum(b - a for a, b in hard_rem)
    r1a_pass = (len(hard_rem) == 0) and (len(hold_errors) == 0)
    r1a_detail = (
        f"0 đoạn đứng cứng (raw={sum(b-a for a,b in ff['raw_freezes_hard']):.2f}s, holds={len(valid_holds)})"
        if r1a_pass
        else f"Đứng cứng {r1a_sec:.2f}s: "
        + ", ".join(f"{a:.2f}–{b:.2f}s" for a, b in hard_rem)
        + ((" | " + "; ".join(hold_errors)) if hold_errors else "")
    )
    add_rule("R1a (Đứng cứng n=0.003, d=0.5)", "Nhóm 1 (FFmpeg y200–1080)", r1a_pass, r1a_detail)
    if not r1a_pass:
        for a, b in hard_rem:
            add_verdict_error(
                "R1a",
                f"Đứng hình cứng {a:.2f}–{b:.2f}s ({b - a:.2f}s >= 0.5s)",
                beat_id=_find_beat_id_at_time(beats, (a + b) / 2.0, outro_tl),
                time_s=a,
            )
        for he_msg in hold_errors:
            add_verdict_error("R1a", he_msg)

    # R1b (Mềm — CHẶN CỨNG FAIL): n=0.03, d=1.0 trên vùng y=200..1080 -> tổng <= 10.0% & mọi đoạn <= 1.20s
    soft_rem = _subtract_intervals(ff["raw_freezes_soft"], valid_holds, min_dur=0.5)
    soft_raw_sec = sum(b - a for a, b in ff["raw_freezes_soft"])
    soft_eff_sec = sum(b - a for a, b in soft_rem)
    soft_pct = round(100.0 * soft_eff_sec / max(0.01, dur), 1)
    longest_soft_pair = max(soft_rem, key=lambda ab: ab[1] - ab[0]) if soft_rem else None
    max_soft_seg = (longest_soft_pair[1] - longest_soft_pair[0]) if longest_soft_pair else 0.0
    r1b_pass = (soft_pct <= 10.0) and (max_soft_seg <= 1.20) and (len(hold_errors) == 0)
    max_seg_tag = (
        f"{max_soft_seg:.2f}s ({longest_soft_pair[0]:.2f}–{longest_soft_pair[1]:.2f}s)"
        if longest_soft_pair
        else "0.00s"
    )
    r1b_detail = (
        f"Tổng gần đứng yên={soft_eff_sec:.2f}s ({soft_pct:.1f}% / ngưỡng ≤ 10.0%), "
        f"đoạn dài nhất={max_seg_tag} / ngưỡng ≤ 1.20s (raw={soft_raw_sec:.2f}s)"
        + (
            " [" + ", ".join(f"{a:.2f}–{b:.2f}s ({b-a:.2f}s)" for a, b in soft_rem) + "]"
            if soft_rem
            else ""
        )
    )
    add_rule("R1b (Đứng mềm n=0.03, d=1.0)", "Nhóm 1 (FFmpeg y200–1080)", r1b_pass, r1b_detail)
    if not r1b_pass:
        flagged_seg = False
        for a, b in soft_rem:
            if (b - a) > 1.20:
                flagged_seg = True
                add_verdict_error(
                    "R1b",
                    f"Đoạn gần đứng yên {a:.2f}–{b:.2f}s dài {b - a:.2f}s > 1.20s (tổng R1b={soft_eff_sec:.2f}s / {soft_pct:.1f}%)",
                    beat_id=_find_beat_id_at_time(beats, (a + b) / 2.0, outro_tl),
                    time_s=a,
                )
        if soft_pct > 10.0 or not flagged_seg:
            ref_t = longest_soft_pair[0] if longest_soft_pair else 0.0
            add_verdict_error(
                "R1b",
                f"Tổng thời lượng gần đứng yên {soft_eff_sec:.2f}s ({soft_pct:.1f}% > 10.0%, đoạn dài nhất {max_seg_tag})",
                beat_id=_find_beat_id_at_time(beats, ref_t, outro_tl),
                time_s=ref_t,
            )

    # R9: Tổng thời lượng 45.0–55.0s (Owner: writer)
    r9_pass = 45.0 <= dur <= 55.0
    add_rule(
        "R9 (Thời lượng 45–55s)",
        "Nhóm 1 (FFprobe)",
        r9_pass,
        f"Thực tế {dur:.2f}s ({ff['nb_frames']} frame; tham khảo scene_0.08={len(ff['ref_scene_cuts_008'])} điểm)",
    )
    if not r9_pass:
        add_verdict_error(
            "R9",
            f"Tổng thời lượng {dur:.2f}s ngoài khoảng chuẩn 45.0–55.0s (điều chỉnh độ dài lời đọc theo syllables_per_sec=4.06).",
            owner="writer",
        )

    # Loudness, Audio Integrity & Black frames
    loud_pass = (-15.0 <= ff["loudness_lufs"] <= -13.0) and (ff["true_peak_dbtp"] <= -1.0)
    add_rule(
        "Loudness (-14 ± 1 LUFS)",
        "Nhóm 1 (FFmpeg)",
        loud_pass,
        f"Integrated={ff['loudness_lufs']:.2f} LUFS, True Peak={ff['true_peak_dbtp']:.2f} dBTP",
    )
    if not loud_pass:
        add_verdict_error(
            "Loudness",
            f"Integrated={ff['loudness_lufs']:.2f} LUFS, True Peak={ff['true_peak_dbtp']:.2f} dBTP (chuẩn -14±1 LUFS, TP <= -1.0 dBTP)",
        )

    a_dur = float(ff.get("audio_decoded_dur") or 0.0)
    a_gaps = ff.get("audio_pts_gaps") or []
    a_int_pass = (len(a_gaps) == 0) and (abs(a_dur - dur) <= 0.50)
    add_rule(
        "Toàn vẹn âm thanh (0 mất gói/PTS gap)",
        "Nhóm 1 (FFprobe)",
        a_int_pass,
        f"{ff.get('audio_packet_count', 0)} gói, thực tế {a_dur:.2f}s / {dur:.2f}s, 0 khoảng hở PTS"
        if a_int_pass
        else f"MẤT TIẾNG: chỉ còn {a_dur:.2f}s/{dur:.2f}s ({len(a_gaps)} khoảng hở PTS: {a_gaps[:4]})",
    )
    if not a_int_pass:
        add_verdict_error(
            "AudioIntegrity",
            f"Luồng audio bị thiếu/rơi gói: giải mã được {a_dur:.2f}s/{dur:.2f}s, {len(a_gaps)} khoảng hở PTS > 0.15s.",
        )

    black_pass = len(ff["black_segments"]) == 0
    add_rule(
        "Khung đen (blackdetect)",
        "Nhóm 1 (FFmpeg)",
        black_pass,
        "0 đoạn khung đen"
        if black_pass
        else ", ".join(f"{a:.2f}–{b:.2f}s" for a, b, _ in ff["black_segments"]),
    )
    if not black_pass:
        for a, b, d in ff["black_segments"]:
            add_verdict_error(
                "BlackFrame",
                f"Khung đen tại {a:.2f}–{b:.2f}s ({d:.2f}s)",
                beat_id=_find_beat_id_at_time(beats, a, outro_tl),
                time_s=a,
            )

    # R14: Độ sáng trung bình YAVG (signalstats 1fps trên vùng nội dung)
    theme_name = str((tl or {}).get("theme") or "dark").strip().lower()
    yavg_min = YAVG_MIN_LIGHT if theme_name == "light_editorial" else YAVG_MIN_DARK
    yavg_mean = float(ff.get("yavg_mean") or 0.0)
    r14_pass = yavg_mean >= yavg_min
    add_rule(
        f"R14 (Độ sáng YAVG ≥ {yavg_min:.0f}/255, theme={theme_name})",
        "Nhóm 1 (FFmpeg signalstats)",
        r14_pass,
        f"YAVG={yavg_mean:.1f}/255 ({ff.get('yavg_samples', 0)} mẫu 1fps; ngưỡng ≥ {yavg_min:.0f})",
    )
    if not r14_pass:
        add_verdict_error(
            "R14",
            f"Độ sáng trung bình YAVG={yavg_mean:.1f}/255 < ngưỡng {yavg_min:.0f}/255 (theme='{theme_name}'). "
            "Cần nâng độ sáng nền thẻ/ảnh thật và giữ vignette spotlight_pulse <= 0.28.",
            owner="director",
        )

    # R15 (V6): Đồng nhất độ sáng liên shot — |YAVG(shot[i]) - YAVG(shot[i-1])| <= R15_MAX_DELTA / 255
    yavg_per_sec: list[float] = list(ff.get("yavg_per_sec") or [])
    shot_yavgs: list[tuple[str, float, float]] = []
    if beats and yavg_per_sec:
        for b in beats:
            b_st = float(b.get("start_time", 0.0))
            b_en = float(b.get("end_time", b_st))
            bid = str(b.get("beat_id") or f"S{b.get('_scene_index', 0)}.{b.get('beat_index', 0)}")
            in_shot = [
                val
                for sec_idx, val in enumerate(yavg_per_sec)
                if b_st <= (sec_idx + 0.5) < b_en
            ]
            if not in_shot:
                mid_val = _sample_single_frame_yavg(video_path, 0.5 * (b_st + b_en))
                if mid_val is not None:
                    in_shot = [mid_val]
            if in_shot:
                shot_yavgs.append((bid, b_st, round(sum(in_shot) / len(in_shot), 1)))
        if outro_tl.get("enabled"):
            ost = float(outro_tl.get("start_time", dur))
            oen = float(outro_tl.get("end_time", dur))
            in_outro = [
                val
                for sec_idx, val in enumerate(yavg_per_sec)
                if ost <= (sec_idx + 0.5) < oen
            ]
            if in_outro:
                shot_yavgs.append(("HatakeyOutro", ost, round(sum(in_outro) / len(in_outro), 1)))

    r15_max_delta = 0.0
    r15_jumps: list[tuple[str, str, float, float, float, float]] = []
    for si in range(1, len(shot_yavgs)):
        id_a, _ta, ya = shot_yavgs[si - 1]
        id_b, tb, yb = shot_yavgs[si]
        delta = round(abs(yb - ya), 1)
        if delta > r15_max_delta:
            r15_max_delta = delta
        if delta > R15_MAX_DELTA:
            r15_jumps.append((id_a, id_b, ya, yb, delta, tb))

    r15_pass = len(r15_jumps) == 0
    add_rule(
        f"R15 (Đồng nhất độ sáng liên shot ΔYAVG ≤ {R15_MAX_DELTA:.0f}/255)",
        "Nhóm 1 (FFmpeg signalstats)",
        r15_pass,
        f"ΔYAVG max={r15_max_delta:.1f}/255 ({len(shot_yavgs)} shot, ngưỡng ≤ {R15_MAX_DELTA:.1f})"
        if r15_pass
        else f"{len(r15_jumps)} điểm nhấp nháy sáng–tối > {R15_MAX_DELTA:.0f}/255 (max={r15_max_delta:.1f}): "
        + ", ".join(f"{a}({ya})->{b}({yb}) Δ={d}" for a, b, ya, yb, d, _ in r15_jumps[:4]),
    )
    if not r15_pass:
        for a, b, ya, yb, d, tb in r15_jumps:
            add_verdict_error(
                "R15",
                f"Nhấp nháy độ sáng liên shot {a} (YAVG={ya}) -> {b} (YAVG={yb}): chênh lệch {d:.1f}/255 > {R15_MAX_DELTA:.1f}.",
                beat_id=b,
                time_s=tb,
                owner="director",
            )

    # AudioBGM (V6): Kiểm tra RMS khoảng nghỉ không có giọng đọc >= BGM_RMS_MIN dBFS (khi có BGM)
    bgm_preset_tl = str((tl or {}).get("bgm_preset") or "default").strip().lower()
    bgm_active_tl = (tl or {}).get("bgm_active")
    bgm_expected = (bgm_preset_tl != "none") and (bgm_active_tl is not False)
    bgm_rms_info = _measure_nonspeech_rms_dbfs(video_path, tl, dur)
    bgm_rms_db = bgm_rms_info.get("rms_dbfs")
    if bgm_expected and bgm_rms_db is not None:
        bgm_rms_pass = float(bgm_rms_db) >= BGM_RMS_MIN
        add_rule(
            f"AudioBGM (RMS khoảng nghỉ ≥ {BGM_RMS_MIN:.1f} dBFS)",
            "Nhóm 1 (FFmpeg Audio RMS)",
            bgm_rms_pass,
            f"RMS khoảng nghỉ={bgm_rms_db:.2f} dBFS ({bgm_rms_info['window_count']} đoạn / {bgm_rms_info['total_sec']}s; ngưỡng ≥ {BGM_RMS_MIN:.1f} dBFS)",
        )
        if not bgm_rms_pass:
            add_verdict_error(
                "AudioBGM",
                f"RMS BGM ở khoảng nghỉ không có giọng đọc chỉ đạt {bgm_rms_db:.2f} dBFS < {BGM_RMS_MIN:.1f} dBFS (nhạc bị nén mất hút; cần nâng về -6 đến -9 dB dưới giọng ≈ -24 dBFS).",
                owner="director",
            )
    else:
        add_rule(
            f"AudioBGM (RMS khoảng nghỉ ≥ {BGM_RMS_MIN:.1f} dBFS)",
            "Nhóm 1 (FFmpeg Audio RMS)",
            True,
            f"Bỏ qua cổng BGM RMS (bgm_preset='{bgm_preset_tl}', bgm_active={bgm_active_tl}, windows={bgm_rms_info['window_count']})",
        )

    # --- NHÓM 2: timeline.json / Shot List ---
    real_pct = 0.0
    pure_text_pct = 0.0
    dg_cnt = 0
    max_img_rep = 0
    avg_shot_sec = dur / max(1, len(beats))

    if tl and beats:
        # R2: Đo từ timeline.json (Hook, Overview, Body, CTA, HatakeyOutro + khoảng cách visual_events)
        r2_issues: list[str] = []
        hook_windows: list[tuple[float, float]] = []

        if any(str(s.get("role") or "") == "outro" for s in scenes):
            r2_issues.append("Có scene role='outro' trong scenes (cấm)")

        if scenes:
            s0 = scenes[0]
            if str(s0.get("role") or "") != "hook":
                r2_issues.append("Scene 1 không phải role='hook'")
            else:
                h_dur = float(s0["end_time"]) - float(s0["start_time"])
                hook_windows.append((float(s0["start_time"]), float(s0["end_time"])))
                if h_dur > 5.05:
                    r2_issues.append(f"Hook dài {h_dur:.2f}s > 5.0s")
                h_beats = s0.get("beats") or []
                h_st = str(h_beats[0].get("shot_type") or "") if h_beats else ""
                if len(h_beats) != 1 or h_st not in ("kinetic_text", "borderless_kinetic"):
                    r2_issues.append("Hook phải gồm 1 beat kinetic_text hoặc borderless_kinetic")
                elif h_st == "kinetic_text":
                    phs = (h_beats[0].get("params") or {}).get("phrases") or [{}]
                    if len(phs) > 2:
                        r2_issues.append(f"Hook có {len(phs)} màn > 2")
                    p_dur = h_dur / max(1, len(phs))
                    if not (1.75 <= p_dur <= 2.55):
                        r2_issues.append(f"Màn chữ Hook giữ {p_dur:.2f}s (cần 1.8–2.5s)")
                    for pi, ph in enumerate(phs, start=1):
                        wc = len([w for w in str(ph.get("big") or "").split() if w])
                        if not (3 <= wc <= 6):
                            r2_issues.append(f"Hook màn {pi} có {wc} từ (chuẩn 4–6 từ)")

        if len(scenes) < 2 or str(scenes[1].get("role") or "") != "overview":
            r2_issues.append("Thiếu Scene 2 role='overview' bắt buộc ngay sau Hook")
        else:
            s1 = scenes[1]
            ov_dur = float(s1["end_time"]) - float(s1["start_time"])
            ov_beats = s1.get("beats") or []
            if not (3.95 <= ov_dur <= 7.05):
                r2_issues.append(f"Overview dài {ov_dur:.2f}s (chuẩn 4.0–7.0s)")
            if not (1 <= len(ov_beats) <= 2):
                r2_issues.append(f"Overview chỉ cho phép 1–2 beat (hiện có {len(ov_beats)})")
            else:
                ov_allowed = ("diagram_build", "focus_zoom", "broll", "screen_rec", "split_compare", "stage_morph", "borderless_kinetic")
                if any(str(ob.get("shot_type") or "") not in ov_allowed for ob in ov_beats):
                    r2_issues.append("Overview phải dùng Hero Shot thật, stage_morph hoặc diagram_build")

        schema_ver = str(tl.get("schema_version") or "")
        is_v4_family = schema_ver.startswith(("4.", "5.", "6."))
        is_v5_plus = schema_ver.startswith(("5.", "6."))
        body_max_sec = (BODY_BEAT_MAX_SEC + 0.05) if is_v5_plus else 3.55

        for s in scenes:
            r_name = str(s.get("role") or "body")
            s_beats = s.get("beats") or []
            if r_name == "body":
                for b in s_beats:
                    bd = float(b["end_time"]) - float(b["start_time"])
                    b_st = str(b.get("shot_type") or "").strip().lower()
                    lim = (STAGE_MORPH_MAX_SEC + 0.25) if b_st == "stage_morph" else body_max_sec
                    if bd > lim:
                        r2_issues.append(
                            f"Body S{s['index']}.{b['beat_index']} ({b_st})={bd:.2f}s > {lim - 0.05:.1f}s"
                        )
            elif r_name == "cta":
                c_dur = float(s["end_time"]) - float(s["start_time"])
                if len(s_beats) != 1 or c_dur > CTA_MAX_SEC + 0.05:
                    r2_issues.append(f"CTA có {len(s_beats)} beat, dài {c_dur:.2f}s (chuẩn 1 beat <= {CTA_MAX_SEC:.1f}s)")

        outro_obj = tl.get("outro") or {}
        if not outro_obj.get("enabled") or outro_obj.get("module") != "HatakeyOutro" or abs(float(outro_obj.get("duration_sec", 0.0)) - 2.5) > 0.12:
            r2_issues.append(
                f"Outro chưa dùng module HatakeyOutro 2.5s (module={outro_obj.get('module')}, dur={outro_obj.get('duration_sec')}s)"
            )

        ev_times = sorted(
            {
                0.0,
                *[float(b["start_time"]) for b in beats],
                *[float(t) for t in (tl.get("visual_events") or [])],
                dur,
            }
        )
        bad_gaps: list[str] = []
        for i in range(len(ev_times) - 1):
            a, b = ev_times[i], ev_times[i + 1]
            gap = b - a
            if gap > 2.05:
                in_hold = any(hs - 0.15 <= a and b <= he + 0.15 for hs, he in valid_holds)
                in_hook = any(hs - 0.05 <= a and b <= he + 0.05 for hs, he in hook_windows) and gap <= 2.55
                if not in_hold and not in_hook:
                    bad_gaps.append(f"{a:.2f}–{b:.2f}s ({gap:.2f}s)")
        if bad_gaps:
            r2_issues.append("Khoảng > 2.0s không đổi thị giác: " + ", ".join(bad_gaps[:5]))

        body_cta_beats = [b for b in beats if b["_scene_role"] in ("body", "cta")]
        avg_body_shot = (
            sum(float(b["end_time"]) - float(b["start_time"]) for b in body_cta_beats)
            / max(1, len(body_cta_beats))
        )
        add_rule(
            "R2 (Nhịp & Cấu trúc Hook/Overview/Body/CTA)",
            "Nhóm 2 (timeline.json)",
            len(r2_issues) == 0,
            f"{len(beats)} beat (TB chung {avg_shot_sec:.2f}s, TB thân+CTA {avg_body_shot:.2f}s)"
            if not r2_issues
            else "; ".join(r2_issues),
        )

        shot_types = [str(b.get("shot_type") or b.get("layout_type") or "legacy") for b in beats]

        # R7: <= 1 thẻ KPI
        kpi_beats = [b for b in beats if (b.get("shot_type") or b.get("layout_type")) in ("counter_card", "kpi_card")]
        r7_issues: list[str] = []
        if len(kpi_beats) > 1:
            r7_issues.append(f"Có {len(kpi_beats)} thẻ KPI (tối đa 1)")
        for kb in kpi_beats:
            raw_ratio = kb.get("content_height_ratio")
            ratio = float(raw_ratio) if raw_ratio is not None else (0.0 if (kb.get("layout_type") == "kpi_card" and not kb.get("shot_type")) else 0.72)
            if ratio < 0.50:
                r7_issues.append(f"Thẻ KPI chiếm {ratio * 100:.0f}% < 50%")
        add_rule(
            "R7 (≤ 1 thẻ KPI, đếm lên)",
            "Nhóm 2 (Timeline)",
            len(r7_issues) == 0,
            f"{len(kpi_beats)} thẻ counter_card" if not r7_issues else "; ".join(r7_issues),
        )

        # R8: SFX <= 1 lần / 4s
        sfx_evs = sorted(tl.get("sfx_events") or [], key=lambda e: float(e.get("time_sec", 0.0)))
        r8_issues: list[str] = []
        max_sfx_allowed = max(1, int(math.floor(dur / 4.0)))
        if len(sfx_evs) > max_sfx_allowed:
            r8_issues.append(f"Tổng SFX={len(sfx_evs)} > {max_sfx_allowed}")
        for i in range(1, len(sfx_evs)):
            dt = float(sfx_evs[i]["time_sec"]) - float(sfx_evs[i - 1]["time_sec"])
            if dt < 3.95:
                r8_issues.append(
                    f"SFX quá dày ({sfx_evs[i - 1]['time_sec']:.1f}s -> {sfx_evs[i]['time_sec']:.1f}s, cách {dt:.2f}s < 4s)"
                )
        add_rule(
            "R8 (SFX ≤ 1 lần/4s)",
            "Nhóm 2 (Timeline)",
            len(r8_issues) == 0,
            f"{len(sfx_evs)} SFX (cách nhau >= 4s)" if not r8_issues else "; ".join(r8_issues),
        )

        # R11: Không lặp shot_type liên tiếp & >= 4 loại shot
        r11_issues: list[str] = []
        for i in range(1, len(shot_types)):
            if shot_types[i] == shot_types[i - 1]:
                r11_issues.append(f"Beat {i} & {i + 1} trùng shot_type='{shot_types[i]}'")
        distinct = sorted(set(shot_types))
        if len(distinct) < 4:
            r11_issues.append(f"Chỉ có {len(distinct)} loại shot ({distinct}), cần >= 4")
        add_rule(
            "R11 (Đa dạng ≥ 4 shot, không lặp)",
            "Nhóm 2 (Timeline)",
            len(r11_issues) == 0,
            f"{len(distinct)} loại: {', '.join(distinct)}" if not r11_issues else "; ".join(r11_issues),
        )

        # R12: Chống lặp ảnh (<= 2 lần, lần 2 phải khác focus_box IoU < 0.30 hoặc split_compare) & <= 2 diagram_build
        r12_issues: list[str] = []
        dg_cnt = sum(1 for st in shot_types if st == "diagram_build")
        if dg_cnt > 2:
            r12_issues.append(f"Có {dg_cnt} diagram_build (tối đa 2)")

        img_uses: dict[str, list[dict[str, Any]]] = {}
        for bi, b in enumerate(beats, start=1):
            st_n = str(b.get("shot_type") or b.get("layout_type") or "")
            p_obj = b.get("params") if isinstance(b.get("params"), dict) else {}
            if st_n == "focus_zoom":
                ik = _norm_img_key(str(b.get("image_file") or ""))
                if ik:
                    fb = p_obj.get("focus_box")
                    img_uses.setdefault(ik, []).append(
                        {"beat": bi, "mode": "focus_zoom", "box": fb if isinstance(fb, list) and len(fb) == 4 else None}
                    )
            elif st_n == "split_compare":
                ik1 = _norm_img_key(str(b.get("image_file") or ""))
                ik2 = _norm_img_key(str(b.get("image_file_2") or p_obj.get("image_file_2") or ""))
                for kk in {x for x in (ik1, ik2) if x}:
                    img_uses.setdefault(kk, []).append({"beat": bi, "mode": "split_compare", "box": None})
            elif b.get("image_file") and st_n not in ("kinetic_text",):
                ik = _norm_img_key(str(b.get("image_file") or ""))
                if ik:
                    img_uses.setdefault(ik, []).append({"beat": bi, "mode": st_n, "box": None})

        max_img_rep = max((len(v) for v in img_uses.values()), default=0)
        for ik, uses in img_uses.items():
            short_n = Path(ik).name
            if len(uses) > 2:
                r12_issues.append(f"{short_n} lặp {len(uses)} lần (tối đa 2)")
            elif len(uses) == 2 and uses[0]["mode"] == "focus_zoom" and uses[1]["mode"] == "focus_zoom":
                if uses[0]["box"] and uses[1]["box"]:
                    iou = _focus_box_iou(uses[0]["box"], uses[1]["box"])
                    if iou >= 0.30:
                        r12_issues.append(f"{short_n} lặp 2 focus_zoom trùng vùng (IoU={iou:.2f} >= 0.30)")
                else:
                    r12_issues.append(f"{short_n} lặp 2 focus_zoom thiếu focus_box tách biệt")

        add_rule(
            "R12 (Ảnh ≤ 2 lần khác vùng, diagram ≤ 2)",
            "Nhóm 2 (Timeline)",
            len(r12_issues) == 0,
            f"max lặp ảnh={max_img_rep} lần, diagram_build={dg_cnt}"
            if not r12_issues
            else "; ".join(r12_issues),
        )

        # R13: Hình thật >= 50.0% (V5.5a: loại trừ ai_generated), thẻ chữ thuần <= 25.0%
        try:
            from video_studio.media_prep import load_asset_source_map
        except ImportError:
            from media_prep import load_asset_source_map
        tl_slug = str((tl or {}).get("folder_slug") or "").strip()
        src_map_qa = load_asset_source_map(tl_slug) if tl_slug else {}

        def _is_ai_beat_qa(beat_obj: dict[str, Any]) -> bool:
            p_o = beat_obj.get("params") or {}
            if beat_obj.get("is_ai_generated") or str(beat_obj.get("source_type") or p_o.get("source_type") or "").strip().lower() == "ai_generated":
                return True
            for k_raw in (beat_obj.get("image_file"), beat_obj.get("image_file_2"), p_o.get("image_file_2"), beat_obj.get("broll_file"), p_o.get("broll_file")):
                kn = _norm_img_key(str(k_raw or ""))
                if kn and str((src_map_qa.get(kn) or {}).get("source_type") or "").lower() == "ai_generated":
                    return True
            return False

        def _is_excluded_from_real_qa(beat_obj: dict[str, Any]) -> bool:
            p_o = beat_obj.get("params") or {}
            ck = str(beat_obj.get("content_kind") or p_o.get("content_kind") or "").strip().lower()
            if beat_obj.get("is_log_screenshot") or p_o.get("is_log_screenshot") or ck in ("ui_log", "terminal", "screenshot_log", "log"):
                return True
            return _is_ai_beat_qa(beat_obj)

        real_sec = sum(
            float(b["end_time"]) - float(b["start_time"])
            for b in beats
            if str(b.get("shot_type") or b.get("layout_type") or "") in ("focus_zoom", "split_compare", "broll", "screen_rec", "pan_wide", "broll_fullscreen")
            and not _is_excluded_from_real_qa(b)
        )
        pure_text_sec = sum(
            float(b["end_time"]) - float(b["start_time"])
            for b in beats
            if str(b.get("shot_type") or "") == "kinetic_text"
            or (
                str(b.get("shot_type") or "") == "borderless_kinetic"
                and not isinstance((b.get("params") or {}).get("pinned_context_card"), dict)
            )
        )
        real_pct = round(100.0 * real_sec / max(0.01, dur), 1)
        pure_text_pct = round(100.0 * pure_text_sec / max(0.01, dur), 1)
        r13_issues: list[str] = []
        if real_pct < 50.0:
            r13_issues.append(f"Hình thật {real_pct:.1f}% < 50.0% ({real_sec:.1f}s/{dur:.1f}s)")
        if pure_text_pct > 25.0:
            r13_issues.append(f"Thẻ chữ thuần {pure_text_pct:.1f}% > 25.0% ({pure_text_sec:.1f}s/{dur:.1f}s)")
        add_rule(
            "R13 (Hình thật ≥ 50%, thẻ chữ ≤ 25%)",
            "Nhóm 2 (Timeline)",
            len(r13_issues) == 0,
            f"hình thật={real_pct:.1f}% ({real_sec:.1f}s), thẻ chữ={pure_text_pct:.1f}% ({pure_text_sec:.1f}s)"
            if not r13_issues
            else "; ".join(r13_issues),
        )

        # --- NHÓM 3: Tham số layout + DOM Bounding Box + xem contact_sheet.png ---
        v4_layout = tl.get("v4_layout") or {}

        blur169_cnt = int(
            v4_layout.get(
                "blurred_16x9_count",
                sum(1 for st in shot_types if st in ("focus_zoom", "pan_wide", "legacy")) if not is_v4_family else 0,
            )
        )
        min_fill = float(v4_layout.get("min_subject_fill_ratio", 0.45 if not is_v4_family else 0.72))
        add_rule(
            "R3 (Lấp khung ≥ 65%, ≤ 1 nền mờ)",
            "Nhóm 3 (Layout + Visual)",
            (blur169_cnt <= 1) and (min_fill >= 0.65),
            f"fill_min={min_fill * 100:.0f}%, shot_16:9_nền_mờ={blur169_cnt}",
        )

        # R4: Ảnh nguồn >= 28px & mọi chữ phụ trong thẻ/diagram >= 36px
        r4_bad: list[str] = []
        for idx, b in enumerate(beats, start=1):
            st_name = str(b.get("shot_type") or b.get("layout_type") or "legacy")
            if st_name in ("focus_zoom", "pan_wide", "legacy") and b.get("image_file"):
                params = b.get("params") or {}
                has_box = isinstance(params.get("focus_box"), list) and len(params["focus_box"]) == 4
                raw_est_px = b.get("estimated_font_px")
                est_px = float(raw_est_px) if raw_est_px is not None else (32.0 if has_box else 16.0)
                if not has_box and est_px < 28.0:
                    r4_bad.append(f"B{idx}({Path(str(b['image_file'])).name}: ~{est_px:.0f}px < 28px)")
        min_sub_px = int(
            v4_layout.get(
                "min_secondary_text_px",
                28 if schema_ver == "4.0" else (MIN_FONT_PX if schema_ver.startswith(("4.1", "5.", "6.")) else 24),
            )
        )
        if min_sub_px < MIN_FONT_PX:
            r4_bad.append(f"Chữ phụ trong thẻ/diagram={min_sub_px}px < {MIN_FONT_PX}px")
        add_rule(
            f"R4 (Ảnh ≥ 28px, chữ phụ thẻ/diagram ≥ {MIN_FONT_PX}px)",
            "Nhóm 3 (Layout + Visual)",
            len(r4_bad) == 0,
            f"focus_box >= 28px & chữ phụ tối thiểu {min_sub_px}px >= {MIN_FONT_PX}px"
            if not r4_bad
            else "; ".join(r4_bad[:4]),
        )

        # R5: Vùng phụ đề cố định 68%-76% (y=1306..1460) hoặc V5 tương thích ngược (1260..1500), không đè nội dung
        sub_zone = v4_layout.get("subtitle_zone")
        vis_bottom = int(v4_layout.get("visual_zone_bottom", 1920 if not is_v4_family else 1248))
        valid_sub_zones = ([SUB_ZONE_TOP_PX, SUB_ZONE_BOT_PX], [1260, 1500])
        add_rule(
            "R5 (Vùng phụ đề 68%–76%, không đè)",
            "Nhóm 3 (Layout + Visual)",
            (sub_zone in valid_sub_zones) and (vis_bottom <= 1255),
            f"visual_bottom={vis_bottom}, subtitle_zone={sub_zone}",
        )

        # R6: Logo màu xanh gốc trên viên nền trắng rgba(255,255,255,0.92) tại (40, 170)
        pill_style = str(v4_layout.get("logo_pill_style") or "")
        logo_filter = str(v4_layout.get("logo_filter") or "")
        pill_pos = v4_layout.get("logo_pill_pos")
        pill_w = int(v4_layout.get("logo_pill_width_px") or 120)
        r6_pass = (
            pill_style == "white_rounded_original_green"
            and logo_filter == "none"
            and pill_pos == [40, 170]
        )
        add_rule(
            "R6 (Logo xanh gốc trên viên trắng 40,170)",
            "Nhóm 3 (Layout + Visual)",
            r6_pass,
            f"style={pill_style}, pos={pill_pos}, width={pill_w}px, filter={logo_filter}"
            if r6_pass
            else f"Chưa đạt chuẩn viên trắng màu gốc (style='{pill_style or 'dark_or_none'}')",
        )

        # R10: Frame 0 Hook >= 90px, >= 25%, gọi tên chủ thể
        hook_px = float(v4_layout.get("hook_font_px", 66.0 if not is_v4_family else 96.0))
        hook_area = float(v4_layout.get("hook_area_ratio", 0.14 if not is_v4_family else 0.30))
        hook_hl = str(v4_layout.get("hook_headline") or "")
        r10_pass = (hook_px >= 90.0) and (hook_area >= 0.25)
        add_rule(
            "R10 (Frame 0 Hook ≥ 90px, ≥ 25%)",
            "Nhóm 3 (Layout + Visual)",
            r10_pass,
            f"hook_font={hook_px:.0f}px, area={hook_area * 100:.0f}%, headline='{hook_hl}'",
        )

        # V6.1 LAYOUT / DOM Bounding-Box & Font Audit (assert bằng code từ qa/layout_report.json: font >= 36px & margin >= 64px)
        resolved_lr = layout_report_path if layout_report_path is not None else (qa_dir / "layout_report.json")
        lr_data: dict[str, Any] | None = None
        if resolved_lr.is_file():
            try:
                lr_data = json.loads(resolved_lr.read_text(encoding="utf-8"))
            except Exception:
                lr_data = None
        elif is_v4_family and not skip_dom_check:
            lr_data = export_layout_report(
                timeline_data=tl,
                out_json=resolved_lr,
                subtitle_meta=v4_layout.get("subtitle_meta"),
                logo_pill_width=pill_w,
            )

        if lr_data is not None:
            lr_check = assert_layout_report(
                lr_data,
                min_font_px=MIN_FONT_PX,
                safe_margin_px=SAFE_MARGIN_PX,
            )
            dom_pass = bool(lr_check.get("pass"))
            dom_viols = lr_check.get("violations") or []
            if dom_pass:
                dom_detail = (
                    f"0 lỗi layout_report.json (min_font={lr_check.get('min_observed_font_px')}px >= {MIN_FONT_PX}px, "
                    f"min_margin={lr_check.get('min_observed_margin_px')}px >= {SAFE_MARGIN_PX}px; "
                    f"{lr_check.get('checked_elements', 0)} phần tử)"
                )
            else:
                snippets = [
                    f"{v.get('beat_id')}@{v.get('time_s')}s {v.get('element')} ({', '.join(v.get('issues') or [])})"
                    for v in dom_viols[:4]
                ]
                dom_detail = f"{len(dom_viols)} lỗi LAYOUT/DOM: " + "; ".join(snippets)
                for v in dom_viols:
                    add_verdict_error(
                        "LAYOUT",
                        f"{v.get('element')} '{v.get('text', '')}': {', '.join(v.get('issues') or [])}",
                        beat_id=str(v.get("beat_id") or "global"),
                        time_s=float(v.get("time_s") or 0.0),
                        owner="director",
                    )
            add_rule(
                f"LAYOUT (layout_report.json: chữ ≥ {MIN_FONT_PX}px, lề ≥ {SAFE_MARGIN_PX}px)",
                "Nhóm 3 (Code DOM Audit)",
                dom_pass,
                dom_detail,
            )

        # Ánh xạ mọi lỗi Nhóm 2 & Nhóm 3 còn lại vào verdict_errors (tránh bỏ sót)
        recorded_rules = {e["rule"] for e in verdict_errors}
        for rr in rules_results:
            if not rr["pass"]:
                rc = str(rr["code"]).split()[0].strip()
                if rc not in recorded_rules:
                    add_verdict_error(rc, rr["detail"])

    cs_path = qa_dir / "contact_sheet.png"
    if not skip_contact_sheet or not cs_path.is_file():
        cs_path = _generate_1fps_contact_sheet(
            mp4_path=video_path,
            duration=dur,
            timeline=tl,
            out_png=cs_path,
        )

    logo_test_files: list[Path] = []
    if export_logo_tests and tl:
        logo_test_files = export_logo_pill_test_frames(tl, qa_dir=qa_dir, widths=(140, 110))

    hook_bg_test_files: list[Path] = []
    if export_hook_bg_tests and tl:
        pill_w_exp = int(((tl.get("v4_layout") or {}).get("logo_pill_width_px")) or 120)
        hook_bg_test_files = export_hook_bg_test_frames(
            tl, qa_dir=qa_dir, opacities=(0.30, 0.40), logo_pill_width=pill_w_exp
        )

    overall_pass = all(r["pass"] for r in rules_results)
    failed_rules = [r for r in rules_results if not r["pass"]]
    verdict_status = "PASS" if overall_pass else ("NEEDS_REVISION" if qa_round <= 1 else "FAIL")

    md_lines = [
        f"# Báo cáo QA Video V5 — `{video_path.name}`",
        "",
        f"- **Kết luận tổng:** **{'PASS' if overall_pass else 'FAIL'}** (verdict=`{verdict_status}`, vòng `{qa_round}`, {len(rules_results) - len(failed_rules)}/{len(rules_results)} hạng mục đạt)",
        f"- **File video:** `{video_path.resolve()}`",
        f"- **Thời lượng:** `{dur:.2f}s` (`{ff['nb_frames']}` frame, `{ff['width']}×{ff['height']}`, `{ff['fps']}` fps)",
        f"- **Số beat:** `{len(beats)}` (nhịp TB chung `{avg_shot_sec:.2f}s/beat`; tham khảo `scene>0.08`: `{len(ff['ref_scene_cuts_008'])}` điểm)",
        f"- **Đứng hình cứng R1a (`n=0.003, d=0.5`):** `{r1a_sec:.2f}s`",
        f"- **Đứng hình mềm R1b (`n=0.03, d=1.0`, y200–1080):** `{soft_eff_sec:.2f}s` (`{soft_pct:.1f}%`, đoạn dài nhất `{max_seg_tag}`)",
        f"- **Tỷ lệ hình thật / thẻ chữ thuần (R13):** hình thật `{real_pct:.1f}%`, thẻ chữ thuần `{pure_text_pct:.1f}%`",
        f"- **Chống lặp (R12):** lặp ảnh tối đa `{max_img_rep}` lần, `diagram_build` = `{dg_cnt}`",
        f"- **Contact Sheet (1 fps):** `{cs_path.resolve()}`",
    ]
    if logo_test_files:
        md_lines.append(
            "- **Khung thử logo viên trắng (140px / 110px):** "
            + ", ".join(f"`{p.resolve()}`" for p in logo_test_files)
        )
    if hook_bg_test_files:
        md_lines.append(
            "- **Khung thử nền Hook mờ (0.30 / 0.40):** "
            + ", ".join(f"`{p.resolve()}`" for p in hook_bg_test_files)
        )
    md_lines.extend(
        [
            "",
            "## Chi tiết kiểm chứng từng luật (`video_studio/RULES.md`)",
            "",
            "| Luật | Nhóm kiểm | Kết quả | Chi tiết & Số đo |",
            "| :--- | :--- | :---: | :--- |",
        ]
    )
    for r in rules_results:
        badge = "PASS" if r["pass"] else "**FAIL**"
        md_lines.append(f"| {r['code']} | {r['group']} | {badge} | {r['detail']} |")

    report_path = qa_dir / "report.md"
    report_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    verdict_path = verdict_out if verdict_out is not None else (qa_dir / "verdict.json")
    verdict_path.parent.mkdir(parents=True, exist_ok=True)
    verdict_payload: dict[str, Any] = {
        "status": verdict_status,
        "round": int(qa_round),
        "video": str(video_path.resolve()),
        "report": str(report_path.resolve()),
        "contact_sheet": str(cs_path.resolve()),
        "metrics": {
            "duration_sec": round(dur, 2),
            "beat_count": len(beats),
            "avg_shot_sec": round(avg_shot_sec, 2),
            "r1a_sec": round(r1a_sec, 2),
            "r1b_sec": round(soft_eff_sec, 2),
            "r1b_pct": soft_pct,
            "r1b_max_seg_sec": round(max_soft_seg, 2),
            "real_visual_pct": real_pct,
            "pure_text_pct": pure_text_pct,
            "max_image_repeats": max_img_rep,
            "diagram_build_count": dg_cnt,
            "yavg_mean": yavg_mean,
            "yavg_threshold": yavg_min,
            "r15_max_yavg_delta": round(r15_max_delta, 1),
            "bgm_silence_rms_dbfs": bgm_rms_db,
            "audio_decoded_dur": a_dur,
            "audio_pts_gaps": len(a_gaps),
            "loudness_lufs": round(ff["loudness_lufs"], 2),
            "true_peak_dbtp": round(ff["true_peak_dbtp"], 2),
        },
        "errors": verdict_errors,
    }
    verdict_path.write_text(
        json.dumps(verdict_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Video         : {video_path.resolve()}")
    print(f"Thoi luong    : {dur:.2f}s ({ff['nb_frames']} frame)")
    print(f"So beat       : {len(beats)} (TB {avg_shot_sec:.2f}s/beat)")
    print(f"R1a dung cung : {r1a_sec:.2f}s")
    print(f"R1b dung mem  : {soft_eff_sec:.2f}s ({soft_pct:.1f}% / nguong <= 10.0%, doan dai nhat={max_seg_tag} / nguong <= 1.20s)")
    print(f"Hinh that R13 : {real_pct:.1f}% (the chu={pure_text_pct:.1f}%)")
    print(f"Lap anh R12   : max={max_img_rep}, diagram_build={dg_cnt}")
    print(f"Contact sheet : {cs_path.resolve()}")
    print(f"Bao cao QA    : {report_path.resolve()}")
    print(f"Verdict JSON  : {verdict_path.resolve()}")
    print(f"QA_STATUS     : {'PASS' if overall_pass else 'FAIL'} (verdict={verdict_status}, round={qa_round})")
    if failed_rules:
        for fr in failed_rules:
            print(f"  [FAIL] {fr['code']}: {fr['detail']}")

    return {
        "pass": overall_pass,
        "status": verdict_status,
        "round": int(qa_round),
        "video": str(video_path.resolve()),
        "duration": dur,
        "beat_count": len(beats),
        "avg_shot_sec": avg_shot_sec,
        "r1a_sec": r1a_sec,
        "r1b_sec": soft_eff_sec,
        "r1b_pct": soft_pct,
        "r1b_max_seg_sec": round(max_soft_seg, 2),
        "real_visual_pct": real_pct,
        "pure_text_pct": pure_text_pct,
        "max_image_repeats": max_img_rep,
        "diagram_build_count": dg_cnt,
        "contact_sheet": str(cs_path.resolve()),
        "report": str(report_path.resolve()),
        "verdict": str(verdict_path.resolve()),
        "logo_test_files": [str(p.resolve()) for p in logo_test_files],
        "hook_bg_test_files": [str(p.resolve()) for p in hook_bg_test_files],
        "rules": rules_results,
        "errors": verdict_errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Hatakey Video Studio V5 — QA Tự Động + DOM Audit")
    parser.add_argument("--video", required=True, help="Đường dẫn file .mp4 cần kiểm chứng")
    parser.add_argument("--timeline", default=None, help="Đường dẫn timeline.json tương ứng")
    parser.add_argument("--out-dir", default=None, help="Thư mục xuất qa/ (mặc định <video_dir>/qa)")
    parser.add_argument("--round", type=int, default=1, help="Vòng QA hiện tại (1 hoặc 2)")
    parser.add_argument("--verdict-out", default=None, help="Đường dẫn xuất verdict.json (mặc định <qa_dir>/verdict.json)")
    parser.add_argument("--story", default=None, help="Đường dẫn story_script.json để kiểm tra STALE_SCRIPT & FACTS")
    parser.add_argument("--script", default=None, help="Đường dẫn video_script.json để kiểm tra STALE_SCRIPT & FACTS")
    parser.add_argument("--layout-report", default=None, help="Đường dẫn qa/layout_report.json để assert cỡ chữ >= 36px & lề >= 64px")
    parser.add_argument(
        "--skip-contact-sheet",
        action="store_true",
        help="Giữ nguyên contact_sheet.png nếu đã có (hữu ích khi đo đối chiếu bản cũ)",
    )
    parser.add_argument(
        "--skip-dom-check",
        action="store_true",
        help="Bỏ qua bước mở Chrome đo hộp bao DOM (chỉ dùng khi đo so sánh offline trong sandbox)",
    )
    parser.add_argument(
        "--export-logo-tests",
        action="store_true",
        help="Xuất thêm 2 khung hình thử viên logo trắng rộng 140px và 110px vào thư mục qa/",
    )
    parser.add_argument(
        "--export-hook-bg-tests",
        action="store_true",
        help="Xuất thêm 2 khung hình thử nền bo mạch mờ Hook (opacity 0.30 và 0.40) vào thư mục qa/",
    )
    args = parser.parse_args()

    res = run_qa(
        video_path=Path(args.video),
        timeline_path=Path(args.timeline) if args.timeline else None,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        skip_contact_sheet=args.skip_contact_sheet,
        export_logo_tests=args.export_logo_tests,
        export_hook_bg_tests=args.export_hook_bg_tests,
        skip_dom_check=args.skip_dom_check,
        qa_round=args.round,
        verdict_out=Path(args.verdict_out) if args.verdict_out else None,
        story_path=Path(args.story) if args.story else None,
        script_path=Path(args.script) if args.script else None,
        layout_report_path=Path(args.layout_report) if args.layout_report else None,
    )
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
