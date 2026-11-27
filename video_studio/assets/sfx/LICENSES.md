# Bản quyền Tài nguyên Âm thanh & Hình ảnh — Hatakey Video Studio

Tất cả tệp âm thanh SFX và nhạc nền mặc định dưới đây đều **100% sạch bản quyền thương mại** (được tổng hợp nguyên bản bằng DSP trong dự án Điện tử Hatakey, phát hành nội bộ theo chuẩn CC0 1.0 / Hatakey Owned — không trích mẫu từ bất kỳ bản ghi bên thứ ba nào).

| Tệp tài nguyên | Vị trí | Nguồn tạo / Tác giả | Giấy phép | Ghi chú mức trộn mặc định |
| :--- | :--- | :--- | :--- | :--- |
| `whoosh.wav` | `video_studio/assets/sfx/whoosh.wav` | Tổng hợp DSP gốc bởi `video_studio/audio_assets_gen.py` (Điện tử Hatakey) | CC0 1.0 / Hatakey Owned (thương mại miễn phí) | `-18 dB` — chỉ chèn tại Intro & mốc chuyển ý lớn |
| `pop.wav` | `video_studio/assets/sfx/pop.wav` | Tổng hợp DSP gốc bởi `video_studio/audio_assets_gen.py` (Điện tử Hatakey) | CC0 1.0 / Hatakey Owned (thương mại miễn phí) | `-20 dB` — dùng khi hiện thẻ KPI / Overlay nổi bật |
| `ding.wav` | `video_studio/assets/sfx/ding.wav` | Tổng hợp DSP gốc bởi `video_studio/audio_assets_gen.py` (Điện tử Hatakey) | CC0 1.0 / Hatakey Owned (thương mại miễn phí) | `-18 dB` — dùng nhấn mốc kết quả kỹ thuật (vd: 0 lỗi DRC) |
| `bgm.mp3` | `video_studio/assets/bgm.mp3` | Tổng hợp nhạc nền Tech Ambient 104 BPM gốc bởi `video_studio/audio_assets_gen.py` (Điện tử Hatakey) | CC0 1.0 / Hatakey Owned (thương mại miễn phí) | Tự duck theo giọng đọc bằng `sidechaincompress`, fade out 1s cuối |
| `hatakey_logo.png` | `video_studio/assets/hatakey_logo.png` | Sao chép từ bộ nhận diện chính thức `assets/brand/hatakey-logo-white.png` của Điện tử Hatakey | Hatakey Owned | Đặt góc trên trái `x=40, y=170`, rộng `140px`, opacity `0.85` & Outro Card |

## Hướng dẫn thay thế bằng nhạc / SFX ngoài (tùy chọn)
Nếu bạn muốn thay `bgm.mp3` hoặc các tệp trong `sfx/` bằng tệp tải từ nguồn miễn phí bản quyền bên ngoài (ví dụ: Pixabay Music, Mixkit, Freesound CC0, YouTube Audio Library không yêu cầu ghi công), hãy ghi đè cùng tên tệp và **cập nhật lại bảng trên kèm link nguồn & loại giấy phép** để đảm bảo an toàn bản quyền Facebook Reels / TikTok / YouTube Shorts.
