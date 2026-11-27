"""Phân tích giữ chân người xem (Retention Analyzer V6 — video_studio/analyze_retention.py).

Tính năng:
- Nhận file CSV gọn chỉ 5–10 dòng điểm đọc tay từ biểu đồ Meta Business Suite / TikTok Studio
  (cột `time_s,retention_pct`, tự bỏ dấu `%` nếu có, nội suy tuyến tính nhẹ theo lưới 1 giây và ranh giới beat).
- Đối chiếu trực tiếp với `timeline.json` để tìm 3 mốc rớt người xem dốc nhất (drop-off steepest slopes).
- Xuất báo cáo UTF-8 không BOM tại `video_studio/analytics/<slug>_report.md` kèm chẩn đoán từng beat
  và đề xuất chỉnh sửa `video_studio/RULES.md` (TUYỆT ĐỐI KHÔNG tự sửa `video_studio/RULES.md`).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

try:
    from video_studio.ffmpeg_tools import configure_stdio
except ImportError:
    from ffmpeg_tools import configure_stdio

configure_stdio()

VIDEO_STUDIO_DIR = Path(__file__).resolve().parent
ANALYTICS_DIR = VIDEO_STUDIO_DIR / "analytics"


def _parse_float(raw: str) -> float | None:
    s = str(raw or "").strip().replace("%", "").replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_retention_csv(csv_path: Path) -> list[tuple[float, float]]:
    """Đọc file CSV retention gọn (5–10 dòng time_s,retention_pct), lọc trùng và sắp xếp tăng dần theo time_s."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy file CSV giữ chân: {csv_path}")

    raw_text = csv_path.read_text(encoding="utf-8-sig")
    rows = list(csv.reader(raw_text.splitlines()))
    points: list[tuple[float, float]] = []

    for r_idx, row in enumerate(rows):
        if len(row) < 2:
            continue
        t_val = _parse_float(row[0])
        p_val = _parse_float(row[1])
        if t_val is None or p_val is None:
            if r_idx == 0:
                continue  # bỏ qua dòng tiêu đề time_s,retention_pct
            continue
        points.append((max(0.0, t_val), max(0.0, min(100.0, p_val))))

    if len(points) < 2:
        raise ValueError("File CSV cần tối thiểu 2 điểm (khuyến nghị 5–10 dòng time_s,retention_pct).")

    # Gộp trùng mốc thời gian và sắp xếp tăng dần
    dedup: dict[float, float] = {}
    for t_s, pct in points:
        dedup[round(t_s, 3)] = pct
    return sorted(dedup.items(), key=lambda x: x[0])


def interpolate_retention(points: list[tuple[float, float]], t_sec: float) -> float:
    """Nội suy tuyến tính nhẹ tỷ lệ giữ chân (%) tại mốc t_sec từ các điểm đọc tay."""
    if t_sec <= points[0][0]:
        return points[0][1]
    if t_sec >= points[-1][0]:
        return points[-1][1]
    for i in range(1, len(points)):
        t0, p0 = points[i - 1]
        t1, p1 = points[i]
        if t0 <= t_sec <= t1:
            span = max(1e-6, t1 - t0)
            frac = (t_sec - t0) / span
            return p0 + (p1 - p0) * frac
    return points[-1][1]


