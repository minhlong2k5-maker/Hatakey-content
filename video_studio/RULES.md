# LUẬT DỰNG VIDEO HATAKEY V6.1 — NGUỒN QUY CHUẨN DUY NHẤT

> **NGUYÊN TẮC TỐI THƯỢNG (L1):** Tài liệu `video_studio/RULES.md` (đặc biệt khối ````yaml rules```` bên dưới) là **NGUỒN DUY NHẤT** chứa mọi con số ngưỡng, tọa độ bố cục 9:16, tỷ lệ, thời lượng, hằng số tốc độ đọc, ngưỡng âm thanh dBFS/RMS, thang điểm Scout và bảng ánh xạ `rule → owner`. `render_video.py`, `validate_shot_list.py`, `qa_video.py`, `media_prep.py` và `hyperframes_renderer.py` **parse trực tiếp từ khối ````yaml rules````** (qua `video_studio/rules_loader.py`), tuyệt đối không hardcode lặp lại hay sao chép con số sang file skill/agent.

```yaml rules
version: "6.1"

speech:
  syllables_per_sec: 4.06
  scene_gap_sec: 0.20
  outro_duration_sec: 2.50
  target_syllables_min: 168
  target_syllables_max: 202
  target_syllables_optimal: 182

duration:
  min_sec: 45.0
  max_sec: 55.0
  preflight_min_sec: 42.5
  preflight_max_sec: 57.5
  hook_max_sec: 5.0
  hook_phrase_min_sec: 1.8
  hook_phrase_max_sec: 2.5
  hook_max_words: 12
  hook_subject_within_sec: 1.5
  overview_min_sec: 4.0
  overview_max_sec: 7.0
  body_beat_max_sec: 3.0
  stage_morph_min_sec: 6.0
  stage_morph_max_sec: 12.0
  cta_max_sec: 3.0
  visual_event_max_gap_sec: 2.0
  hero_real_visual_before_sec: 6.0

freeze:
  max_holds: 2
  max_hold_sec: 1.20
  r1a_noise: 0.003
  r1a_duration_sec: 0.50
  r1b_noise: 0.03
  r1b_duration_sec: 1.00
  r1b_max_pct: 10.0
  r1b_max_segment_sec: 1.20

layout_9x16:
  width_px: 1080
  height_px: 1920
  visual_zone_top_px: 240
  visual_zone_bottom_px: 1248
  visual_zone_height_px: 1008
  visual_zone_bottom_pct: 65.0
  subtitle_zone_top_px: 1306
  subtitle_zone_bottom_px: 1460
  subtitle_zone_pct: [68.0, 76.0]
  bottom_ui_reserve_pct: 18.0
  chapter_badge_min_y_px: 192
  logo_x_px: 40
  logo_y_px: 170
  logo_width_px: 120
  logo_clearance_px: 24
  top_label_min_y_px: 260
  dom_safe_margin_px: 64
  min_font_size_px: 36
  min_source_image_font_px: 28
  hook_min_font_px: 90
  hook_min_area_ratio: 0.25
  min_subject_fill_ratio: 0.65
  max_blurred_16x9_shots: 1
  min_loupe_crop_px: 400
  focus_zoom_log_max_lines: 6
  minimal_chrome_sub_min_words: 3
  minimal_chrome_sub_max_words: 5

content:
  default_audience_mode: "mass_appeal"
  max_main_ideas_mass_appeal: 3
  max_technical_terms_mass_appeal: 2
  max_counter_cards: 1
  counter_direct_threshold: 20
  min_distinct_shot_types: 4
  max_diagram_builds: 2
  max_image_repeats_default: 2
  max_image_repeats_multi_visual: 1
  focus_box_max_iou: 0.30
  real_visual_min_pct: 50.0
  pure_text_max_pct: 25.0
  multi_visual_text_diagram_max_pct: 30.0
  require_facts_for_v61: true

brightness:
  yavg_min_dark: 55.0
  yavg_min_light: 150.0
  max_consecutive_shot_delta: 60.0
  spotlight_vignette_max_dark: 0.28
  spotlight_vignette_max_light: 0.14

audio:
  loudnorm_target_lufs: -14.0
  loudnorm_tolerance_lufs: 1.0
  true_peak_max_dbtp: -1.0
  loudnorm_tp_dbtp: -1.5
  bgm_speech_below_voice_min_db: 15.0
  bgm_speech_below_voice_max_db: 18.0
  bgm_idle_below_voice_min_db: 6.0
  bgm_idle_below_voice_max_db: 9.0
  bgm_silence_rms_min_dbfs: -28.0
  sfx_min_gap_sec: 4.0
  max_pts_gap_sec: 0.15
  max_audio_video_drift_sec: 0.50

source_probe:
  min_usable_images_800px: 5
  min_long_edge_px: 800
  min_short_edge_px: 300
  min_real_media_readiness: 5
  scout_hatakey_fit_max: 30
  scout_hatakey_fit_knockout: 20
  scout_mass_appeal_max: 25
  scout_visual_readiness_max: 30
  scout_visual_readiness_knockout: 20
  scout_hatakey_shootable_max: 15

qa:
  max_render_rounds: 2
```

