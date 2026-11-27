"""Pipeline dựng Video ngắn 9:16 (1080x1920) V3 — Phương án A (FFmpeg + Manim/Pillow — 0đ).

Tính năng V3 (tương thích ngược 100% với video_script.json Bước 1 & V2):
- 5 kiểu bố cục (layout_type): kpi_card, split_compare, focus_zoom, broll_fullscreen, pan_wide
- Đồ họa động Manim Community (MIT) tự động fallback sang Pillow (--gfx-backend auto|manim|pillow)
- Overlay hook_banner có kênh alpha (.mov qtrle) chạy song song giọng đọc 0–2.5s (tự tắt Title/IntroBadge ASS)
- Chuyển cảnh hard-cut mặc định + tùy chọn xfade trong config.json (khớp chính xác total_frames, lệch tự quay về hard-cut)
- Cờ --out-name <tên_thư_mục> chọn thư mục xuất trong video_studio/output/
- Xuất timeline.json additive (schema_version: "3.0"), kiểm tra Anti-Monotony (cảnh báo, không làm hỏng JSON V2)
- Kiểm chứng --selftest (giữ nguyên toàn bộ assert Bước 1/V2) và --selftest-v3 (đủ 5 layout + hook_banner)
"""

from __future__ import annotations

import argparse
import array
import copy
import json
import math
import re
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

try:
    from video_studio.audio_presets import (
        VALID_BGM_PRESETS,
        resolve_bgm_path,
        resolve_sfx_path,
    )
    from video_studio.ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )
    from video_studio.hyperframes_renderer import (
        ACTIVE_V4_SHOT_TYPES,
        CHAPTER_BADGE_MIN_Y_PX,
        DEFAULT_LOGO_PILL_WIDTH_PX,
        DEFERRED_V4_SHOT_TYPES,
        DOM_SAFE_MARGIN_PX,
        HATAKEY_OUTRO_DURATION_SEC,
        MIN_SECONDARY_TEXT_PX,
        VALID_THEMES,
        VISUAL_ZONE_BOTTOM_PX,
        export_layout_report,
        export_openmotion_zip,
        normalize_theme,
        render_outro_preview,
        render_v4_visual_track,
    )
    from video_studio.rules_loader import get_rule
    from video_studio.manim_scenes import (
        detect_gfx_backend,
        render_hook_banner,
    )
    from video_studio.media_prep import (
        VALID_LAYOUT_TYPES,
        create_technical_background,
        enforce_source_gate,
        load_asset_source_map,
        prepare_scene_clip,
        render_outro_clip,
        validate_youtube_scene_fields,
    )
    from video_studio.tts_engine import (
        TTSNetworkError,
        align_tts_boundaries_to_display,
        build_tts_text_and_alignment,
        concat_wavs_with_gaps,
        create_silent_wav,
        estimate_boundaries_by_syllables,
        load_pronunciation_dict,
        synthesize_text,
    )
except ImportError:
    from audio_presets import (
        VALID_BGM_PRESETS,
        resolve_bgm_path,
        resolve_sfx_path,
    )
    from ffmpeg_tools import (
        configure_stdio,
        find_ffmpeg,
        find_ffprobe,
        run_subprocess,
    )
    from hyperframes_renderer import (
        ACTIVE_V4_SHOT_TYPES,
        CHAPTER_BADGE_MIN_Y_PX,
        DEFAULT_LOGO_PILL_WIDTH_PX,
        DEFERRED_V4_SHOT_TYPES,
        DOM_SAFE_MARGIN_PX,
        HATAKEY_OUTRO_DURATION_SEC,
        MIN_SECONDARY_TEXT_PX,
        VALID_THEMES,
        VISUAL_ZONE_BOTTOM_PX,
        export_layout_report,
        export_openmotion_zip,
        normalize_theme,
        render_outro_preview,
        render_v4_visual_track,
    )
    from rules_loader import get_rule
    from manim_scenes import (
        detect_gfx_backend,
        render_hook_banner,
    )
    from media_prep import (
        VALID_LAYOUT_TYPES,
        create_technical_background,
        enforce_source_gate,
        load_asset_source_map,
        prepare_scene_clip,
        render_outro_clip,
        validate_youtube_scene_fields,
    )
    from tts_engine import (
        TTSNetworkError,
        align_tts_boundaries_to_display,
        build_tts_text_and_alignment,
        concat_wavs_with_gaps,
        create_silent_wav,
        estimate_boundaries_by_syllables,
        load_pronunciation_dict,
        synthesize_text,
    )

configure_stdio()

