"""Tiền kiểm độc lập Shot List V5 (video_studio/validate_shot_list.py) — chạy miễn phí trước khi render.

Đọc video_script.json (và story_script.json nếu có) để kiểm tra toàn bộ chuẩn tại video_studio/RULES.md:
- Director tuyệt đối không sửa voiceover_text so với story_script.json.
- Cấu trúc 4 chặng: Hook (1-2 màn kinetic_text, 4-6 từ), Overview (1 beat diagram_build), Body (chia word_start/word_end), CTA (1 beat).
- Không có outro trong scenes (renderer tự ghép HatakeyOutro 2.5s).
- R2 (ước lượng nhịp <= 3.0s/shot theo hằng số syllables_per_sec=4.06 từ RULES.md), R4 (focus_box),
  R7 (<= 1 counter_card), R8 (SFX >= 4.0s), R9 (45-55s), R11 (không lặp shot_type & >= 4 loại),
  R12 (ảnh <= 2 lần & IoU < 0.30, diagram_build <= 2), R13 (hình thật >= 50%, thẻ chữ <= 25%).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image

try:
    from video_studio.audio_presets import VALID_BGM_PRESETS, VALID_SFX_NAMES
    from video_studio.ffmpeg_tools import configure_stdio
    from video_studio.hyperframes_renderer import (
        ACTIVE_V4_SHOT_TYPES,
        DEFERRED_V4_SHOT_TYPES,
        HATAKEY_OUTRO_DURATION_SEC,
        MIN_LOUPE_CROP_PX,
        REPO_ROOT,
        VALID_CALLOUT_STYLES,
        VALID_INTERACTIONS,
        VALID_LOTTIE_POSITIONS,
        VALID_THEMES,
        VALID_TRANSITIONS,
        _resolve_asset_file,
        _resolve_lottie_file,
        load_icon_catalog,
        load_lottie_catalog,
    )
    from video_studio.media_prep import (
        is_valid_youtube_license,
        load_asset_source_map,
    )
    from video_studio.rules_loader import get_rule
    from video_studio.tts_engine import (
        build_tts_text_and_alignment,
        load_pronunciation_dict,
        number_to_vietnamese,
    )
except ImportError:
    from audio_presets import VALID_BGM_PRESETS, VALID_SFX_NAMES
    from ffmpeg_tools import configure_stdio
    from hyperframes_renderer import (
        ACTIVE_V4_SHOT_TYPES,
        DEFERRED_V4_SHOT_TYPES,
        HATAKEY_OUTRO_DURATION_SEC,
        MIN_LOUPE_CROP_PX,
        REPO_ROOT,
        VALID_CALLOUT_STYLES,
        VALID_INTERACTIONS,
        VALID_LOTTIE_POSITIONS,
        VALID_THEMES,
        VALID_TRANSITIONS,
        _resolve_asset_file,
        _resolve_lottie_file,
        load_icon_catalog,
        load_lottie_catalog,
    )
    from media_prep import (
        is_valid_youtube_license,
        load_asset_source_map,
    )
    from rules_loader import get_rule
    from tts_engine import (
        build_tts_text_and_alignment,
        load_pronunciation_dict,
        number_to_vietnamese,
    )

configure_stdio()

# Nguồn quy chuẩn duy nhất L1: đọc trực tiếp từ khối ```yaml rules trong video_studio/RULES.md
SYLLABLES_PER_SEC = float(get_rule("speech.syllables_per_sec", 4.06))
SCENE_GAP_SEC = float(get_rule("speech.scene_gap_sec", 0.20))
PREFLIGHT_MIN_SEC = float(get_rule("duration.preflight_min_sec", 42.5))
PREFLIGHT_MAX_SEC = float(get_rule("duration.preflight_max_sec", 57.5))
HOOK_MAX_SEC = float(get_rule("duration.hook_max_sec", 5.0))
HOOK_MAX_WORDS = int(get_rule("duration.hook_max_words", 12))
BODY_BEAT_MAX_SEC = float(get_rule("duration.body_beat_max_sec", 3.0))
STAGE_MORPH_MIN_SEC = float(get_rule("duration.stage_morph_min_sec", 6.0))
STAGE_MORPH_MAX_SEC = float(get_rule("duration.stage_morph_max_sec", 12.0))
CTA_MAX_SEC = float(get_rule("duration.cta_max_sec", 3.0))
HERO_REAL_VISUAL_BEFORE_SEC = float(get_rule("duration.hero_real_visual_before_sec", 6.0))
SFX_MIN_GAP_SEC = float(get_rule("audio.sfx_min_gap_sec", 4.0))
MAX_MAIN_IDEAS_MASS = int(get_rule("content.max_main_ideas_mass_appeal", 3))
MAX_TECH_TERMS_MASS = int(get_rule("content.max_technical_terms_mass_appeal", 2))
MAX_COUNTER_CARDS = int(get_rule("content.max_counter_cards", 1))
MIN_DISTINCT_SHOT_TYPES = int(get_rule("content.min_distinct_shot_types", 4))
MAX_DIAGRAM_BUILDS = int(get_rule("content.max_diagram_builds", 2))
MAX_IMAGE_REPEATS_DEFAULT = int(get_rule("content.max_image_repeats_default", 2))
FOCUS_BOX_MAX_IOU = float(get_rule("content.focus_box_max_iou", 0.30))
REAL_VISUAL_MIN_PCT = float(get_rule("content.real_visual_min_pct", 50.0))
PURE_TEXT_MAX_PCT = float(get_rule("content.pure_text_max_pct", 25.0))
FOCUS_ZOOM_LOG_MAX_LINES = int(get_rule("layout_9x16.focus_zoom_log_max_lines", 6))
MIN_FONT_SIZE_PX = int(get_rule("layout_9x16.min_font_size_px", 36))


def count_vietnamese_syllables(voiceover_text: str, pron_cfg: dict[str, Any] | None = None) -> int:
    """Đếm số âm tiết tiếng Việt thực tế khi đọc thành lời (sau khi áp pronunciation.json & bung số)."""
    cfg = pron_cfg if pron_cfg is not None else load_pronunciation_dict()
    tts_txt, _ = build_tts_text_and_alignment(voiceover_text, cfg)
    expanded = re.sub(r"\b\d+(?:\.\d+)?\b", lambda m: number_to_vietnamese(m.group(0)), tts_txt)
    syls = [w for w in re.split(r"[^\wÀ-ỹ]+", expanded) if w]
    return len(syls)


def estimate_speech_seconds(voiceover_text: str, pron_cfg: dict[str, Any] | None = None) -> tuple[int, float]:
    """Ước lượng thời lượng giọng đọc (giây) theo hằng số syllables_per_sec = 4.06 trong RULES.md."""
    n_syl = count_vietnamese_syllables(voiceover_text, pron_cfg)
    punct_pause = 0.14 * len(re.findall(r"[,;:—–]", voiceover_text))
    est_sec = max(1.2, (n_syl / SYLLABLES_PER_SEC) + punct_pause)
    return n_syl, est_sec


def _norm_img_key(raw_path: str) -> str:
    return str(raw_path or "").strip().replace("\\", "/").lower()


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip())


# V6: Bộ kiểm tra cứng chế độ đại chúng (tối đa 3 ý chính, tối đa 2 thuật ngữ, quy đổi tiền tệ/đơn vị)
_FOREIGN_CURRENCY_RE = re.compile(
    r"(?:\$\s*\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?\s*(?:\$|xu|cent|cents|usd|đô(?:\s*la)?|eur|euro|bảng\s*anh|yên|tệ|nhân\s*dân\s*tệ)\b)",
    re.IGNORECASE,
)
_FOREIGN_UNIT_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:mil|mils|oz|inch|inches|lbs?|°f)\b",
    re.IGNORECASE,
)
_VN_CONVERSION_CUE_RE = re.compile(
    r"(?:nghìn|ngàn|triệu|tỷ|đồng|vnđ|vnd|mm|mi\s*li\s*mét|cm|xen\s*ti\s*mét|gram|gam|kg|độ\s*c|cỡ\s+bằng|dày\s+bằng|mỏng\s+bằng|nặng\s+bằng|rẻ\s+hơn|chưa\s+tới\s+\d+\s*(?:nghìn|ngàn|triệu|trăm))",
    re.IGNORECASE,
)
_SPECIALIST_TERM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CHxxx", re.compile(r"\bCH\d+[A-Z0-9]*\b")),
    ("STM32", re.compile(r"\bSTM32[A-Z0-9]*\b")),
    ("ESP32", re.compile(r"\bESP32[A-Z0-9]*\b")),
    ("PCB", re.compile(r"\bPCBA?\b")),
    ("USB CDC", re.compile(r"\bUSB\s+CDC\b|\bCDC\b")),
    ("RCA", re.compile(r"\bRCA\b")),
    ("SRAM", re.compile(r"\b[SD]RAM\b")),
    ("Flash", re.compile(r"\bflash\b", re.IGNORECASE)),
    ("PWM", re.compile(r"\bPWM\b")),
    ("SPI", re.compile(r"\bSPI\b")),
    ("I2C", re.compile(r"\bI2C\b")),
    ("UART", re.compile(r"\bUART\b")),
    ("PAL", re.compile(r"\bPAL\b")),
    ("NTSC", re.compile(r"\bNTSC\b")),
    ("CRT", re.compile(r"\bCRT\b")),
    ("VGA", re.compile(r"\bVGA\b")),
    ("RF", re.compile(r"\bRF\b")),
    ("MOSFET", re.compile(r"\bMOSFET\b", re.IGNORECASE)),
    ("GaN", re.compile(r"\bGaN\b")),
    ("LDO", re.compile(r"\bLDO\b")),
    ("EMI/EMC", re.compile(r"\bEM[IC]\b")),
    ("ESD/TVS", re.compile(r"\b(?:ESD|TVS)\b")),
    ("DRC/ERC/DFM", re.compile(r"\b(?:DRC|ERC|DFM)\b")),
    ("SMT/BGA/QFN", re.compile(r"\b(?:SMT|SMD|BGA|QFN|HDI|ENIG|HASL)\b")),
    ("MCP", re.compile(r"\bMCP\b")),
    ("EDA", re.compile(r"\bEDA\b")),
    ("MCU", re.compile(r"\bMCU\b")),
    ("GPIO", re.compile(r"\bGPIO\b")),
    ("FPGA/DSP", re.compile(r"\b(?:FPGA|DSP|PLL|VRM|BMS|ADC|DAC)\b")),
    ("Gerber", re.compile(r"\bgerber\b", re.IGNORECASE)),
    ("Schematic", re.compile(r"\bschematic\b", re.IGNORECASE)),
    ("Stackup", re.compile(r"\bstackup\b", re.IGNORECASE)),
    ("thạch anh", re.compile(r"\bthạch\s+anh\b", re.IGNORECASE)),
    ("trình biên dịch", re.compile(r"\btrình\s+biên\s+dịch\b", re.IGNORECASE)),
    ("ép xung", re.compile(r"\bép\s+xung\b", re.IGNORECASE)),
    ("wait-state", re.compile(r"\bwait[- ]state\b", re.IGNORECASE)),
    ("trở kháng", re.compile(r"\btrở\s+kháng\b", re.IGNORECASE)),
    ("serial terminal", re.compile(r"\bserial\s+terminal\b", re.IGNORECASE)),
    ("thanh ghi", re.compile(r"\bthanh\s+ghi\b", re.IGNORECASE)),
    ("analog", re.compile(r"\banalog\b", re.IGNORECASE)),
)


def _detect_specialist_terms(full_text: str, declared_terms: list[Any] | None = None) -> list[str]:
    """Đếm các thuật ngữ chuyên môn điện tử xuất hiện trong lời thoại (phục vụ cổng chặn đại chúng V6)."""
    found: list[str] = []
    seen: set[str] = set()
    for label, pat in _SPECIALIST_TERM_PATTERNS:
        if pat.search(full_text):
            if label not in seen:
                seen.add(label)
                found.append(label)
    for dt in declared_terms or []:
        s = str(dt or "").strip()
        if s and s.lower() not in {x.lower() for x in seen}:
            seen.add(s)
            found.append(s)
    return found


def _resolve_image_dimensions(beat: dict[str, Any], params: dict[str, Any]) -> tuple[int, int] | None:
    """Lấy kích thước thật (width, height) của ảnh gốc cho kiểm tra magnifier_loupe >= 400px."""
    raw_img = str(beat.get("image_file") or "").strip()
    if raw_img:
        resolved = _resolve_asset_file(raw_img)
        if resolved and resolved.is_file():
            try:
                with Image.open(resolved) as im:
                    return int(im.width), int(im.height)
            except Exception:
                pass
    w = beat.get("img_width") or params.get("source_width")
    h = beat.get("img_height") or params.get("source_height")
    if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0:
        return int(w), int(h)
    sz = params.get("source_size")
    if isinstance(sz, list) and len(sz) == 2:
        try:
            return int(sz[0]), int(sz[1])
        except (TypeError, ValueError):
            pass
    return None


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


# V6.1: Khóa mâu thuẫn số liệu bằng facts[] (trích xuất & so khớp mọi con số định lượng)
_QUANT_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:[.,]\d+)*)"
    r"(?=(?:\s|$|[,.;:!?%°$₫đ)\]/\-]|"
    r"(?:W|kW|mW|V|mV|A|mA|mAh|Wh|Hz|kHz|MHz|GHz|Ω|ohm|mm|cm|m|um|µm|nm|mil|mils|oz|g|kg|s|ms|us|µs|ns|h|p|fps|px|K|dB|dBFS|LUFS|x|X)\b))"
)


def _parse_version_tuple(raw: Any) -> tuple[int, ...]:
    s = re.sub(r"[^0-9.]", "", str(raw or "").strip())
    if not s:
        return (0, 0)
    parts = [int(p) for p in s.split(".") if p.isdigit()]
    return tuple(parts) if parts else (0, 0)


def _normalize_numeric_token(tok: str) -> float | None:
    s = str(tok or "").strip()
    if not s:
        return None
    # Dạng hàng nghìn Việt Nam/Anh (vd 5.000 hoặc 1.000.000 hoặc 5,000)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _extract_quantitative_numbers(text: str) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    for m in _QUANT_NUM_RE.finditer(str(text or "")):
        raw = m.group(1)
        val = _normalize_numeric_token(raw)
        if val is not None:
            out.append((raw, val))
    return out


def _collect_beat_onscreen_texts(beat: dict[str, Any]) -> list[str]:
    texts: list[str] = []
    params = beat.get("params") if isinstance(beat.get("params"), dict) else {}
    for k in ("kpi_badge", "overlay_title", "label_top", "label_bottom", "kpi_title", "chapter_badge"):
        if beat.get(k):
            texts.append(str(beat[k]))
    for k in ("callout", "title", "headline", "text", "big", "sub", "kicker", "footer", "label_top", "label_bottom", "closing_badge"):
        if params.get(k):
            texts.append(str(params[k]))
    for ph in (params.get("phrases") or []):
        if isinstance(ph, dict):
            for k in ("kicker", "big", "sub"):
                if ph.get(k):
                    texts.append(str(ph[k]))
    for it in (params.get("items") or []):
        if isinstance(it, dict):
            for k in ("value", "label", "title", "sub"):
                if it.get(k) is not None:
                    texts.append(str(it[k]))
    for nd in (params.get("nodes") or []):
        if isinstance(nd, dict):
            for k in ("title", "subtitle"):
                if nd.get(k):
                    texts.append(str(nd[k]))
    for br in (params.get("bezier_branches") or []):
        if isinstance(br, dict) and br.get("label"):
            texts.append(str(br["label"]))
    for bb in (params.get("pop_bubbles") or []):
        if isinstance(bb, dict) and bb.get("text"):
            texts.append(str(bb["text"]))
    for cp in (params.get("context_phases") or []):
        if isinstance(cp, dict) and cp.get("text"):
            texts.append(str(cp["text"]))
    for wr in (params.get("word_synced_reveal") or []):
        if isinstance(wr, dict) and wr.get("text"):
            texts.append(str(wr["text"]))
        elif isinstance(wr, str):
            texts.append(wr)
    pin = params.get("pinned_context_card")
    if isinstance(pin, dict) and pin.get("label"):
        texts.append(str(pin["label"]))
    co = params.get("center_object")
    if isinstance(co, dict) and co.get("label"):
        texts.append(str(co["label"]))
    return texts


def validate_facts_consistency(
    script_data: dict[str, Any],
    story_data: dict[str, Any] | None = None,
    force_require: bool = False,
) -> dict[str, Any]:
    """V6.1 FACTS: Khóa chặt mọi con số trong lời đọc và trên màn hình phải nằm trong mảng facts[] (owner: writer)."""
    errors: list[str] = []
    ver_script = _parse_version_tuple(script_data.get("schema_version") or script_data.get("version"))
    ver_story = _parse_version_tuple((story_data or {}).get("schema_version") or (story_data or {}).get("version"))
    has_facts_key = ("facts" in script_data) or (isinstance(story_data, dict) and "facts" in story_data)
    is_v61 = force_require or has_facts_key or ver_script >= (6, 1) or ver_story >= (6, 1)

    if not is_v61:
        return {"pass": True, "checked": False, "errors": [], "facts_count": 0, "unmatched_numbers": []}

    raw_facts = (
        script_data.get("facts")
        if isinstance(script_data.get("facts"), list)
        else ((story_data or {}).get("facts") if isinstance((story_data or {}).get("facts"), list) else None)
    )
    if not isinstance(raw_facts, list) or len(raw_facts) == 0:
        errors.append(
            "FACTS (Chặn cứng — owner: writer): Kịch bản V6.1 bắt buộc khai báo mảng facts[] "
            "gồm {value, unit, quote} trích nguyên văn từ raw_article.md."
        )
        return {"pass": False, "checked": True, "errors": errors, "facts_count": 0, "unmatched_numbers": []}

    allowed_values: set[float] = set()
    for fi, item in enumerate(raw_facts, start=1):
        if not isinstance(item, dict):
            errors.append(f"FACTS (owner: writer): facts[{fi}] phải là JSON object {{value, unit, quote}}.")
            continue
        val_raw = item.get("value")
        quote_raw = str(item.get("quote") or "").strip()
        if val_raw is None or str(val_raw).strip() == "":
            errors.append(f"FACTS (owner: writer): facts[{fi}] thiếu trường 'value'.")
        if "unit" not in item:
            errors.append(f"FACTS (owner: writer): facts[{fi}] thiếu trường 'unit'.")
        if not quote_raw:
            errors.append(f"FACTS (owner: writer): facts[{fi}] thiếu trường 'quote' trích nguyên văn từ raw_article.md.")

        for field_name in ("value", "converted_value", "quote"):
            fv = item.get(field_name)
            if fv is not None:
                if isinstance(fv, (int, float)):
                    allowed_values.add(float(fv))
                for _, num_f in _extract_quantitative_numbers(str(fv)):
                    allowed_values.add(num_f)

    def _is_allowed(num_val: float) -> bool:
        for av in allowed_values:
            if abs(num_val - av) <= max(1e-6, abs(av) * 1e-4):
                return True
        return False

    unmatched: list[dict[str, Any]] = []
    scenes = script_data.get("scenes") or []
    for s_idx, sc in enumerate(scenes, start=1):
        vo = str(sc.get("voiceover_text") or "")
        for raw_tok, num_f in _extract_quantitative_numbers(vo):
            if not _is_allowed(num_f):
                unmatched.append({"where": f"Scene {s_idx} voiceover_text", "token": raw_tok, "value": num_f})
        beats = sc.get("beats") if isinstance(sc.get("beats"), list) and sc.get("beats") else [sc]
        for bi, b in enumerate(beats, start=1):
            for txt in _collect_beat_onscreen_texts(b):
                for raw_tok, num_f in _extract_quantitative_numbers(txt):
                    if not _is_allowed(num_f):
                        unmatched.append({"where": f"S{s_idx}.{bi} màn hình ('{txt[:36]}')", "token": raw_tok, "value": num_f})

    if unmatched:
        sample_desc = "; ".join(f"{u['token']} tại {u['where']}" for u in unmatched[:6])
        errors.append(
            f"FACTS (Chặn cứng — owner: writer): Phát hiện {len(unmatched)} con số không có trong facts[]: "
            f"{sample_desc}. Mọi số liệu đọc/hiển thị phải được khai báo kèm quote gốc trong facts[]."
        )

    return {
        "pass": len(errors) == 0,
        "checked": True,
        "errors": errors,
        "facts_count": len(raw_facts),
        "unmatched_numbers": unmatched,
    }


def validate_v5_shot_list(
    script_data: dict[str, Any],
    story_data: dict[str, Any] | None = None,
    strict_timing: bool = True,
) -> dict[str, Any]:
    """Kiểm tra toàn diện Shot List V5 trước khi render. Trả về {pass, errors, warnings, stats}."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(script_data, dict):
        return {"pass": False, "errors": ["video_script.json phải là JSON object."], "warnings": [], "stats": {}}

    scenes = script_data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) < 3:
        return {
            "pass": False,
            "errors": ["Shot List V5 cần tối thiểu 3 scene (Hook + Overview + Body/CTA)."],
            "warnings": [],
            "stats": {},
        }

    if "outro" in script_data and script_data.get("outro") not in (None, False):
        errors.append("Cấm khai báo trường 'outro' trong video_script.json; renderer tự ghép HatakeyOutro (2.5s).")

    raw_theme = script_data.get("theme")
    if raw_theme is not None and str(raw_theme).strip().lower() not in VALID_THEMES:
        errors.append(
            f"Trường 'theme' không hợp lệ ('{raw_theme}'). Chỉ chấp nhận: {', '.join(VALID_THEMES)}."
        )

    raw_bgm = script_data.get("bgm_preset")
    if raw_bgm is not None and str(raw_bgm).strip().lower() not in VALID_BGM_PRESETS:
        errors.append(
            f"Trường 'bgm_preset' không hợp lệ ('{raw_bgm}'). Chỉ chấp nhận: {', '.join(VALID_BGM_PRESETS)}."
        )

    # 1. Đối chiếu tuyệt đối voiceover_text với story_script.json (Director CẤM sửa lời thoại)
    if isinstance(story_data, dict):
        story_scenes = story_data.get("scenes") or story_data.get("beats") or []
        if len(story_scenes) != len(scenes):
            errors.append(
                f"Director làm lệch số scene so với story_script.json ({len(scenes)} vs {len(story_scenes)}). "
                "Để giữ nguyên lời thoại mà chia shot <= 3.0s, hãy tách beats trong cùng scene bằng word_start/word_end."
            )
        else:
            for idx, (sc_v, sc_s) in enumerate(zip(scenes, story_scenes), start=1):
                vo_v = _norm_ws(sc_v.get("voiceover_text", ""))
                vo_s = _norm_ws(sc_s.get("voiceover_text", ""))
                if vo_v != vo_s:
                    errors.append(
                        f"Scene {idx}: Director đã sửa voiceover_text (BỊ CẤM). "
                        f"Gốc='{vo_s}' | Hiện tại='{vo_v}'."
                    )

    # 1b. V6.1 FACTS: Khóa mâu thuẫn số liệu bằng mảng facts[]
    facts_res = validate_facts_consistency(script_data, story_data=story_data)
    if not facts_res["pass"]:
        errors.extend(facts_res["errors"])

    # 1c. V6.1 hook_candidates[]: Thang chấm 3 phương án Hook theo 4 tiêu chí (khi có hoặc schema >= 6.1)
    ver_cur = max(
        _parse_version_tuple(script_data.get("schema_version") or script_data.get("version")),
        _parse_version_tuple((story_data or {}).get("schema_version") or (story_data or {}).get("version")),
    )
    raw_hooks = (
        script_data.get("hook_candidates")
        if isinstance(script_data.get("hook_candidates"), list)
        else ((story_data or {}).get("hook_candidates") if isinstance((story_data or {}).get("hook_candidates"), list) else None)
    )
    if ver_cur >= (6, 1) or raw_hooks is not None:
        if not isinstance(raw_hooks, list) or len(raw_hooks) < 3:
            errors.append(
                "R2 (Chặn cứng — owner: writer): Kịch bản V6.1 bắt buộc có mảng hook_candidates[] gồm 3 phương án Hook "
                "chấm điểm theo 4 tiêu chí (chủ thể <= 1.5s, có số từ facts[], câu hỏi mở open loop, <= 12 từ)."
            )
        else:
            req_crit = ("subject_in_1_5s", "number_from_facts", "open_loop_question", "within_12_words")
            for hi, hc in enumerate(raw_hooks[:3], start=1):
                if not isinstance(hc, dict):
                    errors.append(f"R2 (owner: writer): hook_candidates[{hi}] phải là JSON object.")
                    continue
                htxt = str(hc.get("text") or hc.get("hook") or "").strip()
                wc = len([w for w in htxt.split() if w])
                if not htxt:
                    errors.append(f"R2 (owner: writer): hook_candidates[{hi}] thiếu trường 'text'.")
                elif wc > HOOK_MAX_WORDS:
                    errors.append(
                        f"R2 (owner: writer): hook_candidates[{hi}] dài {wc} từ (> {HOOK_MAX_WORDS} từ theo RULES.md)."
                    )
                crit = hc.get("criteria") if isinstance(hc.get("criteria"), dict) else (hc.get("scores") if isinstance(hc.get("scores"), dict) else None)
                if not isinstance(crit, dict) or len(crit) < 4:
                    errors.append(
                        f"R2 (owner: writer): hook_candidates[{hi}] thiếu điểm 4 tiêu chí ({', '.join(req_crit)})."
                    )

    pron_cfg = load_pronunciation_dict()
    overrides = {}
    if isinstance(story_data, dict) and isinstance(story_data.get("pronunciation_overrides"), dict):
        overrides.update(story_data["pronunciation_overrides"])
    if isinstance(script_data.get("pronunciation_overrides"), dict):
        overrides.update(script_data["pronunciation_overrides"])
    if overrides:
        merged_terms = dict(pron_cfg.get("case_sensitive_terms") or {})
        merged_terms.update(overrides)
        pron_cfg = {**pron_cfg, "case_sensitive_terms": merged_terms}

    folder_slug_str = str(script_data.get("folder_slug") or "").strip()
    asset_source_map = load_asset_source_map(folder_slug_str) if folder_slug_str else {}
    icon_catalog = load_icon_catalog()
    lottie_catalog = load_lottie_catalog()
    v5_2_icons_used: set[str] = set()
    v5_2_interactions_count = 0
    v5_2_transitions_count = 0
    v5_3_lottie_used: set[str] = set()
    flat_beats: list[dict[str, Any]] = []
    sfx_timeline: list[tuple[float, str]] = []

    intro_obj = script_data.get("intro") if isinstance(script_data.get("intro"), dict) else {}
    intro_sfx = str(intro_obj.get("sfx") or "").strip().lower()
    if intro_obj.get("enabled", True) and intro_sfx:
        sfx_timeline.append((0.05, f"intro:{intro_sfx}"))

    cursor = 0.0
    total_syllables = 0
    total_speech_est = 0.0

    for s_idx, sc in enumerate(scenes, start=1):
        role = str(sc.get("role") or "body").strip().lower()
        if role == "outro":
            errors.append(f"Scene {s_idx}: Cấm đặt role='outro' trong scenes.")
        elif role not in ("hook", "overview", "body", "cta"):
            errors.append(f"Scene {s_idx}: role không hợp lệ ('{role}').")

        vo = str(sc.get("voiceover_text") or "").strip()
        if not vo:
            errors.append(f"Scene {s_idx}: Thiếu voiceover_text.")
            continue

        n_syl, est_sp = estimate_speech_seconds(vo, pron_cfg)
        total_syllables += n_syl
        total_speech_est += est_sp
        gap = SCENE_GAP_SEC if s_idx < len(scenes) else 0.0
        sc_dur = est_sp + gap
        sc_start = cursor
        cursor += sc_dur

        sc_sfx = str(sc.get("sfx") or sc.get("sfx_cue") or "").strip().lower()
        if sc_sfx:
            sfx_timeline.append((sc_start, f"S{s_idx}:{sc_sfx}"))

        raw_beats = sc.get("beats") if isinstance(sc.get("beats"), list) and sc.get("beats") else [sc]
        vo_words = vo.split()
        n_words = len(vo_words)

        # Kiểm tra chia shot bằng word_start / word_end (Director) hoặc weight (tương thích ngược)
        has_word_spans = any("word_start" in b or "word_end" in b for b in raw_beats)
        beat_durs: list[float] = []
        if has_word_spans:
            prev_end = 0
            span_ok = True
            for bi, b in enumerate(raw_beats, start=1):
                ws = b.get("word_start")
                we = b.get("word_end")
                if not isinstance(ws, int) or not isinstance(we, int):
                    errors.append(f"Scene {s_idx} Beat {bi}: Đã dùng word_start/word_end thì cả hai phải là số nguyên.")
                    span_ok = False
                    continue
                if ws != prev_end:
                    errors.append(
                        f"Scene {s_idx} Beat {bi}: word_start={ws} không nối tiếp word_end trước đó ({prev_end})."
                    )
                    span_ok = False
                if not (0 <= ws < we <= n_words):
                    errors.append(
                        f"Scene {s_idx} Beat {bi}: Khoảng từ [{ws}, {we}) ngoài phạm vi 0..{n_words}."
                    )
                    span_ok = False
                prev_end = we
            if span_ok and prev_end != n_words:
                errors.append(
                    f"Scene {s_idx}: word_end cuối ({prev_end}) chưa phủ hết {n_words} từ của voiceover_text."
                )
            # Ước lượng thời lượng mỗi beat dựa trên số âm tiết thực của đoạn từ [word_start:word_end]
            sub_syls: list[int] = []
            for b in raw_beats:
                ws = int(b.get("word_start", 0))
                we = int(b.get("word_end", n_words))
                chunk = " ".join(vo_words[max(0, ws) : min(n_words, we)])
                sub_syls.append(max(1, count_vietnamese_syllables(chunk, pron_cfg)))
            tot_sub = max(1, sum(sub_syls))
            beat_durs = [sc_dur * (ss / tot_sub) for ss in sub_syls]
        else:
            weights = [max(0.05, float(b.get("weight", 1.0))) for b in raw_beats]
            w_sum = sum(weights)
            beat_durs = [sc_dur * (w / w_sum) for w in weights]

        # Kiểm cấu trúc Hook / Overview / CTA
        if s_idx == 1:
            if role != "hook":
                errors.append("Scene 1 bắt buộc có role='hook'.")
            hook_st = str(raw_beats[0].get("shot_type") or "").strip().lower() if raw_beats else ""
            if len(raw_beats) != 1 or hook_st not in ("kinetic_text", "borderless_kinetic"):
                errors.append("Hook (Scene 1) bắt buộc gồm 1 beat kinetic_text hoặc borderless_kinetic.")
            elif hook_st == "kinetic_text":
                phs = (raw_beats[0].get("params") or {}).get("phrases") or []
                if not (1 <= len(phs) <= 2):
                    errors.append(f"Hook chỉ cho phép 1–2 màn chữ (hiện có {len(phs)}).")
                for pi, ph in enumerate(phs, start=1):
                    wc = len([w for w in str(ph.get("big") or "").split() if w])
                    if not (3 <= wc <= 6):
                        errors.append(f"Hook màn {pi} ('{ph.get('big')}') có {wc} từ (chuẩn RULES.md: 4–6 từ).")
            if strict_timing and sc_dur > HOOK_MAX_SEC + 0.30:
                errors.append(f"Hook ước tính dài {sc_dur:.2f}s > {HOOK_MAX_SEC:.1f}s (R2).")
        elif s_idx == 2:
            if role != "overview":
                errors.append("Scene 2 ngay sau Hook bắt buộc có role='overview'.")
            if not (1 <= len(raw_beats) <= 2):
                errors.append(f"Overview (Scene 2) chỉ cho phép 1–2 beat (hiện có {len(raw_beats)}).")
            else:
                ov_types = [str(b.get("shot_type") or "").strip().lower() for b in raw_beats]
                allowed_ov = (
                    "diagram_build",
                    "focus_zoom",
                    "broll",
                    "screen_rec",
                    "split_compare",
                    "stage_morph",
                    "borderless_kinetic",
                )
                if any(t not in allowed_ov for t in ov_types):
                    errors.append(
                        f"Overview (Scene 2) chứa shot_type không phù hợp ({ov_types}); chỉ dùng Hero Shot thật, stage_morph hoặc diagram_build."
                    )
            if strict_timing and not (3.5 <= sc_dur <= 7.5):
                warnings.append(f"Overview ước tính {sc_dur:.2f}s (mục tiêu chuẩn 4.0–7.0s).")
        elif s_idx == len(scenes) and role == "cta":
            if len(raw_beats) != 1:
                errors.append(f"CTA (Scene cuối) bắt buộc gộp đúng 1 beat <= {CTA_MAX_SEC:.1f}s (hiện có {len(raw_beats)} beat).")
            if strict_timing and sc_dur > CTA_MAX_SEC + 0.25:
                errors.append(f"CTA ước tính dài {sc_dur:.2f}s > {CTA_MAX_SEC:.1f}s (R2).")

        b_cursor = sc_start
        for bi, (b, b_dur) in enumerate(zip(raw_beats, beat_durs), start=1):
            st_type = str(b.get("shot_type") or "").strip().lower()
            if st_type in DEFERRED_V4_SHOT_TYPES:
                errors.append(f"S{s_idx}.{bi}: shot_type '{st_type}' đang hoãn đợt sau (CẤM CHỌN).")
            elif st_type not in ACTIVE_V4_SHOT_TYPES:
                errors.append(f"S{s_idx}.{bi}: shot_type không hợp lệ ('{st_type}').")

            b_sfx = str(b.get("sfx") or b.get("sfx_cue") or "").strip().lower()
            if b_sfx:
                if b_sfx not in VALID_SFX_NAMES:
                    errors.append(
                        f"S{s_idx}.{bi}: sfx_cue='{b_sfx}' không hợp lệ (chỉ nhận 8 nhóm V6 hoặc tên chuẩn: {', '.join(VALID_SFX_NAMES)})."
                    )
                sfx_timeline.append((b_cursor, f"S{s_idx}.{bi}:{b_sfx}"))

            b_params = b.get("params") if isinstance(b.get("params"), dict) else {}
            if role == "body" and strict_timing:
                if st_type == "stage_morph":
                    if b_dur > STAGE_MORPH_MAX_SEC + 0.50:
                        errors.append(
                            f"R2 (Tiền kiểm): Beat S{s_idx}.{bi} (stage_morph) ước tính {b_dur:.2f}s > {STAGE_MORPH_MAX_SEC:.1f}s."
                        )
                    elif b_dur < STAGE_MORPH_MIN_SEC - 0.50:
                        warnings.append(
                            f"R2: Beat S{s_idx}.{bi} (stage_morph) dài {b_dur:.2f}s (khuyến nghị {STAGE_MORPH_MIN_SEC:.0f}–{STAGE_MORPH_MAX_SEC:.0f}s liên tục)."
                        )
                    morph_events = (
                        len(b_params.get("bezier_branches") or [])
                        + len(b_params.get("pop_bubbles") or [])
                        + len(b_params.get("context_phases") or [])
                    )
                    if morph_events < 2:
                        errors.append(
                            f"R2 (Tiền kiểm): Beat S{s_idx}.{bi} (stage_morph) cần >= 2 mốc morph nội bộ "
                            "(bezier_branches / pop_bubbles / context_phases) để giữ nhịp thị giác <= 2.0s."
                        )
                elif b_dur > BODY_BEAT_MAX_SEC + 0.25:
                    errors.append(
                        f"R2 (Tiền kiểm): Beat S{s_idx}.{bi} ({st_type}) ước tính {b_dur:.2f}s > {BODY_BEAT_MAX_SEC:.1f}s. "
                        "Hãy tách thêm shot bằng word_start/word_end."
                    )

            # Kiểm tra các trường V5.2 / V6 / V6.1 tùy chọn: callout_style, icons, interaction, interaction_label, transition_in
            raw_callout_style = b.get("callout_style") if b.get("callout_style") is not None else b_params.get("callout_style")
            callout_style_val = "rect_zoom"
            if raw_callout_style is not None:
                callout_style_val = str(raw_callout_style).strip().lower()
                if callout_style_val not in VALID_CALLOUT_STYLES:
                    errors.append(
                        f"S{s_idx}.{bi}: callout_style='{raw_callout_style}' không hợp lệ "
                        f"(chỉ nhận: {', '.join(VALID_CALLOUT_STYLES)})."
                    )
            raw_icons = b.get("icons")
            if raw_icons is not None:
                if not isinstance(raw_icons, list):
                    errors.append(f"S{s_idx}.{bi}: Trường 'icons' phải là mảng tên icon trong catalog.json.")
                else:
                    for raw_ic in raw_icons:
                        ic_id = str(raw_ic or "").strip().lower()
                        if not ic_id or ic_id not in icon_catalog:
                            errors.append(
                                f"S{s_idx}.{bi}: Icon '{raw_ic}' không có trong video_studio/assets/icons/catalog.json "
                                f"(hợp lệ: {', '.join(sorted(icon_catalog))})."
                            )
                        else:
                            v5_2_icons_used.add(ic_id)

            raw_hero_icons = b_params.get("hero_icons")
            if raw_hero_icons is not None:
                if not isinstance(raw_hero_icons, list):
                    errors.append(f"S{s_idx}.{bi}: params.hero_icons phải là mảng tên icon.")
                else:
                    for raw_ic in raw_hero_icons:
                        ic_id = str(raw_ic or "").strip().lower()
                        if not ic_id or ic_id not in icon_catalog:
                            errors.append(
                                f"S{s_idx}.{bi}: hero_icons '{raw_ic}' không có trong catalog.json."
                            )
                        else:
                            v5_2_icons_used.add(ic_id)

            for n_idx, nd in enumerate(b_params.get("nodes") or [], start=1):
                if isinstance(nd, dict) and nd.get("icon") is not None:
                    ic_id = str(nd.get("icon") or "").strip().lower()
                    if not ic_id or ic_id not in icon_catalog:
                        errors.append(
                            f"S{s_idx}.{bi} node #{n_idx}: icon '{nd.get('icon')}' không có trong catalog.json."
                        )
                    else:
                        v5_2_icons_used.add(ic_id)

            raw_inter = b.get("interaction")
            if raw_inter is not None:
                if not isinstance(raw_inter, str):
                    errors.append(
                        f"S{s_idx}.{bi}: 'interaction' phải là chuỗi đơn (tối đa 1 tương tác chính/shot, cấm chồng)."
                    )
                else:
                    inter_val = raw_inter.strip().lower()
                    if inter_val not in VALID_INTERACTIONS:
                        errors.append(
                            f"S{s_idx}.{bi}: interaction='{raw_inter}' không hợp lệ "
                            f"(chỉ nhận: {', '.join(VALID_INTERACTIONS)})."
                        )
                    elif inter_val != "none":
                        v5_2_interactions_count += 1
                        if st_type not in ("focus_zoom", "broll", "screen_rec"):
                            errors.append(
                                f"S{s_idx}.{bi}: interaction='{inter_val}' chỉ hỗ trợ trên focus_zoom/broll/screen_rec "
                                f"(hiện đang đặt trên '{st_type}')."
                            )

            raw_inter_lbl = b.get("interaction_label")
            if raw_inter_lbl is not None:
                if not isinstance(raw_inter_lbl, str):
                    errors.append(f"S{s_idx}.{bi}: interaction_label phải là chuỗi ngắn.")
                elif len(raw_inter_lbl.strip()) > 48:
                    errors.append(
                        f"S{s_idx}.{bi}: interaction_label dài {len(raw_inter_lbl.strip())} ký tự (> 48), "
                        "dễ bị cắt chữ ở cỡ 36px (R4)."
                    )

            raw_trans = b.get("transition_in")
            if raw_trans is not None:
                trans_val = str(raw_trans).strip().lower()
                if trans_val not in VALID_TRANSITIONS:
                    errors.append(
                        f"S{s_idx}.{bi}: transition_in='{raw_trans}' không hợp lệ "
                        f"(chỉ nhận: {', '.join(VALID_TRANSITIONS)})."
                    )
                elif trans_val != "cut":
                    v5_2_transitions_count += 1

            # Kiểm tra trường V5.3 tùy chọn: lottie { name, position, scale }
            raw_lottie = b.get("lottie") if b.get("lottie") is not None else b_params.get("lottie")
            if raw_lottie is not None:
                if not isinstance(raw_lottie, dict):
                    errors.append(
                        f"S{s_idx}.{bi}: Trường 'lottie' phải là JSON object dạng {{name, position, scale}}."
                    )
                else:
                    l_name = str(raw_lottie.get("name") or "").strip().lower()
                    if not l_name or l_name not in lottie_catalog:
                        errors.append(
                            f"S{s_idx}.{bi}: lottie.name='{raw_lottie.get('name')}' không có trong "
                            f"video_studio/assets/lottie/catalog.json (hợp lệ: {', '.join(sorted(lottie_catalog))})."
                        )
                    else:
                        l_file = _resolve_lottie_file(l_name, lottie_catalog)
                        if not l_file or not l_file.is_file():
                            errors.append(
                                f"S{s_idx}.{bi}: Thiếu file Lottie JSON của '{l_name}' trong video_studio/assets/lottie/."
                            )
                        else:
                            try:
                                l_data = json.loads(l_file.read_text(encoding="utf-8"))
                                if not isinstance(l_data, dict) or not isinstance(l_data.get("layers"), list):
                                    errors.append(
                                        f"S{s_idx}.{bi}: File Lottie '{l_file.name}' không đúng cấu trúc Bodymovin/Lottie JSON."
                                    )
                                else:
                                    v5_3_lottie_used.add(l_name)
                            except Exception as exc:
                                errors.append(f"S{s_idx}.{bi}: File Lottie '{l_file.name}' lỗi JSON ({exc}).")

                    l_pos = str(raw_lottie.get("position") or "top_right").strip().lower()
                    if l_pos not in VALID_LOTTIE_POSITIONS:
                        errors.append(
                            f"S{s_idx}.{bi}: lottie.position='{l_pos}' không hợp lệ "
                            f"(chỉ nhận: {', '.join(VALID_LOTTIE_POSITIONS)})."
                        )

                    raw_l_scale = raw_lottie.get("scale", 1.0)
                    try:
                        l_scale = float(raw_l_scale)
                        if not (0.3 <= l_scale <= 1.6):
                            errors.append(
                                f"S{s_idx}.{bi}: lottie.scale={l_scale} ngoài vùng an toàn [0.3, 1.6] (tránh tràn lề DOM >= 40px)."
                            )
                    except (TypeError, ValueError):
                        errors.append(f"S{s_idx}.{bi}: lottie.scale phải là số thực.")

                    # Quy tắc tiết chế V5.3: tối đa 1 lớp lottie HOẶC 1 tương tác màn hình chính mỗi shot
                    inter_active = isinstance(raw_inter, str) and raw_inter.strip().lower() not in ("", "none")
                    if inter_active:
                        errors.append(
                            f"S{s_idx}.{bi}: Quy tắc tiết chế V5.3 — không chồng đồng thời 'lottie' và "
                            f"interaction='{raw_inter}' trên cùng 1 shot."
                        )

            b_img1 = _norm_img_key(str(b.get("image_file") or ""))
            b_img2 = _norm_img_key(str(b.get("image_file_2") or b_params.get("image_file_2") or ""))
            b_broll = _norm_img_key(str(b.get("broll_file") or b_params.get("broll_file") or ""))
            b_vsrc = str(b.get("visual_source") or "").strip().lower()
            b_src_type = str(b.get("source_type") or b_params.get("source_type") or "").strip().lower()

            # Cổng bản quyền YouTube: cấm youtube_clip thiếu license hợp lệ hoặc thiếu ghi nguồn trong caption
            if b_vsrc == "youtube_clip":
                if not is_valid_youtube_license(b.get("license")):
                    errors.append(
                        f"S{s_idx}.{bi}: youtube_clip thiếu license hợp lệ (CC-BY / permitted / hatakey_owned)."
                    )
                cap_txt = str(script_data.get("social_caption") or "").lower()
                if not any(k in cap_txt for k in ("nguồn", "source", "credit", "youtube.com", "youtu.be")):
                    errors.append(
                        f"S{s_idx}.{bi}: Dùng youtube_clip có license nhưng social_caption thiếu ghi nguồn rõ ràng."
                    )

            # Kiểm tra phân loại source_type của từng file tư liệu (reference_only -> CẤM; ai_generated -> không tính hình thật + BẮT BUỘC nhãn 'Minh họa')
            used_paths = [p for p in (b_img1, b_img2, b_broll) if p]
            is_ai_beat = bool(b.get("is_ai_generated")) or (b_src_type == "ai_generated")
            for up in used_paths:
                meta = asset_source_map.get(up)
                st_meta = str((meta or {}).get("source_type") or "").strip().lower()
                if st_meta == "reference_only" or "/reference_only/" in up:
                    errors.append(
                        f"S{s_idx}.{bi}: CẤM đưa tư liệu chế độ 'reference_only' ({Path(up).name}) lên video thành phẩm."
                    )
                if st_meta == "ai_generated":
                    is_ai_beat = True

            # V6 CHẶN CỨNG: Ảnh ai_generated bắt buộc có nhãn 'Minh họa' rõ ràng (không giả vật thật)
            if is_ai_beat and st_type in ("focus_zoom", "split_compare", "broll", "screen_rec"):
                ai_label_blob = " ".join(
                    str(x or "")
                    for x in (
                        b.get("ai_label"),
                        b.get("illustration_label"),
                        b_params.get("ai_label"),
                        b_params.get("illustration_label"),
                        b_params.get("badge"),
                        b_params.get("callout"),
                    )
                ).lower()
                if "minh họa" not in ai_label_blob and "minh hoa" not in ai_label_blob:
                    errors.append(
                        f"R13 (Chặn cứng): S{s_idx}.{bi} dùng ảnh ai_generated dưới lời đọc nhưng thiếu nhãn 'Minh họa' "
                        "(bắt buộc khai báo ai_label: 'Minh họa' và không dán nhãn như phần cứng thật)."
                    )

            # V6.1 CHẶN CỨNG: Ảnh chụp màn hình log/terminal chữ nhỏ trên focus_zoom (> 6 dòng hoặc < 36px)
            content_kind = str(b.get("content_kind") or b_params.get("content_kind") or "").strip().lower()
            is_log_shot = (
                bool(b.get("is_log_screenshot") or b_params.get("is_log_screenshot"))
                or content_kind in ("ui_log", "terminal", "screenshot_log", "log", "console")
            )
            if st_type == "focus_zoom" and is_log_shot:
                est_lines = b_params.get("estimated_lines")
                est_font = b_params.get("estimated_font_px")
                bad_lines = isinstance(est_lines, (int, float)) and est_lines > FOCUS_ZOOM_LOG_MAX_LINES
                bad_font = isinstance(est_font, (int, float)) and est_font < MIN_FONT_SIZE_PX
                if bad_lines or bad_font or (est_lines is None and est_font is None):
                    errors.append(
                        f"R4/R13 (Chặn cứng — owner: director): S{s_idx}.{bi} dùng focus_zoom trên ảnh chụp log/terminal "
                        f"(dòng={est_lines}, cỡ chữ={est_font}px; chuẩn tối đa {FOCUS_ZOOM_LOG_MAX_LINES} dòng ở >= {MIN_FONT_SIZE_PX}px). "
                        "Bắt buộc đổi sang scrolling_ui_card hoặc borderless_kinetic (1–3 dòng) và KHÔNG tính vào R13 hình thật."
                    )

            flat_beats.append(
                {
                    "id": f"S{s_idx}.{bi}",
                    "role": role,
                    "shot_type": st_type,
                    "callout_style": callout_style_val,
                    "est_start": b_cursor,
                    "est_dur": b_dur,
                    "image_file": b.get("image_file"),
                    "image_file_2": b.get("image_file_2") or b_params.get("image_file_2"),
                    "img_width": b.get("img_width"),
                    "img_height": b.get("img_height"),
                    "is_ai_generated": is_ai_beat,
                    "is_log_screenshot": is_log_shot,
                    "params": b_params,
                }
            )
            b_cursor += b_dur

    est_total = cursor + HATAKEY_OUTRO_DURATION_SEC
    # Tự động tính thêm 1 SFX ding của HatakeyOutro tại cursor + 0.55s
    sfx_timeline.append((cursor + 0.55, "HatakeyOutro:ding"))
    sfx_timeline.sort(key=lambda x: x[0])

    # R8: Kiểm khoảng cách SFX >= SFX_MIN_GAP_SEC (4.0s)
    max_sfx = max(1, int(math.floor(est_total / SFX_MIN_GAP_SEC)))
    if len(sfx_timeline) > max_sfx:
        errors.append(f"R8 (Tiền kiểm): Tổng SFX={len(sfx_timeline)} > {max_sfx} (gồm 1 ding của HatakeyOutro).")
    for i in range(1, len(sfx_timeline)):
        dt = sfx_timeline[i][0] - sfx_timeline[i - 1][0]
        if dt < SFX_MIN_GAP_SEC - 0.15:
            errors.append(
                f"R8 (Tiền kiểm): SFX quá sát ({sfx_timeline[i - 1][1]} @ {sfx_timeline[i - 1][0]:.2f}s -> "
                f"{sfx_timeline[i][1]} @ {sfx_timeline[i][0]:.2f}s, cách {dt:.2f}s < {SFX_MIN_GAP_SEC:.1f}s)."
            )

    # R11: Không lặp shot_type liên tiếp & >= MIN_DISTINCT_SHOT_TYPES loại shot
    shot_types = [b["shot_type"] for b in flat_beats]
    for i in range(1, len(shot_types)):
        if shot_types[i] and shot_types[i] == shot_types[i - 1]:
            errors.append(
                f"R11 (Tiền kiểm): {flat_beats[i - 1]['id']} và {flat_beats[i]['id']} trùng shot_type='{shot_types[i]}'."
            )
    distinct_types = sorted({t for t in shot_types if t})
    if len(distinct_types) < MIN_DISTINCT_SHOT_TYPES:
        errors.append(
            f"R11 (Tiền kiểm): Chỉ có {len(distinct_types)} loại shot ({distinct_types}), cần >= {MIN_DISTINCT_SHOT_TYPES}."
        )

    # R7: <= MAX_COUNTER_CARDS counter_card
    kpi_cnt = sum(1 for t in shot_types if t == "counter_card")
    if kpi_cnt > MAX_COUNTER_CARDS:
        errors.append(f"R7 (Tiền kiểm): Có {kpi_cnt} counter_card (tối đa {MAX_COUNTER_CARDS}).")

    # R12: <= MAX_DIAGRAM_BUILDS diagram_build & ảnh <= MAX_IMAGE_REPEATS_DEFAULT lần + đổi focus_box (IoU < FOCUS_BOX_MAX_IOU)
    dg_cnt = sum(1 for t in shot_types if t == "diagram_build")
    if dg_cnt > MAX_DIAGRAM_BUILDS:
        errors.append(f"R12 (Tiền kiểm): Có {dg_cnt} diagram_build (tối đa {MAX_DIAGRAM_BUILDS}).")

    img_uses: dict[str, list[dict[str, Any]]] = {}
    for b in flat_beats:
        st = b["shot_type"]
        params = b["params"]
        if st == "focus_zoom":
            ik = _norm_img_key(str(b.get("image_file") or ""))
            fb = params.get("focus_box")
            if not ik:
                errors.append(f"{b['id']} (focus_zoom): Thiếu image_file.")
            if not (isinstance(fb, list) and len(fb) == 4):
                errors.append(f"R4 (Tiền kiểm): {b['id']} (focus_zoom) thiếu focus_box [x,y,w,h].")
            else:
                fb_vals = [float(v) for v in fb]
                img_uses.setdefault(ik, []).append({"id": b["id"], "mode": "focus_zoom", "box": fb_vals})
                # V6 CHẶN CỨNG: magnifier_loupe yêu cầu vùng crop gốc >= 400px cả rộng và cao
                if b.get("callout_style") == "magnifier_loupe":
                    dims = _resolve_image_dimensions(b, params)
                    if dims is None:
                        errors.append(
                            f"R4 (Chặn cứng): {b['id']} dùng magnifier_loupe nhưng không đọc được kích thước ảnh gốc "
                            f"để xác minh vùng crop >= {MIN_LOUPE_CROP_PX}px; hãy đổi sang callout_pin hoặc radar_ring."
                        )
                    else:
                        crop_w = dims[0] * max(0.0, fb_vals[2])
                        crop_h = dims[1] * max(0.0, fb_vals[3])
                        if crop_w < MIN_LOUPE_CROP_PX or crop_h < MIN_LOUPE_CROP_PX:
                            errors.append(
                                f"R4 (Chặn cứng): {b['id']} dùng magnifier_loupe nhưng vùng crop gốc chỉ "
                                f"{crop_w:.0f}x{crop_h:.0f}px (< {MIN_LOUPE_CROP_PX}px trên ảnh {dims[0]}x{dims[1]}px). "
                                "Buộc chuyển sang callout_pin hoặc radar_ring để không bị phóng nhòe."
                            )
        elif st == "split_compare":
            k1 = _norm_img_key(str(b.get("image_file") or ""))
            k2 = _norm_img_key(str(b.get("image_file_2") or ""))
            if not k1 or not k2:
                errors.append(f"{b['id']} (split_compare): Thiếu image_file hoặc image_file_2.")
            for kk in {x for x in (k1, k2) if x}:
                img_uses.setdefault(kk, []).append({"id": b["id"], "mode": "split_compare", "box": None})

    for ik, uses in img_uses.items():
        short_n = Path(ik).name
        if len(uses) > MAX_IMAGE_REPEATS_DEFAULT:
            errors.append(
                f"R12 (Tiền kiểm): Ảnh '{short_n}' lặp {len(uses)} lần ({[u['id'] for u in uses]}), tối đa {MAX_IMAGE_REPEATS_DEFAULT}."
            )
        elif len(uses) == 2 and uses[0]["mode"] == "focus_zoom" and uses[1]["mode"] == "focus_zoom":
            iou = _focus_box_iou(uses[0]["box"], uses[1]["box"])
            if iou >= FOCUS_BOX_MAX_IOU:
                errors.append(
                    f"R12 (Tiền kiểm): Ảnh '{short_n}' dùng 2 focus_zoom ({uses[0]['id']}, {uses[1]['id']}) "
                    f"trùng vùng IoU={iou:.2f} >= {FOCUS_BOX_MAX_IOU:.2f}."
                )

    # R9 & R13 (V6.1: CẤM tính ai_generated, scrolling_ui_card, borderless_kinetic, stage_morph thuần vector và ảnh chụp log chữ nhỏ vào hình thật!)
    def _is_real_visual_beat(beat_obj: dict[str, Any]) -> bool:
        if beat_obj.get("is_ai_generated", False) or beat_obj.get("is_log_screenshot", False):
            return False
        st_t = beat_obj["shot_type"]
        if st_t in ("focus_zoom", "split_compare", "broll", "screen_rec"):
            return True
        return False

    est_real = sum(b["est_dur"] for b in flat_beats if _is_real_visual_beat(b))
    est_ai = sum(b["est_dur"] for b in flat_beats if b.get("is_ai_generated", False))
    est_text = sum(
        b["est_dur"]
        for b in flat_beats
        if b["shot_type"] == "kinetic_text"
        or (
            b["shot_type"] == "borderless_kinetic"
            and not isinstance((b.get("params") or {}).get("pinned_context_card"), dict)
        )
    )
    est_real_pct = round(100.0 * est_real / max(0.1, est_total), 1)
    est_ai_pct = round(100.0 * est_ai / max(0.1, est_total), 1)
    est_text_pct = round(100.0 * est_text / max(0.1, est_total), 1)

    # V6 CHẶN CỨNG 1: Chế độ đại chúng (mặc định 'mass_appeal'): tối đa MAX_MAIN_IDEAS_MASS ý chính & MAX_TECH_TERMS_MASS thuật ngữ chuyên môn
    audience_mode = str(
        script_data.get("audience_mode")
        or ((story_data or {}).get("audience_mode"))
        or "mass_appeal"
    ).strip().lower()
    body_scenes = [sc for sc in scenes if str(sc.get("role") or "body").strip().lower() == "body"]
    declared_ideas = (
        script_data.get("main_ideas")
        or (story_data or {}).get("main_ideas")
        or script_data.get("key_points")
        or (story_data or {}).get("key_points")
    )
    idea_count = len(declared_ideas) if isinstance(declared_ideas, list) and declared_ideas else len(body_scenes)
    all_vo_text = " ".join(str(sc.get("voiceover_text") or "") for sc in scenes)
    declared_terms = script_data.get("technical_terms") or (story_data or {}).get("technical_terms") or []
    detected_tech_terms = _detect_specialist_terms(all_vo_text, declared_terms if isinstance(declared_terms, list) else [])

    if audience_mode != "deep_tech":
        if idea_count > MAX_MAIN_IDEAS_MASS:
            errors.append(
                f"R2 (Chặn cứng — Đại chúng): Kịch bản có {idea_count} ý chính (> {MAX_MAIN_IDEAS_MASS} ý tối đa theo RULES.md). "
                f"Hãy gọt bớt chi tiết râu ria xuống tối đa {MAX_MAIN_IDEAS_MASS} ý chính."
            )
        if len(body_scenes) > MAX_MAIN_IDEAS_MASS and idea_count <= MAX_MAIN_IDEAS_MASS:
            errors.append(
                f"R2 (Chặn cứng — Đại chúng): Có {len(body_scenes)} scene thân bài (> {MAX_MAIN_IDEAS_MASS} ý chính tối đa)."
            )
        if len(detected_tech_terms) > MAX_TECH_TERMS_MASS:
            errors.append(
                f"R2 (Chặn cứng — Đại chúng): Phát hiện {len(detected_tech_terms)} thuật ngữ chuyên môn "
                f"({', '.join(detected_tech_terms[:8])}) > {MAX_TECH_TERMS_MASS} tối đa theo RULES.md."
            )

    # V6 CHẶN CỨNG 2: Tiền tệ / đơn vị lạ (xu, cent, $, USD, mil, oz...) bắt buộc kèm quy đổi VNĐ/đơn vị quen thuộc
    for s_idx, sc in enumerate(scenes, start=1):
        sc_vo = str(sc.get("voiceover_text") or "")
        # Kiểm tra thêm tiêu đề Hook trên màn hình
        sc_extra = ""
        if s_idx == 1:
            for b in (sc.get("beats") or [sc]):
                for ph in ((b.get("params") or {}).get("phrases") or []):
                    sc_extra += f" {ph.get('big', '')} {ph.get('sub', '')}"
        combined_txt = f"{sc_vo} {sc_extra}"
        cur_matches = _FOREIGN_CURRENCY_RE.findall(combined_txt)
        unit_matches = _FOREIGN_UNIT_RE.findall(combined_txt)
        unconverted = cur_matches + unit_matches
        if unconverted and not _VN_CONVERSION_CUE_RE.search(sc_vo):
            errors.append(
                f"R2 (Chặn cứng): Scene {s_idx} còn tiền tệ/đơn vị chưa quy đổi sang chuẩn người Việt dễ hình dung "
                f"({', '.join(dict.fromkeys(m.strip() for m in unconverted))})."
            )

    # V6 CHẶN CỨNG 3: Bắt buộc có ảnh thật / footage thật (không phải ai_generated) xuất hiện TRƯỚC giây HERO_REAL_VISUAL_BEFORE_SEC
    first_real_start = next(
        (
            float(b.get("est_start", 0.0))
            for b in flat_beats
            if _is_real_visual_beat(b)
        ),
        None,
    )
    if first_real_start is None:
        errors.append(
            "R2/R13 (Chặn cứng): Không có bất kỳ ảnh thật / footage thật nào (real_images / hatakey_build / clips_licensed) "
            "trong kịch bản (không được tính ảnh ai_generated, scrolling_ui_card hay ảnh log chữ nhỏ)."
        )
    elif first_real_start >= HERO_REAL_VISUAL_BEFORE_SEC:
        errors.append(
            f"R2 (Chặn cứng): Ảnh thật / footage thật đầu tiên xuất hiện ở {first_real_start:.2f}s (>= {HERO_REAL_VISUAL_BEFORE_SEC:.1f}s). "
            f"Bắt buộc đưa Hero Shot thật xuất hiện trước giây {HERO_REAL_VISUAL_BEFORE_SEC:.1f} theo RULES.md."
        )

    # Cảnh báo lặp callout_style trên 2 shot focus_zoom liên tiếp (V6 chọn theo mục đích)
    fz_beats = [b for b in flat_beats if b["shot_type"] == "focus_zoom"]
    for fi in range(1, len(fz_beats)):
        c_prev = fz_beats[fi - 1].get("callout_style")
        c_cur = fz_beats[fi].get("callout_style")
        if c_prev and c_cur and c_prev == c_cur and c_cur == "rect_zoom":
            warnings.append(
                f"Callout (V6): {fz_beats[fi - 1]['id']} và {fz_beats[fi]['id']} cùng dùng rect_zoom; "
                "nên chọn callout_pin / magnifier_loupe / full_bleed_pan / radar_ring đúng mục đích."
            )

    if strict_timing and not (PREFLIGHT_MIN_SEC <= est_total <= PREFLIGHT_MAX_SEC):
        errors.append(
            f"R9 (Tiền kiểm): Thời lượng ước tính {est_total:.1f}s ({total_syllables} âm tiết / {SYLLABLES_PER_SEC} syl/s) "
            "lệch khỏi vùng chuẩn 45–55s."
        )
    if est_real_pct < REAL_VISUAL_MIN_PCT:
        ai_hint = f" (đã loại trừ {est_ai_pct:.1f}% tư liệu ai_generated)" if est_ai_pct > 0 else ""
        errors.append(
            f"R13 (Tiền kiểm): Tỷ lệ hình thật ước tính {est_real_pct:.1f}% < {REAL_VISUAL_MIN_PCT:.1f}%{ai_hint}."
        )
    if est_text_pct > PURE_TEXT_MAX_PCT:
        errors.append(
            f"R13 (Tiền kiểm): Tỷ lệ thẻ chữ thuần ước tính {est_text_pct:.1f}% > {PURE_TEXT_MAX_PCT:.1f}%."
        )

    stats = {
        "audience_mode": audience_mode,
        "idea_count": idea_count,
        "technical_terms_detected": detected_tech_terms,
        "first_real_visual_sec": round(first_real_start, 2) if first_real_start is not None else None,
        "scene_count": len(scenes),
        "beat_count": len(flat_beats),
        "total_syllables": total_syllables,
        "syllables_per_sec": SYLLABLES_PER_SEC,
        "est_speech_sec": round(total_speech_est, 2),
        "est_total_sec": round(est_total, 2),
        "est_real_pct": est_real_pct,
        "est_text_pct": est_text_pct,
        "diagram_build_count": dg_cnt,
        "counter_card_count": kpi_cnt,
        "max_image_repeats": max((len(v) for v in img_uses.values()), default=0),
        "distinct_shot_types": distinct_types,
        "callout_styles_used": sorted({str(b.get("callout_style") or "") for b in fz_beats if b.get("callout_style")}),
        "v5_2_icons_used": sorted(v5_2_icons_used),
        "v5_2_interactions_count": v5_2_interactions_count,
        "v5_2_transitions_count": v5_2_transitions_count,
        "v5_3_lottie_used": sorted(v5_3_lottie_used),
    }
    return {"pass": len(errors) == 0, "errors": errors, "warnings": warnings, "stats": stats}