---

## 1. HẰNG SỐ TỐC ĐỘ ĐỌC CHUẨN (CHO WRITER ƯỚC LƯỢNG THỜI LƯỢNG)

Hiệu chuẩn cho giọng `vi-VN-NamMinhNeural` (`edge_rate = +12%`, đọc trực tiếp từ khối `yaml rules`):
- **`syllables_per_sec = 4.06`** âm tiết tiếng Việt/giây (đếm sau khi bung số và thuật ngữ theo `video_studio/pronunciation.json`).
- **Công thức ước lượng cho Writer:**
  - `tổng_thời_lượng_ước_tính (s) = (tổng_âm_tiết / 4.06) + (số_scene - 1) × 0.20 + 2.50 (HatakeyOutro)`
  - Khung tổng âm tiết mục tiêu để đạt **`45.0 – 55.0 giây`** (R9): **`168 – 202` âm tiết** (điểm tối ưu: **`~182` âm tiết ≈ `48.7s`**).

---

## 2. BẢNG 15 LUẬT DỰNG & KIỂM CHỨNG BẮT BUỘC (R1 – R15 + FACTS + LAYOUT_REPORT + AUDIO + STALE_SCRIPT)

| Mã | Tên luật | Quy chuẩn kỹ thuật (mọi con số khóa trong khối `yaml rules`) | Cách kiểm tra |
| :--- | :--- | :--- | :--- |
| **R1** | **Không đứng hình (2 tầng — chặn cứng)** | Đo trên vùng nội dung `crop=1080:880:0:200,scale=540:-1`, trừ tối đa `max_holds` khoảng `hold ≤ max_hold_sec`: R1a (`0` đoạn), R1b (tổng `≤ 10.0%` và không đoạn nào `> 1.20s`). Cấm dùng nhiễu nền giả. | Nhóm 1 (FFmpeg 2 tầng) |
| **R2** | **Nhịp dựng, Đại chúng ("1 Chuyện – ≤ 3 Ý – ≤ 2 Thuật ngữ"), `hook_candidates[]` & Hero Shot `< 6.0s`** | • Chế độ `mass_appeal`: tối đa `3` ý chính, `2` thuật ngữ chuyên môn, giải thích bằng ẩn dụ đời thường, **bắt buộc quy đổi** tiền tệ/đơn vị lạ sang chuẩn người Việt.<br>• **`hook_candidates[]`**: 3 phương án Hook chấm theo 4 tiêu chí: (1) chủ thể xuất hiện trong `1.5s` đầu, (2) có con số lấy từ `facts[]`, (3) có câu hỏi treo `open loop`, (4) `≤ 12` từ.<br>• **Hero Shot thật `< 6.0s` (chặn cứng):** Có ít nhất 1 shot ảnh/footage thật (không phải `ai_generated`) xuất hiện trước `6.0s`.<br>• **Nhịp beat:** Beat thân bài thường `≤ 3.0s`; riêng `stage_morph` (Sân khấu vô cực) được giữ liên tục **`6.0 – 12.0s`** không cắt slide với các mốc morph nội bộ cách nhau `≤ 2.0s`.<br>• **Không khoảnh khắc tối/chết:** Chuyển Hook 1 → Hook 2 và beat cuối → `HatakeyOutro` phải nối mượt (overlap/crossfade), cấm khung tối trống.<br>• **Cố định `beat_id`:** Khi Writer sửa lời thoại của `beat_id` nào, Director chỉ cập nhật đồng bộ đúng các `beat_id` bị đổi. | `validate_shot_list.py` + `qa_video.py` |
| **FACTS** | **Khóa mâu thuẫn số liệu (`facts[]`)** | `story_script.json` (và `video_script.json`) bắt buộc khai báo mảng `facts[]` gồm `{ "value", "unit", "quote" }` trích nguyên văn từ `raw_article.md`. Bất kỳ con số nào xuất hiện trong lời đọc hoặc trên màn hình mà **không có trong `facts[]`** → **FAIL (`owner: "writer"`)**. | `validate_shot_list.py` + `qa_video.py` |
| **R3** | **Lấp khung & Bố cục dọc 9:16 thoáng đầy** | Vùng hình/nội dung chính kéo xuống tới **`~65%` chiều cao** (`y = 240..1248px`), chủ thể chiếm `≥ 65%` vùng nội dung, tối đa `1` shot nền mờ 16:9. | Nhóm 3 (`layout_report.json` + `contact_sheet.png`) |
| **R4** | **Cỡ chữ thực đo bằng code (`≥ 36px`) & Loupe `≥ 400px`** | • Mọi chữ hiển thị trên màn hình (kể cả dòng phụ trong thẻ và phụ đề) phải có `font_size_px ≥ 36` (assert tự động trên `qa/layout_report.json`).<br>• **`magnifier_loupe`:** vùng crop gốc `≥ 400px` cả rộng & cao.<br>• **Ảnh chụp log/terminal trên `focus_zoom`:** chỉ hợp lệ nếu `≤ 6` dòng ở cỡ `≥ 36px`; nếu không đạt bắt buộc đổi sang `scrolling_ui_card` hoặc `borderless_kinetic` (trích 1–3 dòng) và **KHÔNG** tính vào R13 hình thật. | `validate_shot_list.py` + `qa/layout_report.json` + `qa_video.py` |
| **R5** | **Vùng phụ đề `68%–76%` & Chừa 18% đáy + mép phải** | Phụ đề đặt trong dải **`68%–76%` chiều cao** (`y = 1306..1460px`), chừa `~18%` dưới đáy và mép phải cho cụm nút Shorts/TikTok/Reels. Cấm tách từ có dấu gạch nối. Khi bật `minimal_chrome: true`: ẩn progress bar và hộp nền đặc của phụ đề, hiển thị `3–5` từ/lần sắc nét (`≥ 36px`, có drop-shadow). | `subtitles.ass` + `qa/layout_report.json` |
| **R6** | **Logo xanh gốc, Vùng an toàn Logo & `chapter_badge ≥ 192px`** | • Logo `#0CAD4B` trên viên trắng `rgba(255,255,255,0.92)` tại `(40, 170)`, rộng `120px`.<br>• Mọi nhãn nửa trên `y ≥ 260px`; mọi phần tử cách `#logo-pill` **`≥ 24px`**.<br>• **`chapter_badge`** đặt thấp hơn `~10%` chiều cao từ mép trên (**`y ≥ 192px`**) để không bị thanh tab trên của TikTok che. | `check_dom_bounds.mjs` + `qa/layout_report.json` |
| **R7** | **Thẻ KPI chuẩn & Timing bộ đếm số** | Tối đa `1` thẻ `counter_card` / video. **Timing V6.1:** Số **`< 20`** hiện thẳng không chạy đếm; số **`≥ 20`** phải chạy đếm xong **trước khi giọng đọc chạm tới con số đó**. | `validate_shot_list.py` + `hyperframes_renderer.py` |
| **R8** | **Kỷ luật SFX (8 nhóm CC0 + Micro-SFX mềm)** | Tối đa `1` SFX / `4.0s` (khoảng cách `≥ 4.0s` tính cả Micro-SFX mềm và `outro_ding` tại `+0.55s` của Outro). | `timeline.json` `sfx_events` |
| **R9** | **Tổng thời lượng chuẩn** | Tổng thời lượng video nằm trong **`45.0 – 55.0 giây`** (gồm `HatakeyOutro` `2.5s`). | FFprobe duration |
| **R10** | **Frame 0 đọc được khi tắt tiếng** | Tại `t = 0.0–0.5s`, tiêu đề lớn Hook `≥ 90px`, chiếm `≥ 25%` diện tích khung, gọi thẳng chủ thể. | Layout + `contact_sheet.png` |
| **R11** | **Đa dạng shot & Callout theo mục đích** | Không lặp `shot_type` liên tiếp; `≥ 4` loại shot / video; chọn `callout_style` theo mục đích. | `validate_shot_list.py` + `qa_video.py` |
| **R12** | **Chống lặp ảnh & sơ đồ** | Nguồn ít ảnh: mỗi ảnh `≤ 2` lần (lần 2 khác `focus_box` `IoU < 0.30` hoặc `split_compare`); Multi-Visual Mode: mỗi ảnh/clip `≤ 1` lần; `diagram_build ≤ 2`. | `validate_shot_list.py` + `qa_video.py` |
| **R13** | **Tỷ lệ hình thật, Cấm ảnh AI giả vật thật & Cấm ảnh log chữ nhỏ** | Hình thật `≥ 50.0%` (loại trừ `ai_generated`, `scrolling_ui_card`, `borderless_kinetic`, `stage_morph` thuần vector và ảnh chụp log chữ nhỏ); ảnh `ai_generated` bắt buộc có nhãn `"Minh họa"`; thẻ chữ thuần `≤ 25.0%`. | `validate_shot_list.py` + `qa_video.py` |
| **R14** | **Độ sáng trung bình khung hình (`YAVG`)** | Theme `dark`: `YAVG ≥ 55.0/255` (vignette `≤ 0.28`); Theme `light_editorial`: `YAVG ≥ 150.0/255` (vignette `≤ 0.14`). | FFmpeg `signalstats` |
| **R15** | **Đồng nhất độ sáng liên shot (Chống nhấp nháy)** | Chênh lệch `|YAVG(shot[i]) - YAVG(shot[i-1])| ≤ 60.0 / 255` giữa 2 shot liên tiếp; cấm trộn nền tối vào `light_editorial`. | FFmpeg `signalstats` per-shot |
| **DOM / LAYOUT** | **Hộp bao & Cỡ chữ thực (`qa/layout_report.json`)** | Xuất `qa/layout_report.json` ghi `font_size_px` và `bbox` mọi lớp chữ tại đầu/giữa/cuối mỗi beat. Assert tự động: mọi chữ `≥ 36px`, lề an toàn chung **`≥ 64px`** (`left ≥ 64`, `right ≤ 1016`, `top ≥ 64`, `bottom ≤ 1856`), `logo_clearance ≥ 24px`, `top_label y ≥ 260px`, `chapter_badge y ≥ 192px`. | `check_dom_bounds.mjs` + `qa/layout_report.json` + `qa_video.py` |
| **Audio/Đen** | **Chuẩn phát sóng, Cân bằng BGM dBFS/RMS & Toàn vẹn** | `-14.0 ± 1.0 LUFS`, `TP ≤ -1.0 dBTP`; BGM khi có giọng thấp hơn `15–18 dB`, khoảng nghỉ & `0–0.8s` thấp hơn `6–9 dB` (`≈ -24 dBFS`), cổng RMS khoảng nghỉ **`≥ -28.0 dBFS`**; `0` PTS gap `> 0.15s`, `0` khung đen. | FFmpeg `loudnorm` + RMS + `blackdetect` |
| **STALE_SCRIPT** | **Chống render lại kịch bản cũ** | `mtime` của `story_script.json` & `video_script.json` bắt buộc `≥ mtime` của `video_studio/RULES.md`. | `qa_video.py` |

