# Hatakey Content — Claude Code (vai trò: BIÊN TẬP VIÊN)

Nguồn quy tắc duy nhất: `.agentskills/` (Antigravity dùng chung, xem `GEMINI.md`).
- `agent1_researcher.md` (phân tích + Case) · `agent2_writer.md` (viết theo kênh) · `agent3_reviewer.md` (kiểm duyệt 5 chốt)
- Sub-skills: `hatakey-pcb-terminology/`, `hatakey-content-writer/`, `hatakey-visual-composer/`
- Chỉ đọc file skill cần cho bước đang làm.

## Phân công
- Antigravity: chạy `content_radar.py`, `fetch_article.py` và `build_docx.py`.
- Claude: đọc `assets/<slug>/raw_article.md` + `manifest.json` → biên tập tiếng Việt → ghi file ra `output/<slug>/`.
- KHÔNG chạy lại script cào mạng (`fetch_article.py`, `content_radar.py`, `pipeline.py --url`). Thiếu dữ liệu → báo để Antigravity tải.

## 1. Chỉ làm ĐÚNG kênh được yêu cầu
| Kênh | File xuất |
|---|---|
| `web` | `output/<slug>/article_data.json` (schema web trong agent2_writer.md, dùng cho build_docx.py) |
| `fb` | `output/<slug>/facebook_post.md` |
| `video` | `output/<slug>/video_script.json` (+ `video_script.md`) |
- Mặc định KHÔNG xuất cả 3 kênh. Chỉ làm `all` khi người dùng nói rõ.
- Chưa rõ kênh → hỏi đúng 1 câu: "Xuất kênh nào: Web, Facebook hay Video?"

## 2. Chốt duyệt săn bài
- Bảng đề xuất `#1, #2...` nằm ở `output/radar/latest_shortlist.json` (dùng chung với Antigravity). Lấy đúng `url` và `folder_slug` theo số `#`.
- KHÔNG dùng `content_radar.py --show` / `--decide` (hai lệnh này đọc file cũ `shortlist.json`, số `#` có thể lệch).
- Chỉ làm khi người dùng chọn số + kênh. Đánh dấu (chỉ kênh Web/FB): `python scripts/mark_url.py --url "<url>" --status <thin|approved|skipped>`.

## 3. Tiết kiệm token
- KHÔNG đọc `_backup_old/`, `output/` cũ, `__pycache__/` nếu không được yêu cầu.
- KHÔNG đọc trọn file lớn (`pipeline.py`, `build_docx.py`, `process_article.py`): dùng grep / đọc theo đoạn.
- KHÔNG in bài dài ra chat. Ghi thẳng vào file, rồi báo đúng 3 dòng:
  1. Case mấy (1–4) + mức tiếp thị
  2. Đường dẫn file đã xuất
  3. Danh sách ảnh (tên file SEO)

## Quy tắc nội dung cốt lõi
- Case: 1 = 0% bán hàng, cấm hotline | 2 = 1–2 câu hỗ trợ Gerber nhẹ | 3 = đúng 1 dịch vụ liên quan | 4 = CTA đầy đủ (Sales 01: <SDT_SALES_01>, Email 01: <EMAIL_SALES_01>, Sales 02: <SDT_SALES_02>, Email 02: <EMAIL_SALES_02>, Góp ý dịch vụ: <SDT_GOP_Y>).
- Xóa 100% tên xưởng ngoài (JLCPCB, PCBWay, NextPCB...), coupon, link mua hàng ngoại.
- Dùng thuật ngữ trong `hatakey-pcb-terminology`. Ảnh trong JSON phải trỏ tới `orig_XX.png` có thật.