REPO_ROOT = Path(__file__).resolve().parent.parent
VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = VIDEO_STUDIO_DIR / "config.json"
ASSETS_DIR = VIDEO_STUDIO_DIR / "assets"
SFX_DIR = ASSETS_DIR / "sfx"
OUTPUT_ROOT = VIDEO_STUDIO_DIR / "output"


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Đọc tệp cấu hình video_studio/config.json (UTF-8)."""
    if not config_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file cấu hình: {config_path}")
    return json.loads(config_path.read_text(encoding="utf-8"))


def _validate_visual_unit(
    unit: dict[str, Any],
    label: str,
    fallback_source_url: str,
) -> None:
    """Xác thực nguồn hình ảnh, shot_type (V4) và layout_type (V3) của 1 scene hoặc 1 beat."""
    shot_type = str(unit.get("shot_type") or "").strip().lower()
    if shot_type:
        if shot_type in DEFERRED_V4_SHOT_TYPES:
            raise ValueError(
                f"{label}: shot_type '{shot_type}' chưa triển khai ở đợt 1 V4. "
                f"Chỉ được chọn trong 6 shot cốt lõi: {', '.join(ACTIVE_V4_SHOT_TYPES)}."
            )
        if shot_type not in ACTIVE_V4_SHOT_TYPES:
            raise ValueError(
                f"{label}: shot_type không hợp lệ ('{shot_type}'). "
                f"Chỉ chấp nhận: {', '.join(ACTIVE_V4_SHOT_TYPES)}."
            )
        if shot_type in (
            "kinetic_text",
            "diagram_build",
            "counter_card",
            "broll",
            "screen_rec",
            "stage_morph",
            "borderless_kinetic",
            "scrolling_ui_card",
        ):
            return
        if shot_type in ("focus_zoom", "split_compare"):
            image_file = str(unit.get("image_file") or "").strip()
            if not image_file:
                raise ValueError(f"{label} ({shot_type}): Thiếu trường bắt buộc 'image_file'.")
            return

    layout_type = str(unit.get("layout_type") or "").strip().lower()
    if layout_type and layout_type not in VALID_LAYOUT_TYPES:
        raise ValueError(
            f"{label}: layout_type không hợp lệ ('{layout_type}'). "
            f"Chỉ chọn: {', '.join(VALID_LAYOUT_TYPES)}."
        )

    if layout_type == "kpi_card":
        items = unit.get("kpi_items")
        if not isinstance(items, list) or len(items) == 0:
            raise ValueError(
                f"{label} (kpi_card): Thiếu mảng 'kpi_items' (tối thiểu 1 thẻ {{value, label}})."
            )
        for idx, it in enumerate(items, start=1):
            if not isinstance(it, dict) or not str(it.get("value") or "").strip():
                raise ValueError(
                    f"{label} (kpi_card): kpi_items[{idx}] phải có trường 'value' không trống."
                )
        return

    if layout_type == "broll_fullscreen":
        # B-roll có thể dùng broll_file / assets/broll / Pexels hoặc fallback focus_zoom trên image_file
        return

    visual_source = str(unit.get("visual_source") or "").strip()
    if not visual_source and layout_type in ("split_compare", "focus_zoom", "pan_wide"):
        visual_source = "local_image"

    if visual_source not in ("local_image", "youtube_clip"):
        raise ValueError(
            f"{label}: visual_source không hợp lệ ('{visual_source}'). "
            f"Chỉ chọn: 'local_image' hoặc 'youtube_clip'."
        )
    if visual_source == "local_image":
        image_file = str(unit.get("image_file") or "").strip()
        if not image_file:
            raise ValueError(f"{label} (local_image): Thiếu trường bắt buộc 'image_file'.")
        if "fg_scale" in unit and unit["fg_scale"] is not None:
            try:
                fg_val = float(unit["fg_scale"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{label}: fg_scale phải là số dương.") from exc
            if fg_val <= 0:
                raise ValueError(f"{label}: fg_scale phải lớn hơn 0.")
    elif visual_source == "youtube_clip":
        validate_youtube_scene_fields(unit, fallback_source_url=fallback_source_url)


def validate_script(script_data: dict[str, Any]) -> None:
    """Xác thực sớm toàn bộ schema video_script.json (tương thích ngược Bước 1 + V2 + V3)."""
    if not isinstance(script_data, dict):
        raise ValueError("video_script.json phải là một JSON object.")

    folder_slug = str(script_data.get("folder_slug") or "").strip()
    if not folder_slug:
        raise ValueError("Thiếu trường bắt buộc 'folder_slug' trong video_script.json.")
    if any(bad in folder_slug for bad in ("..", "/", "\\", ":")):
        raise ValueError(f"folder_slug không hợp lệ: '{folder_slug}'.")

    title = str(script_data.get("title") or "").strip()
    if not title:
        raise ValueError("Thiếu trường bắt buộc 'title' trong video_script.json.")

    source_type = script_data.get("source_type")
    if source_type is not None:
        st_str = str(source_type).strip()
        if st_str not in ("blog", "youtube"):
            raise ValueError(
                f"source_type không hợp lệ ('{st_str}'). Chỉ chọn đúng 1 giá trị: 'blog' hoặc 'youtube'."
            )

    case_cta = script_data.get("case_cta")
    if case_cta is not None:
        cta_str = str(case_cta).strip()
        if cta_str not in ("Case 1", "Case 2", "Case 3", "Case 4"):
            raise ValueError(
                f"case_cta không hợp lệ ('{cta_str}'). Chỉ chọn đúng 1 giá trị: Case 1 | Case 2 | Case 3 | Case 4."
            )

    hook_banner = script_data.get("hook_banner")
    if hook_banner is not None:
        if not isinstance(hook_banner, dict):
            raise ValueError("hook_banner phải là JSON object dạng {text, highlight}.")
        if not str(hook_banner.get("text") or "").strip() and not str(
            hook_banner.get("highlight") or ""
        ).strip():
            raise ValueError("hook_banner phải có ít nhất 'text' hoặc 'highlight'.")

    outro_cfg = script_data.get("outro")
    if isinstance(outro_cfg, dict) and outro_cfg.get("enabled"):
        outro_dur = float(outro_cfg.get("duration_sec", 1.8))
        if not (0.5 <= outro_dur <= 4.0):
            raise ValueError(
                f"outro.duration_sec không hợp lệ ({outro_dur}s). Khuyến nghị 1.5–2.0s."
            )

    scenes = script_data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) == 0:
        raise ValueError("Trường 'scenes' phải là một danh sách có ít nhất 1 scene.")

    top_source_url = str(script_data.get("source_url") or "").strip()

    for idx, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            raise ValueError(f"Scene #{idx} phải là một JSON object.")
        sid = scene.get("scene_id", idx)

        vo_text = str(scene.get("voiceover_text") or "").strip()
        if not vo_text:
            raise ValueError(f"Scene {sid}: Thiếu 'voiceover_text' (không được để trống).")

        role = scene.get("role")
        if role is not None:
            role_str = str(role).strip()
            if role_str == "outro":
                raise ValueError(
                    f"Scene {sid}: Cấm đưa 'outro' vào mảng scenes; renderer tự ghép HatakeyOutro (2.5s)."
                )
            if role_str not in ("hook", "overview", "body", "cta"):
                raise ValueError(
                    f"Scene {sid}: role không hợp lệ ('{role_str}'). Chỉ chọn: 'hook', 'overview', 'body' hoặc 'cta'."
                )

        beats = scene.get("beats")
        if beats is not None:
            if not isinstance(beats, list) or len(beats) == 0:
                raise ValueError(f"Scene {sid}: Mảng 'beats' phải có ít nhất 1 beat.")
            for b_idx, beat in enumerate(beats, start=1):
                if not isinstance(beat, dict):
                    raise ValueError(f"Scene {sid} Beat {b_idx} phải là JSON object.")
                merged_beat = {
                    "scene_id": f"{sid}.{b_idx}",
                    "visual_source": scene.get("visual_source"),
                    "source_url": scene.get("source_url"),
                    "layout_type": scene.get("layout_type"),
                    **beat,
                }
                _validate_visual_unit(
                    merged_beat,
                    label=f"Scene {sid} Beat {b_idx}",
                    fallback_source_url=top_source_url,
                )
        else:
            _validate_visual_unit(
                scene,
                label=f"Scene {sid}",
                fallback_source_url=top_source_url,
            )

    has_v4 = any(
        bool(s.get("shot_type")) or any(bool(b.get("shot_type")) for b in (s.get("beats") or []))
        for s in scenes
    )
    if has_v4:
        validate_v4_shot_list(script_data)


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


def validate_v4_shot_list(script_data: dict[str, Any]) -> dict[str, Any]:
    """Tiền kiểm Shot List V4.1 TRƯỚC KHI RENDER (theo video_studio/RULES.md)."""
    scenes: list[dict[str, Any]] = script_data.get("scenes") or []
    if len(scenes) < 3:
        raise ValueError("Shot List V4.1 cần tối thiểu 3 scene (Hook + Overview + Thân bài/CTA).")

    if "outro" in script_data and script_data.get("outro") not in (None, False):
        raise ValueError(
            "Shot List V4.1 không được khai báo 'outro' thủ công; renderer tự ghép HatakeyOutro (2.5s)."
        )

    # 1. Kiểm tra Hook (Scene 1) & Overview (Scene 2) & CTA (Scene cuối)
    s_hook = scenes[0]
    if str(s_hook.get("role") or "") != "hook":
        raise ValueError("Scene 1 bắt buộc có role='hook'.")
    hook_beats = _normalize_scene_beats(s_hook)
    hook_st = str(hook_beats[0].get("shot_type") or "") if hook_beats else ""
    if len(hook_beats) != 1 or hook_st not in ("kinetic_text", "borderless_kinetic"):
        raise ValueError("Hook (Scene 1) bắt buộc gồm 1 beat kinetic_text hoặc borderless_kinetic.")
    if hook_st == "kinetic_text":
        hook_phrases = (hook_beats[0].get("params") or {}).get("phrases") or []
        if not (1 <= len(hook_phrases) <= 2):
            raise ValueError(f"Hook chỉ được phép có 1–2 màn chữ (hiện có {len(hook_phrases)}).")
        for p_idx, ph in enumerate(hook_phrases, start=1):
            big_words = [w for w in str(ph.get("big") or "").strip().split() if w]
            if not (3 <= len(big_words) <= 6):
                raise ValueError(
                    f"Hook màn {p_idx}: dòng tiêu đề lớn ('{ph.get('big')}') có {len(big_words)} từ; chuẩn RULES.md yêu cầu 4–6 từ (chấp nhận 3–6)."
                )

    s_ov = scenes[1]
    if str(s_ov.get("role") or "") != "overview":
        raise ValueError("Scene 2 ngay sau Hook bắt buộc có role='overview'.")
    ov_beats = _normalize_scene_beats(s_ov)
    ov_allowed = ("diagram_build", "focus_zoom", "broll", "screen_rec", "split_compare", "stage_morph", "borderless_kinetic")
    if not (1 <= len(ov_beats) <= 2) or any(str(b.get("shot_type") or "") not in ov_allowed for b in ov_beats):
        raise ValueError(
            "Overview (Scene 2) chỉ cho phép 1–2 beat dùng Hero Shot thật, stage_morph hoặc diagram_build."
        )

    s_last = scenes[-1]
    if str(s_last.get("role") or "") == "cta":
        cta_beats = _normalize_scene_beats(s_last)
        if len(cta_beats) != 1:
            raise ValueError(
                f"CTA (Scene cuối) bắt buộc gộp thành đúng 1 beat <= 3s (hiện có {len(cta_beats)} beat)."
            )

    # 2. Trải phẳng beat để đếm R7, R11, R12 và ước tính thời lượng + R13 trước TTS (chuẩn syllables_per_sec = 4.06 từ RULES.md)
    try:
        from video_studio.validate_shot_list import SYLLABLES_PER_SEC, count_vietnamese_syllables
    except ImportError:
        from validate_shot_list import SYLLABLES_PER_SEC, count_vietnamese_syllables

    pron_cfg = load_pronunciation_dict()
    flat: list[tuple[str, dict[str, Any], float]] = []
    est_cursor = 0.0
    for idx, sc in enumerate(scenes):
        role_s = str(sc.get("role") or "body")
        vo = str(sc.get("voiceover_text") or "").strip()
        sc_syl = max(1, count_vietnamese_syllables(vo, pron_cfg))
        gap = 0.2 if idx < len(scenes) - 1 else 0.0
        est_sc_dur = max(1.2, sc_syl / SYLLABLES_PER_SEC) + gap
        est_cursor += est_sc_dur

        r_beats = _normalize_scene_beats(sc)
        vo_words = [w for w in vo.split() if w]
        use_word_spans = bool(
            vo_words
            and all(
                b.get("word_start") is not None and b.get("word_end") is not None
                for b in r_beats
            )
        )
        if use_word_spans:
            beat_syls = [
                max(
                    1,
                    count_vietnamese_syllables(
                        " ".join(vo_words[int(b["word_start"]) : int(b["word_end"])]),
                        pron_cfg,
                    ),
                )
                for b in r_beats
            ]
            total_syl = max(1, sum(beat_syls))
            for b, b_syl in zip(r_beats, beat_syls):
                flat.append((role_s, b, est_sc_dur * (b_syl / float(total_syl))))
        else:
            weights = [max(0.05, float(b.get("weight", 1.0))) for b in r_beats]
            w_sum = sum(weights)
            for b, w in zip(r_beats, weights):
                flat.append((role_s, b, est_sc_dur * (w / w_sum)))

    est_total = est_cursor + HATAKEY_OUTRO_DURATION_SEC
    shot_types = [str(b.get("shot_type") or "") for _, b, _ in flat]

    # R11: Không lặp shot_type liên tiếp & >= 4 loại shot
    for i in range(1, len(shot_types)):
        if shot_types[i] == shot_types[i - 1]:
            raise ValueError(
                f"Vi phạm R11 (Tiền kiểm): Beat {i} và Beat {i + 1} trùng shot_type='{shot_types[i]}'."
            )
    if len(set(shot_types)) < 4:
        raise ValueError(
            f"Vi phạm R11 (Tiền kiểm): Chỉ có {len(set(shot_types))} loại shot ({sorted(set(shot_types))}), cần >= 4."
        )

    # R7: <= 1 counter_card
    kpi_cnt = sum(1 for st in shot_types if st == "counter_card")
    if kpi_cnt > 1:
        raise ValueError(f"Vi phạm R7 (Tiền kiểm): Có {kpi_cnt} counter_card (tối đa 1/video).")

    # R12: <= 2 diagram_build & mỗi file ảnh gốc <= 2 lần (lần 2 phải khác focus_box hoặc split_compare)
    dg_cnt = sum(1 for st in shot_types if st == "diagram_build")
    if dg_cnt > 2:
        raise ValueError(f"Vi phạm R12 (Tiền kiểm): Có {dg_cnt} diagram_build (tối đa 2/video).")

    img_uses: dict[str, list[dict[str, Any]]] = {}
    for b_num, (_, b, _) in enumerate(flat, start=1):
        st = str(b.get("shot_type") or "")
        params = b.get("params") if isinstance(b.get("params"), dict) else {}
        if st == "focus_zoom":
            k = _norm_img_key(str(b.get("image_file") or ""))
            fb = params.get("focus_box")
            if not (isinstance(fb, list) and len(fb) == 4):
                raise ValueError(f"Vi phạm R4 (Tiền kiểm): Beat {b_num} (focus_zoom) thiếu focus_box [x,y,w,h].")
            img_uses.setdefault(k, []).append({"beat": b_num, "mode": "focus_zoom", "box": [float(v) for v in fb]})
        elif st == "split_compare":
            k1 = _norm_img_key(str(b.get("image_file") or ""))
            k2 = _norm_img_key(str(b.get("image_file_2") or params.get("image_file_2") or ""))
            seen_in_split: set[str] = set()
            for kk in (k1, k2):
                if kk and kk not in seen_in_split:
                    seen_in_split.add(kk)
                    img_uses.setdefault(kk, []).append({"beat": b_num, "mode": "split_compare", "box": None})

    for img_k, uses in img_uses.items():
        if len(uses) > 2:
            raise ValueError(
                f"Vi phạm R12 (Tiền kiểm): Ảnh '{img_k}' lặp {len(uses)} lần (beats {[u['beat'] for u in uses]}), tối đa 2 lần."
            )
        if len(uses) == 2 and uses[0]["mode"] == "focus_zoom" and uses[1]["mode"] == "focus_zoom":
            iou = _focus_box_iou(uses[0]["box"], uses[1]["box"])
            if iou >= 0.30:
                raise ValueError(
                    f"Vi phạm R12 (Tiền kiểm): Ảnh '{img_k}' dùng 2 lần ở focus_zoom (beats {uses[0]['beat']}, {uses[1]['beat']}) "
                    f"nhưng focus_box trùng lặp cao (IoU={iou:.2f} >= 0.30)."
                )

    # Ước tính sơ bộ R9 & R13 trước TTS (biên độ dung sai tốc độ nói +-15%; sau TTS sẽ kiểm chính xác tuyệt đối trước khi mở Chrome)
    est_real = sum(
        d for _, b, d in flat if str(b.get("shot_type") or "") in ("focus_zoom", "split_compare", "broll", "screen_rec")
    )
    est_text = sum(d for _, b, d in flat if str(b.get("shot_type") or "") == "kinetic_text")
    est_real_pct = 100.0 * est_real / max(0.1, est_total)
    est_text_pct = 100.0 * est_text / max(0.1, est_total)

    if not (38.0 <= est_total <= 62.0):
        raise ValueError(
            f"Vi phạm R9 (Tiền kiểm ước tính): Thời lượng ước tính {est_total:.1f}s lệch xa khung chuẩn 45–55s."
        )
    if est_real_pct < 45.0:
        raise ValueError(
            f"Vi phạm R13 (Tiền kiểm ước tính): Tỷ lệ hình thật ước tính chỉ đạt {est_real_pct:.1f}% (< 50%)."
        )
    if est_text_pct > 28.0:
        raise ValueError(
            f"Vi phạm R13 (Tiền kiểm ước tính): Thẻ chữ thuần ước tính {est_text_pct:.1f}% (> 25%)."
        )

    return {
        "est_total_sec": round(est_total, 2),
        "est_real_pct": round(est_real_pct, 1),
        "est_text_pct": round(est_text_pct, 1),
        "diagram_build_count": dg_cnt,
        "max_image_repeats": max((len(v) for v in img_uses.values()), default=0),
    }


def _format_ass_time(seconds: float) -> str:
    """Chuyển số giây sang định dạng thời gian ASS H:MM:SS.cs."""
    sec = max(0.0, float(seconds))
    total_cs = int(round(sec * 100))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    """Escape ký tự đặc biệt của ASS (trừ thẻ định dạng sẽ ghép riêng)."""
    cleaned = re.sub(r"\s+", " ", text.strip())
    cleaned = cleaned.replace("\\", "\\\\")
    cleaned = cleaned.replace("{", "(").replace("}", ")")
    return cleaned


def _wrap_tokens_to_lines(
    tokens: list[dict[str, Any]],
    max_chars_per_line: int = 32,
) -> list[list[dict[str, Any]]]:
    """Chia danh sách token (mỗi token có text/start/end) thành các dòng <= max_chars_per_line."""
    lines: list[list[dict[str, Any]]] = []
    cur_line: list[dict[str, Any]] = []
    cur_len = 0
    for tok in tokens:
        t_str = str(tok["text"])
        if not cur_line:
            cur_line = [tok]
            cur_len = len(t_str)
        elif cur_len + 1 + len(t_str) <= max_chars_per_line:
            cur_line.append(tok)
            cur_len += 1 + len(t_str)
        else:
            lines.append(cur_line)
            cur_line = [tok]
            cur_len = len(t_str)
    if cur_line:
        lines.append(cur_line)
    return lines


def _wrap_plain_words(words: list[str], max_chars_per_line: int = 24) -> list[str]:
    lines: list[str] = []
    cur = ""
    for w in words:
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= max_chars_per_line:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _normalize_display_tokens(
    boundaries: list[dict[str, Any]],
    fallback_text: str,
    speech_dur: float,
) -> list[dict[str, Any]]:
    """Chuẩn hóa danh sách token hiển thị, gộp chặt từ có dấu gạch nối (USB-C, Wi-Fi, CH-570) tránh rớt dòng."""
    if not boundaries:
        return estimate_boundaries_by_syllables(fallback_text, speech_dur)
    out: list[dict[str, Any]] = []
    for item in boundaries:
        txt = str(item.get("text") or "").strip()
        if not txt:
            continue
        st = float(item.get("start", 0.0))
        en = float(item.get("end", st + float(item.get("duration", 0.0))))
        if en < st:
            en = st
        # Cấm tách từ có dấu gạch nối giữa 2 token (vd 'USB' + '-C' -> 'USB-C', 'Wi-' + 'Fi' -> 'Wi-Fi')
        if out and (txt.startswith("-") or out[-1]["text"].endswith("-")):
            out[-1]["text"] = f"{out[-1]['text']}{txt}"
            out[-1]["end"] = max(out[-1]["end"], en)
        else:
            out.append({"text": txt, "start": st, "end": en})
    return out or estimate_boundaries_by_syllables(fallback_text, speech_dur)


def _group_tokens_into_karaoke_cues(
    boundaries: list[dict[str, Any]],
    fallback_text: str,
    speech_dur: float,
    max_lines: int = 2,
    max_chars_per_line: int = 32,
    karaoke_enabled: bool = True,
    max_words_per_cue: int | None = None,
) -> list[tuple[float, float, str]]:
    """Gom các token hiển thị đã ánh xạ thành từng cụm phụ đề (<= 2 dòng; hoặc 3–5 từ/cụm khi minimal_chrome) kèm \\kf karaoke."""
    tokens = _normalize_display_tokens(boundaries, fallback_text, speech_dur)
    raw_cues: list[list[dict[str, Any]]] = []
    cur_tokens: list[dict[str, Any]] = []

    for tok in tokens:
        if not cur_tokens:
            cur_tokens.append(tok)
            continue

        candidate = cur_tokens + [tok]
        candidate_lines = _wrap_tokens_to_lines(
            candidate, max_chars_per_line=max_chars_per_line
        )
        prev_text = str(cur_tokens[-1]["text"])
        gap_from_prev = float(tok["start"]) - float(cur_tokens[-1]["end"])
        exceed_words = (max_words_per_cue is not None) and (len(candidate) > max_words_per_cue)

        should_break = (
            exceed_words
            or len(candidate_lines) > max_lines
            or bool(re.search(r"[.!?…;]$", prev_text))
            or (gap_from_prev > 0.40 and len(cur_tokens) >= 3)
            or (bool(re.search(r"[,:—–]$", prev_text)) and (len(candidate_lines) >= max_lines or (max_words_per_cue is not None and len(cur_tokens) >= 3)))
        )
        if should_break:
            raw_cues.append(cur_tokens)
            cur_tokens = [tok]
        else:
            cur_tokens.append(tok)

    if cur_tokens:
        raw_cues.append(cur_tokens)

    cues: list[tuple[float, float, str]] = []
    for cue_tokens in raw_cues:
        lines = _wrap_tokens_to_lines(cue_tokens, max_chars_per_line=max_chars_per_line)
        if len(lines) > max_lines:
            lines = lines[:max_lines]

        cue_start = max(0.0, float(cue_tokens[0]["start"]))
        cue_end = min(speech_dur, max(cue_start + 0.15, float(cue_tokens[-1]["end"])))

        if karaoke_enabled:
            ass_lines: list[str] = []
            cursor_t = cue_start
            for line_toks in lines:
                parts: list[str] = []
                for idx_in_line, tok in enumerate(line_toks):
                    t_st = max(cursor_t, float(tok["start"]))
                    t_en = max(t_st + 0.04, min(cue_end, float(tok["end"])))
                    gap_cs = int(round((t_st - cursor_t) * 100))
                    if gap_cs >= 2:
                        parts.append(f"{{\\k{gap_cs}}}")
                    dur_cs = max(3, int(round((t_en - t_st) * 100)))
                    escaped = _escape_ass_text(str(tok["text"]))
                    suffix = " " if idx_in_line < len(line_toks) - 1 else ""
                    parts.append(f"{{\\kf{dur_cs}}}{escaped}{suffix}")
                    cursor_t = t_en
                ass_lines.append("".join(parts))
            text_ass = "\\N".join(ass_lines)
        else:
            text_ass = "\\N".join(
                " ".join(_escape_ass_text(str(t["text"])) for t in ln) for ln in lines
            )

        cues.append((cue_start, cue_end, text_ass))

    cleaned: list[tuple[float, float, str]] = []
    for st, en, txt in cues:
        if cleaned and st < cleaned[-1][1]:
            p_st, _p_en, p_txt = cleaned[-1]
            cleaned[-1] = (p_st, max(p_st + 0.05, st), p_txt)
        cleaned.append((st, max(st + 0.10, en), txt))
    return cleaned


def _style_line(name: str, cfg: dict[str, Any]) -> str:
    """Tạo dòng Style hợp lệ cho ASS V4+ Styles."""
    return (
        f"Style: {name},"
        f"{cfg.get('font_name', 'Segoe UI')},"
        f"{int(cfg.get('font_size', 68))},"
        f"{cfg.get('primary_colour', '&H0000E5FF')},"
        f"{cfg.get('secondary_colour', '&H00FFFFFF')},"
        f"{cfg.get('outline_colour', '&H00000000')},"
        f"{cfg.get('back_colour', '&H80000000')},"
        f"{int(cfg.get('bold', -1))},"
        f"0,0,0,100,100,0,0,1,"
        f"{int(cfg.get('outline', 4))},"
        f"{int(cfg.get('shadow', 2))},"
        f"{int(cfg.get('alignment', 2))},"
        f"{int(cfg.get('margin_l', 90))},"
        f"{int(cfg.get('margin_r', 90))},"
        f"{int(cfg.get('margin_v', 520))},"
        f"1"
    )


def build_ass_subtitles(
    script_data: dict[str, Any],
    timeline_data: dict[str, Any],
    config: dict[str, Any],
    out_ass: Path,
    has_hook_banner: bool = False,
    v4_subtitle_only: bool = False,
) -> Path:
    """Sinh subtitles.ass: V4 khóa phụ đề trong vùng riêng y=1260-1500; V3 tắt Title khi có hook_banner."""
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    total_duration = float(timeline_data["total_duration"])
    styles_cfg = config.get("subtitle_styles", {})

    sub_cfg = {
        "font_name": "Segoe UI",
        "font_size": 68,
        "bold": -1,
        "primary_colour": "&H0000E5FF",
        "secondary_colour": "&H00FFFFFF",
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "outline": 4,
        "shadow": 2,
        "alignment": 2,
        "margin_l": 90,
        "margin_r": 90,
        "margin_v": 520,
        "max_lines": 2,
        "max_chars_per_line": 32,
        "karaoke_enabled": True,
        **styles_cfg.get("sub", {}),
    }
    minimal_chrome = bool(timeline_data.get("minimal_chrome", False))
    if v4_subtitle_only:
        # V6.1 R5: Khóa phụ đề trong dải 68%–76% (y=1306..1460), chừa 18% đáy & mép phải cho nút Shorts/TikTok/Reels
        sub_cfg["font_size"] = 62 if minimal_chrome else 58
        sub_cfg["margin_v"] = 480
        sub_cfg["margin_l"] = 80
        sub_cfg["margin_r"] = 120
        sub_cfg["max_chars_per_line"] = 24 if minimal_chrome else 28
        sub_cfg["max_lines"] = 1 if minimal_chrome else 2
        if minimal_chrome:
            # V6.1 minimal_chrome: bỏ hộp nền đặc, hiển thị 3–5 từ sắc nét với drop-shadow & tô màu từ đang đọc
            sub_cfg["back_colour"] = "&H00000000"
            sub_cfg["outline"] = 4
            sub_cfg["shadow"] = 3

    # V5.5b: Đổi bảng màu phụ đề ASS tương phản cao cho theme sáng (light_editorial)
    active_theme = normalize_theme(timeline_data.get("theme") or config.get("theme"))
    if active_theme == "light_editorial":
        # ASS dùng định dạng &HAABBGGRR: mực tối #0F172A -> &H002A170F; xanh Hatakey #0CAD4B -> &H004BAD0C
        sub_cfg["primary_colour"] = "&H004BAD0C"
        sub_cfg["secondary_colour"] = "&H002A170F"
        sub_cfg["outline_colour"] = "&H00FFFFFF"
        sub_cfg["back_colour"] = "&H00000000" if minimal_chrome else "&H30000000"
        sub_cfg["outline"] = 4 if minimal_chrome else 3
        sub_cfg["shadow"] = 2 if minimal_chrome else 1
    title_cfg = {
        "font_name": "Segoe UI",
        "font_size": 74,
        "bold": -1,
        "primary_colour": "&H0000E5FF",
        "secondary_colour": "&H0000E5FF",
        "outline_colour": "&H00000000",
        "back_colour": "&H80000000",
        "outline": 5,
        "shadow": 2,
        "alignment": 8,
        "margin_l": 200,
        "margin_r": 200,
        "margin_v": 260,
        "duration_sec": 2.5,
        **styles_cfg.get("title", {}),
    }
    badge_cfg = {
        "font_name": "Segoe UI",
        "font_size": 36,
        "bold": -1,
        "primary_colour": "&H004BAC0B",
        "secondary_colour": "&H004BAC0B",
        "outline_colour": "&H00000000",
        "back_colour": "&H90000000",
        "outline": 3,
        "shadow": 1,
        "alignment": 8,
        "margin_l": 200,
        "margin_r": 200,
        "margin_v": 200,
        **styles_cfg.get("intro_badge", {}),
    }
    overlay_cfg = {
        "font_name": "Segoe UI",
        "font_size": 52,
        "bold": -1,
        "primary_colour": "&H00FFFFFF",
        "secondary_colour": "&H00FFFFFF",
        "outline_colour": "&H00101010",
        "back_colour": "&H90000000",
        "outline": 4,
        "shadow": 2,
        "alignment": 8,
        "margin_l": 100,
        "margin_r": 100,
        "margin_v": 420,
        **styles_cfg.get("overlay", {}),
    }

    title_text = str(script_data.get("title") or "").strip()
    intro_meta = timeline_data.get("intro") or {}
    intro_dur = float(intro_meta.get("duration_sec", title_cfg.get("duration_sec", 2.5)))
    title_end = min(intro_dur, total_duration)

    lines: list[str] = [
        "[Script Info]",
        f"Title: {_escape_ass_text(title_text)}",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        _style_line("Sub", sub_cfg),
        _style_line("Title", title_cfg),
        _style_line("IntroBadge", badge_cfg),
        _style_line("Overlay", overlay_cfg),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    # 1. Chỉ vẽ Title + IntroBadge ASS khi KHÔNG có hook_banner và KHÔNG ở chế độ V4
    if not has_hook_banner and not v4_subtitle_only:
        intro_anim = (
            "{\\fscx84\\fscy84\\t(0,180,\\fscx104\\fscy104)"
            "\\t(180,300,\\fscx100\\fscy100)\\fad(100,220)}"
        )
        intro_badge = str(intro_meta.get("badge") or "").strip()
        if intro_badge and title_end > 0.1:
            lines.append(
                f"Dialogue: 2,{_format_ass_time(0.0)},{_format_ass_time(title_end)},"
                f"IntroBadge,,0,0,0,,{intro_anim}[ {_escape_ass_text(intro_badge.upper())} ]"
            )

        if title_text and title_end > 0.05:
            wrapped_title = "\\N".join(
                _escape_ass_text(ln)
                for ln in _wrap_plain_words(title_text.split(), max_chars_per_line=22)[:2]
            )
            lines.append(
                f"Dialogue: 2,{_format_ass_time(0.0)},{_format_ass_time(title_end)},"
                f"Title,,0,0,0,,{intro_anim}{wrapped_title}"
            )

    max_lines = int(sub_cfg.get("max_lines", 2))
    max_chars = int(sub_cfg.get("max_chars_per_line", 32))
    karaoke_enabled = bool(sub_cfg.get("karaoke_enabled", True))
    kpi_pop_anim = (
        "{\\fscx76\\fscy76\\t(0,150,\\fscx106\\fscy106)"
        "\\t(150,260,\\fscx100\\fscy100)\\fad(70,150)}"
    )

    # 2. Thẻ Overlay pop theo từng beat + Phụ đề Karaoke \kf
    for s_idx, s_entry in enumerate(timeline_data["scenes"]):
        scene_start = float(s_entry["start_time"])
        speech_dur = float(s_entry["speech_dur"])
        scene_speech_end = scene_start + speech_dur

        for beat in s_entry["beats"]:
            if v4_subtitle_only:
                continue
            actual_layout = str(beat.get("layout_type") or "").strip().lower()
            # Tránh đè Overlay ASS lên tiêu đề có sẵn của kpi_card hoặc nhãn nửa trên của split_compare
            if actual_layout in ("kpi_card", "split_compare"):
                continue
            ov_text = str(
                beat.get("kpi_badge") or beat.get("overlay_title") or ""
            ).strip()
            if not ov_text:
                continue
            b_start = float(beat["start_time"])
            b_end = min(scene_speech_end, float(beat["end_time"]))
            # Không hiện Overlay trước 2.5s để không đè lên Title hoặc hook_banner
            if b_start < title_end:
                b_start = title_end
            if b_end - b_start >= 0.20:
                lines.append(
                    f"Dialogue: 1,{_format_ass_time(b_start)},{_format_ass_time(b_end)},"
                    f"Overlay,,0,0,0,,{kpi_pop_anim}{_escape_ass_text(ov_text)}"
                )

        cues = _group_tokens_into_karaoke_cues(
            boundaries=s_entry["words"],
            fallback_text=str(s_entry["voiceover_text"]),
            speech_dur=speech_dur,
            max_lines=max_lines,
            max_chars_per_line=max_chars,
            karaoke_enabled=karaoke_enabled,
            max_words_per_cue=int(get_rule("layout_9x16.minimal_chrome_sub_max_words", 5)) if (v4_subtitle_only and minimal_chrome) else None,
        )
        for rel_st, rel_en, cue_text in cues:
            abs_st = scene_start + rel_st
            abs_en = min(scene_speech_end, scene_start + rel_en)
            if abs_en - abs_st < 0.05:
                abs_en = min(total_duration, abs_st + 0.10)
            lines.append(
                f"Dialogue: 0,{_format_ass_time(abs_st)},{_format_ass_time(abs_en)},"
                f"Sub,,0,0,0,,{cue_text}"
            )

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_ass


def _count_video_frames(video_path: Path) -> int:
    """Đếm chính xác số khung hình của video bằng ffprobe."""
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
    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    if not streams:
        return -1
    return int(streams[0].get("nb_read_frames") or -1)


def concat_silent_clips_hardcut(
    clip_specs: list[dict[str, Any]],
    out_concat: Path,
    fps: int = 30,
) -> Path:
    """Nối các clip câm bằng hard-cut (nếu clip có dư frame xfade thì tự cắt gọn về num_frames)."""
    ffmpeg = find_ffmpeg()
    out_concat.parent.mkdir(parents=True, exist_ok=True)
    final_names: list[str] = []

    for idx, spec in enumerate(clip_specs):
        src_p = Path(spec["clip_path"])
        target_f = int(spec["num_frames"])
        rendered_f = int(spec.get("rendered_frames", target_f))
        if rendered_f != target_f:
            trimmed = out_concat.parent / f"trim_{idx + 1:02d}_{src_p.name}"
            proc = run_subprocess(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    src_p.name,
                    "-frames:v",
                    str(target_f),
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
                    trimmed.name,
                ],
                cwd=out_concat.parent,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"FFmpeg cắt gọn clip hard-cut thất bại: {proc.stderr.strip()}")
            final_names.append(trimmed.name)
        else:
            final_names.append(src_p.name)

    list_file = out_concat.parent / "concat_list.txt"
    entries = [
        f"file '{name.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'"
        for name in final_names
    ]
    list_file.write_text("\n".join(entries) + "\n", encoding="utf-8")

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
            out_concat.name,
        ],
        cwd=out_concat.parent,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"FFmpeg nối các clip câm thất bại: {proc.stderr.strip()}"
        )
    return out_concat


def concat_silent_clips_xfade(
    clip_specs: list[dict[str, Any]],
    out_concat: Path,
    total_frames: int,
    xfade_frames: int,
    fps: int = 30,
) -> Path:
    """Nối các clip câm bằng FFmpeg xfade; kiểm chứng ffprobe đúng total_frames, lệch thì tự quay về hard-cut."""
    if len(clip_specs) <= 1 or xfade_frames <= 0:
        return concat_silent_clips_hardcut(clip_specs, out_concat, fps=fps)

    ffmpeg = find_ffmpeg()
    out_concat.parent.mkdir(parents=True, exist_ok=True)
    dur_sec = xfade_frames / float(fps)

    cmd: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for spec in clip_specs:
        cmd.extend(["-i", Path(spec["clip_path"]).name])

    filter_parts: list[str] = []
    for i in range(len(clip_specs)):
        filter_parts.append(
            f"[{i}:v]settb=AVTB,fps={fps},format=yuv420p,setpts=PTS-STARTPTS[v{i}]"
        )

    prev_lbl = "[v0]"
    for i in range(1, len(clip_specs)):
        offset_sec = int(clip_specs[i]["start_frame"]) / float(fps)
        out_lbl = "[vout]" if i == len(clip_specs) - 1 else f"[vx{i}]"
        filter_parts.append(
            f"{prev_lbl}[v{i}]xfade=transition=fade:duration={dur_sec:.6f}:"
            f"offset={offset_sec:.6f}{out_lbl}"
        )
        prev_lbl = out_lbl

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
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
            out_concat.name,
        ]
    )

    proc = run_subprocess(cmd, cwd=out_concat.parent, check=False)
    if proc.returncode != 0:
        print(
            f"[CẢNH BÁO] FFmpeg xfade thất bại ({proc.stderr.strip()}) -> tự quay về hard-cut.",
            file=sys.stderr,
        )
        return concat_silent_clips_hardcut(clip_specs, out_concat, fps=fps)

    actual_frames = _count_video_frames(out_concat)
    if actual_frames != total_frames:
        print(
            f"[CẢNH BÁO] xfade lệch số frame (kỳ vọng {total_frames}, thực tế {actual_frames}) "
            f"-> tự quay về hard-cut để bảo toàn đồng bộ tuyệt đối.",
            file=sys.stderr,
        )
        return concat_silent_clips_hardcut(clip_specs, out_concat, fps=fps)

    return out_concat


def _measure_audio_active_rms_dbfs(audio_path: Path, sample_rate: int = 48000) -> float | None:
    """V6: Đo RMS (dBFS) của các đoạn có âm thanh hoạt động (bỏ qua khoảng lặng tuyệt đối < -55 dBFS)."""
    if not audio_path.is_file():
        return None
    ffmpeg = find_ffmpeg()
    with tempfile.TemporaryDirectory(prefix="hatakey_rms_") as td:
        wav_p = Path(td) / "probe.wav"
        proc = run_subprocess(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(audio_path),
                "-t",
                "60",
                "-vn",
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                str(wav_p),
            ],
            check=False,
        )
        if proc.returncode != 0 or not wav_p.is_file():
            return None
        with wave.open(str(wav_p), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
    pcm = array.array("h")
    pcm.frombytes(raw)
    if not pcm:
        return None
    # Tính RMS theo từng khung 50ms và chỉ lấy các khung hoạt động (> -50 dBFS)
    win = max(1, int(sample_rate * 0.05))
    active_sq: list[float] = []
    all_sq = 0.0
    for i in range(0, len(pcm), win):
        chunk = pcm[i : i + win]
        if not chunk:
            continue
        ms = sum(float(v) * float(v) for v in chunk) / (len(chunk) * 32768.0 * 32768.0)
        all_sq += ms * len(chunk)
        if ms > 1e-5:  # > -50 dBFS
            active_sq.append(ms)
    if active_sq:
        mean_ms = sum(active_sq) / len(active_sq)
    else:
        mean_ms = all_sq / max(1, len(pcm))
    if mean_ms <= 1e-10:
        return None
    return round(10.0 * math.log10(mean_ms), 2)


def mux_final_video(
    output_dir: Path,
    concat_video_rel: str,
    full_audio_rel: str,
    timeline_data: dict[str, Any],
    config: dict[str, Any],
    hook_banner_rel: str | None = None,
    hook_banner_dur: float = 2.5,
    skip_logo_overlay: bool = False,
    output_filename: str = "final_short.mp4",
) -> Path:
    """Ghép hình + logo + hook_banner (alpha) + subtitles.ass + audio + SFX (8 nhóm CC0) + BGM RMS-calibrated + loudnorm."""
    if any(bad in output_filename for bad in ("..", "/", "\\", ":")):
        raise ValueError(f"output_filename không hợp lệ: '{output_filename}'.")
    ffmpeg = find_ffmpeg()
    fps = int(config.get("fps", 30))
    total_duration = float(timeline_data["total_duration"])

    audio_cfg = config.get("audio", {})
    sample_rate = int(audio_cfg.get("sample_rate", 48000))
    bitrate = str(audio_cfg.get("bitrate", "192k"))
    fade_out_sec = float(audio_cfg.get("fade_out_sec", 1.0))
    loudnorm_i = audio_cfg.get("loudnorm_i", -14)
    loudnorm_tp = audio_cfg.get("loudnorm_tp", -1.5)
    bgm_idle_below_voice_db = float(audio_cfg.get("bgm_idle_below_voice_db", 7.5))
    bgm_voice_carve_db = float(audio_cfg.get("bgm_voice_carve_db", -3.5))

    duck_cfg = audio_cfg.get("ducking", {})
    duck_thresh = float(duck_cfg.get("threshold", 0.02))
    duck_ratio = float(duck_cfg.get("ratio", 4.5))
    duck_attack = float(duck_cfg.get("attack_ms", 25))
    duck_release = float(duck_cfg.get("release_ms", 340))
    duck_makeup = float(duck_cfg.get("makeup", 1))

    logo_cfg = config.get("logo", {})
    logo_x = int(logo_cfg.get("x", 40))
    logo_y = int(logo_cfg.get("y", 170))
    logo_w = int(logo_cfg.get("width", 140))
    logo_opacity = float(logo_cfg.get("opacity", 0.85))

    bgm_preset = str(
        timeline_data.get("bgm_preset") or config.get("bgm_preset") or "default"
    ).strip().lower()
    bgm_path = resolve_bgm_path(bgm_preset, ASSETS_DIR)
    logo_path = ASSETS_DIR / "hatakey_logo.png"
    has_bgm = bool(bgm_path is not None and bgm_path.is_file())
    has_logo = (not skip_logo_overlay) and logo_path.is_file()
    has_hook = bool(hook_banner_rel and (output_dir / hook_banner_rel).is_file())

    # V6: Hiệu chuẩn mức gain BGM dựa trên RMS thực của giọng đọc & BGM (tránh chìm ở -35 dBFS)
    # Khi không có giọng & 0–0.8s đầu: BGM thấp hơn giọng 6–9 dB (mục tiêu -7.5 dB ≈ -24 dBFS).
    # Khi có giọng đọc: sidechaincompress giảm thêm ~8–10 dB -> thấp hơn giọng 15–18 dB.
    voice_rms_db = _measure_audio_active_rms_dbfs(output_dir / full_audio_rel, sample_rate=sample_rate)
    bgm_raw_rms_db = _measure_audio_active_rms_dbfs(bgm_path, sample_rate=sample_rate) if (has_bgm and bgm_path) else None
    if has_bgm and voice_rms_db is not None and bgm_raw_rms_db is not None:
        target_idle_db = voice_rms_db - bgm_idle_below_voice_db
        # Bù nhẹ ~2 dB suy hao từ highpass 80Hz + lowpass 6500Hz + EQ -3.5dB@2kHz
        bgm_volume_db = max(-28.0, min(12.0, target_idle_db - bgm_raw_rms_db + 2.0))
    else:
        bgm_volume_db = float(config.get("bgm_volume_db", -16.5))

    timeline_data["bgm_active"] = has_bgm
    timeline_data["bgm_gain_db"] = round(bgm_volume_db, 2) if has_bgm else None
    timeline_data["voice_rms_dbfs"] = voice_rms_db

    sfx_events_ready: list[tuple[dict[str, Any], Path]] = []
    for ev in timeline_data.get("sfx_events") or []:
        name = str(ev.get("name") or "").strip().lower()
        if not name:
            continue
        sfx_file, default_vol = resolve_sfx_path(name, SFX_DIR)
        if sfx_file is not None and sfx_file.is_file():
            ev_copy = dict(ev)
            if "volume_db" not in ev_copy or ev_copy["volume_db"] is None:
                ev_copy["volume_db"] = default_vol
            sfx_events_ready.append((ev_copy, sfx_file))

    # Bước A: Trộn toàn bộ âm thanh (voice + BGM ducking + SFX + loudnorm) ra WAV riêng
    # để tránh lỗi FFmpeg 9.1 rơi block 3s của loudnorm khi gộp chung filter_complex với encode libx264.
    mixed_audio_rel = "audio/mixed_master.wav"
    (output_dir / "audio").mkdir(parents=True, exist_ok=True)
    audio_cmd: list[str] = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        full_audio_rel,
    ]
    a_next_idx = 1
    bgm_idx: int | None = None
    sfx_inputs: list[tuple[int, dict[str, Any]]] = []

    if has_bgm:
        bgm_idx = a_next_idx
        a_next_idx += 1
        audio_cmd.extend(["-stream_loop", "-1", "-i", str(bgm_path)])

    for ev, sfx_file in sfx_events_ready:
        sfx_inputs.append((a_next_idx, ev))
        a_next_idx += 1
        audio_cmd.extend(["-i", str(sfx_file)])

    audio_filter_parts: list[str] = []
    mix_labels: list[str] = []
    if has_bgm and bgm_idx is not None:
        audio_filter_parts.append(
            f"[0:a]aresample={sample_rate},aformat=channel_layouts=stereo,"
            f"asplit=2[voice_main][voice_sc]"
        )
        mix_labels.append("[voice_main]")

        actual_fade = min(fade_out_sec, max(0.1, total_duration * 0.5))
        fade_start = max(0.0, total_duration - actual_fade)
        audio_filter_parts.append(
            f"[{bgm_idx}:a]atrim=0:{total_duration:.4f},asetpts=PTS-STARTPTS,"
            f"aresample={sample_rate},aformat=channel_layouts=stereo,"
            f"highpass=f=80,lowpass=f=6500,"
            f"equalizer=f=2000:t=q:w=1.2:g={bgm_voice_carve_db:.1f},"
            f"volume={bgm_volume_db:.1f}dB,"
            f"afade=t=out:st={fade_start:.4f}:d={actual_fade:.4f}[bgm_pre]"
        )
        audio_filter_parts.append(
            f"[bgm_pre][voice_sc]sidechaincompress="
            f"threshold={duck_thresh}:ratio={duck_ratio}:"
            f"attack={duck_attack}:release={duck_release}:makeup={duck_makeup}[bgm_ducked]"
        )
        mix_labels.append("[bgm_ducked]")
    else:
        audio_filter_parts.append(
            f"[0:a]aresample={sample_rate},aformat=channel_layouts=stereo[voice_main]"
        )
        mix_labels.append("[voice_main]")

    for k, (in_idx, ev) in enumerate(sfx_inputs):
        delay_ms = max(0, int(round(float(ev.get("time_sec", 0.0)) * 1000)))
        vol_db = float(ev.get("volume_db", -18.0))
        lbl = f"[sfx_{k}]"
        audio_filter_parts.append(
            f"[{in_idx}:a]aresample={sample_rate},aformat=channel_layouts=stereo,"
            f"highpass=f=60,volume={vol_db:.1f}dB,adelay={delay_ms}|{delay_ms}[sfx_{k}]"
        )
        mix_labels.append(lbl)

    if len(mix_labels) > 1:
        audio_filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:"
            f"normalize=0:duration=first,"
            f"aresample={sample_rate},asetpts=N/SR/TB,"
            f"loudnorm=I={loudnorm_i}:TP={loudnorm_tp},aresample={sample_rate},asetpts=N/SR/TB[aout]"
        )
    else:
        audio_filter_parts.append(
            f"{mix_labels[0]}loudnorm=I={loudnorm_i}:TP={loudnorm_tp},"
            f"aresample={sample_rate},asetpts=N/SR/TB[aout]"
        )

    audio_cmd.extend(
        [
            "-filter_complex",
            ";".join(audio_filter_parts),
            "-map",
            "[aout]",
            "-c:a",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "2",
            mixed_audio_rel,
        ]
    )
    proc_a = run_subprocess(audio_cmd, cwd=output_dir, check=False)
    if proc_a.returncode != 0:
        raise RuntimeError(
            f"FFmpeg trộn âm thanh master thất bại: {proc_a.stderr.strip()}"
        )

    # Bước B: Ghép hình + logo + hook_banner + phụ đề ASS với file WAV master sạch
    cmd: list[str] = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        concat_video_rel,
        "-i",
        mixed_audio_rel,
    ]

    next_idx = 2
    logo_idx: int | None = None
    hook_idx: int | None = None

    if has_logo:
        logo_idx = next_idx
        next_idx += 1
        cmd.extend(["-i", str(logo_path)])

    if has_hook and hook_banner_rel:
        hook_idx = next_idx
        next_idx += 1
        cmd.extend(["-i", hook_banner_rel])

    filter_parts: list[str] = []

    # 1. Video chain: [0:v] -> logo (ẩn trên Outro) -> hook_banner alpha (0..2.5s) -> ass=subtitles.ass
    outro_info = timeline_data.get("outro") or {}
    outro_start = (
        float(outro_info.get("start_time", total_duration + 1.0))
        if outro_info.get("enabled")
        else (total_duration + 1.0)
    )

    cur_v = "[0:v]"
    if has_logo and logo_idx is not None:
        filter_parts.append(
            f"[{logo_idx}:v]scale={logo_w}:-1,format=rgba,"
            f"colorchannelmixer=aa={logo_opacity:.2f}[logo]"
        )
        enable_expr = f"lt(t\\,{outro_start:.3f})"
        filter_parts.append(
            f"{cur_v}[logo]overlay=x={logo_x}:y={logo_y}:enable='{enable_expr}'[v_logo]"
        )
        cur_v = "[v_logo]"

    if has_hook and hook_idx is not None:
        hook_enable = f"lt(t\\,{hook_banner_dur:.3f})"
        filter_parts.append(
            f"{cur_v}[{hook_idx}:v]overlay=x=0:y=0:eof_action=pass:"
            f"enable='{hook_enable}'[v_hook]"
        )
        cur_v = "[v_hook]"

    filter_parts.append(f"{cur_v}ass=subtitles.ass,format=yuv420p[vout]")

    final_name = output_filename
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "aac",
            "-b:a",
            bitrate,
            "-ar",
            str(sample_rate),
            "-movflags",
            "+faststart",
            final_name,
        ]
    )

    proc = run_subprocess(cmd, cwd=output_dir, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"FFmpeg đóng gói final_short.mp4 thất bại: {proc.stderr.strip()}"
        )
    return output_dir / final_name


def _normalize_scene_beats(scene: dict[str, Any]) -> list[dict[str, Any]]:
    """Chuẩn hóa danh sách beats của 1 scene (tương thích ngược: scene không có beats -> 1 beat)."""
    v3_inherit_keys = (
        "visual_source",
        "source_url",
        "layout_type",
        "shot_type",
        "params",
        "chapter_badge",
        "sfx_cue",
        "word_start",
        "word_end",
        "hold",
        "beat_id",
        "estimated_font_px",
        "content_height_ratio",
        "video_file",
        "image_file",
        "image_file_2",
        "label_top",
        "label_bottom",
        "focus_x",
        "focus_y",
        "zoom_to",
        "kpi_title",
        "kpi_items",
        "broll_query",
        "broll_file",
        "icons",
        "interaction",
        "interaction_label",
        "transition_in",
        "lottie",
        "callout_style",
        "source_type",
        "is_ai_generated",
        "ai_label",
    )
    raw_beats = scene.get("beats")
    if isinstance(raw_beats, list) and len(raw_beats) > 0:
        out: list[dict[str, Any]] = []
        for b in raw_beats:
            base = {
                k: scene.get(k)
                for k in ("visual_source", "source_url", "chapter_badge")
                if k in scene
            }
            merged = {
                **base,
                "fg_scale": 1.0,
                "weight": 1.0,
                **b,
            }
            out.append(merged)
        return out
    single = {k: scene.get(k) for k in v3_inherit_keys if k in scene}
    return [
        {
            **single,
            "visual_source": scene.get("visual_source"),
            "image_file": scene.get("image_file"),
            "fg_scale": scene.get("fg_scale", 1.0),
            "clip_start": scene.get("clip_start"),
            "clip_end": scene.get("clip_end"),
            "license": scene.get("license"),
            "source_url": scene.get("source_url"),
            "overlay_title": scene.get("overlay_title"),
            "kpi_badge": scene.get("kpi_badge"),
            "motion_mode": scene.get("motion_mode", "auto"),
            "weight": 1.0,
        }
    ]


def _check_anti_monotony_warnings(timeline_data: dict[str, Any]) -> list[str]:
    """Kiểm tra Anti-Monotony cho kịch bản V3 (chỉ in CẢNH BÁO, không raise để không phá JSON V2)."""
    all_beats: list[tuple[int, int, str | None]] = []
    has_any_v3_layout = False
    for s in timeline_data.get("scenes") or []:
        s_idx = int(s.get("index", 0))
        for b in s.get("beats") or []:
            if b.get("requested_layout_type") or b.get("layout_type"):
                has_any_v3_layout = True
            all_beats.append((s_idx, int(b.get("beat_index", 0)), b.get("layout_type")))

    if not has_any_v3_layout:
        return []

    warnings: list[str] = []
    for i in range(1, len(all_beats)):
        prev_s, prev_b, prev_l = all_beats[i - 1]
        cur_s, cur_b, cur_l = all_beats[i]
        if prev_l and cur_l and prev_l == cur_l:
            warnings.append(
                f"[CẢNH BÁO Anti-Monotony] 2 beat liên tiếp trùng layout_type='{cur_l}': "
                f"Scene {prev_s}.{prev_b} và Scene {cur_s}.{cur_b}."
            )

    distinct_layouts = {l for _, _, l in all_beats if l}
    total_dur = float(timeline_data.get("total_duration") or 0.0)
    if total_dur >= 40.0 and len(distinct_layouts) < 3:
        warnings.append(
            f"[CẢNH BÁO Anti-Monotony] Video dài {total_dur:.1f}s nhưng chỉ có "
            f"{len(distinct_layouts)} layout khác nhau ({sorted(distinct_layouts)}); khuyến nghị >= 3 layout."
        )

    for w in warnings:
        print(w, file=sys.stderr)
    return warnings


def _build_v4_metadata(
    flat_beats: list[tuple[dict[str, Any], dict[str, Any]]],
    outro_meta: dict[str, Any],
    total_duration: float,
    logo_pill_width: int = DEFAULT_LOGO_PILL_WIDTH_PX,
    minimal_chrome: bool = False,
) -> tuple[list[float], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """Tính visual_events, holds (<= 2 khoảng <= 1.2s), v4_layout và v4_shot_stats cho timeline.json V6.1."""
    visual_events_set: set[float] = {0.0}
    holds: list[dict[str, Any]] = []

    real_sec = 0.0
    pure_text_sec = 0.0
    diagram_cnt = 0
    kpi_cnt = 0
    img_counts: dict[str, int] = {}

    for s_entry, beat in flat_beats:
        st = float(beat["start_time"])
        en = float(beat["end_time"])
        dur = max(0.1, en - st)
        role_s = str(s_entry.get("role") or "body")
        shot_type = str(beat.get("shot_type") or "")
        params = beat.get("params") if isinstance(beat.get("params"), dict) else {}

        visual_events_set.add(round(st, 4))

        ck = str(beat.get("content_kind") or params.get("content_kind") or "").strip().lower()
        is_log_shot = bool(beat.get("is_log_screenshot") or params.get("is_log_screenshot") or ck in ("ui_log", "terminal", "screenshot_log", "log"))
        if (
            shot_type in ("focus_zoom", "split_compare", "broll", "screen_rec")
            and not bool(beat.get("is_ai_generated"))
            and not is_log_shot
        ):
            real_sec += dur
        if shot_type == "kinetic_text" or (
            shot_type == "borderless_kinetic"
            and not isinstance(params.get("pinned_context_card"), dict)
        ):
            pure_text_sec += dur
        elif shot_type == "diagram_build":
            diagram_cnt += 1
        elif shot_type == "counter_card":
            kpi_cnt += 1

        if shot_type == "focus_zoom":
            ik = _norm_img_key(str(beat.get("image_file") or ""))
            if ik:
                img_counts[ik] = img_counts.get(ik, 0) + 1
        elif shot_type == "split_compare":
            ik1 = _norm_img_key(str(beat.get("image_file") or ""))
            ik2 = _norm_img_key(str(beat.get("image_file_2") or params.get("image_file_2") or ""))
            for kk in {x for x in (ik1, ik2) if x}:
                img_counts[kk] = img_counts.get(kk, 0) + 1

        if shot_type == "kinetic_text":
            phrases = params.get("phrases") if isinstance(params.get("phrases"), list) else []
            p_cnt = max(1, len(phrases))
            p_dur = dur / p_cnt
            for pi in range(p_cnt):
                p_st = st + pi * p_dur
                visual_events_set.add(round(p_st, 4))
                # Trên màn chữ > 1.7s, thanh quét & dòng phụ trượt vào ở ~48% tạo điểm nhấn thị giác
                if p_dur > 1.7 and role_s != "hook":
                    visual_events_set.add(round(p_st + p_dur * 0.48, 4))
        elif shot_type == "focus_zoom":
            visual_events_set.add(round(st + dur * 0.28, 4))
            visual_events_set.add(round(st + dur * 0.52, 4))
            if dur > 2.4:
                visual_events_set.add(round(st + dur * 0.76, 4))
        elif shot_type == "diagram_build":
            nodes = params.get("nodes") if isinstance(params.get("nodes"), list) else [{}, {}, {}]
            has_footer = bool(str(params.get("footer") or "").strip())
            total_steps = len(nodes) + (1 if has_footer else 0)
            step_int = min(0.90, (dur * 0.72) / max(1, total_steps))
            for k in range(1, total_steps):
                visual_events_set.add(round(st + k * step_int, 4))
            visual_events_set.add(round(st + dur * 0.62, 4))
            if dur > 4.5:
                visual_events_set.add(round(st + dur * 0.78, 4))
        elif shot_type == "split_compare":
            bot_rev = min(0.16, dur * 0.10) + 0.24
            visual_events_set.add(round(st + bot_rev, 4))
            visual_events_set.add(round(st + dur * 0.56, 4))
        elif shot_type == "counter_card":
            items = params.get("items") if isinstance(params.get("items"), list) else (beat.get("kpi_items") or [{}])
            hold_d = min(1.10, max(0.55, dur * 0.34))
            active_dur = max(0.95, dur - hold_d)
            stagger = min(0.48, active_dur / max(1, len(items) * 1.25))
            for ii in range(1, min(3, len(items))):
                visual_events_set.add(round(st + ii * stagger, 4))
            visual_events_set.add(round(st + active_dur, 4))
            if len(holds) < 1 and dur >= 1.4:
                holds.append(
                    {
                        "start_time": round(en - hold_d, 4),
                        "end_time": round(en, 4),
                        "reason": "counter_card_settle",
                    }
                )
        elif shot_type in ("broll", "screen_rec"):
            if dur > 1.8:
                visual_events_set.add(round(st + dur * 0.5, 4))
        elif shot_type == "stage_morph":
            # Sân khấu vô cực 6–12s: ghi mốc morph nội bộ cách nhau <= 1.6s
            steps_n = max(3, int(math.ceil(dur / 1.5)))
            for k in range(1, steps_n):
                visual_events_set.add(round(st + dur * (k / float(steps_n)), 4))
        elif shot_type == "borderless_kinetic":
            visual_events_set.add(round(st + min(0.85, dur * 0.35), 4))
            if dur > 1.8:
                visual_events_set.add(round(st + dur * 0.65, 4))
        elif shot_type == "scrolling_ui_card":
            steps_n = max(2, int(math.ceil(dur / 1.4)))
            for k in range(1, steps_n):
                visual_events_set.add(round(st + dur * (k / float(steps_n)), 4))

    if outro_meta.get("enabled"):
        o_st = float(outro_meta["start_time"])
        o_en = float(outro_meta["end_time"])
        o_dur = max(0.1, o_en - o_st)
        visual_events_set.add(round(o_st, 4))
        visual_events_set.add(round(o_st + min(0.44, o_dur * 0.22), 4))
        visual_events_set.add(round(o_st + min(0.76, o_dur * 0.36), 4))
        visual_events_set.add(round(o_st + min(1.02, o_dur * 0.48), 4))
        outro_hold_d = min(1.16, max(0.6, o_dur - 1.34))
        if outro_hold_d <= 1.20 and len(holds) < 2:
            holds.append(
                {
                    "start_time": round(o_en - outro_hold_d, 4),
                    "end_time": round(o_en, 4),
                    "reason": "hatakey_outro_hold",
                }
            )

    hook_font_px = 108.0
    hook_area_ratio = 0.36
    hook_headline = ""
    hook_bg_opacity: float | None = None
    if flat_beats:
        b0 = flat_beats[0][1]
        p0 = b0.get("params") if isinstance(b0.get("params"), dict) else {}
        if b0.get("shot_type") == "kinetic_text":
            phrases0 = p0.get("phrases") if isinstance(p0.get("phrases"), list) else []
            if phrases0 and isinstance(phrases0[0], dict):
                hook_font_px = float(phrases0[0].get("font_size") or 98.0)
                hook_headline = str(phrases0[0].get("big") or "")
            if p0.get("bg_image") or b0.get("image_file"):
                hook_bg_opacity = float(p0.get("bg_opacity", 0.35))
            hook_area_ratio = 0.36
        elif b0.get("shot_type") == "borderless_kinetic":
            hook_font_px = 92.0
            hook_headline = str(p0.get("headline") or p0.get("text") or "")
            hook_area_ratio = 0.34

    sub_top_px = int(get_rule("layout_9x16.subtitle_zone_top_px", 1306))
    sub_bot_px = int(get_rule("layout_9x16.subtitle_zone_bottom_px", 1460))
    v4_layout = {
        "subtitle_zone": [sub_top_px, sub_bot_px],
        "visual_zone_bottom": VISUAL_ZONE_BOTTOM_PX,
        "logo_pill_enabled": True,
        "logo_pill_style": "white_rounded_original_green",
        "logo_pill_rgba": [255, 255, 255, 0.92],
        "logo_pill_pos": [40, 170],
        "logo_pill_width_px": int(logo_pill_width),
        "logo_filter": "none",
        "chapter_badge_min_y": CHAPTER_BADGE_MIN_Y_PX,
        "dom_safe_margin_px": DOM_SAFE_MARGIN_PX,
        "min_secondary_text_px": MIN_SECONDARY_TEXT_PX,
        "blurred_16x9_count": 0,
        "min_subject_fill_ratio": 0.78,
        "hook_font_px": hook_font_px,
        "hook_area_ratio": hook_area_ratio,
        "hook_headline": hook_headline,
        "hook_bg_opacity": hook_bg_opacity,
        "minimal_chrome": bool(minimal_chrome),
        "subtitle_meta": {
            "font_size_px": 62 if minimal_chrome else 58,
            "margin_l_px": 80,
            "margin_r_px": 120,
            "zone_top_px": sub_top_px,
            "zone_bottom_px": sub_bot_px,
            "minimal_chrome": bool(minimal_chrome),
        },
    }
    v4_shot_stats = {
        "real_visual_sec": round(real_sec, 4),
        "real_visual_pct": round(100.0 * real_sec / max(0.01, total_duration), 2),
        "pure_text_sec": round(pure_text_sec, 4),
        "pure_text_pct": round(100.0 * pure_text_sec / max(0.01, total_duration), 2),
        "diagram_build_count": diagram_cnt,
        "counter_card_count": kpi_cnt,
        "image_usage_counts": img_counts,
        "max_image_repeats": max(img_counts.values(), default=0),
    }
    return sorted(visual_events_set), holds, v4_layout, v4_shot_stats


def _validate_post_tts_v4_timeline(timeline_data: dict[str, Any]) -> None:
    """Kiểm tra chính xác R2, R8, R9, R13 trên timeline thực tế sau TTS TRƯỚC KHI mở Chrome render."""
    dur = float(timeline_data["total_duration"])
    stats = timeline_data.get("v4_shot_stats") or {}
    scenes = timeline_data.get("scenes") or []
    issues: list[str] = []

    min_dur_r9 = float(get_rule("duration.min_sec", 45.0))
    max_dur_r9 = float(get_rule("duration.max_sec", 55.0))
    min_real_r13 = float(get_rule("content.real_visual_min_pct", 50.0))
    max_text_r13 = float(get_rule("content.pure_text_max_pct", 25.0))
    stage_morph_max = float(get_rule("duration.stage_morph_max_sec", 12.0))
    body_beat_max = float(get_rule("duration.body_beat_max_sec", 3.0))
    sfx_min_gap = float(get_rule("audio.sfx_min_gap_sec", 4.0))

    if not (min_dur_r9 <= dur <= max_dur_r9):
        issues.append(f"R9: Tổng thời lượng thực tế {dur:.2f}s nằm ngoài chuẩn [{min_dur_r9:.1f}s, {max_dur_r9:.1f}s].")

    real_pct = float(stats.get("real_visual_pct", 0.0))
    text_pct = float(stats.get("pure_text_pct", 0.0))
    if real_pct < min_real_r13:
        issues.append(f"R13: Thời lượng hình thật {real_pct:.1f}% < {min_real_r13:.1f}% ({stats.get('real_visual_sec')}s/{dur:.2f}s).")
    if text_pct > max_text_r13:
        issues.append(f"R13: Thời lượng thẻ chữ thuần {text_pct:.1f}% > {max_text_r13:.1f}% ({stats.get('pure_text_sec')}s/{dur:.2f}s).")

    for sc in scenes:
        role = str(sc.get("role") or "body")
        sc_dur = float(sc["end_time"]) - float(sc["start_time"])
        beats = sc.get("beats") or []
        if role == "hook":
            if sc_dur > 5.05:
                issues.append(f"R2 (Hook): Dài {sc_dur:.2f}s > 5.0s.")
            if beats and str(beats[0].get("shot_type") or "") == "kinetic_text":
                phrases = (beats[0].get("params") or {}).get("phrases") or [{}]
                p_dur = sc_dur / max(1, len(phrases))
                if not (1.75 <= p_dur <= 2.55):
                    issues.append(
                        f"R2 (Hook): Mỗi màn chữ hiện giữ {p_dur:.2f}s (cần 1.8–2.5s; tổng Hook={sc_dur:.2f}s/{len(phrases)} màn)."
                    )
        elif role == "overview":
            if not (3.95 <= sc_dur <= 7.05):
                issues.append(f"R2 (Overview): Dài {sc_dur:.2f}s (chuẩn bắt buộc 4.0–7.0s).")
        elif role == "cta":
            if len(beats) != 1 or sc_dur > 3.05:
                issues.append(f"R2 (CTA): Dài {sc_dur:.2f}s với {len(beats)} beat (chuẩn gộp 1 beat <= 3.0s).")
        else:
            is_v5_plus = str(timeline_data.get("schema_version") or "").startswith(("5.", "6."))
            max_body_sec = (body_beat_max + 0.05) if is_v5_plus else 3.55
            for b in beats:
                bd = float(b["end_time"]) - float(b["start_time"])
                b_st = str(b.get("shot_type") or "").strip().lower()
                lim = (stage_morph_max + 0.25) if b_st == "stage_morph" else max_body_sec
                if bd > lim:
                    issues.append(
                        f"R2 (Body S{sc['index']}.{b['beat_index']} {b_st}): Beat dài {bd:.2f}s > {lim - 0.05:.1f}s."
                    )

    sfx_evs = sorted(timeline_data.get("sfx_events") or [], key=lambda e: float(e.get("time_sec", 0.0)))
    max_sfx = max(1, int(dur // sfx_min_gap))
    if len(sfx_evs) > max_sfx:
        issues.append(f"R8: Tổng SFX={len(sfx_evs)} > {max_sfx}.")
    for i in range(1, len(sfx_evs)):
        dt = float(sfx_evs[i]["time_sec"]) - float(sfx_evs[i - 1]["time_sec"])
        if dt < sfx_min_gap - 0.05:
            issues.append(
                f"R8: SFX quá dày ({sfx_evs[i - 1]['time_sec']:.2f}s -> {sfx_evs[i]['time_sec']:.2f}s, cách {dt:.2f}s < {sfx_min_gap:.1f}s)."
            )

    if issues:
        raise ValueError(
            "Dừng trước khi render HyperFrames do Shot List/Timeline sau TTS chưa đạt RULES.md:\n - "
            + "\n - ".join(issues)
        )


def render_from_script_data(
    script_data: dict[str, Any],
    config: dict[str, Any],
    force_tts: bool = False,
    provider_override: str | None = None,
    allow_network_fallback: bool = False,
    source_json_path: Path | None = None,
    out_name: str | None = None,
    gfx_backend: str = "auto",
    out_file: str = "final_short.mp4",
    v4_engine: str = "auto",
    theme_override: str | None = None,
    bgm_preset_override: str | None = None,
    minimal_chrome_override: bool | None = None,
) -> dict[str, Any]:
    """Thực thi toàn bộ pipeline V3/V4/V6.1: Validate -> TTS -> timeline.json -> Clips/HyperFrames -> layout_report.json -> ASS -> Mux."""
    # Bước 1: Xác thực schema sớm trước khi chạy TTS/FFmpeg
    validate_script(script_data)

    active_theme = normalize_theme(
        theme_override or script_data.get("theme") or config.get("theme") or "dark"
    )
    active_minimal_chrome = (
        bool(minimal_chrome_override)
        if minimal_chrome_override is not None
        else bool(script_data.get("minimal_chrome", config.get("minimal_chrome", False)))
    )
    active_bgm_preset = str(
        bgm_preset_override
        or script_data.get("bgm_preset")
        or config.get("bgm_preset")
        or "default"
    ).strip().lower()
    if active_bgm_preset not in VALID_BGM_PRESETS:
        active_bgm_preset = "default"

    folder_slug = str(script_data["folder_slug"]).strip()
    resolved_out_name = (out_name or folder_slug).strip()
    if any(bad in resolved_out_name for bad in ("..", "/", "\\", ":")):
        raise ValueError(f"--out-name không hợp lệ: '{resolved_out_name}'.")

    resolved_gfx_backend = detect_gfx_backend(gfx_backend)

    output_dir = OUTPUT_ROOT / resolved_out_name
    audio_dir = output_dir / "audio"
    cache_dir = audio_dir / "cache"
    clips_dir = output_dir / "clips"
    gfx_cache_dir = OUTPUT_ROOT / "_gfx_cache"
    output_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    clips_dir.mkdir(parents=True, exist_ok=True)

    # Ghi video_script.json vào thư mục xuất (nếu đường dẫn nguồn khác)
    out_script_path = output_dir / "video_script.json"
    if source_json_path is None or source_json_path.resolve() != out_script_path.resolve():
        out_script_path.write_text(
            json.dumps(script_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    # Ghi social_caption ra caption.txt (UTF-8)
    caption_text = str(script_data.get("social_caption") or "").strip()
    (output_dir / "caption.txt").write_text(
        caption_text + ("\n" if caption_text else ""),
        encoding="utf-8",
    )

    fps = int(config.get("fps", 30))
    width = int(config.get("width", 1080))
    height = int(config.get("height", 1920))
    scene_gap_sec = float(config.get("scene_gap_sec", 0.2))
    sample_rate = int(config.get("audio", {}).get("sample_rate", 48000))
    sfx_vol_map = dict(
        config.get("audio", {}).get(
            "sfx_volumes_db", {"whoosh": -18.0, "pop": -20.0, "ding": -18.0}
        )
    )
    trans_cfg = config.get("transition") if isinstance(config.get("transition"), dict) else {}
    trans_type = str(trans_cfg.get("type") or "hard-cut").strip().lower()
    trans_dur = float(trans_cfg.get("duration_sec") or 0.0)
    use_xfade = trans_type == "xfade" and trans_dur > 0.0
    xfade_frames = max(1, round(trans_dur * fps)) if use_xfade else 0

    pron_cfg = load_pronunciation_dict()
    pron_overrides = (
        script_data.get("pronunciation_overrides")
        if isinstance(script_data.get("pronunciation_overrides"), dict)
        else None
    )
    scenes: list[dict[str, Any]] = script_data["scenes"]
    top_source_url = str(script_data.get("source_url") or "").strip()
    asset_source_map = load_asset_source_map(folder_slug) if folder_slug else {}

    # Bước 2: Chạy TTS + lập timeline cộng dồn chính xác cho từng scene và từng beat
    timeline_scenes: list[dict[str, Any]] = []
    wav_entries: list[tuple[Path, float]] = []
    sfx_events: list[dict[str, Any]] = []
    cursor = 0.0
    tts_fallback_used = False

    intro_raw = script_data.get("intro") if isinstance(script_data.get("intro"), dict) else {}
    intro_dur = float(
        intro_raw.get(
            "duration_sec",
            config.get("subtitle_styles", {}).get("title", {}).get("duration_sec", 2.5),
        )
    )
    intro_meta = {
        "enabled": bool(intro_raw.get("enabled", True)),
        "badge": str(intro_raw.get("badge") or "").strip(),
        "duration_sec": intro_dur,
        "sfx": str(intro_raw.get("sfx") or "").strip().lower(),
    }
    if intro_meta["enabled"] and intro_meta["sfx"]:
        sfx_name = intro_meta["sfx"]
        sfx_events.append(
            {
                "time_sec": 0.05,
                "name": sfx_name,
                "volume_db": float(sfx_vol_map.get(sfx_name, -18.0)),
                "reason": "intro_hook",
            }
        )

    for idx, scene in enumerate(scenes):
        vo_text = str(scene["voiceover_text"]).strip()
        tts_override = (
            str(scene.get("tts_override")).strip()
            if scene.get("tts_override")
            else None
        )
        try:
            tts_res = synthesize_text(
                text=vo_text,
                cache_dir=cache_dir,
                config=config,
                force=force_tts,
                provider_override=provider_override,
                pronunciation_cfg=pron_cfg,
                tts_override=tts_override,
                pronunciation_overrides=pron_overrides,
                recorded_audio_path=scene.get("recorded_audio") or script_data.get("recorded_audio"),
            )
            wav_path = Path(tts_res["wav_path"])
            speech_dur = float(tts_res["duration_sec"])
            aligned_words = tts_res["boundaries"]
            tts_text = str(tts_res["tts_text"])
        except TTSNetworkError as exc:
            if not allow_network_fallback:
                raise
            if not tts_fallback_used:
                print("TTS fail do mang", flush=True)
                tts_fallback_used = True
            print(
                f"[CẢNH BÁO] Scene {idx + 1}: Fallback sang audio câm 3.0s ({exc})",
                file=sys.stderr,
            )
            wav_path = audio_dir / f"fallback_scene_{idx + 1:02d}.wav"
            speech_dur = create_silent_wav(wav_path, 3.0, sample_rate=sample_rate)
            tts_text, token_map = build_tts_text_and_alignment(
                vo_text, pron_cfg, tts_override=tts_override, pronunciation_overrides=pron_overrides
            )
            est_tts = estimate_boundaries_by_syllables(tts_text, speech_dur)
            aligned_words = align_tts_boundaries_to_display(
                est_tts, token_map, tts_text, speech_dur
            )

        gap_sec = scene_gap_sec if idx < len(scenes) - 1 else 0.0
        scene_start = cursor
        scene_end = scene_start + speech_dur + gap_sec
        scene_start_frame = round(scene_start * fps)
        scene_end_frame = round(scene_end * fps)
        scene_num_frames = max(1, scene_end_frame - scene_start_frame)
        cursor = scene_end

        scene_sfx = str(scene.get("sfx") or scene.get("sfx_cue") or "").strip().lower()
        if scene_sfx:
            sfx_events.append(
                {
                    "time_sec": round(scene_start, 4),
                    "name": scene_sfx,
                    "volume_db": float(sfx_vol_map.get(scene_sfx, -18.0)),
                    "reason": f"scene_{idx + 1}_transition",
                }
            )

        raw_beats = _normalize_scene_beats(scene)
        weights = [max(0.05, float(b.get("weight", 1.0))) for b in raw_beats]
        total_w = sum(weights)
        vo_words = [w for w in vo_text.split() if w]
        use_word_spans = bool(
            len(raw_beats) > 1
            and aligned_words
            and vo_words
            and all(
                b.get("word_start") is not None and b.get("word_end") is not None
                for b in raw_beats
            )
        )
        beat_cursor_t = scene_start
        beat_entries: list[dict[str, Any]] = []

        for b_idx, (beat_def, w) in enumerate(zip(raw_beats, weights)):
            b_start_t = beat_cursor_t
            if b_idx == len(raw_beats) - 1:
                b_end_t = scene_end
            elif use_word_spans:
                raw_we = int(beat_def["word_end"])
                n_al = len(aligned_words)
                scaled_we = (
                    raw_we
                    if len(vo_words) == n_al
                    else max(1, min(n_al - 1, round(raw_we * n_al / max(1, len(vo_words)))))
                )
                scaled_we = max(1, min(n_al - 1, scaled_we))
                prev_end = float(aligned_words[scaled_we - 1].get("end", 0.0))
                next_st = float(aligned_words[scaled_we].get("start", prev_end))
                split_rel = 0.5 * (prev_end + next_st)
                rem_beats = len(raw_beats) - b_idx - 1
                b_end_t = max(
                    b_start_t + 0.45,
                    min(scene_end - 0.45 * rem_beats, scene_start + split_rel),
                )
            else:
                b_end_t = beat_cursor_t + (scene_end - scene_start) * (w / total_w)
            b_start_f = round(b_start_t * fps)
            b_end_f = round(b_end_t * fps)
            b_frames = max(1, b_end_f - b_start_f)
            beat_cursor_t = b_end_t

            beat_sfx = str(beat_def.get("sfx") or beat_def.get("sfx_cue") or "").strip().lower()
            if beat_sfx:
                sfx_events.append(
                    {
                        "time_sec": round(b_start_t, 4),
                        "name": beat_sfx,
                        "volume_db": float(sfx_vol_map.get(beat_sfx, -20.0)),
                        "reason": f"scene_{idx + 1}_beat_{b_idx + 1}",
                    }
                )

            req_layout = str(beat_def.get("layout_type") or "").strip().lower() or None
            req_shot_type = str(beat_def.get("shot_type") or "").strip().lower() or None
            beat_params = beat_def.get("params") if isinstance(beat_def.get("params"), dict) else {}

            # V5.5a/V6: Đồng bộ chính xác source_type & is_ai_generated từ manifest.json (sửa lỗi so sánh dict V5.5)
            resolved_src_type = str(
                beat_def.get("source_type") or beat_params.get("source_type") or ""
            ).strip().lower()
            if not resolved_src_type and asset_source_map:
                for cand_key in ("image_file", "image_file_2", "video_file", "broll_file"):
                    cand_raw = str(beat_def.get(cand_key) or beat_params.get(cand_key) or "").strip()
                    if not cand_raw:
                        continue
                    norm_cand = cand_raw.replace("\\", "/").lower()
                    base_cand = Path(norm_cand).name.lower()
                    matched_entry = asset_source_map.get(norm_cand) or asset_source_map.get(base_cand)
                    matched_st = (
                        str(matched_entry.get("source_type") or "").strip().lower()
                        if isinstance(matched_entry, dict)
                        else str(matched_entry or "").strip().lower()
                    )
                    if matched_st:
                        resolved_src_type = matched_st
                        if matched_st == "ai_generated":
                            break
            is_ai_beat = bool(beat_def.get("is_ai_generated")) or (resolved_src_type == "ai_generated")

            beat_entry: dict[str, Any] = {
                "beat_id": str(beat_def.get("beat_id") or f"S{idx + 1}.{b_idx + 1}"),
                "beat_index": b_idx + 1,
                "start_time": round(b_start_t, 4),
                "end_time": round(b_end_t, 4),
                "start_frame": b_start_f,
                "end_frame": b_end_f,
                "num_frames": b_frames,
                "visual_source": beat_def.get("visual_source"),
                "source_type": resolved_src_type or None,
                "is_ai_generated": is_ai_beat,
                "image_file": beat_def.get("image_file"),
                "fg_scale": float(beat_def.get("fg_scale", 1.0)),
                "clip_start": beat_def.get("clip_start"),
                "clip_end": beat_def.get("clip_end"),
                "license": beat_def.get("license"),
                "source_url": beat_def.get("source_url"),
                "overlay_title": beat_def.get("overlay_title"),
                "kpi_badge": beat_def.get("kpi_badge"),
                "motion_mode": str(beat_def.get("motion_mode") or "auto"),
                "sfx": beat_sfx or None,
                "sfx_cue": beat_sfx or None,
                "chapter_badge": beat_def.get("chapter_badge"),
                "word_start": beat_def.get("word_start"),
                "word_end": beat_def.get("word_end"),
                "hold": beat_def.get("hold"),
                # Trường V3 additive
                "requested_layout_type": req_layout,
                "layout_type": req_layout or req_shot_type,
                "layout_fallback_from": None,
                "gfx_backend_used": None,
                "image_file_2": beat_def.get("image_file_2"),
                "label_top": beat_def.get("label_top"),
                "label_bottom": beat_def.get("label_bottom"),
                "focus_x": beat_def.get("focus_x"),
                "focus_y": beat_def.get("focus_y"),
                "zoom_to": beat_def.get("zoom_to"),
                "kpi_title": beat_def.get("kpi_title"),
                "kpi_items": beat_def.get("kpi_items"),
                "broll_query": beat_def.get("broll_query"),
                "broll_file": beat_def.get("broll_file"),
                # Trường V4 additive
                "shot_type": req_shot_type,
                "params": beat_def.get("params") if isinstance(beat_def.get("params"), dict) else {},
                "estimated_font_px": beat_def.get("estimated_font_px"),
                "content_height_ratio": beat_def.get("content_height_ratio"),
                "video_file": beat_def.get("video_file"),
                # Trường V5.2 / V5.3 / V6 / V6.1 additive (tùy chọn, tương thích ngược 100%)
                "icons": beat_def.get("icons"),
                "interaction": beat_def.get("interaction"),
                "interaction_label": beat_def.get("interaction_label"),
                "transition_in": beat_def.get("transition_in"),
                "lottie": beat_def.get("lottie"),
                "callout_style": beat_def.get("callout_style") or beat_params.get("callout_style"),
                "ai_label": beat_def.get("ai_label") or beat_params.get("ai_label"),
                "content_kind": beat_def.get("content_kind") or beat_params.get("content_kind"),
                "is_log_screenshot": bool(beat_def.get("is_log_screenshot") or beat_params.get("is_log_screenshot")),
                # Truyền word_timestamps tuyệt đối của beat để counter_card & stage_morph pop_bubbles khớp giọng đọc
                "words": [
                    {
                        "word": str(w_item.get("text") or ""),
                        "start": round(scene_start + float(w_item.get("start", 0.0)), 4),
                        "end": round(scene_start + float(w_item.get("end", 0.0)), 4),
                    }
                    for w_item in (aligned_words or [])
                    if (b_start_t - 0.05) <= (scene_start + float(w_item.get("start", 0.0))) <= (b_end_t + 0.05)
                ],
            }
            beat_entries.append(beat_entry)

        timeline_scenes.append(
            {
                "scene_id": scene.get("scene_id", idx + 1),
                "index": idx + 1,
                "role": scene.get("role", "body"),
                "start_time": round(scene_start, 4),
                "end_time": round(scene_end, 4),
                "start_frame": scene_start_frame,
                "end_frame": scene_end_frame,
                "num_frames": scene_num_frames,
                "speech_dur": round(speech_dur, 4),
                "gap_sec": round(gap_sec, 4),
                "voiceover_text": vo_text,
                "tts_text": tts_text,
                "words": aligned_words,
                "beats": beat_entries,
            }
        )
        wav_entries.append((wav_path, gap_sec))

    # Bước 2.5: V4.1 tự động ghép module HatakeyOutro (2.5s); V2/V3 giữ hành vi outro tùy chọn cũ
    has_v4_shots = any(
        bool(b.get("shot_type"))
        for s_entry in timeline_scenes
        for b in s_entry["beats"]
    )
    outro_raw = script_data.get("outro") if isinstance(script_data.get("outro"), dict) else {}
    outro_meta: dict[str, Any] = {"enabled": False}

    if has_v4_shots:
        outro_dur = float(HATAKEY_OUTRO_DURATION_SEC)
        outro_start = cursor
        outro_end = outro_start + outro_dur
        outro_start_f = round(outro_start * fps)
        outro_end_f = round(outro_end * fps)
        outro_frames = max(1, outro_end_f - outro_start_f)
        cursor = outro_end

        outro_silence_wav = audio_dir / "outro_silence.wav"
        create_silent_wav(outro_silence_wav, outro_dur, sample_rate=sample_rate)
        wav_entries.append((outro_silence_wav, 0.0))

        # 1 tiếng ding nhẹ khi logo chốt (~0.55s sau khi vào HatakeyOutro)
        sfx_events.append(
            {
                "time_sec": round(outro_start + 0.55, 4),
                "name": "ding",
                "volume_db": float(sfx_vol_map.get("ding", -18.0)) - 1.0,
                "reason": "hatakey_outro_ding",
            }
        )

        outro_meta = {
            "enabled": True,
            "module": "HatakeyOutro",
            "start_time": round(outro_start, 4),
            "end_time": round(outro_end, 4),
            "start_frame": outro_start_f,
            "end_frame": outro_end_f,
            "num_frames": outro_frames,
            "duration_sec": round(outro_dur, 4),
            "brand": "ĐIỆN TỬ HATAKEY",
            "tagline": "hatakey.com.vn",
            "services": "PCB · PCBA · Linh kiện chính hãng",
            "subtitle": "PCB · PCBA · Linh kiện chính hãng",
        }
    elif bool(outro_raw.get("enabled", False)):
        outro_dur = float(outro_raw.get("duration_sec", 1.8))
        outro_start = cursor
        outro_end = outro_start + outro_dur
        outro_start_f = round(outro_start * fps)
        outro_end_f = round(outro_end * fps)
        outro_frames = max(1, outro_end_f - outro_start_f)
        cursor = outro_end

        outro_silence_wav = audio_dir / "outro_silence.wav"
        create_silent_wav(outro_silence_wav, outro_dur, sample_rate=sample_rate)
        wav_entries.append((outro_silence_wav, 0.0))

        outro_sfx = str(outro_raw.get("sfx") or "").strip().lower()
        if outro_sfx:
            sfx_events.append(
                {
                    "time_sec": round(outro_start, 4),
                    "name": outro_sfx,
                    "volume_db": float(sfx_vol_map.get(outro_sfx, -18.0)),
                    "reason": "outro_card",
                }
            )

        outro_meta = {
            "enabled": True,
            "start_time": round(outro_start, 4),
            "end_time": round(outro_end, 4),
            "start_frame": outro_start_f,
            "end_frame": outro_end_f,
            "num_frames": outro_frames,
            "duration_sec": round(outro_dur, 4),
            "tagline": str(outro_raw.get("tagline") or "hatakey.com.vn"),
            "subtitle": str(
                outro_raw.get("subtitle") or "CHIA SẺ KIẾN THỨC THIẾT KẾ PCB & ĐIỆN TỬ"
            ),
        }

    # Bước 3: Nối toàn bộ file WAV + gap (+ outro silence) thành 1 track audio WAV liền mạch
    full_voice_wav = audio_dir / "full_voice.wav"
    total_duration = concat_wavs_with_gaps(
        wav_entries, full_voice_wav, sample_rate=sample_rate
    )
    total_frames = round(total_duration * fps)

    # Xác định tổng số clip câm để biết clip nào cần render dư xfade_frames
    flat_beats: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for s_entry in timeline_scenes:
        for beat in s_entry["beats"]:
            flat_beats.append((s_entry, beat))
    total_clip_count = len(flat_beats) + (1 if outro_meta.get("enabled") else 0)
    is_v4_mode = has_v4_shots

    if is_v4_mode:
        # V6.1: Tự động gắn Micro-SFX mềm pop_soft cho điểm neo pinned_context_card / pop_bubbles (lọc nghiêm ngặt R8 >= 4.0s)
        sfx_min_gap_r8 = float(get_rule("audio.sfx_min_gap_sec", 4.0))
        max_sfx_r8 = max(1, int(total_duration // sfx_min_gap_r8))
        for _s_e, _b in flat_beats:
            if len(sfx_events) >= max_sfx_r8:
                break
            _bst = str(_b.get("shot_type") or "").strip().lower()
            _bp = _b.get("params") if isinstance(_b.get("params"), dict) else {}
            cand_t: float | None = None
            if _bst == "borderless_kinetic" and isinstance(_bp.get("pinned_context_card"), dict):
                cand_t = float(_b["start_time"]) + float(_bp["pinned_context_card"].get("dock_at_sec", 0.65))
            elif _bst == "stage_morph" and isinstance(_bp.get("pop_bubbles"), list) and _bp["pop_bubbles"]:
                cand_t = float(_b["start_time"]) + float(_bp["pop_bubbles"][0].get("at_sec", 1.2))
            if cand_t is not None and all(abs(cand_t - float(ev["time_sec"])) >= sfx_min_gap_r8 for ev in sfx_events):
                sfx_events.append(
                    {
                        "time_sec": round(cand_t, 4),
                        "name": "pop_soft",
                        "volume_db": -22.0,
                        "reason": f"v61_micro_sfx_{_bst}",
                    }
                )
        sfx_events.sort(key=lambda e: float(e.get("time_sec", 0.0)))

        # ---- NHÁNH V4.1/V6.1: HYBRID PYTHON (TIMELINE/AUDIO) + HYPERFRAMES (APACHE-2.0) ----
        logo_pill_w = int((config.get("logo") or {}).get("width", DEFAULT_LOGO_PILL_WIDTH_PX))
        visual_events, holds, v4_layout, v4_shot_stats = _build_v4_metadata(
            flat_beats=flat_beats,
            outro_meta=outro_meta,
            total_duration=total_duration,
            logo_pill_width=logo_pill_w,
            minimal_chrome=active_minimal_chrome,
        )
        is_v61_script = bool(
            str(script_data.get("schema_version") or "").startswith("6")
            or active_minimal_chrome
            or script_data.get("facts")
            or any(
                str(b.get("shot_type") or "") in ("stage_morph", "borderless_kinetic", "scrolling_ui_card")
                for _, b in flat_beats
            )
        )
        is_v5_script = bool(
            str(script_data.get("schema_version") or "").startswith("5")
            or any(
                b.get("word_start") is not None or b.get("chapter_badge")
                for _, b in flat_beats
            )
        )
        resolved_schema_ver = "6.1" if is_v61_script else ("5.0" if is_v5_script else "4.1")
        timeline_data: dict[str, Any] = {
            "schema_version": resolved_schema_ver,
            "folder_slug": folder_slug,
            "out_name": resolved_out_name,
            "title": str(script_data["title"]).strip(),
            "case_cta": script_data.get("case_cta"),
            "theme": active_theme,
            "bgm_preset": active_bgm_preset,
            "minimal_chrome": active_minimal_chrome,
            "facts": script_data.get("facts"),
            "hook_candidates": script_data.get("hook_candidates"),
            "width": width,
            "height": height,
            "fps": fps,
            "total_duration": round(total_duration, 4),
            "total_frames": total_frames,
            "gfx_backend": "hyperframes",
            "v4_engine": v4_engine,
            "transition": {"type": "hard-cut", "duration_sec": 0.0},
            "hook_banner": None,
            "intro": intro_meta,
            "outro": outro_meta,
            "scenes": timeline_scenes,
            "sfx_events": sfx_events,
            # Trường V4/V4.1/V6.1 additive
            "holds": holds,
            "visual_events": visual_events,
            "v4_layout": v4_layout,
            "v4_shot_stats": v4_shot_stats,
        }

        # Hậu kiểm timeline chính xác sau TTS trước khi gọi Chrome HyperFrames
        _validate_post_tts_v4_timeline(timeline_data)

        v4_res = render_v4_visual_track(
            timeline_data=timeline_data,
            clips_dir=clips_dir,
            engine=v4_engine,
            logo_pill_width=logo_pill_w,
            theme=active_theme,
        )
        timeline_data["v4_engine"] = v4_res["engine_used"]
        timeline_data["gfx_backend"] = v4_res["engine_used"]

        # V6.1: Tự động xuất qa/layout_report.json ghi lại font_size_px & bbox mọi lớp chữ (gồm phụ đề)
        layout_report_path = output_dir / "qa" / "layout_report.json"
        if v4_res["engine_used"] == "hyperframes":
            try:
                export_layout_report(
                    timeline_data=timeline_data,
                    out_json=layout_report_path,
                    subtitle_meta=v4_layout.get("subtitle_meta"),
                    logo_pill_width=logo_pill_w,
                )
            except Exception as exc:
                print(f"[CẢNH BÁO] Không xuất được qa/layout_report.json tự động: {exc}", file=sys.stderr)

        timeline_path = output_dir / "timeline.json"
        timeline_path.write_text(
            json.dumps(timeline_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        anti_monotony_warnings = _check_anti_monotony_warnings(timeline_data)

        ass_path = output_dir / "subtitles.ass"
        build_ass_subtitles(
            script_data=script_data,
            timeline_data=timeline_data,
            config=config,
            out_ass=ass_path,
            has_hook_banner=True,
            v4_subtitle_only=True,
        )

        final_mp4 = mux_final_video(
            output_dir=output_dir,
            concat_video_rel="clips/concat_silent.mp4",
            full_audio_rel="audio/full_voice.wav",
            timeline_data=timeline_data,
            config=config,
            hook_banner_rel=None,
            skip_logo_overlay=True,
            output_filename=out_file,
        )
        # Ghi lại timeline.json kèm bgm_active / bgm_gain_db / voice_rms_dbfs sau khi mux
        timeline_path.write_text(
            json.dumps(timeline_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        print(f"File thanh pham: {final_mp4}")
        print(f"Timeline JSON  : {timeline_path}")
        print(f"Tong thoi luong: {total_duration:.2f}s (total_frames={total_frames})")
        print(
            f"So scene: {len(scenes)} (tong so shot V4: {len(flat_beats)}, "
            f"v4_engine={v4_res['engine_used']})"
        )
        return {
            "final_mp4": final_mp4,
            "timeline_path": timeline_path,
            "total_duration": total_duration,
            "total_frames": total_frames,
            "scene_count": len(scenes),
            "beat_count": len(flat_beats),
            "output_dir": output_dir,
            "tts_fallback_used": tts_fallback_used,
            "anti_monotony_warnings": anti_monotony_warnings,
            "v4_engine": v4_res["engine_used"],
        }

    # Bước 4 (V1/V2/V3 tương thích ngược): Dựng từng clip câm theo timeline
    clip_specs: list[dict[str, Any]] = []
    global_beat_num = 0

    for s_entry, beat in flat_beats:
        global_beat_num += 1
        s_idx = s_entry["index"]
        b_idx = beat["beat_index"]
        clip_name = (
            f"scene_{s_idx:02d}_beat_{b_idx:02d}.mp4"
            if len(s_entry["beats"]) > 1
            else f"scene_{s_idx:02d}.mp4"
        )
        clip_path = clips_dir / clip_name
        is_last_clip = global_beat_num == total_clip_count
        render_frames = int(beat["num_frames"]) + (
            xfade_frames if (use_xfade and not is_last_clip) else 0
        )

        motion_mode = beat["motion_mode"]
        if motion_mode == "auto":
            if beat["fg_scale"] > 1.0:
                motion_mode = "pan_ltr" if global_beat_num % 2 == 1 else "pan_rtl"
            else:
                motion_mode = "zoom_in" if global_beat_num % 2 == 1 else "zoom_out"

        prep_res = prepare_scene_clip(
            scene=beat,
            fallback_source_url=top_source_url,
            out_clip=clip_path,
            num_frames=render_frames,
            config=config,
            scene_index=global_beat_num,
            motion_mode=motion_mode,
            folder_slug=folder_slug,
            gfx_backend=resolved_gfx_backend,
            gfx_cache_dir=gfx_cache_dir,
            repo_root=REPO_ROOT,
        )
        beat["layout_type"] = prep_res["actual_layout"]
        beat["layout_fallback_from"] = prep_res["fallback_from"]
        beat["gfx_backend_used"] = prep_res["gfx_backend"]

        clip_specs.append(
            {
                "clip_path": prep_res["clip_path"],
                "start_frame": int(beat["start_frame"]),
                "num_frames": int(beat["num_frames"]),
                "rendered_frames": render_frames,
            }
        )

    if outro_meta.get("enabled"):
        outro_clip = clips_dir / "outro.mp4"
        render_outro_clip(
            out_clip=outro_clip,
            num_frames=int(outro_meta["num_frames"]),
            config=config,
            tagline=str(outro_meta["tagline"]),
            subtitle=str(outro_meta["subtitle"]),
        )
        clip_specs.append(
            {
                "clip_path": outro_clip,
                "start_frame": int(outro_meta["start_frame"]),
                "num_frames": int(outro_meta["num_frames"]),
                "rendered_frames": int(outro_meta["num_frames"]),
            }
        )

    # Dựng overlay hook_banner có kênh alpha (nếu khai báo trong JSON)
    hook_banner_raw = (
        script_data.get("hook_banner")
        if isinstance(script_data.get("hook_banner"), dict)
        else None
    )
    hook_banner_rel: str | None = None
    hook_banner_dur = min(2.5, total_duration)
    hook_banner_meta: dict[str, Any] | None = None
    if hook_banner_raw is not None:
        hook_frames = max(1, round(hook_banner_dur * fps))
        hook_mov_path = clips_dir / "hook_banner.mov"
        _, used_hb_backend = render_hook_banner(
            text=str(hook_banner_raw.get("text") or ""),
            highlight=str(hook_banner_raw.get("highlight") or ""),
            out_overlay=hook_mov_path,
            num_frames=hook_frames,
            config=config,
            cache_dir=gfx_cache_dir,
            backend=resolved_gfx_backend,
        )
        hook_banner_rel = "clips/hook_banner.mov"
        hook_banner_meta = {
            "text": str(hook_banner_raw.get("text") or ""),
            "highlight": str(hook_banner_raw.get("highlight") or ""),
            "duration_sec": round(hook_banner_dur, 4),
            "num_frames": hook_frames,
            "gfx_backend_used": used_hb_backend,
        }

    # Xuất timeline.json additive (schema_version: "3.0") sau khi đã ghi nhận layout_type thực tế
    timeline_data: dict[str, Any] = {
        "schema_version": "3.0",
        "folder_slug": folder_slug,
        "out_name": resolved_out_name,
        "title": str(script_data["title"]).strip(),
        "case_cta": script_data.get("case_cta"),
        "theme": active_theme,
        "bgm_preset": active_bgm_preset,
        "width": width,
        "height": height,
        "fps": fps,
        "total_duration": round(total_duration, 4),
        "total_frames": total_frames,
        "gfx_backend": resolved_gfx_backend,
        "transition": {
            "type": trans_type if use_xfade else "hard-cut",
            "duration_sec": round(xfade_frames / float(fps), 4) if use_xfade else 0.0,
        },
        "hook_banner": hook_banner_meta,
        "intro": intro_meta,
        "outro": outro_meta,
        "scenes": timeline_scenes,
        "sfx_events": sfx_events,
    }
    timeline_path = output_dir / "timeline.json"
    timeline_path.write_text(
        json.dumps(timeline_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Kiểm tra Anti-Monotony (chỉ cảnh báo, không raise để bảo toàn JSON V2)
    anti_monotony_warnings = _check_anti_monotony_warnings(timeline_data)

    # Nối toàn bộ clip câm thành 1 track hình câm (hard-cut hoặc xfade có kiểm chứng frame)
    concat_video = clips_dir / "concat_silent.mp4"
    if use_xfade:
        concat_silent_clips_xfade(
            clip_specs=clip_specs,
            out_concat=concat_video,
            total_frames=total_frames,
            xfade_frames=xfade_frames,
            fps=fps,
        )
    else:
        concat_silent_clips_hardcut(clip_specs=clip_specs, out_concat=concat_video, fps=fps)

    # Bước 5: Sinh phụ đề động subtitles.ass (tắt Title/IntroBadge ASS khi có hook_banner)
    ass_path = output_dir / "subtitles.ass"
    build_ass_subtitles(
        script_data=script_data,
        timeline_data=timeline_data,
        config=config,
        out_ass=ass_path,
        has_hook_banner=bool(hook_banner_rel),
    )

    # Bước 6: Mux hình + logo + hook_banner + phụ đề + voice + BGM ducking + SFX + loudnorm
    final_mp4 = mux_final_video(
        output_dir=output_dir,
        concat_video_rel="clips/concat_silent.mp4",
        full_audio_rel="audio/full_voice.wav",
        timeline_data=timeline_data,
        config=config,
        hook_banner_rel=hook_banner_rel,
        hook_banner_dur=hook_banner_dur,
        output_filename=out_file,
    )
    timeline_path.write_text(
        json.dumps(timeline_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"File thanh pham: {final_mp4}")
    print(f"Timeline JSON  : {timeline_path}")
    print(f"Tong thoi luong: {total_duration:.2f}s (total_frames={total_frames})")
    print(f"So scene: {len(scenes)} (tong so nhip hinh/beat: {global_beat_num}, backend={resolved_gfx_backend})")

    return {
        "final_mp4": final_mp4,
        "timeline_path": timeline_path,
        "total_duration": total_duration,
        "total_frames": total_frames,
        "scene_count": len(scenes),
        "beat_count": global_beat_num,
        "output_dir": output_dir,
        "tts_fallback_used": tts_fallback_used,
        "anti_monotony_warnings": anti_monotony_warnings,
    }


def _parse_fps(rate_str: str) -> float:
    """Chuyển chuỗi avg_frame_rate/r_frame_rate dạng '30/1' sang số thực."""
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        den_f = float(den)
        return float(num) / den_f if den_f > 0 else 0.0
    return float(rate_str)


def probe_and_verify_video(
    mp4_path: Path,
    min_dur: float = 4.0,
    max_dur: float = 9.0,
    expected_frames: int | None = None,
) -> tuple[bool, list[str]]:
    """Tự kiểm chứng final_short.mp4 bằng ffprobe với các điều kiện assert chặt chẽ."""
    errors: list[str] = []
    try:
        ffprobe = find_ffprobe()
    except FileNotFoundError as exc:
        return False, [str(exc)]

    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
        str(mp4_path),
    ]
    if expected_frames is not None:
        cmd.insert(3, "-count_frames")

    proc = run_subprocess(cmd, check=False)
    if proc.returncode != 0:
        return False, [f"ffprobe thất bại: {proc.stderr.strip()}"]

    info = json.loads(proc.stdout)
    streams = info.get("streams") or []
    fmt = info.get("format") or {}

    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

    if not video_streams:
        errors.append("Assert lỗi: Không có luồng video.")
    else:
        vs = video_streams[0]
        w = int(vs.get("width", 0))
        h = int(vs.get("height", 0))
        pix_fmt = str(vs.get("pix_fmt", ""))
        fps_avg = _parse_fps(str(vs.get("avg_frame_rate", "0/0")))
        fps_r = _parse_fps(str(vs.get("r_frame_rate", "0/0")))
        fps_val = fps_avg if fps_avg > 0 else fps_r

        if (w, h) != (1080, 1920):
            errors.append(f"Assert lỗi: Độ phân giải phải là 1080x1920, nhận được {w}x{h}.")
        if abs(fps_val - 30.0) > 0.05:
            errors.append(
                f"Assert lỗi: FPS phải là 30, nhận được {fps_val:.3f} "
                f"(avg={vs.get('avg_frame_rate')}, r={vs.get('r_frame_rate')})."
            )
        if pix_fmt != "yuv420p":
            errors.append(f"Assert lỗi: pix_fmt phải là yuv420p, nhận được '{pix_fmt}'.")
        if expected_frames is not None:
            actual_f = int(vs.get("nb_read_frames") or 0)
            if actual_f != expected_frames:
                errors.append(
                    f"Assert lỗi: Tổng frame kỳ vọng {expected_frames}, thực tế {actual_f}."
                )

    if not audio_streams:
        errors.append("Assert lỗi: Không có luồng âm thanh.")
    else:
        a_codecs = [str(a.get("codec_name", "")) for a in audio_streams]
        if "aac" not in a_codecs:
            errors.append(f"Assert lỗi: Phải có luồng âm thanh aac, nhận được {a_codecs}.")

    duration = float(fmt.get("duration") or 0.0)
    if not (min_dur <= duration <= max_dur):
        errors.append(
            f"Assert lỗi: Thời lượng phải nằm trong khoảng {min_dur}–{max_dur}s, nhận được {duration:.3f}s."
        )

    return len(errors) == 0, errors


def run_selftest(config: dict[str, Any], force_tts: bool = False) -> int:
    """Chạy --selftest tạo video mẫu ~6–7 giây (tương thích Bước 1/V2) và kiểm chứng ffprobe."""
    slug = "_selftest"
    selftest_dir = OUTPUT_ROOT / slug
    selftest_dir.mkdir(parents=True, exist_ok=True)

    bg1 = selftest_dir / "tech_bg_01.png"
    bg2 = selftest_dir / "tech_bg_02.png"
    create_technical_background(bg1, width=1080, height=1920, accent_seed=1)
    create_technical_background(bg2, width=1080, height=1920, accent_seed=2)

    rel_bg1 = str(bg1.relative_to(REPO_ROOT)).replace("\\", "/")
    rel_bg2 = str(bg2.relative_to(REPO_ROOT)).replace("\\", "/")

    selftest_script: dict[str, Any] = {
        "folder_slug": slug,
        "title": "Kiểm Tra Hatakey Video Studio",
        "source_type": "blog",
        "source_url": "https://hatakey.com.vn/",
        "case_cta": "Case 1",
        "scenes": [
            {
                "scene_id": 1,
                "role": "hook",
                "visual_source": "local_image",
                "image_file": rel_bg1,
                "fg_scale": 1.0,
                "overlay_title": "TỰ ĐỘNG DỰNG VIDEO 9:16",
                "voiceover_text": "Điện tử Hatakey kiểm tra dựng video dọc tự động.",
            },
            {
                "scene_id": 2,
                "role": "cta",
                "visual_source": "local_image",
                "image_file": rel_bg2,
                "fg_scale": 1.0,
                "overlay_title": "HATAKEY.COM.VN",
                "voiceover_text": "Đồng bộ ba mươi khung hình và phụ đề sắc nét.",
            },
        ],
        "social_caption": (
            "Video tự kiểm chứng kỹ thuật hệ thống Hatakey Video Studio.\n"
            "Điện tử Hatakey | hatakey.com.vn\n"
            "#DienTuHatakey #ThietKePCB #VideoStudio"
        ),
    }

    result = render_from_script_data(
        script_data=selftest_script,
        config=config,
        force_tts=force_tts,
        provider_override="edge",
        allow_network_fallback=True,
    )

    ok, errors = probe_and_verify_video(result["final_mp4"], min_dur=4.0, max_dur=9.0)
    if ok:
        print("SELFTEST: PASS")
        return 0
    print("SELFTEST: FAIL")
    for err in errors:
        print(f" - {err}")
    return 1


def run_selftest_v3(
    config: dict[str, Any],
    gfx_backend: str = "pillow",
    force_tts: bool = False,
) -> int:
    """Chạy --selftest-v3 gồm đủ 5 layout (focus_zoom, pan_wide, split_compare, kpi_card, broll_fullscreen) + hook_banner."""
    resolved_backend = detect_gfx_backend(gfx_backend)
    out_name = f"_selftest_v3_{resolved_backend}"
    test_dir = OUTPUT_ROOT / out_name
    test_dir.mkdir(parents=True, exist_ok=True)

    # Tạo 3 ảnh kỹ thuật ngang mẫu + 1 clip broll test ngắn (2s) để kiểm chứng đủ cả 5 layout thực tế
    from PIL import Image, ImageDraw

    img_a = test_dir / "sample_pcb_a.png"
    img_b = test_dir / "sample_pcb_b.png"
    img_wide = test_dir / "sample_schematic_wide.png"
    for p, col in [(img_a, (16, 48, 72)), (img_b, (20, 66, 48))]:
        im = Image.new("RGB", (1400, 900), col)
        dr = ImageDraw.Draw(im)
        for gx in range(0, 1400, 70):
            dr.line([(gx, 0), (gx, 900)], fill=(35, 90, 115), width=2)
        dr.rectangle([420, 260, 980, 640], outline=(0, 229, 255), width=8)
        im.save(p, format="PNG")

    im_w = Image.new("RGB", (1800, 820), (14, 24, 42))
    dw = ImageDraw.Draw(im_w)
    for gx in range(0, 1800, 90):
        dw.line([(gx, 0), (gx, 820)], fill=(28, 56, 86), width=2)
    dw.rectangle([120, 180, 1680, 640], outline=(255, 212, 0), width=6)
    im_w.save(img_wide, format="PNG")

    # Tạo clip broll mẫu 2s để kiểm chứng broll_fullscreen (crop/loop/phủ đen 35%)
    broll_sample = test_dir / "sample_broll.mp4"
    ffmpeg = find_ffmpeg()
    run_subprocess(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=30:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(broll_sample),
        ]
    )

    rel_a = str(img_a.relative_to(REPO_ROOT)).replace("\\", "/")
    rel_b = str(img_b.relative_to(REPO_ROOT)).replace("\\", "/")
    rel_w = str(img_wide.relative_to(REPO_ROOT)).replace("\\", "/")
    rel_br = str(broll_sample.relative_to(REPO_ROOT)).replace("\\", "/")

    v3_script: dict[str, Any] = {
        "folder_slug": out_name,
        "title": "Kiểm Chứng V3 Năm Bố Cục",
        "source_type": "blog",
        "source_url": "https://hatakey.com.vn/",
        "case_cta": "Case 1",
        "hook_banner": {
            "highlight": "424 LỆNH",
            "text": "KIỂM CHỨNG V3: Ữ Ộ Ậ",
        },
        "scenes": [
            {
                "scene_id": 1,
                "role": "hook",
                "voiceover_text": "Kiểm chứng năm bố cục động trên Altium Designer.",
                "beats": [
                    {
                        "layout_type": "focus_zoom",
                        "image_file": rel_a,
                        "focus_x": 0.5,
                        "focus_y": 0.5,
                        "zoom_to": 1.25,
                        "weight": 0.5,
                    },
                    {
                        "layout_type": "pan_wide",
                        "image_file": rel_w,
                        "fg_scale": 1.45,
                        "weight": 0.5,
                    },
                ],
            },
            {
                "scene_id": 2,
                "role": "body",
                "sfx": "whoosh",
                "voiceover_text": "So sánh trực quan và hiển thị thẻ số nổi bật.",
                "beats": [
                    {
                        "layout_type": "split_compare",
                        "image_file": rel_a,
                        "image_file_2": rel_b,
                        "label_top": "TRƯỚC: AI XẾP",
                        "label_bottom": "SAU: KỸ SƯ XẾP",
                        "weight": 0.5,
                    },
                    {
                        "layout_type": "kpi_card",
                        "kpi_title": "CHỈ SỐ KIỂM CHỨNG Ữ Ộ Ậ",
                        "kpi_items": [
                            {"value": "270", "label": "ĐƯỜNG MẠCH"},
                            {"value": "48", "label": "VIA"},
                            {"value": "0", "label": "LỖI DRC"},
                        ],
                        "weight": 0.5,
                    },
                ],
            },
            {
                "scene_id": 3,
                "role": "cta",
                "voiceover_text": "Bố cục video nền dọc đầy đủ và sắc nét.",
                "beats": [
                    {
                        "layout_type": "broll_fullscreen",
                        "broll_file": rel_br,
                        "image_file": rel_a,
                        "weight": 1.0,
                    }
                ],
            },
        ],
        "social_caption": "Kiểm chứng V3 đầy đủ 5 layout + hook_banner.\n#DienTuHatakey",
    }

    result = render_from_script_data(
        script_data=v3_script,
        config=config,
        force_tts=force_tts,
        provider_override="edge",
        allow_network_fallback=True,
        out_name=out_name,
        gfx_backend=resolved_backend,
    )

    ok, errors = probe_and_verify_video(
        result["final_mp4"],
        min_dur=4.0,
        max_dur=25.0,
        expected_frames=int(result["total_frames"]),
    )

    tl = json.loads(Path(result["timeline_path"]).read_text(encoding="utf-8"))
    if tl.get("schema_version") != "3.0":
        ok = False
        errors.append(f"Assert lỗi: timeline.schema_version phải là '3.0', nhận '{tl.get('schema_version')}'.")
    used_layouts = [
        b.get("layout_type")
        for s in tl.get("scenes", [])
        for b in s.get("beats", [])
    ]
    expected_set = {"focus_zoom", "pan_wide", "split_compare", "kpi_card", "broll_fullscreen"}
    if set(used_layouts) != expected_set:
        ok = False
        errors.append(
            f"Assert lỗi: Không đủ 5 layout thực tế (kỳ vọng {sorted(expected_set)}, thực tế {used_layouts})."
        )
    if not tl.get("hook_banner"):
        ok = False
        errors.append("Assert lỗi: Thiếu hook_banner trong timeline.json.")

    if ok:
        print(f"SELFTEST_V3 ({resolved_backend}): PASS")
        return 0
    print(f"SELFTEST_V3 ({resolved_backend}): FAIL")
    for err in errors:
        print(f" - {err}")
    return 1


def _extract_ab_hook_variants(
    script_data: dict[str, Any],
    source_json_path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Lấy 2 biến thể Hook (hook_a, hook_b) từ ab_hooks/hook_variants trong video_script.json hoặc hook_options của story_script.json."""
    scenes = script_data.get("scenes") or []
    if not scenes:
        raise ValueError("Kịch bản không có scene Hook (Scene 1).")
    base_hook = copy.deepcopy(scenes[0])

    def _merge_variant(base: dict[str, Any], var: Any) -> dict[str, Any]:
        out = copy.deepcopy(base)
        if isinstance(var, str) and var.strip():
            out["voiceover_text"] = var.strip()
            beats = out.get("beats") or []
            if beats and isinstance(beats[0], dict):
                w_cnt = len(out["voiceover_text"].split())
                beats[0]["word_start"] = 0
                beats[0]["word_end"] = w_cnt
            return out
        if not isinstance(var, dict):
            return out
        if var.get("voiceover_text"):
            out["voiceover_text"] = str(var["voiceover_text"]).strip()
        if isinstance(var.get("beats"), list) and var["beats"]:
            out["beats"] = copy.deepcopy(var["beats"])
        else:
            beats = out.get("beats") or []
            if beats and isinstance(beats[0], dict):
                if out.get("voiceover_text"):
                    beats[0]["word_start"] = 0
                    beats[0]["word_end"] = len(str(out["voiceover_text"]).split())
                if var.get("phrases") or var.get("headline") or var.get("big"):
                    params = dict(beats[0].get("params") or {})
                    if isinstance(var.get("phrases"), list) and var["phrases"]:
                        params["phrases"] = copy.deepcopy(var["phrases"])
                    elif var.get("headline") or var.get("big"):
                        phs = copy.deepcopy(params.get("phrases") or [{}])
                        phs[0]["big"] = str(var.get("headline") or var.get("big")).strip()
                        if var.get("sub"):
                            phs[0]["sub"] = str(var["sub"]).strip()
                        params["phrases"] = phs
                    beats[0]["params"] = params
        return out

    ab = script_data.get("ab_hooks")
    if isinstance(ab, dict) and (ab.get("hook_a") or ab.get("hook_b")):
        return _merge_variant(base_hook, ab.get("hook_a")), _merge_variant(base_hook, ab.get("hook_b"))

    variants = script_data.get("hook_variants")
    if isinstance(variants, list) and len(variants) >= 2:
        return _merge_variant(base_hook, variants[0]), _merge_variant(base_hook, variants[1])

    # Tự tìm story_script.json cùng thư mục để lấy 2 phương án hook_options đầu tiên
    if source_json_path is not None:
        story_p = source_json_path.parent / "story_script.json"
        if story_p.is_file():
            story_d = json.loads(story_p.read_text(encoding="utf-8"))
            opts = story_d.get("hook_options")
            if isinstance(opts, list) and len(opts) >= 2:
                return _merge_variant(base_hook, opts[0]), _merge_variant(base_hook, opts[1])

    raise ValueError(
        "Chế độ --ab-hooks cần khai báo 'ab_hooks': {'hook_a': ..., 'hook_b': ...} trong video_script.json "
        "hoặc có ít nhất 2 phương án trong 'hook_options' của story_script.json cùng thư mục."
    )