---

## 3. BẢNG ÁNH XẠ CHỦ SỞ HỮU LỖI (`rule → owner`) CHO `qa/verdict.json`

| Chủ lỗi (`owner`) | Các nhóm lỗi thuộc trách nhiệm sửa |
| :--- | :--- |
| **`writer`** | • **R9** (thời lượng ngoài `45–55s`), **`STALE_SCRIPT`** (`story_script.json` cũ hơn `RULES.md`).<br>• **`FACTS`**: bất kỳ con số nào trong lời đọc hoặc trên màn hình không có trong `facts[]` trích từ `raw_article.md`.<br>• Vi phạm `mass_appeal` (`> 3` ý chính / `> 2` thuật ngữ), quên quy đổi tiền tệ/đơn vị, thiếu `hook_candidates[]` chấm 4 tiêu chí, sai Case CTA, PR hãng thứ ba, thiếu `pronunciation_overrides`. |
| **`director`** | • **`STALE_SCRIPT`** (`video_script.json` cũ hơn `RULES.md`), **R1a/R1b**, **R2** (nhịp beat, Hero Shot `< 6.0s`, khoảng tối chuyển thẻ), **R3**, **R4** (chữ `< 36px`, loupe `< 400px`, ảnh log `> 6` dòng), **R5**, **R6** (`chapter_badge < 192`, nhãn `< 260`, logo `< 24px`), **R7** (timing đếm số), **R8**, **R10**, **R11**, **R12**, **R13**, **R14**, **R15**, **`AudioBGM`**, **`DOM`/`LAYOUT`** (`qa/layout_report.json` cỡ chữ `< 36px` hoặc lề `< 64px`). |

