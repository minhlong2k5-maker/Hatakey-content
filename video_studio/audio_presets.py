"""Quản lý kho BGM (KHÔNG tự sinh nhạc bằng code) & 8 nhóm SFX CC0 cho Hatakey Video Studio V6.

Quy chuẩn V6 (video_studio/RULES.md):
- KHÔNG tổng hợp nhạc nền BGM bằng code (tránh âm thanh synth rẻ tiền).
- 4 mood chính thức khai báo tại video_studio/assets/bgm/catalog.json:
  tech_pulse, lab_groove, editorial_clean, tension_build.
  Nếu thiếu file nhạc miễn phí bản quyền thật -> giữ slot trống ('status': 'empty') và báo rõ để người dùng thả file vào.
- 8 nhóm SFX CC0 khai báo tại video_studio/assets/sfx/catalog.json:
  data_blip, ui_click_crisp, whoosh_tech, wipe_digital, pop_soft, counter_tick, reveal_chime, outro_ding.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
ASSETS_DIR = VIDEO_STUDIO_DIR / "assets"
BGM_DIR = ASSETS_DIR / "bgm"
SFX_DIR = ASSETS_DIR / "sfx"
BGM_CATALOG_PATH = BGM_DIR / "catalog.json"
SFX_CATALOG_PATH = SFX_DIR / "catalog.json"

V6_BGM_MOODS = ("tech_pulse", "lab_groove", "editorial_clean", "tension_build")
LEGACY_BGM_PRESETS = ("default", "editorial_light", "tech_clean", "minimal_pulse", "none")
VALID_BGM_PRESETS = (*V6_BGM_MOODS, *LEGACY_BGM_PRESETS)

V6_SFX_GROUPS = (
    "data_blip",
    "ui_click_crisp",
    "whoosh_tech",
    "wipe_digital",
    "pop_soft",
    "counter_tick",
    "reveal_chime",
    "outro_ding",
)
LEGACY_SFX_NAMES = ("whoosh", "pop", "ding", "tick", "chime")
VALID_SFX_NAMES = (*V6_SFX_GROUPS, *LEGACY_SFX_NAMES)

DEFAULT_CALLOUT_TO_SFX = {
    "callout_pin": "data_blip",
    "magnifier_loupe": "ui_click_crisp",
    "full_bleed_pan": "whoosh_tech",
    "radar_ring": "data_blip",
    "rect_zoom": "ui_click_crisp",
    "split_compare": "wipe_digital",
    "diagram_build": "reveal_chime",
    "counter_card": "counter_tick",
    "transition": "whoosh_tech",
    "outro": "outro_ding",
}


def load_bgm_catalog(catalog_path: Path = BGM_CATALOG_PATH) -> dict[str, Any]:
    """Đọc video_studio/assets/bgm/catalog.json và tự đồng bộ trạng thái slot dựa trên file có thật trên đĩa."""
    if catalog_path.is_file():
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
    else:
        data = {"schema_version": "6.0", "moods": {}}
    moods = data.get("moods")
    if not isinstance(moods, dict):
        moods = {}
        data["moods"] = moods

    for mood in V6_BGM_MOODS:
        entry = moods.get(mood) if isinstance(moods.get(mood), dict) else {}
        declared = str(entry.get("file") or "").strip()
        resolved_file: str | None = None
        if declared and (BGM_DIR / declared).is_file():
            resolved_file = declared
        else:
            for ext in (".mp3", ".wav", ".m4a", ".ogg"):
                cand = BGM_DIR / f"{mood}{ext}"
                if cand.is_file():
                    resolved_file = cand.name
                    break
        entry["file"] = resolved_file
        entry["status"] = "ready" if resolved_file else "empty"
        moods[mood] = entry
    return data


def get_bgm_slot_status(catalog_path: Path = BGM_CATALOG_PATH) -> dict[str, dict[str, Any]]:
    """Trả về trạng thái 4 mood slot BGM (ready | empty) để báo cáo rõ slot nào cần thả file nhạc thật."""
    cat = load_bgm_catalog(catalog_path)
    return {m: dict((cat.get("moods") or {}).get(m) or {"file": None, "status": "empty"}) for m in V6_BGM_MOODS}


def load_sfx_catalog(catalog_path: Path = SFX_CATALOG_PATH) -> dict[str, Any]:
    """Đọc danh mục 8 nhóm SFX CC0 từ video_studio/assets/sfx/catalog.json."""
    if catalog_path.is_file():
        return json.loads(catalog_path.read_text(encoding="utf-8"))
    return {"schema_version": "6.0", "callout_to_sfx": dict(DEFAULT_CALLOUT_TO_SFX), "groups": {}}


def map_callout_to_sfx(callout_style: str, sfx_catalog: dict[str, Any] | None = None) -> str:
    """Ánh xạ kiểu callout/shot sang đúng nhóm SFX CC0 chuẩn V6."""
    cat = sfx_catalog if sfx_catalog is not None else load_sfx_catalog()
    mapping = cat.get("callout_to_sfx") or DEFAULT_CALLOUT_TO_SFX
    key = str(callout_style or "").strip().lower()
    return str(mapping.get(key) or DEFAULT_CALLOUT_TO_SFX.get(key) or "whoosh_tech")


def resolve_sfx_path(sfx_name: str, sfx_dir: Path = SFX_DIR) -> tuple[Path | None, float]:
    """Giải đường dẫn file SFX (.wav/.mp3) và mức âm lượng mặc định (dB) cho cả 8 nhóm V6 & tên cũ."""
    name = str(sfx_name or "").strip().lower()
    if not name:
        return None, -19.0

    cat = load_sfx_catalog()
    groups = cat.get("groups") or {}
    if name in groups and isinstance(groups[name], dict):
        g = groups[name]
        vol_db = float(g.get("volume_db", -19.0))
        for key in ("preferred_file", "file"):
            fname = str(g.get(key) or "").strip()
            if fname:
                cand = sfx_dir / fname
                if cand.is_file():
                    return cand, vol_db

    for ext in (".wav", ".mp3"):
        cand = sfx_dir / f"{name}{ext}"
        if cand.is_file():
            return cand, -19.0
    return None, -19.0


def resolve_bgm_path(bgm_preset: str | None, assets_dir: Path = ASSETS_DIR) -> Path | None:
    """Giải đường dẫn file nhạc nền (KHÔNG tự sinh bằng code). Trả None nếu 'none' hoặc slot mood đang trống."""
    preset = str(bgm_preset or "default").strip().lower()
    if preset in ("none", "off", "mute"):
        return None

    bgm_dir = assets_dir / "bgm"
    if preset in V6_BGM_MOODS:
        slots = get_bgm_slot_status(bgm_dir / "catalog.json")
        slot = slots.get(preset) or {}
        fname = slot.get("file")
        if fname and (bgm_dir / str(fname)).is_file():
            return bgm_dir / str(fname)
        print(
            f"[THÔNG BÁO BGM] Slot mood '{preset}' trong video_studio/assets/bgm/catalog.json đang TRỐNG. "
            f"Vui lòng thả file nhạc miễn phí bản quyền thật ({preset}.mp3/.wav) vào video_studio/assets/bgm/.",
            file=sys.stderr,
        )
        return None

    # Tương thích ngược nếu file cũ đã tồn tại trên đĩa (không tổng hợp mới)
    if preset in ("editorial_light", "tech_clean", "minimal_pulse"):
        for ext in (".mp3", ".wav"):
            cand = bgm_dir / f"{preset}{ext}"
            if cand.is_file():
                return cand
        return None

    # 'default': chỉ dùng assets/bgm.mp3 nếu có sẵn trên đĩa (không tự sinh mới)
    legacy = assets_dir / "bgm.mp3"
    if legacy.is_file():
        return legacy
    return None


if __name__ == "__main__":
    slots = get_bgm_slot_status()
    print(json.dumps(slots, ensure_ascii=False, indent=2))