def render_ab_hooks(
    script_data: dict[str, Any],
    config: dict[str, Any],
    force_tts: bool = False,
    provider_override: str | None = None,
    allow_network_fallback: bool = False,
    source_json_path: Path | None = None,
    out_name: str | None = None,
    gfx_backend: str = "auto",
    v4_engine: str = "auto",
    theme_override: str | None = None,
    bgm_preset_override: str | None = None,
) -> dict[str, Any]:
    """V6 A/B Hook: Render phần thân (Scene 2..end + HatakeyOutro) ĐÚNG 1 LẦN, chỉ render lại Hook (~5s đầu) cho hook_a và hook_b."""
    hook_a, hook_b = _extract_ab_hook_variants(script_data, source_json_path=source_json_path)

    # 1. Render đầy đủ bản A (sinh phần thân + outro 1 lần duy nhất)
    script_a = copy.deepcopy(script_data)
    script_a["scenes"][0] = hook_a
    res_a = render_from_script_data(
        script_data=script_a,
        config=config,
        force_tts=force_tts,
        provider_override=provider_override,
        allow_network_fallback=allow_network_fallback,
        source_json_path=source_json_path,
        out_name=out_name,
        gfx_backend=gfx_backend,
        out_file="final_short_hookA.mp4",
        v4_engine=v4_engine,
        theme_override=theme_override,
        bgm_preset_override=bgm_preset_override,
    )

    output_dir = Path(res_a["output_dir"])
    tl_a = json.loads(Path(res_a["timeline_path"]).read_text(encoding="utf-8"))
    fps = int(config.get("fps", 30))
    sample_rate = int(config.get("audio", {}).get("sample_rate", 48000))
    scene_gap_sec = float(config.get("scene_gap_sec", 0.2))
    active_theme = normalize_theme(tl_a.get("theme"))
    logo_pill_w = int((config.get("logo") or {}).get("width", DEFAULT_LOGO_PILL_WIDTH_PX))

    s0_a = tl_a["scenes"][0]
    hook_a_frames = int(s0_a["num_frames"])
    hook_a_end_t = float(s0_a["end_time"])

    # 2. Tách phần thân (Scene 2..end + HatakeyOutro) KHÔNG render lại HyperFrames
    ffmpeg = find_ffmpeg()
    clips_dir = output_dir / "clips"
    audio_dir = output_dir / "audio"
    body_silent_mp4 = clips_dir / "ab_body_shared.mp4"
    concat_a_mp4 = clips_dir / "concat_silent.mp4"

    proc_body = run_subprocess(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(concat_a_mp4),
            "-vf",
            f"trim=start_frame={hook_a_frames},setpts=PTS-STARTPTS",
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
            str(body_silent_mp4),
        ],
        check=False,
    )
    if proc_body.returncode != 0:
        raise RuntimeError(f"Tách phần thân dùng chung cho --ab-hooks thất bại: {proc_body.stderr.strip()}")

    # Tách phần audio giọng thân bài dùng chung
    body_voice_wav = audio_dir / "ab_body_voice.wav"
    proc_bwav = run_subprocess(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{hook_a_end_t:.4f}",
            "-i",
            str(audio_dir / "full_voice.wav"),
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(body_voice_wav),
        ],
        check=False,
    )
    if proc_bwav.returncode != 0:
        raise RuntimeError(f"Tách audio thân bài cho --ab-hooks thất bại: {proc_bwav.stderr.strip()}")

    # 3. Chỉ chạy TTS + render đúng Scene 1 cho Hook B (~5s đầu)
    pron_cfg = load_pronunciation_dict()
    pron_overrides = script_data.get("pronunciation_overrides") if isinstance(script_data.get("pronunciation_overrides"), dict) else None
    vo_b = str(hook_b["voiceover_text"]).strip()
    tts_b = synthesize_text(
        text=vo_b,
        cache_dir=audio_dir / "cache",
        config=config,
        force=force_tts,
        provider_override=provider_override,
        pronunciation_cfg=pron_cfg,
        pronunciation_overrides=pron_overrides,
    )
    hook_b_wav = Path(tts_b["wav_path"])
    hook_b_speech_dur = float(tts_b["duration_sec"])
    hook_b_dur = hook_b_speech_dur + scene_gap_sec
    hook_b_frames = max(1, round(hook_b_dur * fps))
    dt_shift = hook_b_dur - hook_a_end_t

    full_voice_b = audio_dir / "full_voice_hookB.wav"
    total_dur_b = concat_wavs_with_gaps(
        [(hook_b_wav, scene_gap_sec), (body_voice_wav, 0.0)],
        full_voice_b,
        sample_rate=sample_rate,
    )
    total_frames_b = round(total_dur_b * fps)

    # Dựng timeline B từ timeline A bằng cách cập nhật Scene 1 và dịch mốc thời gian các scene sau
    tl_b = copy.deepcopy(tl_a)
    b0_def = (_normalize_scene_beats(hook_b) or [{}])[0]
    tl_b["total_duration"] = round(total_dur_b, 4)
    tl_b["total_frames"] = total_frames_b
    tl_b["scenes"][0]["voiceover_text"] = vo_b
    tl_b["scenes"][0]["tts_text"] = str(tts_b["tts_text"])
    tl_b["scenes"][0]["words"] = tts_b["boundaries"]
    tl_b["scenes"][0]["speech_dur"] = round(hook_b_speech_dur, 4)
    tl_b["scenes"][0]["end_time"] = round(hook_b_dur, 4)
    tl_b["scenes"][0]["end_frame"] = hook_b_frames
    tl_b["scenes"][0]["num_frames"] = hook_b_frames
    if tl_b["scenes"][0].get("beats"):
        tl_b["scenes"][0]["beats"][0]["end_time"] = round(hook_b_dur, 4)
        tl_b["scenes"][0]["beats"][0]["end_frame"] = hook_b_frames
        tl_b["scenes"][0]["beats"][0]["num_frames"] = hook_b_frames
        if isinstance(b0_def.get("params"), dict):
            tl_b["scenes"][0]["beats"][0]["params"] = copy.deepcopy(b0_def["params"])

    for sc in tl_b["scenes"][1:]:
        sc["start_time"] = round(float(sc["start_time"]) + dt_shift, 4)
        sc["end_time"] = round(float(sc["end_time"]) + dt_shift, 4)
        sc["start_frame"] = round(sc["start_time"] * fps)
        sc["end_frame"] = round(sc["end_time"] * fps)
        for bt in sc.get("beats") or []:
            bt["start_time"] = round(float(bt["start_time"]) + dt_shift, 4)
            bt["end_time"] = round(float(bt["end_time"]) + dt_shift, 4)
            bt["start_frame"] = round(bt["start_time"] * fps)
            bt["end_frame"] = round(bt["end_time"] * fps)
    if (tl_b.get("outro") or {}).get("enabled"):
        tl_b["outro"]["start_time"] = round(float(tl_b["outro"]["start_time"]) + dt_shift, 4)
        tl_b["outro"]["end_time"] = round(float(tl_b["outro"]["end_time"]) + dt_shift, 4)
    for ev in tl_b.get("sfx_events") or []:
        if float(ev.get("time_sec", 0.0)) >= hook_a_end_t - 0.05:
            ev["time_sec"] = round(float(ev["time_sec"]) + dt_shift, 4)

    # Render duy nhất Scene 1 của Hook B (chỉ ~5s đầu)
    hook_b_only_tl = {
        **tl_b,
        "total_duration": round(hook_b_dur, 4),
        "total_frames": hook_b_frames,
        "scenes": [tl_b["scenes"][0]],
        "outro": {"enabled": False},
    }
    hook_b_clips_dir = clips_dir / "_ab_hookB"
    hook_b_clips_dir.mkdir(parents=True, exist_ok=True)
    res_hb = render_v4_visual_track(
        timeline_data=hook_b_only_tl,
        clips_dir=hook_b_clips_dir,
        engine=v4_engine,
        logo_pill_width=logo_pill_w,
        theme=active_theme,
    )

    concat_b_mp4 = clips_dir / "concat_silent_hookB.mp4"
    concat_silent_clips_hardcut(
        [
            {"clip_path": Path(res_hb["concat_video"])},
            {"clip_path": body_silent_mp4},
        ],
        concat_b_mp4,
        fps=fps,
    )

    script_b = copy.deepcopy(script_data)
    script_b["scenes"][0] = hook_b
    ass_b = output_dir / "subtitles.ass"
    build_ass_subtitles(
        script_data=script_b,
        timeline_data=tl_b,
        config=config,
        out_ass=ass_b,
        has_hook_banner=True,
        v4_subtitle_only=True,
    )
    final_b = mux_final_video(
        output_dir=output_dir,
        concat_video_rel="clips/concat_silent_hookB.mp4",
        full_audio_rel="audio/full_voice_hookB.wav",
        timeline_data=tl_b,
        config=config,
        hook_banner_rel=None,
        skip_logo_overlay=True,
        output_filename="final_short_hookB.mp4",
    )
    (output_dir / "timeline_hookB.json").write_text(
        json.dumps(tl_b, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"AB Hook A      : {res_a['final_mp4']}")
    print(f"AB Hook B      : {final_b} (chi render lai {hook_b_dur:.2f}s Hook B, tai su dung 100% than bai)")
    return {
        "hook_a_mp4": Path(res_a["final_mp4"]),
        "hook_b_mp4": final_b,
        "output_dir": output_dir,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Hatakey Video Studio V3 — Dựng video ngắn 9:16 tự động"
    )
    parser.add_argument(
        "--json",
        dest="json_path",
        default=None,
        help="Đường dẫn tới tệp video_script.json",
    )
    parser.add_argument(
        "--out-name",
        dest="out_name",
        default=None,
        help="Tên thư mục xuất trong video_studio/output/ (mặc định = folder_slug)",
    )
    parser.add_argument(
        "--out-file",
        dest="out_file",
        default="final_short.mp4",
        help="Tên file .mp4 xuất ra trong thư mục đích (mặc định: final_short.mp4)",
    )
    parser.add_argument(
        "--v4-engine",
        dest="v4_engine",
        choices=["auto", "hyperframes", "pillow"],
        default="auto",
        help="Chọn trình dựng V4 cho kịch bản có shot_type (mặc định: auto = HyperFrames + fallback Pillow)",
    )
    parser.add_argument(
        "--gfx-backend",
        dest="gfx_backend",
        choices=["auto", "manim", "pillow"],
        default="auto",
        help="Chọn backend đồ họa động cho kpi_card & hook_banner (mặc định: auto)",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        default=str(DEFAULT_CONFIG_PATH),
        help="Đường dẫn tệp config.json (mặc định: video_studio/config.json)",
    )
    parser.add_argument(
        "--provider",
        choices=["edge", "elevenlabs", "vbee", "recorded"],
        default=None,
        help="Ghi đè TTS_PROVIDER (edge | elevenlabs | vbee | recorded)",
    )
    parser.add_argument(
        "--theme",
        choices=list(VALID_THEMES),
        default=None,
        help="Ghi đè theme giao diện V5.5b (dark | light_editorial)",
    )
    parser.add_argument(
        "--minimal-chrome",
        dest="minimal_chrome",
        action="store_true",
        default=None,
        help="V6.1: Bật chế độ minimal_chrome (ẩn progress bar, phụ đề 3–5 từ không hộp nền đặc)",
    )
    parser.add_argument(
        "--bgm-preset",
        dest="bgm_preset",
        choices=list(VALID_BGM_PRESETS),
        default=None,
        help="Ghi đè nhạc nền BGM V6 (tech_pulse | lab_groove | editorial_clean | tension_build | default | none)",
    )
    parser.add_argument(
        "--ab-hooks",
        dest="ab_hooks",
        action="store_true",
        help="V6 A/B Hook: Render thân bài 1 lần, chỉ render lại ~5s đầu cho hook_a & hook_b -> final_short_hookA.mp4 & final_short_hookB.mp4",
    )
    parser.add_argument(
        "--export-openmotion-zip",
        dest="export_openmotion_zip",
        nargs="?",
        const="__AUTO__",
        default=None,
        help="V6: Xuất gói dự án HyperFrames ZIP chuẩn OpenMotion Studio (100%% đường dẫn tương đối)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bỏ qua cache TTS và tạo lại toàn bộ file giọng đọc",
    )
    parser.add_argument(
        "--allow-weak-source",
        dest="allow_weak_source",
        action="store_true",
        help="Chỉ để dựng NHÁP khi cổng nguồn ảnh không đạt (qa_video.py vẫn báo FAIL)",
    )
    parser.add_argument(
        "--selftest",
        action="store_true",
        help="Chạy tự kiểm chứng cơ bản ~6–7 giây và xác thực bằng ffprobe",
    )
    parser.add_argument(
        "--selftest-v3",
        dest="selftest_v3",
        action="store_true",
        help="Chạy tự kiểm chứng V3 đủ 5 layout + hook_banner và xác thực bằng ffprobe",
    )
    parser.add_argument(
        "--render-outro-preview",
        dest="render_outro_preview",
        nargs="?",
        const=str(OUTPUT_ROOT / "outro_preview.mp4"),
        default=None,
        help="Xuất clip kiểm chứng riêng HatakeyOutro 2.5s (mặc định: video_studio/output/outro_preview.mp4)",
    )
    args = parser.parse_args()

    config = load_config(Path(args.config_path))

    if args.render_outro_preview:
        out_p = render_outro_preview(
            out_mp4=Path(args.render_outro_preview),
            fps=int(config.get("fps", 30)),
            duration=float(HATAKEY_OUTRO_DURATION_SEC),
            theme=normalize_theme(args.theme or config.get("theme")),
        )
        print(f"Outro preview : {out_p.resolve()}")
        return 0

    if args.selftest:
        return run_selftest(config=config, force_tts=args.force)

    if args.selftest_v3:
        return run_selftest_v3(
            config=config,
            gfx_backend=args.gfx_backend,
            force_tts=args.force,
        )

    if not args.json_path:
        parser.error("Cần truyền --json <path/to/video_script.json>, --selftest hoặc --selftest-v3.")

    json_file = Path(args.json_path)
    if not json_file.is_file():
        print(f"[LỖI] Không tìm thấy tệp kịch bản: {json_file}", file=sys.stderr)
        return 1

    script_data = json.loads(json_file.read_text(encoding="utf-8"))

    # Cổng nguồn ảnh: chặn trước khi tốn thời gian TTS/render (chỉ xuất ZIP thì không cần).
    if args.ab_hooks or args.export_openmotion_zip is None:
        gate_ok, gate_detail = enforce_source_gate(
            str(script_data.get("folder_slug") or json_file.parent.name)
        )
        if not gate_ok:
            if not args.allow_weak_source:
                print(
                    f"[CHẶN] Nguồn ảnh không đạt: {gate_detail}\n"
                    "Bổ sung ảnh/clip thật hoặc đổi bài. Chỉ dựng nháp xem thử mới dùng "
                    "--allow-weak-source (QA vẫn FAIL).",
                    file=sys.stderr,
                )
                return 1
            print(f"[CẢNH BÁO] Dựng NHÁP với nguồn yếu: {gate_detail}", file=sys.stderr)

    if args.ab_hooks:
        render_ab_hooks(
            script_data=script_data,
            config=config,
            force_tts=args.force,
            provider_override=args.provider,
            allow_network_fallback=False,
            source_json_path=json_file,
            out_name=args.out_name,
            gfx_backend=args.gfx_backend,
            v4_engine=args.v4_engine,
            theme_override=args.theme,
            bgm_preset_override=args.bgm_preset,
        )
        return 0

    # Nếu chỉ xuất OpenMotion ZIP từ timeline.json sẵn có cùng thư mục (không cần render lại mp4)
    if args.export_openmotion_zip is not None:
        slug_dir_name = (args.out_name or str(script_data.get("folder_slug") or json_file.parent.name)).strip()
        target_out_dir = OUTPUT_ROOT / slug_dir_name
        existing_tl = target_out_dir / "timeline.json"
        if not existing_tl.is_file():
            existing_tl = json_file.parent / "timeline.json"
        if existing_tl.is_file():
            tl_data = json.loads(existing_tl.read_text(encoding="utf-8"))
            audio_cand = existing_tl.parent / "audio" / "mixed_master.wav"
            if not audio_cand.is_file():
                audio_cand = existing_tl.parent / "audio" / "full_voice.wav"
            out_zip = (
                (existing_tl.parent / f"{slug_dir_name}_openmotion.zip")
                if args.export_openmotion_zip == "__AUTO__"
                else Path(args.export_openmotion_zip)
            )
            zres = export_openmotion_zip(
                timeline_data=tl_data,
                out_zip=out_zip,
                audio_wav=audio_cand if audio_cand.is_file() else None,
                logo_pill_width=int((config.get("logo") or {}).get("width", DEFAULT_LOGO_PILL_WIDTH_PX)),
                theme=args.theme or tl_data.get("theme") or config.get("theme"),
            )
            print(f"OpenMotion ZIP : {zres['zip_path']} ({zres['file_count']} files, 100% relative paths)")
            return 0

    res = render_from_script_data(
        script_data=script_data,
        config=config,
        force_tts=args.force,
        provider_override=args.provider,
        allow_network_fallback=False,
        source_json_path=json_file,
        out_name=args.out_name,
        gfx_backend=args.gfx_backend,
        out_file=args.out_file,
        v4_engine=args.v4_engine,
        theme_override=args.theme,
        bgm_preset_override=args.bgm_preset,
        minimal_chrome_override=args.minimal_chrome,
    )
    if args.export_openmotion_zip is not None:
        tl_data = json.loads(Path(res["timeline_path"]).read_text(encoding="utf-8"))
        out_dir_r = Path(res["output_dir"])
        audio_cand = out_dir_r / "audio" / "mixed_master.wav"
        out_zip = (
            (out_dir_r / f"{out_dir_r.name}_openmotion.zip")
            if args.export_openmotion_zip == "__AUTO__"
            else Path(args.export_openmotion_zip)
        )
        zres = export_openmotion_zip(
            timeline_data=tl_data,
            out_zip=out_zip,
            audio_wav=audio_cand if audio_cand.is_file() else None,
            logo_pill_width=int((config.get("logo") or {}).get("width", DEFAULT_LOGO_PILL_WIDTH_PX)),
            theme=args.theme or tl_data.get("theme") or config.get("theme"),
        )
        print(f"OpenMotion ZIP : {zres['zip_path']} ({zres['file_count']} files, 100% relative paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