---

## 4. MODULE `HatakeyOutro` VECTOR REVEAL PIXEL-EXACT (`2.5s`)
- Đặt tại `video_studio/hyperframes/HatakeyOutro/`, tự ghép cuối mọi video (cấm khai báo Outro trong `scenes`), crossfade nối mượt từ beat cuối (0 khoảng tối/chết), trích path trực tiếp từ `video_studio/assets/hatakey_logo.svg` rồi crossfade pixel-exact sang `hatakey_logo.png` (`#0CAD4B`), duy nhất `1` SFX `outro_ding` tại `+0.55s`, chữ phụ `≥ 36px`, lề `≥ 64px`.

---

## 5. CỔNG DUYỆT NGUỒN, BẢN QUYỀN, `--probe-url` & PHÂN LOẠI MEDIA
- **10 `shot_type` đang hoạt động (tương thích ngược 100%):**
  - Cốt lõi: `kinetic_text`, `focus_zoom`, `diagram_build`, `split_compare`, `counter_card`, `broll`, `screen_rec`.
  - **Sân khấu vô cực V6.1 (200Lab Style):** `stage_morph`, `borderless_kinetic`, `scrolling_ui_card`.
- **3 `shot_type` CẤM CHỌN:** `trace_draw`, `log_scroll`, `pcb_3d_orbit`.
- **Cổng kiểm tra tài nguyên ảnh thật trước khi đề xuất (`python video_studio/media_prep.py --probe-url <URL>`):**
  - Xuất JSON: `usable_images_800px`, `has_pcb_hero`, `copyright_flag` (`SAFE_TECH_SOURCE` | `RESTRICTED_EDITORIAL_MEDIA`), `probe_verdict` (`PASS` | `REJECT_WEAK_ASSETS`).
  - **Chặn cứng ngay ở vòng đề xuất:** Bài web có `usable_images_800px < 5` HOẶC `has_pcb_hero == false` HOẶC `copyright_flag == RESTRICTED_EDITORIAL_MEDIA` → **TỰ ĐỘNG LOẠI**.
