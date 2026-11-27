"""Module tổng hợp giọng đọc TTS V2 cho Hatakey Video Studio.

Tính năng:
- Hỗ trợ TTS_PROVIDER=edge|elevenlabs|vbee (đọc từ .env, mặc định edge-tts).
- Tự động chuẩn hóa phát âm Anh–Việt và số + đơn vị từ video_studio/pronunciation.json,
  đồng thời giữ bảng ánh xạ 1 token phụ đề <-> N token TTS để karaoke không bị lệch.
- Nhánh ElevenLabs dùng model mặc định eleven_flash_v2_5 qua endpoint /with-timestamps
  (hỗ trợ tiếng Việt; cấm dùng eleven_multilingual_v2).
- Cache TTS theo sha256(provider, voice, rate, pitch, tts_text, voiceover_text) trong audio/cache/,
  kèm cờ --force và lệnh nghe thử nhanh --say "<câu test>" xuất 1 file .mp3 lẻ.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

try:
    from video_studio.ffmpeg_tools import configure_stdio, find_ffmpeg, run_subprocess
except ImportError:
    from ffmpeg_tools import configure_stdio, find_ffmpeg, run_subprocess

configure_stdio()

REPO_ROOT = Path(__file__).resolve().parent.parent
VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
DEFAULT_PRONUNCIATION_PATH = VIDEO_STUDIO_DIR / "pronunciation.json"
load_dotenv(REPO_ROOT / ".env", encoding="utf-8")

_VI_DIGITS = [
    "không",
    "một",
    "hai",
    "ba",
    "bốn",
    "năm",
    "sáu",
    "bảy",
    "tám",
    "chín",
]


class TTSNetworkError(RuntimeError):
    """Lỗi kết nối mạng khi gọi dịch vụ TTS."""


def get_wav_duration(wav_path: Path) -> float:
    """Đo chính xác thời lượng file WAV (giây) từ số mẫu PCM."""
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate()
        return frames / float(rate) if rate > 0 else 0.0


def create_silent_wav(
    wav_path: Path,
    duration_sec: float,
    sample_rate: int = 48000,
) -> float:
    """Tạo file WAV 48kHz mono PCM16 câm với độ dài chính xác theo số mẫu."""
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    num_samples = max(1, round(duration_sec * sample_rate))
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * num_samples)
    return num_samples / float(sample_rate)


def concat_wavs_with_gaps(
    entries: list[tuple[Path, float]],
    out_wav: Path,
    sample_rate: int = 48000,
) -> float:
    """Nối toàn bộ các file WAV 48kHz mono và khoảng nghỉ (gap) thành 1 file WAV liền mạch."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    total_samples = 0
    with wave.open(str(out_wav), "wb") as out_wf:
        out_wf.setnchannels(1)
        out_wf.setsampwidth(2)
        out_wf.setframerate(sample_rate)
        for wav_path, gap_sec in entries:
            with wave.open(str(wav_path), "rb") as in_wf:
                if (
                    in_wf.getnchannels() != 1
                    or in_wf.getsampwidth() != 2
                    or in_wf.getframerate() != sample_rate
                ):
                    raise ValueError(
                        f"File WAV không đúng chuẩn 48kHz mono PCM16: {wav_path}"
                    )
                frames = in_wf.readframes(in_wf.getnframes())
                out_wf.writeframes(frames)
                total_samples += in_wf.getnframes()
            gap_samples = round(gap_sec * sample_rate)
            if gap_samples > 0:
                out_wf.writeframes(b"\x00\x00" * gap_samples)
                total_samples += gap_samples
    return total_samples / float(sample_rate)


# ==============================================================================
# CHUẨN HÓA SỐ + ĐƠN VỊ & TỪ ĐIỂN PHÁT ÂM + ÁNH XẠ KARAOKE 1 <-> N
# ==============================================================================


def _vi_int_under_1000(n: int, full_hundred: bool = False) -> str:
    """Đọc số nguyên 0..999 sang tiếng Việt tự nhiên (không dấu gạch nối)."""
    if n < 0 or n >= 1000:
        return str(n)
    hundreds = n // 100
    tens = (n % 100) // 10
    ones = n % 10
    parts: list[str] = []

    if hundreds > 0 or full_hundred:
        parts.append(f"{_VI_DIGITS[hundreds]} trăm")
        if tens == 0 and ones > 0:
            parts.append("lẻ")

    if tens > 1:
        parts.append(f"{_VI_DIGITS[tens]} mươi")
        if ones == 1:
            parts.append("mốt")
        elif ones == 4:
            parts.append("tư")
        elif ones == 5:
            parts.append("lăm")
        elif ones > 0:
            parts.append(_VI_DIGITS[ones])
    elif tens == 1:
        parts.append("mười")
        if ones == 5:
            parts.append("lăm")
        elif ones > 0:
            parts.append(_VI_DIGITS[ones])
    else:
        if ones > 0 or (hundreds == 0 and not full_hundred):
            parts.append(_VI_DIGITS[ones])

    return " ".join(parts)


def number_to_vietnamese(num_str: str) -> str:
    """Quy đổi số nguyên hoặc thập phân (vd '0.2', '60', '3.3') sang tiếng Việt."""
    raw = num_str.strip().replace(",", ".")
    if not re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return raw

    if "." in raw:
        int_part, dec_part = raw.split(".", 1)
        int_words = number_to_vietnamese(int_part)
        # Đọc phần thập phân: 1–2 chữ số không bắt đầu bằng 0 đọc tự nhiên, ngược lại đọc từng số
        if len(dec_part) == 1:
            dec_words = _VI_DIGITS[int(dec_part)]
        elif len(dec_part) == 2 and not dec_part.startswith("0"):
            dec_words = _vi_int_under_1000(int(dec_part))
        else:
            dec_words = " ".join(_VI_DIGITS[int(ch)] for ch in dec_part)
        return f"{int_words} phẩy {dec_words}"

    val = int(raw)
    if val < 1000:
        return _vi_int_under_1000(val, full_hundred=False)
    if val < 1_000_000:
        thousands = val // 1000
        rem = val % 1000
        t_words = f"{_vi_int_under_1000(thousands)} nghìn"
        if rem == 0:
            return t_words
        return f"{t_words} {_vi_int_under_1000(rem, full_hundred=True)}"
    return " ".join(_VI_DIGITS[int(ch)] for ch in raw)


def load_pronunciation_dict(
    path: Path = DEFAULT_PRONUNCIATION_PATH,
) -> dict[str, Any]:
    """Đọc tệp từ điển phát âm video_studio/pronunciation.json (UTF-8)."""
    if not path.is_file():
        return {"case_sensitive_terms": {}, "units": {}, "chip_code_guard": {}}
    return json.loads(path.read_text(encoding="utf-8"))


