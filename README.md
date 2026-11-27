# Hatakey Content Studio

Dây chuyền biên tập nội dung kỹ thuật điện tử (bài web, Facebook) và dựng video ngắn 9:16.

## Thành phần
- `scripts/`: săn bài, tải bài, dựng Word, link nội bộ
- `.agentskills/`, `.agents/`: quy tắc cho các agent biên tập (`CLAUDE.md`, `GEMINI.md`)
- `video_studio/`: kịch bản -> giọng đọc -> HyperFrames/FFmpeg -> QA (xem `video_studio/README.md`)

## Cài đặt
```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r scripts/requirements.txt -r video_studio/requirements-video.txt pyyaml
npm --prefix video_studio/hyperframes install
```
Cần có thêm FFmpeg và Google Chrome.

## Bản công khai đã được lọc
- Số điện thoại và email được thay bằng chỗ trống dạng `<SDT_SALES_01>`, `<EMAIL_SALES_01>`.
- Không kèm logo thương hiệu: tự thêm `video_studio/assets/hatakey_logo.png`, `hatakey_logo.svg` và `assets/brand/`.
- Không kèm khóa API (xem `.env.example`), dữ liệu đầu vào, ghi chú, bài viết nguồn và thành phẩm.

Chưa cấp giấy phép mã nguồn mở: mọi quyền được bảo lưu.