- **Cổng bản quyền YouTube:** Mặc định `reference_only` (chỉ tham khảo, cấm đưa lên video); chỉ dùng `youtube_clip` khi có license `CC-BY` | `permitted` | `hatakey_owned` kèm ghi nguồn rõ.
- **Cấm ảnh AI giả vật thật:** Mọi ảnh `ai_generated` không tính vào R13/Readiness và bắt buộc gắn nhãn `"Minh họa"`.

---

## 6. LỚP ĐỒ HỌA V6.1: CALLOUT THEO MỤC ĐÍCH & "SÂN KHẤU VÔ CỰC" (INFINITE-STAGE)

### A. 5 kiểu `callout_style` trên `focus_zoom` (chọn theo mục đích)
- `callout_pin` (gọi tên 1 linh kiện cụ thể → `data_blip`), `magnifier_loupe` (phóng `2×` giữ toàn cảnh, khóa crop gốc `≥ 400px` → `ui_click_crisp`), `full_bleed_pan` (toàn cảnh vật thể tràn khung mượt → `whoosh_tech`), `radar_ring` (chỉ khu vực/khối trên bo mạch → `data_blip`), `rect_zoom` (khoanh khối giao diện/bảng lớn → `ui_click_crisp`).

### B. 4 thành phần Motion Graphics "Sân khấu vô cực" (V6.1)
1. **`stage_morph` (6–12s liên tục không cắt slide):** 1 chủ thể SVG trung tâm cố định (chip, PCB, nguồn GaN...) + `context_phases[]` trượt đổi trên/dưới + `bezier_branches[]` (3–5 đường cong Bezier SVG tự vẽ nét tới node vệ tinh) + `pop_bubbles[]` (bong bóng nhãn 2–3 từ bật spring pop-up khớp `word_timestamps`) + `outline_wrap` (viền nét phát sáng tự vẽ quanh chủ thể chốt ý).
2. **`borderless_kinetic` (Chữ lớn không viền + Vật thể neo góc):** Bỏ khung hộp chữ nhật cứng, đặt chữ lớn trực tiếp trên nền tối sâu có quầng sáng `radial-gradient` dịu hoặc nền sáng `light_editorial`, `word_synced_reveal` tô màu từ khóa + icon chốt câu + tùy chọn `pinned_context_card` (ảnh mở lớn giây đầu rồi thu nhỏ mượt lên góc trên phải, `y ≥ 260px`, không chạm logo Hatakey).
3. **`scrolling_ui_card` (Thẻ UI mô phỏng tự cuộn mượt):** Thẻ danh sách sạch cỡ chữ `≥ 36px` tự cuộn dọc mượt (`scrollY`), thay thế ảnh chụp màn hình/log chữ nhỏ (không tính vào R13 ảnh thật).
4. **`minimal_chrome: true` & Micro-SFX mềm:** Ẩn progress bar, bỏ hộp nền đặc phụ đề (chỉ hiện `3–5` từ/lần sắc nét `≥ 36px` có drop-shadow, tô màu từ đang đọc) + gắn Micro-SFX `pop_soft` khớp điểm thẻ thu nhỏ / icon bật / bong bóng nảy (qua bộ lọc R8 `≥ 4.0s`).