def main() -> int:
    parser = argparse.ArgumentParser(description="Hatakey Video Studio V5 — Tiền kiểm Shot List")
    parser.add_argument("--json", required=True, dest="json_path", help="Đường dẫn video_script.json")
    parser.add_argument(
        "--story",
        default=None,
        dest="story_path",
        help="Đường dẫn story_script.json để đối chiếu voiceover_text (mặc định tự tìm cùng thư mục)",
    )
    args = parser.parse_args()

    jp = Path(args.json_path)
    if not jp.is_file():
        print(f"[LỖI] Không tìm thấy file: {jp}", file=sys.stderr)
        return 1

    script_data = json.loads(jp.read_text(encoding="utf-8"))
    story_data: dict[str, Any] | None = None
    sp = Path(args.story_path) if args.story_path else (jp.parent / "story_script.json")
    if sp.is_file():
        story_data = json.loads(sp.read_text(encoding="utf-8"))

    res = validate_v5_shot_list(script_data, story_data=story_data)
    st = res["stats"]
    print(f"Shot List     : {jp.resolve()}")
    if st:
        print(
            f"Uoc luong     : {st['est_total_sec']:.2f}s ({st['total_syllables']} am tiet @ {st['syllables_per_sec']} syl/s + 2.5s Outro)"
        )
        print(
            f"Cau truc      : {st['scene_count']} scene, {st['beat_count']} beat | "
            f"hinh that={st['est_real_pct']}%, the chu={st['est_text_pct']}%"
        )
        print(
            f"Chong lap R12 : max_anh={st['max_image_repeats']}, diagram_build={st['diagram_build_count']}, "
            f"counter_card={st['counter_card_count']}, loai={','.join(st['distinct_shot_types'])}"
        )
    for w in res["warnings"]:
        print(f"  [CANH BAO] {w}")
    if res["pass"]:
        print("VALIDATE_SHOT_LIST: PASS")
        return 0
    print("VALIDATE_SHOT_LIST: FAIL")
    for err in res["errors"]:
        print(f"  [LOI] {err}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
