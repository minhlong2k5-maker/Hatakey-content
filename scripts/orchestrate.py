#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Hatakey Bidirectional Orchestrator (Antigravity <-> Claude Code Headless)
Điều phối trọn gói 1 lần chạy với màn hình theo dõi tiến độ 4 chặng,
luồng hội thoại 2 bên ([ANTIGRAVITY -> CLAUDE] / [CLAUDE -> ANTIGRAVITY])
và bảng trực quan thời gian thực tại output/LIVE_BOARD.md.

4 chặng tự động:
  [1/4 Tải nguồn] -> [2/4 Quality Gate] -> [3/4 Claude biên tập] -> [4/4 Đóng gói Word]

Dùng:
  python scripts/orchestrate.py --pick 3 --channel web
  python scripts/orchestrate.py --pick 3 --fallback 4 --channel web
  python scripts/orchestrate.py --url "https://..." --channel web
"""

import os
import sys
import time
import json
import glob
import shutil
import argparse
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from rich.console import Console
    from rich.markup import escape as rich_escape
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich import box
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

    def rich_escape(text: str) -> str:
        return text

BASE_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BASE_DIR / "scripts"
ASSETS_DIR = BASE_DIR / "assets"
OUTPUT_DIR = BASE_DIR / "output"
SHORTLIST_PATH = OUTPUT_DIR / "radar" / "shortlist.json"
LIVE_BOARD_PATH = OUTPUT_DIR / "LIVE_BOARD.md"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from fetch_article import extract_slug_from_url, make_slug  # noqa: E402
from content_radar import update_processed_urls  # noqa: E402

STAGE_DEFS = [
    ("fetch", "1/4 Tải nguồn"),
    ("gate", "2/4 Quality Gate"),
    ("claude", "3/4 Claude biên tập"),
    ("package", "4/4 Đóng gói Word"),
]

CASE_CTA_DESC = {
    1: "Case 1 (0% bán hàng, cấm hotline)",
    2: "Case 2 (Soft Tech-Support kiểm tra Gerber)",
    3: "Case 3 (Điều hướng đúng 1 dịch vụ liên quan)",
    4: "Case 4 (CTA chuyển đổi & liên hệ đầy đủ)",
}

STATUS_STYLE = {
    "CHỜ": "dim",
    "ĐANG CHẠY": "bold yellow",
    "XONG": "bold green",
    "TỪ CHỐI": "bold red",
    "CHUYỂN DỰ PHÒNG": "bold magenta",
    "LỖI": "bold red",
}


def log(msg: str = ""):
    print(msg, flush=True)


def format_case_cta(case_val) -> str:
    try:
        c = int(case_val)
        return CASE_CTA_DESC.get(c, f"Case {c}")
    except Exception:
        return f"Case {case_val}" if case_val not in (None, "") else "Chưa xác định"


def fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"
    return f"{seconds:.1f}s"


def md_escape(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def load_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def shorten_name(slug: str, max_chars: int = 25) -> str:
    slug = (slug or "").strip().strip("-")
    if len(slug) <= max_chars:
        return slug
    parts = slug.split("-")
    short_parts = []
    curr_len = 0
    for p in parts:
        if curr_len + len(p) + 1 <= max_chars:
            short_parts.append(p)
            curr_len += len(p) + 1
        else:
            break
    if not short_parts:
        return slug[:max_chars].strip("-")
    return "-".join(short_parts)


class OrchestratorBoard:
    """
    Màn hình theo dõi tiến độ 4 chặng + luồng hội thoại hai bên
    (hiển thị trực tiếp ra Terminal qua rich hoặc ASCII fallback)
    và tự động ghi đè output/LIVE_BOARD.md sau mỗi bước.
    """

    def __init__(self, channel: str, model: str, targets: List[Dict]):
        self.channel = channel
        self.model = model
        self.targets = targets
        self.started_at = time.perf_counter()
        self.started_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.current_label = ""
        self.current_title = ""
        self.current_slug = ""
        self.current_url = ""
        self.overall_status = "ĐANG CHẠY"
        self.stages: List[Dict] = []
        self.dialog_log: List[Dict] = []
        self.attempt_history: List[Dict] = []
        self.deliverables: Dict[str, str] = {}
        self.console = Console(width=112, highlight=False, soft_wrap=False) if HAS_RICH else None
        self._reset_stages()

    def _reset_stages(self):
        self.stages = [
            {
                "key": key,
                "label": label,
                "status": "CHỜ",
                "elapsed_s": None,
                "started_perf": None,
                "note": "Chờ thực hiện",
            }
            for key, label in STAGE_DEFS
        ]

    def _get_stage(self, key: str) -> Dict:
        for st in self.stages:
            if st["key"] == key:
                return st
        raise KeyError(f"Unknown stage key: {key}")

    def start_target(self, target: Dict, slug: str):
        self.current_label = target["label"]
        self.current_title = target.get("title") or slug
        self.current_slug = slug
        self.current_url = target["url"]
        self.overall_status = "ĐANG CHẠY"
        self.deliverables = {}
        self._reset_stages()
        self.render_progress(header_note=f"Bắt đầu xử lý [{self.current_label}] {self.current_title}")
        self.write_live_board()

    def start_stage(self, key: str, note: str = "Đang thực thi..."):
        st = self._get_stage(key)
        st["status"] = "ĐANG CHẠY"
        st["started_perf"] = time.perf_counter()
        st["elapsed_s"] = None
        st["note"] = note
        self.render_progress()
        self.write_live_board()

    def finish_stage(self, key: str, status: str, note: str = "", elapsed_override: Optional[float] = None):
        st = self._get_stage(key)
        if elapsed_override is not None:
            st["elapsed_s"] = float(elapsed_override)
        elif st["started_perf"] is not None:
            st["elapsed_s"] = max(0.0, time.perf_counter() - st["started_perf"])
        else:
            st["elapsed_s"] = 0.0
        st["status"] = status
        if note:
            st["note"] = note
        if status in ("TỪ CHỐI", "CHUYỂN DỰ PHÒNG", "LỖI"):
            self.overall_status = status
        self.render_progress()
        self.write_live_board()

    def record_fallback_history(self, status: str, reason: str):
        self.attempt_history.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "label": self.current_label,
            "slug": self.current_slug,
            "status": status,
            "reason": reason,
        })
        self.write_live_board()

    def add_dialog(self, speaker: str, body_lines: List[str]):
        """Ghi nhận và in ngay thông điệp hội thoại hai bên ra Terminal + LIVE_BOARD.md."""
        ts = datetime.now().strftime("%H:%M:%S")
        clean_lines = [line.strip() for line in body_lines if line and line.strip()]
        entry = {"time": ts, "speaker": speaker, "lines": clean_lines}
        self.dialog_log.append(entry)
        self._render_dialog_entry(entry)
        self.write_live_board()

    def set_final_status(self, status: str, deliverables: Optional[Dict[str, str]] = None):
        self.overall_status = status
        if deliverables:
            self.deliverables = dict(deliverables)
        self.render_progress(header_note=f"Trạng thái tổng: {status}")
        self.write_live_board()

    def _progress_pipeline_str(self) -> str:
        parts = []
        for st in self.stages:
            dur = f" {fmt_duration(st['elapsed_s'])}" if st["elapsed_s"] is not None else ""
            parts.append(f"[{st['label']}: {st['status']}{dur}]")
        return " -> ".join(parts)

    def render_intro(self):
        if HAS_RICH and self.console:
            lines = [
                f"Kênh xuất bản: [bold cyan]{rich_escape(self.channel)}[/bold cyan] | "
                f"Model Claude: [bold cyan]{rich_escape(self.model)}[/bold cyan] | "
                f"Ứng viên: [bold]{len(self.targets)}[/bold]",
                f"Bảng theo dõi trực quan: [bold green]{rich_escape(str(LIVE_BOARD_PATH.relative_to(BASE_DIR)))}[/bold green]",
            ]
            for idx, t in enumerate(self.targets, 1):
                lbl = rich_escape(f"[{t['label']}]")
                ttl = rich_escape(t["title"] or t["url"])
                lines.append(f"  {idx}. {lbl} {ttl}")
            self.console.print(
                Panel(
                    "\n".join(lines),
                    title="[bold cyan]HATAKEY ORCHESTRATOR — ANTIGRAVITY <-> CLAUDE CODE[/bold cyan]",
                    box=box.ROUNDED,
                    border_style="cyan",
                )
            )
            sys.stdout.flush()
            return

        log("=" * 84)
        log("   HATAKEY ORCHESTRATOR — ANTIGRAVITY <-> CLAUDE CODE (ASCII MODE)")
        log("=" * 84)
        log(f"Kênh: {self.channel} | Model Claude: {self.model} | Ứng viên: {len(self.targets)}")
        log(f"Live Board: {LIVE_BOARD_PATH.relative_to(BASE_DIR)}")
        for idx, t in enumerate(self.targets, 1):
            log(f"  {idx}. [{t['label']}] {t['title'] or t['url']}")
        log("=" * 84)

    def render_progress(self, header_note: str = ""):
        total_s = time.perf_counter() - self.started_at
        if HAS_RICH and self.console:
            bar = Text(overflow="fold")
            for idx, st in enumerate(self.stages):
                if idx > 0:
                    bar.append(" -> ", style="dim")
                dur = f" {fmt_duration(st['elapsed_s'])}" if st["elapsed_s"] is not None else ""
                style = STATUS_STYLE.get(st["status"], "white")
                bar.append(f"[{st['label']}: {st['status']}{dur}]", style=style)

            tbl = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold cyan", expand=True)
            tbl.add_column("Chặng", style="bold", width=22)
            tbl.add_column("Trạng thái", width=18)
            tbl.add_column("Thời gian", justify="right", width=10)
            tbl.add_column("Chi tiết")

            for st in self.stages:
                style = STATUS_STYLE.get(st["status"], "white")
                tbl.add_row(
                    rich_escape(st["label"]),
                    f"[{style}]{rich_escape(st['status'])}[/{style}]",
                    fmt_duration(st["elapsed_s"]),
                    rich_escape(st["note"]),
                )

            title = rich_escape(
                f"TIẾN ĐỘ 4 CHẶNG | [{self.current_label}] {self.current_slug} (Tổng: {total_s:.1f}s)"
            )
            subtitle = rich_escape(header_note or f"LIVE_BOARD: {LIVE_BOARD_PATH.relative_to(BASE_DIR)}")
            self.console.print(
                Panel(
                    bar,
                    title=f"[bold]{title}[/bold]",
                    subtitle=f"[dim]{subtitle}[/dim]",
                    box=box.ROUNDED,
                    border_style="blue",
                )
            )
            self.console.print(tbl)
            sys.stdout.flush()
            return

        # Fallback khung ASCII sạch sẽ
        log("\n+" + "-" * 82 + "+")
        log(f"| TIẾN ĐỘ 4 CHẶNG | [{self.current_label}] {self.current_slug} (Tổng: {total_s:.1f}s)")
        if header_note:
            log(f"| {header_note}")
        log("+" + "-" * 82 + "+")
        log(f"| {self._progress_pipeline_str()}")
        log("+" + "-" * 82 + "+")
        for st in self.stages:
            log(f"| {st['label']:<22} | {st['status']:<16} | {fmt_duration(st['elapsed_s']):>7} | {st['note']}")
        log("+" + "-" * 82 + "+")

    def _render_dialog_entry(self, entry: Dict):
        speaker = entry["speaker"]
        ts = entry["time"]
        lines = entry["lines"]

        if HAS_RICH and self.console:
            if "ANTIGRAVITY -> CLAUDE" in speaker:
                border = "bright_blue"
                title_style = "bold bright_blue"
            elif "CLAUDE -> ANTIGRAVITY" in speaker:
                border = "magenta"
                title_style = "bold magenta"
            else:
                border = "green"
                title_style = "bold green"

            safe_body = "\n".join(rich_escape(line) for line in lines)
            safe_speaker = rich_escape(speaker)
            self.console.print(
                Panel(
                    safe_body,
                    title=f"[{title_style}]{safe_speaker}[/{title_style}] [dim]({ts})[/dim]",
                    box=box.ROUNDED,
                    border_style=border,
                )
            )
            sys.stdout.flush()
            return

        # Fallback khung ASCII sạch sẽ
        log("\n+" + "=" * 82 + "+")
        log(f"| {speaker}  ({ts})")
        log("+" + "-" * 82 + "+")
        for line in lines:
            log(f"|   {line}")
        log("+" + "=" * 82 + "+")

    def write_live_board(self):
        """Ghi đè nguyên tử vào output/LIVE_BOARD.md để xem Preview trực quan bên cạnh chat."""
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        total_s = time.perf_counter() - self.started_at

        md: List[str] = [
            "# HATAKEY LIVE BOARD — ĐIỀU PHỐI ANTIGRAVITY ↔ CLAUDE CODE",
            "",
            f"- **Bắt đầu lúc:** `{self.started_ts}` | **Cập nhật lúc:** `{now_str}` | **Tổng thời gian:** `{total_s:.1f}s`",
            f"- **Bài đang xử lý:** `[{self.current_label or '-'}]` {self.current_title or '-'}",
            f"- **Slug:** `{self.current_slug or '-'}`",
            f"- **URL nguồn:** {self.current_url or '-'}",
            f"- **Kênh / Model:** `{self.channel}` | `claude -p --model {self.model}`",
            f"- **Trạng thái tổng:** **`{self.overall_status}`**",
            "",
            "## Thanh tiến độ 4 chặng",
            "",
            f"`{self._progress_pipeline_str()}`",
            "",
            "### Checklist tiến độ",
            "",
        ]

        for st in self.stages:
            if st["status"] == "XONG":
                box_mark = "[x]"
            elif st["status"] == "ĐANG CHẠY":
                box_mark = "[~]"
            else:
                box_mark = "[ ]"
            dur_str = f" (`{fmt_duration(st['elapsed_s'])}`)" if st["elapsed_s"] is not None else ""
            md.append(f"- {box_mark} **[{st['label']}]** — `{st['status']}`{dur_str} — {st['note']}")

        md.extend([
            "",
            "### Bảng trạng thái 4 chặng",
            "",
            "| Chặng | Trạng thái | Thời gian | Ghi chú |",
            "|---|---|---|---|",
        ])
        for st in self.stages:
            md.append(
                f"| `{st['label']}` | **{st['status']}** | `{fmt_duration(st['elapsed_s'])}` | {md_escape(st['note'])} |"
            )

        md.extend([
            "",
            "## Luồng hội thoại hai bên (Agent Handoff Log)",
            "",
        ])
        if self.dialog_log:
            md.append("| Giờ | Luồng bàn giao | Nội dung trao đổi |")
            md.append("|---|---|---|")
            for entry in self.dialog_log:
                joined = "<br>".join(md_escape(line) for line in entry["lines"])
                md.append(f"| `{entry['time']}` | **`{entry['speaker']}`** | {joined} |")
        else:
            md.append("_Chưa có thông điệp bàn giao giữa các Agent._")

        if self.attempt_history:
            md.extend([
                "",
                "## Lịch sử bài đã bỏ qua / chuyển dự phòng",
                "",
                "| Giờ | Bài | Slug | Trạng thái | Lý do |",
                "|---|---|---|---|---|",
            ])
            for h in self.attempt_history:
                md.append(
                    f"| `{h['time']}` | `{h['label']}` | `{h['slug']}` | **{h['status']}** | {md_escape(h['reason'])} |"
                )

        if self.deliverables:
            md.extend([
                "",
                "## Thành phẩm đầu ra",
                "",
            ])
            for k, v in self.deliverables.items():
                md.append(f"- **{k}:** `{v}`")

        md.append("")
        tmp_path = LIVE_BOARD_PATH.with_suffix(".md.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write("\n".join(md))
        os.replace(tmp_path, LIVE_BOARD_PATH)


def find_claude_cli() -> Optional[str]:
    """Tìm đúng đường dẫn claude.exe / claude.cmd trên Windows (hoặc claude trên Unix)."""
    found = shutil.which("claude")
    if found:
        return found

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        roaming_app = os.environ.get("APPDATA", "")
        candidates = []
        if local_app:
            candidates.extend(
                glob.glob(os.path.join(local_app, "Microsoft", "WinGet", "Packages", "*ClaudeCode*", "claude.exe"))
            )
            candidates.append(os.path.join(local_app, "Programs", "claude-code", "claude.exe"))
        if roaming_app:
            candidates.append(os.path.join(roaming_app, "npm", "claude.cmd"))
            candidates.append(os.path.join(roaming_app, "npm", "claude.exe"))
        for cand in candidates:
            if os.path.isfile(cand):
                return cand
    return None


def resolve_targets(args) -> List[Dict]:
    """Dựng danh sách bài cần chạy gồm bài chính (--pick hoặc --url) và các bài --fallback."""
    shortlist = load_json(SHORTLIST_PATH, []) or []
    targets: List[Dict] = []
    seen_urls = set()

    def _add_shortlist_idx(idx: int, is_fallback: bool, custom_slug: Optional[str] = None):
        if not shortlist:
            raise RuntimeError(
                f"Không tìm thấy dữ liệu trong {SHORTLIST_PATH.relative_to(BASE_DIR)}. "
                "Hãy chạy 'python scripts/content_radar.py' trước hoặc truyền trực tiếp --url."
            )
        if idx < 1 or idx > len(shortlist):
            raise RuntimeError(
                f"Số thứ tự #{idx} nằm ngoài phạm vi shortlist.json (hiện có 1..{len(shortlist)})."
            )
        item = shortlist[idx - 1]
        url = (item.get("url") or "").strip()
        if not url or url in seen_urls:
            return
        seen_urls.add(url)
        label = f"#{idx} (dự phòng)" if is_fallback else f"#{idx}"
        targets.append({
            "label": label,
            "url": url,
            "title": (item.get("title") or "").strip(),
            "slug": custom_slug,
            "is_fallback": is_fallback,
        })

    if args.url:
        u = args.url.strip()
        seen_urls.add(u)
        targets.append({
            "label": "URL trực tiếp",
            "url": u,
            "title": "",
            "slug": args.slug,
            "is_fallback": False,
        })
    elif args.pick is not None:
        _add_shortlist_idx(args.pick, is_fallback=False, custom_slug=args.slug)
    else:
        raise RuntimeError("Cần truyền --pick <số_thứ_tự> hoặc --url \"<link>\".")

    for fb_idx in (args.fallback or []):
        _add_shortlist_idx(fb_idx, is_fallback=True)

    return targets


def parse_manifest_quality(manifest_path: Path, channel: str) -> Tuple[bool, str, Dict]:
    """Đọc kết quả Quality Gate từ assets/<slug>/manifest.json."""
    raw = load_json(manifest_path)
    if isinstance(raw, dict):
        q_pass = bool(raw.get("quality_pass", False))
        reason = raw.get("reason") or raw.get("quality_check") or "Không đạt chuẩn Quality Gate."
        return q_pass, reason, raw

    if isinstance(raw, list):
        return (len(raw) >= 2 if channel == "web" else True), f"Manifest cũ ({len(raw)} ảnh).", {"images": raw}

    return False, "Không đọc được manifest.json hợp lệ.", {}


def build_claude_prompt(slug: str, channel: str, url: str, manifest_meta: Dict) -> str:
    """Tạo prompt rõ ràng, chặt chẽ để Claude Code headless thẩm định và biên tập."""
    short_slug_hint = shorten_name(slug, max_chars=25)
    word_count = manifest_meta.get("word_count", 0)
    valid_img_count = manifest_meta.get("valid_image_count", len(manifest_meta.get("images", [])))
    img_names = [img.get("filename") for img in manifest_meta.get("images", []) if isinstance(img, dict) and img.get("filename")]
    img_list_str = ", ".join(img_names) if img_names else "(không có ảnh)"

    if channel == "web":
        channel_spec = (
            f"- Kênh mục tiêu: **WEB** (`output/{slug}/article_data.json`).\n"
            f"- Đọc `.agentskills/agent1_researcher.md`, `.agentskills/agent2_writer.md`, `.agentskills/agent3_reviewer.md`, "
            f"`.agentskills/hatakey-pcb-terminology/SKILL.md` và `.agentskills/hatakey-visual-composer/SKILL.md`.\n"
            f"- Xuất tệp JSON hợp lệ chuẩn UTF-8 tại `output/{slug}/article_data.json` tương thích 100% với `scripts/build_docx.py`:\n"
            f"  + `slug`: BẮT BUỘC ghi đúng chuỗi `\"{slug}\"`.\n"
            f"  + `short_slug`: chuỗi ngắn không dấu <= 25 ký tự (gợi ý: `\"{short_slug_hint}\"`).\n"
            f"  + `case`: số nguyên 1, 2, 3 hoặc 4 đúng theo Ma trận Hatakey (`case_note` nêu rõ lý do).\n"
            f"  + `thumbnail_mode`: `\"graphic_cover\"`.\n"
            f"  + `cover_config`: `badge`, `title` (4-7 từ), `subtitle` (ngắn gọn), `tags` (2-3 nhãn), `template`, `palette`, `text_side`, "
            f"`image_source` (PHẢI là 1 file có thật trong danh sách: {img_list_str}).\n"
            f"  + `seo`: `focus_keyword`, `title_seo` (< 65 ký tự, kết thúc bằng ` | Hatakey`), `url_slug` (tiếng Việt không dấu), `meta_description` (130-155 ký tự), `category`, `tags`.\n"
            f"  + `article`: `title`, `sapo`, `key_takeaways` (3 ý), `sections` (mỗi section có `heading`, `level`, `content` gồm paragraph/list/table/image; "
            f"chỉ chọn tối đa **3–5 ảnh kỹ thuật thực sự** như sơ đồ khối, ảnh PCB, giao diện phần mềm CAD, ảnh đo đạc/hàn mạch — LOẠI BỎ hoàn toàn ảnh đời sống như chân dung, bàn ăn, thú cưng, phòng ngủ; "
            f"mọi phần tử image PHẢI dùng `source` có thật trong {img_list_str}; Thumbnail là `Hình 1`, nên ảnh đầu tiên trong thân bài BẮT BUỘC đánh số từ `Hình 2` (`output_filename`: `hinh-2-...png`, `caption`: `Hình 2: ...`), không lặp 2 lần `Hình 1`), `faq` (2-3 câu hỏi), `conclusion` (`heading`, `paragraphs`).\n"
            f"- Quy tắc tiếp thị nghiêm ngặt: Case 1 = 0% bán hàng, cấm hotline/email/mời đặt mạch; Case 2 = 1-2 câu hỗ trợ kiểm tra Gerber nhẹ; "
            f"Case 3 = điều hướng đúng 1 dịch vụ liên quan; Case 4 = CTA đầy đủ.\n"
            f"- Xóa 100% tên xưởng PCB/PCBA bên ngoài (JLCPCB, PCBWay, NextPCB, Seeed Studio...), coupon và link mua hàng ngoại."
        )
        expected_out = f"output/{slug}/article_data.json"
    elif channel == "fb":
        channel_spec = (
            f"- Kênh mục tiêu: **FACEBOOK** (`output/{slug}/facebook_post.md`).\n"
            f"- Đọc `.agentskills/agent1_researcher.md`, `.agentskills/agent2_writer.md`, `.agentskills/agent3_reviewer.md` và `.agentskills/hatakey-pcb-terminology/SKILL.md`.\n"
            f"- Xuất bài đăng 150-250 từ đúng cấu trúc Kênh 2 trong `agent2_writer.md` vào `output/{slug}/facebook_post.md`.\n"
            f"- Xóa 100% tên xưởng PCB/PCBA ngoài, coupon, link ngoại."
        )
        expected_out = f"output/{slug}/facebook_post.md"
    else:
        channel_spec = (
            f"- Kênh mục tiêu: **VIDEO NGẮN 60S** (`output/{slug}/video_script.json` và `output/{slug}/video_script.md`).\n"
            f"- Đọc `.agentskills/agent1_researcher.md`, `.agentskills/agent2_writer.md`, `.agentskills/agent3_reviewer.md` và `.agentskills/hatakey-pcb-terminology/SKILL.md`.\n"
            f"- Xuất đúng cấu trúc Kênh 3 trong `agent2_writer.md` (110-145 từ lời thoại tiếng Việt) vào `output/{slug}/video_script.json` và `output/{slug}/video_script.md`."
        )
        expected_out = f"output/{slug}/video_script.json"

    return (
        f"Bạn là Biên tập viên Kỹ thuật cấp cao của Điện tử Hatakey (hatakey.com.vn), đang chạy ở chế độ điều phối tự động.\n\n"
        f"## DỮ LIỆU ĐẦU VÀO\n"
        f"- Slug: `{slug}`\n"
        f"- URL gốc: `{url}`\n"
        f"- Nội dung thô: `assets/{slug}/raw_article.md` (~{word_count} từ)\n"
        f"- Manifest ảnh & Quality Gate: `assets/{slug}/manifest.json` ({valid_img_count} ảnh hợp lệ: {img_list_str})\n\n"
        f"## QUY TRÌNH BẮT BUỘC\n"
        f"1. Đọc `assets/{slug}/raw_article.md`, `assets/{slug}/manifest.json` và các quy tắc cần thiết trong `.agentskills/`.\n"
        f"2. **Tự thẩm định chất lượng kỹ thuật (Self-Review Gate):**\n"
        f"   - Đánh giá xem nguồn tư liệu có đủ dữ kiện kỹ thuật cụ thể (kiến trúc mạch, linh kiện, vi điều khiển, thiết kế phần cứng/PCB/LED/cảm biến/firmware/quy trình thực hành) "
        f"và đủ giá trị chuyên môn để xuất bản bài cho Điện tử Hatakey trên kênh `{channel}` hay không.\n"
        f"   - Loại bỏ nếu bài chỉ là tin vắn rỗng không có chi tiết kỹ thuật, PR/crowdfunding thuần túy, hoặc quá xa lĩnh vực điện tử/phần cứng.\n"
        f"3. **Nếu KHÔNG ĐẠT:**\n"
        f"   - KHÔNG viết bài.\n"
        f"   - Ghi duy nhất tệp `output/{slug}/handoff_status.json` với JSON hợp lệ:\n"
        f"     ```json\n"
        f"     {{\n"
        f"       \"status\": \"REJECTED\",\n"
        f"       \"channel\": \"{channel}\",\n"
        f"       \"reason\": \"<nêu rõ lý do kỹ thuật bằng tiếng Việt>\"\n"
        f"     }}\n"
        f"     ```\n"
        f"   - Thoát ngay.\n"
        f"4. **Nếu ĐẠT:**\n"
        f"{channel_spec}\n"
        f"   - Tự kiểm duyệt đủ 5 chốt trong `.agentskills/agent3_reviewer.md` trước khi chốt file.\n"
        f"   - Sau khi ghi xong `{expected_out}`, BẮT BUỘC ghi tệp `output/{slug}/handoff_status.json` với JSON hợp lệ:\n"
        f"     ```json\n"
        f"     {{\n"
        f"       \"status\": \"READY\",\n"
        f"       \"channel\": \"{channel}\",\n"
        f"       \"case\": 1,\n"
        f"       \"short_slug\": \"{short_slug_hint}\",\n"
        f"       \"output_file\": \"{expected_out}\",\n"
        f"       \"summary\": \"<tóm tắt 1 câu về góc độ kỹ thuật và Case đã chọn>\"\n"
        f"     }}\n"
        f"     ```\n"
        f"     (Thay `case` và `short_slug` khớp chính xác với giá trị bạn ghi trong bài).\n\n"
        f"## RÀNG BUỘC VẬN HÀNH\n"
        f"- CHỈ dùng công cụ đọc/ghi tệp (Read, Write, Edit, Glob). TUYỆT ĐỐI KHÔNG chạy lệnh shell/Bash/PowerShell, KHÔNG gọi `fetch_article.py`, `content_radar.py`, `build_docx.py`.\n"
        f"- KHÔNG đọc `_backup_old/` hoặc các thư mục bài cũ trong `output/`.\n"
        f"- KHÔNG in lại nội dung bài dài ra câu trả lời; chỉ phản hồi tối đa 3 dòng tóm tắt trạng thái sau khi đã ghi `output/{slug}/handoff_status.json`."
    )


def run_stage1_fetch(url: str, slug: str, channel: str) -> Path:
    """Chặng 1/4: Chạy fetch_article.py tải nội dung & ảnh về assets/<slug>/."""
    cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "fetch_article.py"),
        "--url", url,
        "--slug", slug,
        "--channel", channel,
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            encoding="utf-8",
            errors="replace",
            timeout=150,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Quá thời gian (timeout 150s) khi chạy fetch_article.py cho {url}.")

    if proc.returncode != 0:
        raise RuntimeError(f"fetch_article.py thất bại (exit code {proc.returncode}) cho {url}.")

    manifest_path = ASSETS_DIR / slug / "manifest.json"
    if not manifest_path.exists():
        raise RuntimeError(f"Không tìm thấy {manifest_path.relative_to(BASE_DIR)} sau khi tải.")
    return manifest_path


def run_stage3_claude(
    claude_bin: str,
    slug: str,
    channel: str,
    url: str,
    manifest_meta: Dict,
    model: str,
    timeout: int,
) -> Tuple[Optional[Dict], Dict]:
    """Chặng 3/4: Gọi trực tiếp Claude Code headless (claude -p) và đọc handoff_status.json."""
    out_dir = OUTPUT_DIR / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    handoff_path = out_dir / "handoff_status.json"
    if handoff_path.exists():
        handoff_path.unlink()

    prompt_for_claude = build_claude_prompt(slug=slug, channel=channel, url=url, manifest_meta=manifest_meta)

    cmd = [
        claude_bin, "-p", prompt_for_claude,
        "--model", model,
        "--output-format", "json",
        "--permission-mode", "acceptEdits",
    ]

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("CLAUDECODE", None)

    use_shell = claude_bin.lower().endswith((".cmd", ".bat"))
    log(f"[*] Thực thi: {os.path.basename(claude_bin)} -p <prompt> --model {model} --output-format json --permission-mode acceptEdits")
    log(f"[*] Đang chờ Claude Code thẩm định & biên tập (cwd={BASE_DIR}, timeout={timeout}s)...")

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=use_shell,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Claude Code vượt quá thời gian cho phép ({timeout}s) khi xử lý '{slug}'.")

    claude_meta: Dict = {"returncode": proc.returncode}
    raw_stdout = (proc.stdout or "").strip()
    raw_stderr = (proc.stderr or "").strip()

    if raw_stdout:
        try:
            parsed = json.loads(raw_stdout)
            if isinstance(parsed, dict):
                claude_meta.update(parsed)
                with open(out_dir / "claude_run.json", "w", encoding="utf-8") as f:
                    json.dump(parsed, f, ensure_ascii=False, indent=2)
        except Exception:
            claude_meta["raw_stdout"] = raw_stdout[:2000]

    if raw_stderr:
        claude_meta["stderr"] = raw_stderr[:1000]

    if proc.returncode != 0 and not handoff_path.exists():
        err_detail = claude_meta.get("result") or raw_stderr or raw_stdout[:500] or "Không rõ lỗi."
        raise RuntimeError(f"Claude Code thoát lỗi (exit={proc.returncode}): {err_detail}")

    handoff = load_json(handoff_path)
    return handoff, claude_meta


def run_stage4_package_web(slug: str, handoff: Dict, folder_override: Optional[str] = None) -> Dict:
    """Chặng 4/4 (kênh Web): Chạy scripts/build_docx.py tạo file Word + thư mục images/ rời."""
    article_json_path = OUTPUT_DIR / slug / "article_data.json"
    if not article_json_path.exists():
        raise RuntimeError(f"Claude báo READY nhưng không thấy file {article_json_path.relative_to(BASE_DIR)}.")

    article_data = load_json(article_json_path)
    if not isinstance(article_data, dict):
        raise RuntimeError(f"File {article_json_path.relative_to(BASE_DIR)} không phải JSON hợp lệ.")

    short_slug = (
        folder_override
        or article_data.get("short_slug")
        or handoff.get("short_slug")
        or shorten_name(slug, max_chars=25)
    )
    short_slug = make_slug(short_slug)[:25].strip("-") or shorten_name(slug, max_chars=25)

    cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "build_docx.py"),
        "--json", str(article_json_path),
        "--folder", short_slug,
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(BASE_DIR),
        encoding="utf-8",
        errors="replace",
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"scripts/build_docx.py thất bại (exit code {proc.returncode}).")

    out_folder = OUTPUT_DIR / short_slug
    docx_files = sorted(out_folder.glob("*.docx"), key=lambda p: p.stat().st_mtime, reverse=True)
    docx_path = docx_files[0] if docx_files else (out_folder / f"{short_slug}-web.docx")
    images_dir = out_folder / "images"
    email_path = out_folder / "email_gui_duyet.txt"
    png_count = len(list(images_dir.glob("*.png"))) if images_dir.exists() else 0

    return {
        "short_slug": short_slug,
        "article_json": article_json_path,
        "docx_path": docx_path,
        "images_dir": images_dir,
        "png_count": png_count,
        "email_path": email_path if email_path.exists() else None,
        "case": article_data.get("case", handoff.get("case")),
    }


def orchestrate(args) -> int:
    targets = resolve_targets(args)
    claude_bin = find_claude_cli()
    if not claude_bin and not args.dry_run_prompt:
        log("[LỖI] Không tìm thấy lệnh `claude` (Claude Code CLI) trong PATH hoặc WinGet.")
        return 1

    board = OrchestratorBoard(channel=args.channel, model=args.model, targets=targets)
    board.render_intro()

    for idx, target in enumerate(targets):
        url = target["url"]
        title = target["title"]
        label = target["label"]
        slug = make_slug(target["slug"] or extract_slug_from_url(url))
        has_next = idx + 1 < len(targets)

        board.start_target(target=target, slug=slug)

        # --- CHẶNG 1/4: TẢI NGUỒN ---
        board.start_stage("fetch", note=f"Đang tải {url}")
        try:
            manifest_path = run_stage1_fetch(url=url, slug=slug, channel=args.channel)
        except Exception as e:
            board.finish_stage("fetch", "LỖI", note=str(e))
            board.add_dialog("[ANTIGRAVITY]", [f"Lỗi chặng 1/4 (Tải nguồn): {e}", "Dừng theo quy tắc an toàn mạng."])
            return 1

        raw_manifest = load_json(manifest_path, {}) or {}
        if not title and isinstance(raw_manifest, dict) and raw_manifest.get("title"):
            title = raw_manifest["title"]
            board.current_title = title

        word_count = raw_manifest.get("word_count", 0) if isinstance(raw_manifest, dict) else 0
        img_count = (
            raw_manifest.get("valid_image_count", len(raw_manifest.get("images", [])))
            if isinstance(raw_manifest, dict)
            else len(raw_manifest) if isinstance(raw_manifest, list) else 0
        )
        expanded_url = raw_manifest.get("expanded_from_url", "") if isinstance(raw_manifest, dict) else ""
        fetch_note = f"Đã tải {word_count} từ, {img_count} ảnh sạch" + (" (đã mở rộng 1 link gốc)" if expanded_url else "")
        board.finish_stage("fetch", "XONG", note=fetch_note)

        # --- CHẶNG 2/4: QUALITY GATE ---
        board.start_stage("gate", note="Đang kiểm tra độ dày nguồn trong manifest.json...")
        q_pass, q_reason, manifest_meta = parse_manifest_quality(manifest_path, args.channel)

        if not q_pass:
            gate_status = "CHUYỂN DỰ PHÒNG" if has_next else "TỪ CHỐI"
            board.finish_stage("gate", gate_status, note=q_reason)
            board.add_dialog(
                "[ANTIGRAVITY -> QUALITY GATE]",
                [
                    f"Bài [{label}] ({slug}) KHÔNG ĐẠT: {q_reason}",
                    "Đánh dấu `skipped_thin` trong processed_urls.json (tiết kiệm 100% token Claude Pro).",
                    f"Hành động: {'Chuyển sang ' + targets[idx + 1]['label'] if has_next else 'Dừng chờ người dùng chọn số # khác'}.",
                ],
            )
            update_processed_urls([url], "skipped_thin", titles={url: title}, reason=q_reason)
            board.record_fallback_history(gate_status, q_reason)
            if has_next:
                continue
            return 2

        q_check = manifest_meta.get("quality_check", "PASS")
        board.finish_stage("gate", "XONG", note=f"{q_check}: {word_count} từ, {img_count} ảnh hợp lệ")

        raw_rel = f"assets/{slug}/raw_article.md"
        manifest_rel = f"assets/{slug}/manifest.json"
        expected_out = (
            f"output/{slug}/article_data.json" if args.channel == "web"
            else (f"output/{slug}/facebook_post.md" if args.channel == "fb" else f"output/{slug}/video_script.json")
        )
        handoff_lines = [
            f"Bài bàn giao: [{label}] {title or slug} (kênh: {args.channel})",
            f"Số từ: {word_count} từ | Số ảnh hợp lệ: {img_count} ảnh ({q_check})",
            f"Đường dẫn nguồn: {raw_rel} | {manifest_rel}",
            f"Yêu cầu xuất: {expected_out} + output/{slug}/handoff_status.json",
        ]
        if expanded_url:
            handoff_lines.insert(2, f"Nguồn dự án mở rộng: {expanded_url}")
        board.add_dialog("[ANTIGRAVITY -> CLAUDE]", handoff_lines)

        if args.dry_run_prompt:
            log("\n--- DRY RUN PROMPT ---")
            log(build_claude_prompt(slug, args.channel, url, manifest_meta))
            board.set_final_status("DRY RUN")
            return 0

        # --- CHẶNG 3/4: CLAUDE BIÊN TẬP ---
        board.start_stage("claude", note=f"Đang chạy claude -p --model {args.model} (tự thẩm định & biên tập)...")
        try:
            handoff, claude_meta = run_stage3_claude(
                claude_bin=claude_bin,
                slug=slug,
                channel=args.channel,
                url=url,
                manifest_meta=manifest_meta,
                model=args.model,
                timeout=args.timeout,
            )
        except Exception as e:
            board.finish_stage("claude", "LỖI", note=str(e))
            board.add_dialog("[CLAUDE -> ANTIGRAVITY]", [f"Lỗi thực thi Claude Code: {e}"])
            return 1

        if not isinstance(handoff, dict) or not handoff.get("status"):
            err_msg = f"Không tìm thấy hoặc không đọc được output/{slug}/handoff_status.json."
            board.finish_stage("claude", "LỖI", note=err_msg)
            details = [err_msg]
            if claude_meta.get("result"):
                details.append(f"Phản hồi Claude: {str(claude_meta['result'])[:400]}")
            board.add_dialog("[CLAUDE -> ANTIGRAVITY]", details)
            return 1

        status = str(handoff.get("status", "")).strip().upper()
        turns = claude_meta.get("num_turns")
        turns_txt = f" | {turns} lượt công cụ" if turns is not None else ""

        if status == "REJECTED":
            reason = handoff.get("reason") or "Claude từ chối ở vòng thẩm định chất lượng kỹ thuật."
            claude_stage_status = "CHUYỂN DỰ PHÒNG" if has_next else "TỪ CHỐI"
            board.finish_stage("claude", claude_stage_status, note=f"REJECTED: {reason[:90]}")
            board.add_dialog(
                "[CLAUDE -> ANTIGRAVITY]",
                [
                    f"Trạng thái: REJECTED{turns_txt}",
                    "Case CTA: Không xuất bản (từ chối ở Self-Review Gate)",
                    f"Lý do: {reason}",
                    f"Hành động: Đánh dấu `skipped` -> {'Chuyển sang ' + targets[idx + 1]['label'] if has_next else 'Dừng chờ chọn số # khác'}.",
                ],
            )
            update_processed_urls([url], "skipped", titles={url: title}, reason=reason)
            board.record_fallback_history(claude_stage_status, reason)
            if has_next:
                continue
            return 2

        if status != "READY":
            err_msg = f"Trạng thái không hợp lệ trong handoff_status.json: '{status}'"
            board.finish_stage("claude", "LỖI", note=err_msg)
            board.add_dialog("[CLAUDE -> ANTIGRAVITY]", [err_msg])
            return 1

        case_label = format_case_cta(handoff.get("case"))
        summary = handoff.get("summary") or "Đạt chuẩn kỹ thuật và 5 chốt kiểm duyệt Hatakey."
        out_file_rel = handoff.get("output_file") or expected_out
        board.finish_stage("claude", "XONG", note=f"READY | {case_label}{turns_txt}")
        board.add_dialog(
            "[CLAUDE -> ANTIGRAVITY]",
            [
                f"Trạng thái: READY{turns_txt}",
                f"Case CTA đã chọn: {case_label}",
                f"Lý do / Tóm tắt: {summary}",
                f"Tệp bàn giao: {out_file_rel}",
            ],
        )

        # --- CHẶNG 4/4: ĐÓNG GÓI WORD & CHỐT RADAR ---
        if args.channel == "web":
            board.start_stage("package", note="Đang chạy scripts/build_docx.py tạo Word + thư mục images/ rời...")
            try:
                pkg = run_stage4_package_web(slug=slug, handoff=handoff, folder_override=args.folder)
            except Exception as e:
                board.finish_stage("package", "LỖI", note=str(e))
                board.add_dialog("[ANTIGRAVITY]", [f"Lỗi chặng 4/4 (Đóng gói Word): {e}"])
                return 1

            update_processed_urls([url], "approved", titles={url: title})
            docx_rel = str(pkg["docx_path"].relative_to(BASE_DIR))
            imgs_rel = str(pkg["images_dir"].relative_to(BASE_DIR)) + "/"
            json_rel = str(pkg["article_json"].relative_to(BASE_DIR))
            email_rel = str(pkg["email_path"].relative_to(BASE_DIR)) if pkg.get("email_path") else ""

            board.finish_stage("package", "XONG", note=f"{docx_rel} + {pkg['png_count']} ảnh rời (approved)")
            deliverables = {
                "Kênh / Case CTA": f"web | {format_case_cta(pkg['case'])}",
                "JSON biên tập": json_rel,
                "File Word (.docx)": docx_rel,
                "Thư mục ảnh rời": f"{imgs_rel} ({pkg['png_count']} file .png)",
                "Trạng thái Radar": f"approved ({url})",
            }
            if email_rel:
                deliverables["Mẫu email duyệt"] = email_rel

            board.add_dialog(
                "[ANTIGRAVITY -> HOÀN TẤT]",
                [
                    f"File Word: {docx_rel}",
                    f"Thư mục ảnh rời: {imgs_rel} ({pkg['png_count']} file .png)",
                    f"Radar: approved | Live Board: {LIVE_BOARD_PATH.relative_to(BASE_DIR)}",
                ],
            )
            board.set_final_status("HOÀN TẤT", deliverables=deliverables)
            return 0

        # Kênh Facebook / Video
        board.start_stage("package", note=f"Đang xác thực thành phẩm kênh {args.channel} & cập nhật Radar...")
        expected_path = BASE_DIR / out_file_rel
        if not expected_path.exists():
            err_msg = f"Claude báo READY nhưng không thấy tệp thành phẩm: {out_file_rel}"
            board.finish_stage("package", "LỖI", note=err_msg)
            board.add_dialog("[ANTIGRAVITY]", [err_msg])
            return 1

        update_processed_urls([url], "approved", titles={url: title})
        board.finish_stage("package", "XONG", note=f"Đã chốt {out_file_rel} (approved)")
        deliverables = {
            "Kênh / Case CTA": f"{args.channel} | {case_label}",
            "Thành phẩm": out_file_rel,
            "Trạng thái Radar": f"approved ({url})",
        }
        board.add_dialog(
            "[ANTIGRAVITY -> HOÀN TẤT]",
            [
                f"Thành phẩm ({args.channel}): {out_file_rel}",
                f"Radar: approved | Live Board: {LIVE_BOARD_PATH.relative_to(BASE_DIR)}",
            ],
        )
        board.set_final_status("HOÀN TẤT", deliverables=deliverables)
        return 0

    return 2


def main():
    parser = argparse.ArgumentParser(
        description="Hatakey Orchestrator: Điều phối tự động Antigravity (fetch + build_docx) <-> Claude Code (claude -p)."
    )
    parser.add_argument("--pick", type=int, help="Số thứ tự # bài chọn trong output/radar/shortlist.json (bắt đầu từ 1).")
    parser.add_argument("--url", "-u", type=str, help="URL bài viết trực tiếp (thay cho --pick).")
    parser.add_argument("--slug", "-s", type=str, help="Slug tùy chọn cho bài chính.")
    parser.add_argument("--fallback", type=int, nargs="+", help="Số thứ tự # bài dự phòng trong shortlist.json (có thể truyền 1 hoặc nhiều số).")
    parser.add_argument("--channel", "-c", type=str, choices=["web", "fb", "video"], default="web",
                        help="Kênh xuất bản: web (mặc định), fb, hoặc video.")
    parser.add_argument("--model", "-m", type=str, default="sonnet", help="Model Claude Code (mặc định: sonnet).")
    parser.add_argument("--timeout", type=int, default=300, help="Timeout gọi claude -p tính bằng giây (mặc định: 300).")
    parser.add_argument("--folder", "-f", type=str, help="Tên thư mục rút gọn khi xuất Word (tùy chọn).")
    parser.add_argument("--dry-run-prompt", action="store_true", help="Chỉ chạy chặng 1-2 và in prompt gửi Claude (không gọi claude -p).")

    args = parser.parse_args()
    try:
        code = orchestrate(args)
    except Exception as e:
        log(f"\n[LỖI NGHIÊM TRỌNG]: {e}")
        sys.exit(1)
    sys.exit(code)


if __name__ == "__main__":
    main()
