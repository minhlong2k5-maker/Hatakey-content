# Hatakey Video Studio (V6.1)

Module dựng video ngắn dọc `9:16` (`1080×1920`, `30fps`, `-14 LUFS`) cho Reels / TikTok / YouTube Shorts của **Điện tử Hatakey (`hatakey.com.vn`)** theo kiến trúc **Hybrid Python + HyperFrames (Apache-2.0)**. Toàn bộ ngưỡng định lượng nằm duy nhất trong khối ````yaml rules```` của [RULES.md](./RULES.md) (L1) và được mọi module Python parse trực tiếp qua [rules_loader.py](./rules_loader.py).

## Kiến trúc V6.1
- **Python (`rules_loader.py` + `media_prep.py` + `validate_shot_list.py` + `render_video.py` + `qa_video.py` + Growth Tools):**
  - `rules_loader.py`: đọc trực tiếp khối ````yaml rules```` trong `RULES.md` (1 nguồn sự thật duy nhất).
  - `media_prep.py`: bổ sung `--probe-url <URL>` đo thực tế HTTP 200 ảnh `≥ 800px` (`usable_images_800px`, `has_pcb_hero`, `copyright_flag`, `probe_verdict`) trước khi Scout đề xuất bài; cổng duyệt nguồn `--check-source`, bản quyền YouTube (`reference_only` mặc định), `--shoot-list <slug>`.
  - `validate_shot_list.py`: **cổng chặn cứng** kiểm tra `facts[]` (mọi số liệu đọc/hiển thị bắt buộc có trích dẫn gốc, `owner: writer`), `hook_candidates[]` 4 tiêu chí, chế độ đại chúng, quy đổi tiền tệ/đơn vị, Hero Shot thật `< 6.0s`, chặn ảnh log/terminal chữ nhỏ trên `focus_zoom`, ảnh `ai_generated` bắt buộc nhãn `"Minh họa"`, `magnifier_loupe ≥ 400px`, và R2–R13.
  - `qa_video.py`: kiểm định tự động V6.1 gồm **`STALE_SCRIPT`**, **`FACTS`**, assert bằng code trên **`qa/layout_report.json`** (mọi chữ kể cả phụ đề `≥ 36px` & lề `≥ 64px`, `chapter_badge ≥ 192px`, `top_label ≥ 260px`, `logo_clearance ≥ 24px`), FFmpeg R1a/R1b, R14 `YAVG`, **R15** (`ΔYAVG ≤ 60/255`), **AudioBGM** (`≥ -28.0 dBFS`), Loudness `-14 LUFS`, xuất `qa/contact_sheet.png` và `qa/verdict.json`.
  - `tts_engine.py`, `audio_presets.py`, `analyze_retention.py`, `asset_fetcher.py`: bảo toàn trọn vẹn các tính năng V6 (tách cụm viết tắt in hoa, kho 4 mood BGM không tổng hợp + 8 nhóm SFX CC0, dBFS/RMS mixing, phân tích retention, tải icon/B-roll hợp pháp).
- **HyperFrames (`hyperframes_renderer.py` + `hyperframes/`):**
  - Bố cục 9:16 thoáng đầy (vùng hình kéo tới `65%` chiều cao `y=240..1248px`, phụ đề `68%–76%`, chừa `~18%` đáy + mép phải), sửa timing `counter_card` (`< 20` hiện thẳng, `≥ 20` đếm xong trước khi giọng đọc chạm tới số), crossfade mượt Hook 1 → Hook 2 và cuối → `HatakeyOutro` (0 khung tối trống).
  - 5 kiểu `callout_style` + 3 shot **"Sân khấu vô cực" (Infinite-Stage / 200Lab Style)**: `stage_morph` (6–12s liên tục), `borderless_kinetic` (`word_synced_reveal` + `pinned_context_card`), `scrolling_ui_card` (danh sách UI `≥ 36px` tự cuộn mượt), và chế độ `minimal_chrome: true` (ẩn progress bar, phụ đề 3–5 từ không hộp nền đặc + Micro-SFX `pop_soft` tuân thủ R8).
  - Hỗ trợ xuất gói dự án **OpenMotion Studio ZIP** (`--export-openmotion-zip`, 100% đường dẫn tương đối).

## Lệnh CLI thiết yếu
```powershell
# 0. Kiểm tra parse trực tiếp khối yaml rules trong RULES.md
.venv\Scripts\python.exe video_studio/rules_loader.py

# 1. Tự kiểm chứng nền tảng FFmpeg (không nới assert)
.venv\Scripts\python.exe video_studio/render_video.py --selftest

# 2. Đo thực tế tài nguyên ảnh thật >= 800px & bản quyền từ URL bài viết trước khi đề xuất
.venv\Scripts\python.exe video_studio/media_prep.py --probe-url "https://example.com/pcb-article"

# 3. Tiền kiểm cổng chặn cứng Shot List V6.1 (facts[], hook_candidates[], R2-R13)
.venv\Scripts\python.exe video_studio/validate_shot_list.py --json "video_studio/output/<slug>/video_script.json" --story "video_studio/output/<slug>/story_script.json"

# 4. Dựng video chuẩn V6.1 (tự xuất qa/layout_report.json)
.venv\Scripts\python.exe video_studio/render_video.py --json "video_studio/output/<slug>/video_script.json" --out-name "<slug>" --v4-engine hyperframes --minimal-chrome

# 5. Kiểm định QA đầy đủ (STALE_SCRIPT + FACTS + layout_report.json + R1–R15 + AudioBGM + verdict.json)
.venv\Scripts\python.exe video_studio/qa_video.py --video "video_studio/output/<slug>/final_short.mp4" --timeline "video_studio/output/<slug>/timeline.json" --round 1
```

## Lưu ý khi thử nghiệm A/B Hook (`--ab-hooks`)
- **Ưu tiên tính năng thử nghiệm Reel chính thức (Trial Reels / A/B Test)** nếu nền tảng (Meta Reels / TikTok / YouTube) hỗ trợ, để phân phối đồng đều trên cùng điều kiện thuật toán.
- Nếu phải đăng thử thủ công, hãy **so sánh tích lũy qua nhiều cặp video (tối thiểu 5–10 cặp)** thay vì kết luận từ 1 cặp đơn lẻ, nhằm tránh nhiễu do khung giờ đăng và biến động phân phối tự nhiên.

## Kho BGM miễn phí bản quyền thật (`video_studio/assets/bgm/catalog.json`)
- Hệ thống V6 **không tự sinh nhạc nền bằng code**. Hãy thả file nhạc miễn phí bản quyền thật (`.mp3` hoặc `.wav`, từ Pixabay Music / YouTube Audio Library / Mixkit không yêu cầu ghi công) vào `video_studio/assets/bgm/` cho 4 mood: `tech_pulse`, `lab_groove`, `editorial_clean`, `tension_build` và cập nhật `catalog.json` kèm `LICENSES.md`.