def _flatten_timeline_beats(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    beats: list[dict[str, Any]] = []
    for sc in timeline.get("scenes") or []:
        role = str(sc.get("role") or "body")
        vo = str(sc.get("voiceover_text") or "").strip()
        words = vo.split()
        for b in sc.get("beats") or []:
            ws = b.get("word_start")
            we = b.get("word_end")
            if isinstance(ws, int) and isinstance(we, int) and words:
                snippet = " ".join(words[max(0, ws) : min(len(words), we)])
            else:
                snippet = vo
            params = b.get("params") if isinstance(b.get("params"), dict) else {}
            beats.append(
                {
                    "beat_id": str(b.get("beat_id") or f"S{sc.get('index', 0)}.{b.get('beat_index', 0)}"),
                    "role": role,
                    "shot_type": str(b.get("shot_type") or b.get("layout_type") or "unknown"),
                    "callout_style": str(b.get("callout_style") or params.get("callout_style") or ""),
                    "start_time": float(b.get("start_time", 0.0)),
                    "end_time": float(b.get("end_time", 0.0)),
                    "voiceover": snippet,
                    "is_ai_generated": bool(b.get("is_ai_generated")),
                }
            )
    outro = timeline.get("outro") or {}
    if outro.get("enabled"):
        beats.append(
            {
                "beat_id": "HatakeyOutro",
                "role": "outro",
                "shot_type": "HatakeyOutro",
                "callout_style": "",
                "start_time": float(outro.get("start_time", 0.0)),
                "end_time": float(outro.get("end_time", 0.0)),
                "voiceover": "(Outro thương hiệu Điện tử Hatakey)",
                "is_ai_generated": False,
            }
        )
    return beats


def _find_beat_at(beats: list[dict[str, Any]], t_sec: float) -> dict[str, Any] | None:
    for b in beats:
        if b["start_time"] - 0.05 <= t_sec <= b["end_time"] + 0.05:
            return b
    return beats[-1] if beats else None


def _diagnose_dropoff(drop: dict[str, Any]) -> tuple[str, str]:
    """Đưa ra chẩn đoán ngắn và đề xuất chỉnh video_studio/RULES.md (chỉ đề xuất, KHÔNG tự sửa)."""
    t_mid = float(drop["mid_time"])
    beat = drop.get("beat") or {}
    role = str(beat.get("role") or "")
    st = str(beat.get("shot_type") or "")
    cs = str(beat.get("callout_style") or "")

    if t_mid <= 4.5 or role == "hook":
        return (
            "Người xem rời ngay ở Hook (0–4.5s): câu mở đầu chưa đủ gần gũi/bất ngờ hoặc thiếu hình ảnh phần cứng thật.",
            "R2 (Hook): Rút gọn Hook còn 1 màn 3–4s hoặc chèn footage thật `hatakey_build` sớm hơn (từ 2.5–3.5s).",
        )
    if t_mid <= 10.0 or role == "overview":
        return (
            "Rớt nhịp ở đoạn chuyển Hook -> Overview: giải thích còn dài hoặc giữ sơ đồ/thẻ chữ quá lâu.",
            "R2 (Overview): Khóa chặt Hero Shot thật xuất hiện < 5.0s và giới hạn `diagram_build` dưới 4.0s.",
        )
    if st in ("kinetic_text", "diagram_build"):
        return (
            f"Rớt khi màn hình chỉ có đồ họa chữ/sơ đồ (`{st}`) kéo dài.",
            "R13: Giảm trần thẻ chữ thuần xuống <= 20% và thay bằng `focus_zoom` (`callout_pin`/`magnifier_loupe`) trên ảnh thật.",
        )
    if beat.get("is_ai_generated"):
        return (
            "Rớt ở beat dùng ảnh minh họa AI — khán giả giảm tin cậy so với ảnh mạch/thiết bị thật.",
            "R13 / Cổng nguồn: Bổ sung cảnh quay `hatakey_build` tại bàn kỹ thuật thay thế ảnh minh họa.",
        )
    if role == "cta":
        return (
            "Rớt tự nhiên ở đoạn chốt CTA trước Outro (khán giả nhận ra video sắp kết thúc).",
            "R2 (CTA): Rút CTA gọn <= 2.2s và gài câu hỏi mở ngay trên cảnh kết quả cuối thay vì ngắt sang thẻ rời.",
        )
    style_hint = f" (callout=`{cs}`)" if cs else ""
    return (
        f"Rớt dốc tại thân bài `{beat.get('beat_id', '?')}` (`{st}`{style_hint}) — nhịp thông tin hoặc chi tiết thị giác chưa kéo mắt kịp.",
        "R2 / Callout: Rút beat dài > 2.5s xuống 1.8–2.3s, đổi `callout_style` nổi bật hơn (`magnifier_loupe` / `callout_pin`) và gài cầu nối tò mò giữa ý.",
    )


def analyze_retention(
    csv_path: Path,
    timeline_path: Path,
    slug: str | None = None,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Phân tích đường cong giữ chân từ CSV + timeline.json và xuất báo cáo Markdown vào video_studio/analytics/."""
    points = load_retention_csv(csv_path)
    if not timeline_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy timeline.json: {timeline_path}")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))

    resolved_slug = str(slug or timeline.get("folder_slug") or timeline_path.parent.name or "video").strip()
    total_dur = float(timeline.get("total_duration") or points[-1][0])
    beats = _flatten_timeline_beats(timeline)

    # Tính độ dốc rớt theo từng khoảng giữa các điểm CSV gốc (và đối chiếu beat tương ứng)
    raw_segments: list[dict[str, Any]] = []
    for i in range(1, len(points)):
        t0, p0 = points[i - 1]
        t1, p1 = points[i]
        dt = max(0.1, t1 - t0)
        drop_pct = p0 - p1  # dương = rớt người xem
        slope = drop_pct / dt
        mid_t = 0.5 * (t0 + t1)
        beat = _find_beat_at(beats, mid_t)
        raw_segments.append(
            {
                "t_start": round(t0, 2),
                "t_end": round(t1, 2),
                "mid_time": round(mid_t, 2),
                "ret_start": round(p0, 1),
                "ret_end": round(p1, 1),
                "drop_pct": round(drop_pct, 1),
                "slope_pct_per_s": round(slope, 2),
                "beat": beat,
            }
        )

    # Xếp hạng theo độ dốc rớt (%/s) giảm dần, ưu tiên các đoạn có rớt thực (> 0)
    top_drops = sorted(
        raw_segments,
        key=lambda d: (d["slope_pct_per_s"], d["drop_pct"]),
        reverse=True,
    )[:3]

    # Tính nội suy giữ chân theo từng beat trong timeline.json
    beat_curve: list[dict[str, Any]] = []
    for b in beats:
        p_st = interpolate_retention(points, b["start_time"])
        p_en = interpolate_retention(points, b["end_time"])
        beat_curve.append(
            {
                **b,
                "ret_start": round(p_st, 1),
                "ret_end": round(p_en, 1),
                "beat_drop": round(p_st - p_en, 1),
            }
        )

    ret_3s = round(interpolate_retention(points, min(3.0, total_dur)), 1)
    ret_mid = round(interpolate_retention(points, total_dur * 0.5), 1)
    ret_end = round(interpolate_retention(points, min(total_dur, points[-1][0])), 1)

    report_path = out_path if out_path is not None else (ANALYTICS_DIR / f"{resolved_slug}_report.md")
    report_path.parent.mkdir(parents=True, exist_ok=True)

    lines: list[str] = [
        f"# Báo cáo Phân tích Giữ chân (Retention) — `{resolved_slug}`",
        "",
        f"- **Nguồn CSV:** `{csv_path.resolve()}` (`{len(points)}` mốc đọc tay)",
        f"- **Timeline đối chiếu:** `{timeline_path.resolve()}` (`{total_dur:.2f}s`, `{len(beats)}` beat)",
        f"- **Chỉ số nhanh (nội suy tuyến tính):** giữ lại ở `3s` = **`{ret_3s}%`**, giữa video = **`{ret_mid}%`**, cuối video = **`{ret_end}%`**",
        "",
        "## 1. Top 3 mốc rớt người xem dốc nhất",
        "",
        "| Hạng | Khoảng thời gian | Giữ chân (Đầu → Cuối) | Độ rớt & Độ dốc | Beat / Shot đối chiếu | Lời đọc tại mốc |",
        "| :---: | :---: | :---: | :---: | :--- | :--- |",
    ]

    rule_suggestions: list[str] = []
    for rank, dr in enumerate(top_drops, start=1):
        b = dr.get("beat") or {}
        bid = str(b.get("beat_id") or "N/A")
        st = str(b.get("shot_type") or "N/A")
        cs = str(b.get("callout_style") or "")
        shot_tag = f"`{bid}` ({b.get('role', '')} / `{st}`" + (f" / `{cs}`" if cs else "") + ")"
        vo_short = str(b.get("voiceover") or "").replace("|", "/")[:72]
        lines.append(
            f"| #{rank} | `{dr['t_start']:.1f}s – {dr['t_end']:.1f}s` | "
            f"`{dr['ret_start']:.1f}% → {dr['ret_end']:.1f}%` | "
            f"**-{dr['drop_pct']:.1f}%** (`{dr['slope_pct_per_s']:.2f}%/s`) | "
            f"{shot_tag} | {vo_short} |"
        )
        diag, sugg = _diagnose_dropoff(dr)
        rule_suggestions.append(f"- **Mốc #{rank} (`{dr['t_start']:.1f}–{dr['t_end']:.1f}s`, `{bid}`):** {diag}\n  - *Đề xuất cân nhắc cho `video_studio/RULES.md`:* {sugg}")

    lines.extend(
        [
            "",
            "## 2. Chẩn đoán & Đề xuất điều chỉnh `video_studio/RULES.md`",
            "",
            "> **Lưu ý vận hành V6:** Báo cáo này chỉ đưa ra đề xuất để con người duyệt — **KHÔNG tự động sửa `video_studio/RULES.md`**.",
            "",
            *rule_suggestions,
            "",
            "## 3. Đường cong giữ chân đối chiếu theo từng Beat (nội suy tuyến tính)",
            "",
            "| Beat | Mốc (s) | Role / Shot | Giữ chân (Đầu → Cuối) | Rớt trong beat |",
            "| :--- | :---: | :--- | :---: | :---: |",
        ]
    )
    for bc in beat_curve:
        lines.append(
            f"| `{bc['beat_id']}` | `{bc['start_time']:.1f}–{bc['end_time']:.1f}s` | "
            f"{bc['role']} / `{bc['shot_type']}` | `{bc['ret_start']:.1f}% → {bc['ret_end']:.1f}%` | "
            f"`-{bc['beat_drop']:.1f}%` |"
        )

    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "slug": resolved_slug,
        "report_path": str(report_path.resolve()),
        "point_count": len(points),
        "ret_3s": ret_3s,
        "ret_mid": ret_mid,
        "ret_end": ret_end,
        "top_drops": top_drops,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Hatakey Video Studio V6 — Phân tích giữ chân từ CSV gọn (5–10 dòng) đối chiếu timeline.json"
    )
    parser.add_argument("--csv", required=True, dest="csv_path", help="Đường dẫn file CSV (time_s,retention_pct)")
    parser.add_argument("--timeline", required=True, dest="timeline_path", help="Đường dẫn timeline.json của video")
    parser.add_argument("--slug", default=None, help="Tên slug video (mặc định lấy từ timeline.json)")
    parser.add_argument("--out", default=None, dest="out_path", help="Đường dẫn báo cáo .md đầu ra")
    args = parser.parse_args()

    res = analyze_retention(
        csv_path=Path(args.csv_path),
        timeline_path=Path(args.timeline_path),
        slug=args.slug,
        out_path=Path(args.out_path) if args.out_path else None,
    )
    print(f"Retention Report : {res['report_path']}")
    print(
        f"Tom tat          : 3s={res['ret_3s']}% | 50%={res['ret_mid']}% | end={res['ret_end']}% "
        f"({res['point_count']} diem CSV)"
    )
    for idx, d in enumerate(res["top_drops"], start=1):
        bid = (d.get("beat") or {}).get("beat_id", "N/A")
        print(
            f"  Top #{idx} drop: {d['t_start']:.1f}-{d['t_end']:.1f}s "
            f"(-{d['drop_pct']:.1f}%, {d['slope_pct_per_s']:.2f}%/s) @ {bid}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