# Bộ bảo vệ mã chip họ CH (chỉ chạy trên tts_text, có ranh giới từ, phân biệt hoa thường -> không dính 'CHỜ FLASH')
CH_CHIP_CODE_RE = re.compile(r"\bCH\d+[A-Z0-9]*\b")

# V6: Nhận diện cụm viết tắt in hoa ASCII (GPU, USB, CDC, PCB, AI, USB-C, CH570...) để chèn phẩy nghỉ nhẹ trên tts_text
_ACRONYM_CORE_RE = re.compile(r"^(?=[A-Z0-9-]*[A-Z]{2})[A-Z0-9]+(?:-[A-Z0-9]+)*$")
_ACRONYM_PAUSE_SENTINEL = "\u2060"


def _is_uppercase_acronym_token(token: str) -> bool:
    """Trả về True nếu token là cụm viết tắt in hoa ASCII (không khớp chữ in hoa tiếng Việt có dấu như CHỜ)."""
    core = str(token or "").strip().strip(".,!?;:…()[]{}\"'“”‘’")
    if len(core) < 2:
        return False
    if not core.isascii():
        return False
    return bool(_ACRONYM_CORE_RE.fullmatch(core))


def insert_acronym_pauses(text: str, use_sentinel: bool = False) -> str:
    """Chèn dấu phẩy nghỉ nhẹ giữa bất kỳ 2 cụm viết tắt in hoa nào đứng liền nhau (chỉ chạy trên tts_text).

    Ví dụ: 'GPU USB' -> 'GPU, USB'; 'USB CDC' -> 'USB, CDC'; 'PCB AI' -> 'PCB, AI'.
    Không sửa phụ đề hiển thị; khi use_sentinel=True gắn kèm sentinel để giữ display token nguyên gốc.
    """
    if not text:
        return text
    tokens = text.split()
    if len(tokens) < 2:
        return text
    out: list[str] = []
    suffix = f",{_ACRONYM_PAUSE_SENTINEL}" if use_sentinel else ","
    for i, tok in enumerate(tokens):
        if i + 1 < len(tokens):
            cur_has_pause = bool(re.search(r"[,;:—–.!?…]$", tok))
            nxt_starts_punct = bool(re.match(r"^[,;:—–.!?…]", tokens[i + 1]))
            if (
                not cur_has_pause
                and not nxt_starts_punct
                and _is_uppercase_acronym_token(tok)
                and _is_uppercase_acronym_token(tokens[i + 1])
            ):
                out.append(f"{tok}{suffix}")
                continue
        out.append(tok)
    return " ".join(out)


def _expand_ch_chip_code(match: re.Match[str], pron_cfg: dict[str, Any] | None = None) -> str:
    """Tách đọc mã chip CHxxx (vd CH570 -> 'Cê Hát 5 7 0') dựa trên dữ liệu trong pronunciation.json."""
    code = match.group(0)
    guard_cfg = (pron_cfg or {}).get("chip_code_guard") or {}
    prefix = str(guard_cfg.get("ch_prefix_spoken") or "Cê Hát").strip()
    letter_map: dict[str, str] = dict(guard_cfg.get("letter_readings") or {})
    rest = code[2:]
    pieces: list[str] = [prefix]
    for ch in rest:
        if ch.isdigit():
            pieces.append(ch)
        else:
            pieces.append(str(letter_map.get(ch.upper(), ch)))
    return " ".join(pieces)


def apply_pronunciation_guard(
    tts_text: str,
    pronunciation_cfg: dict[str, Any] | None = None,
) -> str:
    """Bộ bảo vệ phát âm pronunciation_guard (CHỈ chạy trên tts_text, KHÔNG chạm phụ đề hiển thị).

    - Chèn dấu phẩy nghỉ nhẹ giữa 2 cụm viết tắt in hoa đứng liền nhau (GPU USB -> GPU, USB; USB CDC -> USB, CDC).
    - Dùng regex ranh giới từ \\bCH\\d+[A-Z0-9]*\\b để tách đọc mã chip (CH570 -> Cê Hát 5 7 0),
      tuyệt đối không chạm chữ in hoa tiếng Việt như 'CHỜ FLASH' và không để TTS đọc thành 'cộng hòa 570'.
    """
    if not tts_text:
        return tts_text
    cfg = pronunciation_cfg if pronunciation_cfg is not None else load_pronunciation_dict()
    paused = insert_acronym_pauses(tts_text, use_sentinel=False)
    return CH_CHIP_CODE_RE.sub(lambda m: _expand_ch_chip_code(m, cfg), paused)


def _split_spoken_words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", text.strip()) if w]


