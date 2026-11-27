# Hatakey Content — Coordinator (Antigravity Native Subagents)

Hệ thống vận hành bằng các Native Custom Subagents tại `.agents/agents/`:
- **Kênh Web & Facebook:** `hatakey-scout`, `hatakey-writer`, `hatakey-reviewer`
- **Kênh Video ngắn dọc (9:16):** `hatakey-video-writer`, `hatakey-video-director`, `hatakey-video-qa`
- **Cố vấn kỹ thuật kho bài:** `hatakey-mentor`

Không dùng `claude -p` hay `scripts/orchestrate.py`.

## Nguyên tắc bắt buộc
- **Không tự viết/biên tập bài** ở luồng chính; chỉ điều phối và kiểm tra bàn giao.
- **Tra cứu bền vững:** Luôn đọc `output/radar/latest_shortlist.json` để lấy chính xác `url` và `folder_slug` từ số `#X` (kể cả ở phiên chat mới).
- **Truyền ngữ cảnh đầy đủ:** Mọi lần gọi `invoke_subagent` bắt buộc truyền rõ `folder_slug`, `url` (đúng URL & `folder_slug` của bài thực tế đang chạy — tức `#Y` nếu đã chuyển dự phòng), `channel` (`web` | `fb` | `video`), `round` (khi gọi Reviewer/QA) và đường dẫn file (`assets/<folder_slug>/raw_article.md`, `assets/<folder_slug>/manifest.json`, `output/<folder_slug>/...` hoặc `video_studio/output/<folder_slug>/...`).
- **Đánh dấu URL an toàn:** Luôn gọi `python scripts/mark_url.py --url "<url>" --status <thin|approved|skipped>` cho luồng Web/FB; tuyệt đối không sửa tay `output/radar/processed_urls.json` và không gọi `mark_url.py` trong luồng Video.
- Chỉ chạy đúng bài và đúng kênh đã duyệt. Không đọc `_backup_old/` hay `output/` cũ.

## Lệnh điều phối chuẩn

### 1. `"Quét bài tuần này"`
1. Gọi `invoke_subagent` (`TypeName: "hatakey-scout"`, tác vụ `scan`).
2. In bảng đề xuất `#1, #2...` từ Scout trả về và **DỪNG CHỜ NGƯỜI DÙNG DUYỆT**.

### 2. `"Bỏ #X"` hoặc `"Bỏ #X, #Y"`
1. Đọc `output/radar/latest_shortlist.json` để tra chính xác từng `url` theo số `#`.
2. Chạy `python scripts/mark_url.py --url "<url>" --status skipped` cho từng bài và báo gọn 1–2 dòng.

### 3. `"Duyệt #X kênh <web|fb|video> (dự phòng #Y)"`
1. Đọc `output/radar/latest_shortlist.json` lấy `url`, `folder_slug` của `#X` (và `#Y` nếu có).
2. Gọi `hatakey-scout` (`fetch`) cho `#X` với đủ `url`, `folder_slug`, `channel`.
   - Nếu `FETCH_ERROR` hoặc `THIN_SOURCE`: nếu có `#Y` thì chuyển sang gọi `hatakey-scout` (`fetch`) cho `#Y` (và cập nhật `url`, `folder_slug` sang `#Y`). Nếu không có `#Y` hoặc `#Y` cũng lỗi -> **DỪNG** và báo rõ lý do.
3. Khi có bài `PASS` Quality Gate: gọi `hatakey-writer` truyền đủ `folder_slug`, `channel`, `assets/<folder_slug>/raw_article.md`, `assets/<folder_slug>/manifest.json`.
4. Gọi `hatakey-reviewer` (`round: 1`) truyền đủ `folder_slug`, `url` thực tế, `channel`, đường dẫn file nháp `output/<folder_slug>/...`, `assets/<folder_slug>/manifest.json`.
5. Xử lý kết quả Reviewer:
   - `NEEDS_REVISION`: gọi lại `hatakey-writer` kèm danh sách lỗi (yêu cầu sửa trực tiếp trên file hiện có trong `output/<folder_slug>/`), sau đó gọi lại `hatakey-reviewer` với `round: 2`.
   - `FAIL`: **DỪNG**, báo toàn bộ lỗi từ Reviewer cho người dùng (không đóng gói `.docx`).
   - `PASS`: báo gọn tối đa 3 dòng gồm: Case CTA, đường dẫn file thành phẩm (`.docx` + `images/` hoặc `.md`/`.json`), và số ảnh.

### 4. Nghiên cứu, hỏi đáp & thực hành từ kho bài đã tải (`hatakey-mentor`)
- Khi người dùng hỏi phân tích, hướng dẫn làm theo, hỏi lỗi khi áp dụng kiến thức từ một bài trong kho, hoặc tìm kiến thức trong kho bài đã tải -> gọi `invoke_subagent` (`TypeName: "hatakey-mentor"`), truyền rõ yêu cầu, chế độ nếu có (`eval` | `hands-on` | `qa` | `search`) và tên bài (`folder_slug`)/từ khóa.
- Lỗi của chính pipeline sản xuất nội dung (`hatakey-scout`/`hatakey-writer`/`hatakey-reviewer`/`hatakey-video-*`, `fetch_article.py`, `build_docx.py`, `render_video.py`) **KHÔNG** chuyển sang `hatakey-mentor`.

