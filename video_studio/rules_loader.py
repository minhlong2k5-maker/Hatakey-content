"""Trình đọc nguồn quy chuẩn duy nhất (L1) từ khối ```yaml rules trong video_studio/RULES.md.

Mọi module Python (render_video.py, validate_shot_list.py, qa_video.py, media_prep.py,
hyperframes_renderer.py) đọc hằng số ngưỡng trực tiếp từ đây thay vì hardcode lặp lại.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
RULES_MD_PATH = VIDEO_STUDIO_DIR / "RULES.md"

_YAML_RULES_BLOCK_RE = re.compile(
    r"```yaml\s+rules\s*\r?\n(.*?)\r?\n```",
    re.DOTALL,
)


@lru_cache(maxsize=4)
def load_rules(rules_path: Path = RULES_MD_PATH) -> dict[str, Any]:
    """Parse trực tiếp khối ```yaml rules từ video_studio/RULES.md (UTF-8)."""
    path = Path(rules_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy nguồn quy chuẩn duy nhất: {path}")
    text = path.read_text(encoding="utf-8")
    m = _YAML_RULES_BLOCK_RE.search(text)
    if not m:
        raise ValueError(f"Thiếu khối ```yaml rules trong {path}")
    data = yaml.safe_load(m.group(1))
    if not isinstance(data, dict):
        raise ValueError(f"Khối ```yaml rules trong {path} không phải YAML mapping hợp lệ.")
    return data


def get_rule(dotted_key: str, default: Any = None, rules_path: Path = RULES_MD_PATH) -> Any:
    """Tra cứu giá trị theo đường dẫn chấm (vd 'layout_9x16.dom_safe_margin_px')."""
    cur: Any = load_rules(rules_path)
    for part in dotted_key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


if __name__ == "__main__":
    import json

    rules = load_rules()
    print(f"RULES_VERSION : {rules.get('version')}")
    print(json.dumps(rules, ensure_ascii=False, indent=2))
