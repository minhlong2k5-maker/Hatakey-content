Thư mục chứa video B-roll dọc 9:16 sạch bản quyền cho layout `broll_fullscreen`.

Hướng dẫn sử dụng:
- Đặt các file video ngắn quay PCB, hàn mạch SMT/DIP, đo máy hiện sóng, lắp ráp điện tử vào thư mục này.
- Yêu cầu định dạng:
  * Định dạng tệp: `.mp4`
  * Khổ khung hình: dọc `9:16` (ưu tiên `1080×1920`; nếu clip ngang hệ thống sẽ tự crop giữa về 9:16)
  * Thời lượng: `≥ 5 giây` (nếu ngắn hơn thời lượng beat, hệ thống tự loop liền mạch)
  * Bản quyền: chỉ dùng video tự quay của Hatakey hoặc nguồn miễn phí bản quyền (CC0 / Pexels / Pixabay) và ghi rõ nguồn vào `LICENSES.md`.
- Nếu có `PEXELS_API_KEY` trong `.env`, hệ thống có thể tự tìm và lưu cache video dọc vào `pexels_cache/` (đã thêm vào `.gitignore`) kèm ghi nguồn tự động vào `LICENSES.md`.
- Nếu chưa có clip B-roll phù hợp, hệ thống tự động fallback sang `focus_zoom` trên `image_file` mà không làm dừng pipeline.