def build_tts_text_and_alignment(
    voiceover_text: str,
    pronunciation_cfg: dict[str, Any] | None = None,
    tts_override: str | None = None,
    pronunciation_overrides: dict[str, str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Sinh tts_text từ voiceover_text + pronunciation.json + pronunciation_guard và ánh xạ 1 <-> N."""
    clean_vo = re.sub(r"\s+", " ", voiceover_text.strip())
    if not clean_vo:
        return "", []

    cfg = pronunciation_cfg if pronunciation_cfg is not None else load_pronunciation_dict()

    # Nếu scene có tts_override thủ công: vẫn áp pronunciation_guard trên tts_text và ánh xạ tỷ lệ
    if tts_override and tts_override.strip():
        override_clean = apply_pronunciation_guard(
            re.sub(r"\s+", " ", tts_override.strip()), cfg
        )
        display_words = _split_spoken_words(clean_vo)
        tts_words = _split_spoken_words(override_clean)
        n_disp = len(display_words)
        n_tts = len(tts_words)
        token_map: list[dict[str, Any]] = []
        for idx, dw in enumerate(display_words):
            st = int(round(idx * n_tts / max(1, n_disp)))
            en = int(round((idx + 1) * n_tts / max(1, n_disp)))
            en = max(st + 1, min(n_tts, en)) if n_tts > 0 else st
            token_map.append(
                {
                    "display": dw,
                    "spoken": " ".join(tts_words[st:en]) if n_tts > 0 else dw,
                    "tts_start_idx": st,
                    "tts_end_idx": en,
                }
            )
        return override_clean, token_map

    terms: dict[str, str] = dict(cfg.get("case_sensitive_terms") or {})
    if isinstance(pronunciation_overrides, dict):
        for k, v in pronunciation_overrides.items():
            ks, vs = str(k or "").strip(), str(v or "").strip()
            if ks and vs:
                terms[ks] = vs
    units: dict[str, str] = dict(cfg.get("units") or {})

    # Sắp xếp thuật ngữ dài trước để khớp 'Altium Designer', 'USB-C' trước 'Altium', 'USB'
    sorted_terms = sorted(terms.keys(), key=len, reverse=True)
    sorted_units = sorted(units.keys(), key=len, reverse=True)

    # Pattern 1: Kích thước + đơn vị (vd: 60x45mm, 60×45mm)
    unit_alt = "|".join(re.escape(u) for u in sorted_units) if sorted_units else ""
    dim_unit_re = (
        re.compile(
            rf"(?<![\wÀ-ỹ-])(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*({unit_alt})(?![\wÀ-ỹ-])"
        )
        if unit_alt
        else None
    )
    # Pattern 2: Số + đơn vị (vd: 0.2mm, 3.3V, 100kHz, 50%)
    num_unit_re = (
        re.compile(rf"(?<![\wÀ-ỹ-])(\d+(?:[.,]\d+)?)\s*({unit_alt})(?![\wÀ-ỹ-])")
        if unit_alt
        else None
    )
    # Pattern 3: Thuật ngữ phân biệt hoa thường — KHÔNG cắt ngang từ có dấu gạch nối (USB-C, Wi-Fi, CH-570)
    term_patterns: list[tuple[re.Pattern[str], str]] = []
    for term in sorted_terms:
        spoken = str(terms[term]).strip()
        if not spoken:
            continue
        pat = re.compile(rf"(?<![\wÀ-ỹ-]){re.escape(term)}(?![\wÀ-ỹ-])")
        term_patterns.append((pat, spoken))

    # V6: Chèn dấu phẩy nghỉ nhẹ có sentinel giữa 2 cụm viết tắt in hoa liền nhau (chỉ áp trên tts_text, display giữ nguyên)
    scan_vo = insert_acronym_pauses(clean_vo, use_sentinel=True)
    _SYNTH_COMMA = f",{_ACRONYM_PAUSE_SENTINEL}"

    def _clean_disp(raw_tok: str) -> str:
        return raw_tok.replace(_SYNTH_COMMA, "").replace(_ACRONYM_PAUSE_SENTINEL, "")

    def _clean_spoken(raw_tok: str) -> str:
        return raw_tok.replace(_SYNTH_COMMA, ",").replace(_ACRONYM_PAUSE_SENTINEL, "")

    # Quét trái -> phải để tạo danh sách token hiển thị + phần đọc tương ứng
    pos = 0
    length = len(scan_vo)
    token_map = []
    tts_word_cursor = 0
    tts_chunks: list[str] = []

    while pos < length:
        if scan_vo[pos].isspace():
            pos += 1
            continue

        matched = False

        # Ưu tiên 1: Số x Số + đơn vị (vd 60x45mm)
        if dim_unit_re is not None:
            m = dim_unit_re.match(scan_vo, pos)
            if m:
                n1, n2, unit = m.group(1), m.group(2), m.group(3)
                end_pos = m.end()
                # Gắn kèm dấu câu dính liền ngay sau (vd dấu phẩy/chấm)
                punct = ""
                while end_pos < length and scan_vo[end_pos] in f".,!?;:…)]}}{_ACRONYM_PAUSE_SENTINEL}":
                    punct += scan_vo[end_pos]
                    end_pos += 1
                disp = _clean_disp(scan_vo[pos:end_pos])
                spoken_core = (
                    f"{number_to_vietnamese(n1)} nhân "
                    f"{number_to_vietnamese(n2)} {units[unit]}"
                )
                spoken_full = _clean_spoken(f"{spoken_core}{punct}")
                spoken_words = _split_spoken_words(spoken_core)
                token_map.append(
                    {
                        "display": disp,
                        "spoken": spoken_full,
                        "tts_start_idx": tts_word_cursor,
                        "tts_end_idx": tts_word_cursor + len(spoken_words),
                    }
                )
                tts_word_cursor += len(spoken_words)
                tts_chunks.append(spoken_full)
                pos = end_pos
                matched = True

        # Ưu tiên 2: Số + đơn vị (vd 0.2mm -> "không phẩy hai mi li mét")
        if not matched and num_unit_re is not None:
            m = num_unit_re.match(scan_vo, pos)
            if m:
                n1, unit = m.group(1), m.group(2)
                end_pos = m.end()
                punct = ""
                while end_pos < length and scan_vo[end_pos] in f".,!?;:…)]}}{_ACRONYM_PAUSE_SENTINEL}":
                    punct += scan_vo[end_pos]
                    end_pos += 1
                disp = _clean_disp(scan_vo[pos:end_pos])
                spoken_core = f"{number_to_vietnamese(n1)} {units[unit]}"
                spoken_full = _clean_spoken(f"{spoken_core}{punct}")
                spoken_words = _split_spoken_words(spoken_core)
                token_map.append(
                    {
                        "display": disp,
                        "spoken": spoken_full,
                        "tts_start_idx": tts_word_cursor,
                        "tts_end_idx": tts_word_cursor + len(spoken_words),
                    }
                )
                tts_word_cursor += len(spoken_words)
                tts_chunks.append(spoken_full)
                pos = end_pos
                matched = True

        # Ưu tiên 3: Thuật ngữ trong pronunciation.json (phân biệt hoa thường, khớp ranh giới từ)
        if not matched:
            for pat, spoken_val in term_patterns:
                m = pat.match(scan_vo, pos)
                if m:
                    end_pos = m.end()
                    punct = ""
                    while end_pos < length and scan_vo[end_pos] in f".,!?;:…)]}}{_ACRONYM_PAUSE_SENTINEL}":
                        punct += scan_vo[end_pos]
                        end_pos += 1
                    disp = _clean_disp(scan_vo[pos:end_pos])
                    spoken_full = _clean_spoken(f"{spoken_val}{punct}")
                    spoken_words = _split_spoken_words(spoken_val)
                    token_map.append(
                        {
                            "display": disp,
                            "spoken": spoken_full,
                            "tts_start_idx": tts_word_cursor,
                            "tts_end_idx": tts_word_cursor + len(spoken_words),
                        }
                    )
                    tts_word_cursor += len(spoken_words)
                    tts_chunks.append(spoken_full)
                    pos = end_pos
                    matched = True
                    break

        # Mặc định: lấy 1 token thông thường đến khoảng trắng kế tiếp + áp pronunciation_guard (CH\d+...)
        if not matched:
            next_ws = pos
            while next_ws < length and not scan_vo[next_ws].isspace():
                next_ws += 1
            raw_tok = scan_vo[pos:next_ws]
            disp = _clean_disp(raw_tok)
            guarded = apply_pronunciation_guard(_clean_spoken(raw_tok), cfg)
            spoken_words = _split_spoken_words(guarded)
            token_map.append(
                {
                    "display": disp,
                    "spoken": guarded,
                    "tts_start_idx": tts_word_cursor,
                    "tts_end_idx": tts_word_cursor + max(1, len(spoken_words)),
                }
            )
            tts_word_cursor += max(1, len(spoken_words))
            tts_chunks.append(guarded)
            pos = next_ws

    tts_text = re.sub(r"\s+", " ", " ".join(tts_chunks)).strip()
    return tts_text, token_map


def _count_syllables(token: str) -> float:
    """Ước lượng trọng số âm tiết của một từ (hỗ trợ tiếng Việt và thuật ngữ tiếng Anh)."""
    clean = re.sub(r"[^\wÀ-ỹ]", "", token, flags=re.UNICODE)
    if not clean:
        return 0.5
    if re.search(r"[À-ỹ]", clean):
        base = 1.0
    else:
        if clean.isupper() and len(clean) <= 5:
            base = float(len(clean)) * 0.85
        else:
            groups = re.findall(r"[aeiouyAEIOUY]+", clean)
            base = float(max(1, len(groups)))
    if re.search(r"[.!?…;]$", token):
        base += 0.8
    elif re.search(r"[,:—–-]$", token):
        base += 0.4
    return base


def estimate_boundaries_by_syllables(
    text: str,
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Chia thời lượng âm thanh theo tỷ lệ số âm tiết khi provider không trả mốc thời gian."""
    tokens = [tok for tok in re.split(r"\s+", text.strip()) if tok]
    if not tokens or duration_sec <= 0:
        return []
    weights = [_count_syllables(tok) for tok in tokens]
    total_weight = sum(weights) or float(len(tokens))
    boundaries: list[dict[str, Any]] = []
    cursor = 0.0
    for tok, weight in zip(tokens, weights):
        dur = duration_sec * (weight / total_weight)
        start = cursor
        end = min(duration_sec, start + dur)
        boundaries.append(
            {
                "text": tok,
                "start": round(start, 4),
                "end": round(end, 4),
                "duration": round(max(0.0, end - start), 4),
                "type": "EstimatedSyllable",
            }
        )
        cursor = end
    if boundaries:
        boundaries[-1]["end"] = round(duration_sec, 4)
        boundaries[-1]["duration"] = round(
            max(0.0, boundaries[-1]["end"] - boundaries[-1]["start"]), 4
        )
    return boundaries


def _flatten_tts_boundaries_to_words(
    tts_boundaries: list[dict[str, Any]],
    tts_text: str,
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Đảm bảo danh sách mốc từ TTS ở cấp độ từng từ đơn."""
    if not tts_boundaries:
        return estimate_boundaries_by_syllables(tts_text, duration_sec)
    words: list[dict[str, Any]] = []
    for item in tts_boundaries:
        txt = str(item.get("text") or "").strip()
        if not txt:
            continue
        st = float(item.get("start", 0.0))
        en = float(item.get("end", st + float(item.get("duration", 0.0))))
        if en < st:
            en = st
        toks = _split_spoken_words(txt)
        if len(toks) == 1:
            words.append({"text": toks[0], "start": st, "end": en})
        else:
            sub = estimate_boundaries_by_syllables(txt, max(0.05, en - st))
            for s in sub:
                words.append(
                    {
                        "text": s["text"],
                        "start": st + float(s["start"]),
                        "end": st + float(s["end"]),
                    }
                )
    return words or estimate_boundaries_by_syllables(tts_text, duration_sec)


def align_tts_boundaries_to_display(
    tts_boundaries: list[dict[str, Any]],
    token_map: list[dict[str, Any]],
    tts_text: str,
    duration_sec: float,
) -> list[dict[str, Any]]:
    """Ánh xạ mốc thời gian từ TTS (N từ đọc) về từng token hiển thị gốc (1 cụm phụ đề).

    Ví dụ: 'CH32V005' -> 'xê hát ba hai vê không không năm' (8 từ TTS)
    sẽ lấy start của từ 'xê' và end của từ 'năm' để karaoke highlight trọn vẹn cụm CH32V005.
    """
    if not token_map:
        return []
    tts_words = _flatten_tts_boundaries_to_words(tts_boundaries, tts_text, duration_sec)
    total_expected = max(1, token_map[-1]["tts_end_idx"])
    n_actual = len(tts_words)

    if n_actual == 0:
        return estimate_boundaries_by_syllables(
            " ".join(m["display"] for m in token_map), duration_sec
        )

    aligned: list[dict[str, Any]] = []
    for entry in token_map:
        exp_st = int(entry["tts_start_idx"])
        exp_en = int(entry["tts_end_idx"])
        if n_actual == total_expected:
            act_st = max(0, min(n_actual - 1, exp_st))
            act_en = max(act_st + 1, min(n_actual, exp_en))
        else:
            # Khi TTS gộp/tách 1–2 dấu câu, quy đổi đơn điệu theo tỷ lệ vị trí từ
            act_st = int(round(exp_st * n_actual / float(total_expected)))
            act_en = int(round(exp_en * n_actual / float(total_expected)))
            act_st = max(0, min(n_actual - 1, act_st))
            act_en = max(act_st + 1, min(n_actual, act_en))

        st_sec = float(tts_words[act_st]["start"])
        en_sec = float(tts_words[act_en - 1]["end"])
        if aligned and st_sec < aligned[-1]["end"]:
            st_sec = aligned[-1]["end"]
        en_sec = max(st_sec + 0.04, min(duration_sec, en_sec))
        aligned.append(
            {
                "text": entry["display"],
                "spoken": entry["spoken"],
                "start": round(st_sec, 4),
                "end": round(en_sec, 4),
                "duration": round(max(0.0, en_sec - st_sec), 4),
                "type": "AlignedDisplayToken",
            }
        )
    return aligned


# ==============================================================================
# CHUYỂN ĐỔI ÂM THANH & TỔNG HỢP TTS (EDGE / ELEVENLABS FLASH V2.5 / VBEE)
# ==============================================================================


def _convert_audio_to_wav_48k_mono(
    src_audio: Path,
    dst_wav: Path,
    sample_rate: int = 48000,
) -> None:
    """Chuyển đổi âm thanh nguồn (MP3 24kHz, v.v.) sang WAV 48kHz mono PCM16 bằng FFmpeg."""
    ffmpeg = find_ffmpeg()
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    proc = run_subprocess(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_audio),
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(dst_wav),
        ],
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"FFmpeg chuyển đổi sang WAV 48kHz mono thất bại: {proc.stderr.strip()}"
        )


def _convert_wav_to_mp3(src_wav: Path, dst_mp3: Path, bitrate: str = "192k") -> None:
    """Xuất file MP3 lẻ để nghe thử nhanh với cờ --say."""
    ffmpeg = find_ffmpeg()
    dst_mp3.parent.mkdir(parents=True, exist_ok=True)
    proc = run_subprocess(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_wav),
            "-c:a",
            "libmp3lame",
            "-b:a",
            bitrate,
            "-ar",
            "48000",
            str(dst_mp3),
        ],
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"FFmpeg xuất MP3 thất bại: {proc.stderr.strip()}")


def compute_cache_key(
    provider: str,
    voice: str,
    rate: str,
    pitch: str,
    tts_text: str,
    voiceover_text: str = "",
) -> str:
    """Tính khóa cache sha256(provider, voice, rate, pitch, tts_text, voiceover_text)."""
    payload = json.dumps(
        [provider, voice, rate, pitch, tts_text, voiceover_text],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _edge_stream_to_mp3(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    mp3_path: Path,
    boundary_mode: str = "WordBoundary",
) -> list[dict[str, Any]]:
    """Gọi edge-tts async để lưu MP3 và thu mốc thời gian WordBoundary/SentenceBoundary."""
    import edge_tts

    communicate = edge_tts.Communicate(
        text=text,
        voice=voice,
        rate=rate,
        pitch=pitch,
        boundary=boundary_mode,
        connect_timeout=8,
        receive_timeout=15,
    )
    boundaries: list[dict[str, Any]] = []
    audio_bytes = 0
    with open(mp3_path, "wb") as f_mp3:
        async for chunk in communicate.stream():
            ctype = chunk.get("type")
            if ctype == "audio":
                data = chunk.get("data", b"")
                if data:
                    f_mp3.write(data)
                    audio_bytes += len(data)
            elif ctype in ("WordBoundary", "SentenceBoundary"):
                offset_100ns = int(chunk.get("offset", 0))
                dur_100ns = int(chunk.get("duration", 0))
                start_sec = offset_100ns / 10_000_000.0
                dur_sec = dur_100ns / 10_000_000.0
                boundaries.append(
                    {
                        "text": str(chunk.get("text", "")).strip(),
                        "start": round(start_sec, 4),
                        "end": round(start_sec + dur_sec, 4),
                        "duration": round(dur_sec, 4),
                        "type": ctype,
                    }
                )
    if audio_bytes == 0:
        raise TTSNetworkError("Edge-TTS không trả về dữ liệu âm thanh.")
    return boundaries


def _check_edge_connectivity(
    host: str = "speech.platform.bing.com",
    port: int = 443,
    timeout: float = 5.0,
) -> None:
    """Kiểm tra nhanh kết nối tới Edge-TTS trong daemon thread để không treo DNS trên Windows."""
    result: dict[str, Any] = {"ok": False, "error": None}

    def _probe() -> None:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                result["ok"] = True
        except Exception as exc:
            result["error"] = exc

    t = threading.Thread(target=_probe, daemon=True)
    t.start()
    t.join(timeout=timeout)
    if t.is_alive():
        raise TTSNetworkError(f"Quá thời gian kiểm tra kết nối mạng tới {host}:{port}")
    if not result["ok"]:
        raise TTSNetworkError(
            f"Không thể kết nối mạng tới {host}:{port}: {result['error']}"
        )


def synthesize_edge(
    text: str,
    out_wav: Path,
    voice: str = "vi-VN-NamMinhNeural",
    rate: str = "+0%",
    pitch: str = "+0Hz",
    sample_rate: int = 48000,
    max_retries: int = 12,
) -> tuple[float, list[dict[str, Any]]]:
    """Tổng hợp giọng nói bằng Edge-TTS (MP3 24kHz -> WAV 48kHz mono + mốc boundary)."""
    try:
        import edge_tts  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "Chưa cài đặt edge-tts trong môi trường Python. Chạy: pip install edge-tts"
        ) from exc

    _check_edge_connectivity(timeout=5.0)

    network_hints = (
        "connect",
        "dns",
        "gaierror",
        "clienterror",
        "timeout",
        "socket",
        "network",
        "ssl",
        "http",
        "noaudio",
        "cannot connect",
        "getaddrinfo",
    )

    with tempfile.TemporaryDirectory(prefix="hatakey_edge_") as tmpdir:
        mp3_path = Path(tmpdir) / "edge_raw.mp3"
        boundaries: list[dict[str, Any]] = []
        last_exc: Exception | None = None

        for attempt in range(1, max(1, max_retries) + 1):
            try:
                boundaries = asyncio.run(
                    asyncio.wait_for(
                        _edge_stream_to_mp3(
                            text=text,
                            voice=voice,
                            rate=rate,
                            pitch=pitch,
                            mp3_path=mp3_path,
                            boundary_mode="WordBoundary",
                        ),
                        timeout=25.0,
                    )
                )
                last_exc = None
                break
            except TTSNetworkError as exc:
                last_exc = exc
            except (asyncio.TimeoutError, TimeoutError) as exc:
                last_exc = TTSNetworkError(f"Edge-TTS quá thời gian kết nối mạng: {exc}")
            except Exception as exc:
                err_name = type(exc).__name__.lower()
                err_msg = str(exc).lower()
                if any(h in err_name or h in err_msg for h in network_hints):
                    last_exc = TTSNetworkError(f"Edge-TTS lỗi mạng: {exc}")
                else:
                    raise

            if attempt < max_retries:
                time.sleep(min(2.5, 0.7 + 0.25 * attempt))

        if last_exc is not None:
            raise last_exc

        _convert_audio_to_wav_48k_mono(mp3_path, out_wav, sample_rate=sample_rate)

    duration_sec = get_wav_duration(out_wav)
    valid_boundaries = [b for b in boundaries if b.get("text")]
    if not valid_boundaries:
        valid_boundaries = estimate_boundaries_by_syllables(text, duration_sec)
    return duration_sec, valid_boundaries


def _alignment_to_word_boundaries(alignment: dict[str, Any]) -> list[dict[str, Any]]:
    """Quy đổi mảng alignment theo ký tự (ElevenLabs /with-timestamps) sang mốc từng từ."""
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    ends = alignment.get("character_end_times_seconds") or []
    if not (len(chars) == len(starts) == len(ends) and chars):
        return []
    words: list[dict[str, Any]] = []
    cur_chars: list[str] = []
    cur_start: float | None = None
    cur_end: float = 0.0
    for ch, st, en in zip(chars, starts, ends):
        if str(ch).isspace():
            if cur_chars and cur_start is not None:
                words.append(
                    {
                        "text": "".join(cur_chars),
                        "start": round(cur_start, 4),
                        "end": round(cur_end, 4),
                        "duration": round(max(0.0, cur_end - cur_start), 4),
                        "type": "WordBoundary",
                    }
                )
                cur_chars = []
                cur_start = None
        else:
            if cur_start is None:
                cur_start = float(st)
            cur_chars.append(str(ch))
            cur_end = float(en)
    if cur_chars and cur_start is not None:
        words.append(
            {
                "text": "".join(cur_chars),
                "start": round(cur_start, 4),
                "end": round(cur_end, 4),
                "duration": round(max(0.0, cur_end - cur_start), 4),
                "type": "WordBoundary",
            }
        )
    return words


def synthesize_elevenlabs(
    text: str,
    out_wav: Path,
    voice_id: str | None = None,
    model_id: str | None = None,
    sample_rate: int = 48000,
) -> tuple[float, list[dict[str, Any]]]:
    """Tích hợp ElevenLabs TTS API qua endpoint /with-timestamps (mặc định eleven_flash_v2_5 hỗ trợ tiếng Việt)."""
    import requests

    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    resolved_voice = (voice_id or os.environ.get("ELEVENLABS_VOICE_ID", "")).strip()
    resolved_model = (
        model_id or os.environ.get("ELEVENLABS_MODEL_ID", "eleven_flash_v2_5")
    ).strip() or "eleven_flash_v2_5"

    if resolved_model == "eleven_multilingual_v2":
        raise ValueError(
            "Model 'eleven_multilingual_v2' không hỗ trợ tiếng Việt. "
            "Hãy đặt ELEVENLABS_MODEL_ID=eleven_flash_v2_5 hoặc eleven_v3 trong .env."
        )
    if not api_key:
        raise ValueError("Thiếu ELEVENLABS_API_KEY trong file .env.")
    if not resolved_voice or resolved_voice == "default":
        raise ValueError("Thiếu ELEVENLABS_VOICE_ID trong file .env.")

    url = (
        f"https://api.elevenlabs.io/v1/text-to-speech/"
        f"{resolved_voice}/with-timestamps"
    )
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    params = {
        "output_format": os.environ.get("ELEVENLABS_OUTPUT_FORMAT", "mp3_44100_128"),
    }
    payload: dict[str, Any] = {
        "text": text,
        "model_id": resolved_model,
        "voice_settings": {
            "stability": float(os.environ.get("ELEVENLABS_STABILITY", "0.5")),
            "similarity_boost": float(os.environ.get("ELEVENLABS_SIMILARITY", "0.75")),
        },
    }
    # Chỉ định language_code='vi' cho Flash v2.5 để khóa phát âm tiếng Việt chuẩn
    if resolved_model in ("eleven_flash_v2_5", "eleven_turbo_v2_5"):
        payload["language_code"] = "vi"

    try:
        resp = requests.post(
            url, headers=headers, params=params, json=payload, timeout=60
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        raise TTSNetworkError(f"ElevenLabs lỗi gọi API /with-timestamps: {exc}") from exc

    audio_b64 = data.get("audio_base64")
    if not audio_b64:
        raise RuntimeError("ElevenLabs không trả về audio_base64.")

    with tempfile.TemporaryDirectory(prefix="hatakey_el_") as tmpdir:
        mp3_path = Path(tmpdir) / "elevenlabs.mp3"
        mp3_path.write_bytes(base64.b64decode(audio_b64))
        _convert_audio_to_wav_48k_mono(mp3_path, out_wav, sample_rate=sample_rate)

    duration_sec = get_wav_duration(out_wav)
    alignment = data.get("normalized_alignment") or data.get("alignment") or {}
    boundaries = _alignment_to_word_boundaries(alignment)
    if not boundaries:
        boundaries = estimate_boundaries_by_syllables(text, duration_sec)
    return duration_sec, boundaries


def synthesize_vbee(
    text: str,
    out_wav: Path,
    voice_code: str | None = None,
    sample_rate: int = 48000,
    poll_interval_sec: float = 1.5,
    max_wait_sec: float = 120.0,
) -> tuple[float, list[dict[str, Any]]]:
    """Khung tích hợp Vbee TTS API bất đồng bộ (tạo tác vụ -> vòng lặp poll -> tải audio)."""
    import requests

    api_token = os.environ.get("VBEE_API_TOKEN", "").strip()
    app_id = os.environ.get("VBEE_APP_ID", "").strip()
    resolved_voice = (
        voice_code
        or os.environ.get("VBEE_VOICE_CODE", "hn_male_manhdung_news_48k-fhg")
    ).strip()
    endpoint = os.environ.get("VBEE_API_URL", "https://vbee.vn/api/v1/tts").rstrip("/")

    if not api_token or not app_id:
        raise ValueError("Thiếu VBEE_API_TOKEN hoặc VBEE_APP_ID trong file .env.")

    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    create_payload = {
        "app_id": app_id,
        "response_type": "indirect",
        "input_text": text,
        "voice_code": resolved_voice,
        "audio_type": "wav",
        "bitrate": 128,
        "speed_rate": "1.0",
    }

    try:
        create_resp = requests.post(
            endpoint, headers=headers, json=create_payload, timeout=30
        )
        create_resp.raise_for_status()
        create_data = create_resp.json()
    except requests.RequestException as exc:
        raise TTSNetworkError(f"Vbee lỗi khởi tạo tác vụ TTS: {exc}") from exc

    result_obj = create_data.get("result") or create_data
    request_id = result_obj.get("request_id")
    if not request_id:
        raise RuntimeError(f"Vbee không trả về request_id: {create_data}")

    deadline = time.monotonic() + max_wait_sec
    audio_link: str | None = None
    poll_url = f"{endpoint}/{request_id}"

    while time.monotonic() < deadline:
        try:
            poll_resp = requests.get(poll_url, headers=headers, timeout=20)
            poll_resp.raise_for_status()
            poll_data = poll_resp.json()
        except requests.RequestException as exc:
            raise TTSNetworkError(f"Vbee lỗi khi poll trạng thái: {exc}") from exc

        poll_res = poll_data.get("result") or poll_data
        status = str(poll_res.get("status", "")).upper()
        if status == "SUCCESS":
            audio_link = poll_res.get("audio_link")
            break
        if status in ("FAILURE", "FAILED", "ERROR"):
            raise RuntimeError(f"Vbee tổng hợp thất bại: {poll_data}")
        time.sleep(poll_interval_sec)

    if not audio_link:
        raise TimeoutError(
            f"Vbee quá thời gian chờ ({max_wait_sec}s) cho request_id={request_id}"
        )

    with tempfile.TemporaryDirectory(prefix="hatakey_vbee_") as tmpdir:
        raw_audio = Path(tmpdir) / "vbee_raw.audio"
        try:
            dl_resp = requests.get(audio_link, timeout=60)
            dl_resp.raise_for_status()
            raw_audio.write_bytes(dl_resp.content)
        except requests.RequestException as exc:
            raise TTSNetworkError(f"Vbee lỗi tải file âm thanh: {exc}") from exc
        _convert_audio_to_wav_48k_mono(raw_audio, out_wav, sample_rate=sample_rate)

    duration_sec = get_wav_duration(out_wav)
    boundaries = estimate_boundaries_by_syllables(text, duration_sec)
    return duration_sec, boundaries


def synthesize_recorded(
    text: str,
    out_wav: Path,
    recorded_audio_path: Path,
    sample_rate: int = 48000,
) -> tuple[float, list[dict[str, Any]]]:
    """Chuẩn hóa giọng thu thật của kỹ sư Hatakey (voice_recorded.wav/.mp3) và chạy forced alignment.

    Ưu tiên:
      1. whisperx (nếu đã cài) -> word_timestamps chính xác từng từ.
      2. faster-whisper (nếu đã cài) -> word_timestamps chính xác từng từ.
      3. Fallback ước lượng mốc theo trọng số âm tiết kèm thông báo hướng dẫn cài đặt.
    """
    if not recorded_audio_path.is_file():
        raise FileNotFoundError(
            f"tts_provider='recorded': Không tìm thấy file giọng thu thật '{recorded_audio_path}'. "
            "Hãy đặt file voice_recorded.wav/.mp3 và khai báo trong recorded_audio / config.json."
        )
    _convert_audio_to_wav_48k_mono(recorded_audio_path, out_wav, sample_rate=sample_rate)
    duration_sec = get_wav_duration(out_wav)
    boundaries: list[dict[str, Any]] = []
    aligner_used = "fallback_syllable"

    # 1. Thử whisperx nếu đã cài đặt
    try:
        import whisperx  # type: ignore

        device = "cpu"
        model = whisperx.load_model("small", device, compute_type="int8", language="vi")
        audio_arr = whisperx.load_audio(str(out_wav))
        result = model.transcribe(audio_arr, batch_size=4, language="vi")
        model_a, metadata = whisperx.load_align_model(language_code="vi", device=device)
        aligned = whisperx.align(result["segments"], model_a, metadata, audio_arr, device)
        for seg in aligned.get("segments") or []:
            for w in seg.get("words") or []:
                word_txt = str(w.get("word") or "").strip()
                if word_txt and w.get("start") is not None and w.get("end") is not None:
                    st, en = float(w["start"]), float(w["end"])
                    boundaries.append(
                        {"text": word_txt, "start": st, "end": max(st + 0.04, en), "duration": max(0.04, en - st)}
                    )
        if boundaries:
            aligner_used = "whisperx"
    except ImportError:
        pass
    except Exception as exc:
        print(f"[CẢNH BÁO] whisperx forced alignment thất bại ({exc}) -> thử faster-whisper.", file=sys.stderr)

    # 2. Thử faster-whisper nếu chưa có mốc từ
    if not boundaries:
        try:
            from faster_whisper import WhisperModel  # type: ignore

            fw_model = WhisperModel("small", device="cpu", compute_type="int8")
            segments, _info = fw_model.transcribe(str(out_wav), language="vi", word_timestamps=True)
            for seg in segments:
                for w in getattr(seg, "words", None) or []:
                    word_txt = str(getattr(w, "word", "") or "").strip()
                    if word_txt:
                        st = float(getattr(w, "start", 0.0))
                        en = max(st + 0.04, float(getattr(w, "end", st + 0.08)))
                        boundaries.append(
                            {"text": word_txt, "start": st, "end": en, "duration": en - st}
                        )
            if boundaries:
                aligner_used = "faster-whisper"
        except ImportError:
            pass
        except Exception as exc:
            print(f"[CẢNH BÁO] faster-whisper forced alignment thất bại ({exc}) -> dùng fallback mốc đoạn.", file=sys.stderr)

    # 3. Fallback mốc đoạn theo âm tiết rõ ràng kèm thông báo hướng dẫn cài đặt
    if not boundaries:
        print(
            "[THÔNG BÁO] tts_provider='recorded': Chưa cài faster-whisper hoặc whisperx -> "
            "đang dùng fallback mốc từ theo tỷ lệ âm tiết. Để forced alignment chuẩn từng từ, chạy: "
            "pip install faster-whisper",
            file=sys.stderr,
        )
        boundaries = estimate_boundaries_by_syllables(text, duration_sec)

    print(
        f"[recorded-tts] File='{recorded_audio_path.name}' ({duration_sec:.2f}s), aligner={aligner_used}, tokens={len(boundaries)}",
        file=sys.stderr,
    )
    return duration_sec, boundaries


def resolve_tts_settings(
    config: dict[str, Any],
    provider_override: str | None = None,
) -> tuple[str, str, str, str]:
    """Đọc cấu hình TTS từ .env (ưu tiên) và fallback về config.json."""
    provider = (
        provider_override
        or os.environ.get("TTS_PROVIDER", "").strip()
        or str(config.get("tts_provider", "edge")).strip()
        or "edge"
    ).lower()

    if provider == "edge":
        voice = (
            os.environ.get("EDGE_VOICE", "").strip()
            or str(config.get("edge_voice", "vi-VN-NamMinhNeural"))
        )
        rate = (
            os.environ.get("EDGE_RATE", "").strip()
            or str(config.get("edge_rate", "+0%"))
        )
        pitch = (
            os.environ.get("EDGE_PITCH", "").strip()
            or str(config.get("edge_pitch", "+0Hz"))
        )
    elif provider == "elevenlabs":
        voice = os.environ.get("ELEVENLABS_VOICE_ID", "").strip() or "default"
        rate = (
            os.environ.get("ELEVENLABS_MODEL_ID", "").strip()
            or str(config.get("elevenlabs_model_id", "eleven_flash_v2_5"))
        )
        pitch = "+0Hz"
    elif provider == "vbee":
        voice = os.environ.get(
            "VBEE_VOICE_CODE", "hn_male_manhdung_news_48k-fhg"
        ).strip()
        rate = "1.0"
        pitch = "+0Hz"
    elif provider == "recorded":
        voice = (
            os.environ.get("RECORDED_AUDIO_PATH", "").strip()
            or str(config.get("recorded_audio_path", "")).strip()
            or "voice_recorded.wav"
        )
        rate = "1.0"
        pitch = "+0Hz"
    else:
        raise ValueError(
            f"TTS_PROVIDER không hợp lệ: '{provider}'. Chỉ hỗ trợ: edge | elevenlabs | vbee | recorded."
        )
    return provider, voice, rate, pitch


def synthesize_text(
    text: str,
    cache_dir: Path,
    config: dict[str, Any],
    force: bool = False,
    provider_override: str | None = None,
    pronunciation_cfg: dict[str, Any] | None = None,
    tts_override: str | None = None,
    pronunciation_overrides: dict[str, str] | None = None,
    recorded_audio_path: str | Path | None = None,
) -> dict[str, Any]:
    """Tổng hợp giọng đọc có cache SHA-256 + tự động áp dụng pronunciation.json, pronunciation_guard & ánh xạ karaoke 1 <-> N."""
    clean_vo = text.strip()
    if not clean_vo:
        raise ValueError("voiceover_text không được để trống.")

    pron_cfg = (
        pronunciation_cfg
        if pronunciation_cfg is not None
        else load_pronunciation_dict()
    )
    tts_text, token_map = build_tts_text_and_alignment(
        voiceover_text=clean_vo,
        pronunciation_cfg=pron_cfg,
        tts_override=tts_override,
        pronunciation_overrides=pronunciation_overrides,
    )

    provider, voice, rate, pitch = resolve_tts_settings(
        config=config, provider_override=provider_override
    )
    if provider == "recorded" and recorded_audio_path:
        voice = str(recorded_audio_path)
    sample_rate = int(config.get("audio", {}).get("sample_rate", 48000))
    cache_key = compute_cache_key(
        provider=provider,
        voice=voice,
        rate=rate,
        pitch=pitch,
        tts_text=tts_text,
        voiceover_text=clean_vo,
    )

    cache_dir.mkdir(parents=True, exist_ok=True)
    wav_path = cache_dir / f"{cache_key}.wav"
    meta_path = cache_dir / f"{cache_key}.json"

    if not force and wav_path.is_file() and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        duration_sec = get_wav_duration(wav_path)
        raw_tts_bounds = meta.get("tts_boundaries") or meta.get("boundaries") or []
        aligned_bounds = meta.get("aligned_boundaries") or align_tts_boundaries_to_display(
            tts_boundaries=raw_tts_bounds,
            token_map=token_map,
            tts_text=tts_text,
            duration_sec=duration_sec,
        )
        return {
            "wav_path": wav_path,
            "duration_sec": duration_sec,
            "boundaries": aligned_bounds,
            "tts_boundaries": raw_tts_bounds,
            "tts_text": tts_text,
            "token_map": token_map,
            "cache_key": cache_key,
            "cached": True,
            "provider": provider,
        }

    if provider == "edge":
        duration_sec, raw_tts_bounds = synthesize_edge(
            text=tts_text,
            out_wav=wav_path,
            voice=voice,
            rate=rate,
            pitch=pitch,
            sample_rate=sample_rate,
        )
    elif provider == "elevenlabs":
        duration_sec, raw_tts_bounds = synthesize_elevenlabs(
            text=tts_text,
            out_wav=wav_path,
            voice_id=voice,
            model_id=rate,
            sample_rate=sample_rate,
        )
    elif provider == "vbee":
        duration_sec, raw_tts_bounds = synthesize_vbee(
            text=tts_text,
            out_wav=wav_path,
            voice_code=voice,
            sample_rate=sample_rate,
        )
    elif provider == "recorded":
        rec_p = Path(voice)
        if not rec_p.is_absolute():
            rec_p = REPO_ROOT / rec_p
        duration_sec, raw_tts_bounds = synthesize_recorded(
            text=clean_vo,
            out_wav=wav_path,
            recorded_audio_path=rec_p,
            sample_rate=sample_rate,
        )
    else:
        raise ValueError(f"Không hỗ trợ TTS_PROVIDER: {provider}")

    aligned_bounds = align_tts_boundaries_to_display(
        tts_boundaries=raw_tts_bounds,
        token_map=token_map,
        tts_text=tts_text,
        duration_sec=duration_sec,
    )

    meta_obj = {
        "provider": provider,
        "voice": voice,
        "rate": rate,
        "pitch": pitch,
        "voiceover_text": clean_vo,
        "tts_text": tts_text,
        "cache_key": cache_key,
        "duration_sec": duration_sec,
        "token_map": token_map,
        "tts_boundaries": raw_tts_bounds,
        "aligned_boundaries": aligned_bounds,
        "boundaries": aligned_bounds,
    }
    meta_path.write_text(
        json.dumps(meta_obj, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "wav_path": wav_path,
        "duration_sec": duration_sec,
        "boundaries": aligned_bounds,
        "tts_boundaries": raw_tts_bounds,
        "tts_text": tts_text,
        "token_map": token_map,
        "cache_key": cache_key,
        "cached": False,
        "provider": provider,
    }


def _load_default_config() -> dict[str, Any]:
    cfg_path = VIDEO_STUDIO_DIR / "config.json"
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Hatakey TTS Engine V2 CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--text", help="Văn bản tiếng Việt cần tổng hợp ra WAV cache")
    group.add_argument(
        "--say",
        help="Nghe thử nhanh 1 câu qua pronunciation.json và xuất ra 1 file .mp3 lẻ",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Đường dẫn file .mp3 đầu ra khi dùng --say (mặc định: video_studio/output/_say_preview/say_preview.mp3)",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(VIDEO_STUDIO_DIR / "output" / "_tts_test" / "audio" / "cache"),
        help="Thư mục lưu cache WAV và mốc thời gian",
    )
    parser.add_argument(
        "--provider",
        choices=["edge", "elevenlabs", "vbee", "recorded"],
        default=None,
        help="Ghi đè TTS_PROVIDER",
    )
    parser.add_argument(
        "--recorded-audio",
        default=None,
        help="Đường dẫn file giọng thu thật (.wav/.mp3) khi dùng --provider recorded",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Bỏ qua cache và tạo lại file TTS",
    )
    args = parser.parse_args()

    cfg = _load_default_config()
    pron_cfg = load_pronunciation_dict()

    if args.say:
        preview_dir = VIDEO_STUDIO_DIR / "output" / "_say_preview"
        cache_dir = preview_dir / "cache"
        out_mp3 = Path(args.out) if args.out else (preview_dir / "say_preview.mp3")
        res = synthesize_text(
            text=args.say,
            cache_dir=cache_dir,
            config=cfg,
            force=args.force,
            provider_override=args.provider,
            pronunciation_cfg=pron_cfg,
            recorded_audio_path=args.recorded_audio,
        )
        _convert_wav_to_mp3(Path(res["wav_path"]), out_mp3)
        print(f"Van ban goc : {args.say}")
        print(f"Van ban TTS : {res['tts_text']}")
        print(f"Thoi luong  : {res['duration_sec']:.2f}s ({len(res['boundaries'])} token hien thi)")
        print("Anh xa karaoke:")
        for b in res["boundaries"]:
            if b.get("spoken") and b["spoken"] != b["text"]:
                print(
                    f"  - '{b['text']}' -> '{b['spoken']}' "
                    f"[{b['start']:.2f}s - {b['end']:.2f}s]"
                )
        print(f"File MP3    : {out_mp3.resolve()}")
        return 0

    result = synthesize_text(
        text=args.text,
        cache_dir=Path(args.cache_dir),
        config=cfg,
        force=args.force,
        provider_override=args.provider,
        pronunciation_cfg=pron_cfg,
        recorded_audio_path=args.recorded_audio,
    )
    print(
        json.dumps(
            {
                "wav_path": str(result["wav_path"]),
                "tts_text": result["tts_text"],
                "duration_sec": round(result["duration_sec"], 3),
                "boundary_count": len(result["boundaries"]),
                "cached": result["cached"],
                "provider": result["provider"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