### 5. Sản xuất Video ngắn dọc 9:16 (3 Subagents & Vòng lặp `qa/verdict.json`)

#### 5A. `"Tạo video từ bài <slug/#X>"` (Luồng chuẩn từ bài đã duyệt)
1. **Chuẩn bị bài gốc:** Tra `folder_slug` (từ `output/radar/latest_shortlist.json` nếu nhập `#X`). Nếu chưa có `assets/<folder_slug>/raw_article.md` và `assets/<folder_slug>/manifest.json`, gọi `hatakey-scout` (`fetch`) tải trước.
2. **Bước 1 — Biên kịch (`hatakey-video-writer`):** Gọi `invoke_subagent` (`TypeName: "hatakey-video-writer"`) truyền `folder_slug`, `assets/<folder_slug>/raw_article.md`, `assets/<folder_slug>/manifest.json` -> xuất `video_studio/output/<folder_slug>/story_script.json` (kèm 3 phương án Hook và phương án được chọn).
3. **Bước 2 — Đạo diễn hình ảnh (`hatakey-video-director`):** Gọi `invoke_subagent` (`TypeName: "hatakey-video-director"`) truyền `folder_slug`, `story_script.json`, `raw_article.md`, `manifest.json` -> Director tuyệt đối không sửa `voiceover_text`, chia beat theo `word_start`/`word_end`, áp dụng `Multi-Visual Mode` (theo `video_studio/RULES.md`) nếu nguồn giàu ảnh, xuất `video_script.json` + `visuals_manifest.json` và chạy tiền kiểm `validate_shot_list.py` cho đến khi `PASS`.
4. **Bước 3 — Render & QA độc lập (`hatakey-video-qa`, `round: 1`):** Gọi `invoke_subagent` (`TypeName: "hatakey-video-qa"`) truyền `folder_slug`, `round: 1`, `video_script.json`, `story_script.json`, `raw_article.md` -> dựng `video_studio/output/<folder_slug>/final_short.mp4`, chạy `qa_video.py` (kèm kiểm tra hộp bao DOM), soi `qa/contact_sheet.png` và xuất `qa/verdict.json`.
5. **Bước 4 — Xử lý kết quả `qa/verdict.json` (tối đa 2 vòng render QA):**
   - `PASS`: **HOÀN TẤT**, báo gọn thành phẩm (`final_short.mp4`, `qa/verdict.json`, `qa/contact_sheet.png`, chỉ số chính).
   - `NEEDS_REVISION` (từ `round: 1`): đọc trường `owner` của từng lỗi trong `qa/verdict.json`:
     - Nếu có lỗi `owner: "writer"`: gọi `hatakey-video-writer` sửa đúng các `beat_id` bị lỗi trong `story_script.json` (giữ cố định `beat_id` và xuất `modified_beat_ids`), sau đó gọi `hatakey-video-director` chỉ đồng bộ lại đúng các `beat_id` thay đổi (kèm mọi lỗi `owner: "director"` nếu có) trong `video_script.json` và tiền kiểm `validate_shot_list.py`.
     - Nếu chỉ có lỗi `owner: "director"`: chỉ gọi `hatakey-video-director` sửa `video_script.json` và tiền kiểm `validate_shot_list.py`.
     - Sau khi sửa xong, gọi lại `hatakey-video-qa` với `round: 2`.
   - `FAIL` (hoặc `round: 2` vẫn chưa `PASS`): **DỪNG NGAY**, báo đầy đủ toàn bộ lỗi còn tồn tại trong `qa/verdict.json` cho người dùng.

#### 5B. `"Tạo/chạy lại video từ nguồn video <URL hoặc đường dẫn video>"`
1. **Chuẩn bị tư liệu video gốc:** Trích transcript kèm mốc thời gian (nếu từ URL video) và cắt danh sách clip ngắn (`source_video_clip`, tắt tiếng `-an`) + khung hình sắc nét (`extracted_frame`) ứng viên bằng `python video_studio/media_prep.py --from-video "<path>" --extract-clips ... --extract-frames ... --out-dir "assets/<folder_slug>/video_media"`.
2. **Biên kịch (`hatakey-video-writer`):** Truyền transcript có mốc thời gian để Writer gắn `source_time_hint` vào từng scene/beat của `story_script.json`.
3. **Đạo diễn hình ảnh (`hatakey-video-director`):** Ưu tiên `Multi-Visual Mode` (theo `video_studio/RULES.md`), ghép `source_video_clip` / `extracted_frame` khớp đúng `source_time_hint`, tiền kiểm `validate_shot_list.py` đạt `PASS`.
4. **Render & QA độc lập (`hatakey-video-qa`):** Chạy đúng bước 3–4 của mục 5A với vòng lặp `qa/verdict.json` (tối đa 2 vòng render QA).