---

## 7. PHÁT ÂM (`pronunciation_guard`), TÁCH CỤM VIẾT TẮT & GIỌNG THU THẬT
- Chỉ chạy trên `tts_text`, tuyệt đối không sửa phụ đề. Tự chèn dấu phẩy nghỉ nhẹ giữa 2 cụm viết tắt in hoa liền nhau (`GPU USB` → `GPU, USB`, `USB CDC` → `USB, CDC`), giữ nguyên `pronunciation.json`, hỗ trợ `\bCH\d+[A-Z0-9]*\b`, `pronunciation_overrides`, và `tts_provider: "recorded"`.

---

## 8. THEME, KHO BGM KHÔNG TỔNG HỢP, MIX dBFS/RMS & 8 NHÓM SFX CC0
- 2 theme (`dark` | `light_editorial`) nhất quán tuyệt đối (đạt R14 & R15).
- Kho 4 mood BGM tại `video_studio/assets/bgm/catalog.json` (`tech_pulse`, `lab_groove`, `editorial_clean`, `tension_build`) — **KHÔNG tự sinh nhạc nền bằng code**.
- 8 nhóm SFX CC0 tại `video_studio/assets/sfx/catalog.json`: `data_blip`, `ui_click_crisp`, `whoosh_tech`, `wipe_digital`, `pop_soft`, `counter_tick`, `reveal_chime`, `outro_ding`.

---

## 9. TRỤC NỘI DUNG HATAKEY ("VÒNG TRÒN GIAO NHAU"), THANG ĐIỂM CÓ ĐIỂM LIỆT & CÔNG CỤ TĂNG TRƯỞNG
- **4 trụ cột bắt buộc (ít nhất 1 trụ cột là nhân vật chính):**
  1. Bo mạch PCB (1–32 lớp, FPC/Rigid-Flex, mạch nhôm/đồng, độ dày đồng, via, lỗi gia công).
  2. Gia công PCBA (SMT/DIP/BGA, kỹ thuật hàn lắp, kiểm tra mạch).
  3. Linh kiện điện tử chính hãng (tụ, MOSFET, IC nguồn, GaN, phân biệt linh kiện thật–giả).
  4. Thiết kế Layout PCB & Công cụ EDA (Altium, KiCad, chống nhiễu, tản nhiệt, AI hỗ trợ vẽ mạch).
- **Danh sách LOẠI THẲNG (Hard Reject):** Review đồ tiêu dùng thuần túy không đi sâu bo mạch (AirPods giả nhét cục tạ, vỏ nhựa), tin an ninh mạng/hacking không đi sâu phần cứng (cáp gián điệp O.MG), nguồn ảnh báo chí/chụp CT thương mại độc quyền (như Lumafield CT).
- **Thang điểm Scout 100 điểm (có điểm liệt):**
  - `hatakey_fit` (`0–30`, **ĐIỂM LIỆT `< 20` → LOẠI NGAY**)
  - `mass_appeal` (`0–25`)
  - `visual_readiness` (`0–30`, **ĐIỂM LIỆT `< 20` → LOẠI NGAY**, chỉ chấm từ kết quả thật của `--probe-url`)
  - `hatakey_shootable` (`0–15`; bài tự quay `hatakey_build` gắn nhãn `[Cần Hatakey tự quay 30s]` + 3 góc máy gợi ý)
- **Công cụ tăng trưởng:** `--ab-hooks`, `analyze_retention.py`, `--export-openmotion-zip`, `media_prep.py --shoot-list <slug>`, `media_prep.py --probe-url <URL>`.
