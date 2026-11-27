---
name: hatakey-visual-composer
description: >-
  Hệ thống thiết kế ảnh đại diện (Thumbnail 16:9) đa phong cách mang nhận diện riêng của Điện tử Hatakey (4 template x 4 bảng màu x đảo bố cục trái/phải), chống đụng hàng bản quyền hãng gốc, chống ảnh 3D ảo AI, việt hóa sơ đồ kỹ thuật và gắn logo chuẩn thương hiệu.
---

# Hatakey Visual Composer (Hệ Thống Thiết Kế & Xử Lý Ảnh Kỹ Thuật Đa Phong Cách)

Quy chuẩn hình ảnh cho blog **hatakey.com.vn** đảm bảo 3 mục tiêu: **Nhận diện riêng của Điện tử Hatakey (không rập khuôn bố cục/màu sắc của hãng ngoài để tránh đụng hàng & rủi ro bản quyền)**, **đa dạng theo từng loại bài**, và **100% sát thực tế kỹ thuật (không ảo AI)**.

---

## 1. HỆ THỐNG MÀU SẮC & LOGO THƯƠNG HIỆU HATAKEY

### Màu nhận diện lõi:
* **Xanh Lá Hatakey (Brand Green — màu logo chính thức):** `#0BAC4B` (`RGB(11, 172, 75)`, CMYK `81.2/2.7/100/0`).
* **Xanh Đậm Hatakey (Navy Core):** `#0F2B46` / `#0F3D5E`.
* **Xanh Kỹ Thuật (Tech Blue):** `#0A6CE8`.
* **Hổ Phách Kỹ Thuật (Lab Amber — điểm nhấn phụ cho bài đo kiểm):** `#D97706`.

### 4 Bảng Màu Độc Bản (`cover_config.palette`) — Tùy biến để không trùng lặp:
| `palette` | Phong cách màu | Nền chủ đạo | Chữ & Nhấn | Phù hợp nhất |
| :--- | :--- | :--- | :--- | :--- |
| **`hatakey_mint`** *(mặc định)* | Sáng Bạc Hà Hatakey | Trắng sáng `#F8FCF9` → Xanh bạc hà dịu `#D2F0DF` | Navy `#0F2B46` + Nhấn `#0BAC4B` | Bài linh kiện, kiến thức cốt lõi, đặt mạch (đậm chất riêng Hatakey, khác hẳn nền xanh dương của hãng ngoài) |
| **`warm_sand`** | Sáng Ấm Phòng Lab | Trắng ấm `#FDFBF7` → Ghi kem sáng `#E6ECF2` | Charcoal `#1E293B` + Nhấn `#0BAC4B` / `#D97706` | Đo kiểm thực nghiệm, oscilloscope, thực hành phần cứng |
| **`cool_slate`** | Sáng Kỹ Thuật Xanh Xám | Trắng `#F8FAFC` → Xám xanh tinh tế `#D7E5F5` | Navy `#0F3D5E` + Nhấn `#0A6CE8` & `#0BAC4B` | Thiết kế PCB, CAD (Altium/KiCad), AI EDA, DFM |
| **`deep_navy`** | Tối Kỹ Thuật Tương Phản | Navy `#0C2338` → Xanh kỹ thuật `#144B78` | Trắng `#F8FAFC` + Nhấn `#22C55E` (logo badge) | Màn hình Oscilloscope tối màu, mạch cao tần, bài chuyên sâu |

### Bộ file Logo chuẩn (`assets/brand/`):
* `assets/brand/hatakey-logo.ai` — Vector gốc (Master).
* `assets/brand/hatakey-logo.svg` — Vector SVG cho web/Canva/Figma.
* `assets/brand/hatakey-logo.png` — PNG nền trong suốt bản màu (`2000×1078`), dùng cho **Thumbnail nền sáng** (`hatakey_mint`, `warm_sand`, `cool_slate`).
* `assets/brand/hatakey-logo-badge.png` — PNG đặt trên thẻ trắng bo góc (`1144×635`), dùng cho **Thumbnail nền đậm** (`deep_navy`) và **ảnh Facebook**.
* `assets/brand/hatakey-logo-white.png` — PNG bản trắng đục chữ (`2000×1078`), dùng cho **Video (Shorts/Reels/TikTok)**.
* `assets/brand/hatakey-logo-square.png` — PNG vuông (`1024×1024`) cho avatar/icon.

### Quy tắc gắn logo theo kênh:
* **Web/Word:** Tự động chèn lên Thumbnail 16:9 tại góc dưới vùng chữ kèm `hatakey.com.vn | Blog Kỹ thuật Điện tử`. Ảnh minh họa trong thân bài chỉ gắn watermark khi cần (`--watermark-images`) để không che thông số mạch/máy đo.
* **Facebook:** `python scripts/brand_logo.py image --variant badge --pos top-left --scale 0.16`.
* **Video ngắn:** `python scripts/brand_logo.py video --variant white --pos top-right --scale 0.18 --opacity 0.85`.

---

## 2. HỆ THỐNG 4 PHONG CÁCH THUMBNAIL (16:9 — 1280×720)

Mọi bài viết đều tuân thủ **Quy tắc Tối giản chữ** (chỉ gồm: **Badge chuyên mục gọn** + **Tiêu đề ngắn 3–7 từ / 2–3 dòng lớn** + tối đa **1 dòng phụ đề ngắn tùy chọn** + **Logo Hatakey**; **CẤM** đưa công thức dài, bảng số liệu hay dãy pill tag nhỏ ≤16px lên ảnh bìa).

### 4 Template hỗ trợ sẵn trong `scripts/build_docx.py` (`cover_config.template`):

1. **`bright_hero` — Ảnh 3D / Studio nền sáng sạch không chữ + Ghép chữ Việt 2x & Logo Hatakey**
   * **Khi dùng:** Bài chủ lực, bài linh kiện/nguyên lý, bài tổng quan công nghệ khi có ảnh nền sạch `assets/<slug>/hero_clean.png` (hoặc `cover_config.hero_image`).
   * **Quy tắc chống đụng hàng & chống "ảo AI" bắt buộc khi dựng ảnh nền:**
     * **Đổi bối cảnh trưng bày (tránh rập khuôn bản quyền):** Không lặp mãi 1 kiểu "bệ tròn trắng phát sáng xanh dương + nền xanh trời". Luân phiên các bề mặt thực tế: **mặt bàn phòng lab nhám màu sáng/xám bạc**, **khối trưng bày hình chữ nhật bo góc màu trắng/bạc hà nhạt**, **mặt nhôm xước tối giản**, hoặc **nền trắng–xanh bạc hà Hatakey** (`#F8FCF9 → #D2F0DF`) / **trắng ấm** (`#FDFBF7 → #E6ECF2`).
     * **Bám sát thực tế chủ đề bài:** Phải dựng đúng thiết bị/mạch có thật trong bài (ví dụ: máy oscilloscope nối dây que đo BNC xuống transistor trên bo đồng; hoặc mô hình bo mạch đúng hình dáng của bài).
     * **Đặt vững vật lý:** Mọi vật thể phải đặt chắc trên bàn/khối trưng bày hoặc nối dây hợp lý — **tuyệt đối CẤM bịa mạch lạ không liên quan, CẤM linh kiện bay lơ lửng hay hiệu ứng sóng ánh sáng sci-fi**.
     * **0% chữ/số/logo trong ảnh AI** và **để trống 45% bên trái (hoặc bên phải nếu dùng `text_side: "right"`)** để `build_docx.py` ghép chữ Việt & logo sắc nét.

2. **`bright_card` — Nền sáng theo `palette` + 1 Ảnh thật của bài nổi khối Full-Bleed**
   * **Khi dùng:** Bài thiết kế PCB, hướng dẫn Altium/KiCad, ảnh 3D CAD thật, ảnh bo mạch/nhà xưởng đẹp có sẵn trong `assets/<slug>/`.
   * **Đặc điểm:** Tự vẽ nền chuyển sắc sáng kèm họa tiết hình học/vệt sáng nhẹ (theo `palette`), đặt ảnh thật **full-bleed (`cover`)** trong khung bo góc viền trắng + đổ bóng studio mềm, loại bỏ hoàn toàn viền trắng thừa trên–dưới.

3. **`bright_layered` — Nền sáng theo `palette` + Xếp lớp 2 Ảnh thật có chiều sâu**
   * **Khi dùng:** Bài **so sánh Trước/Sau** (bố trí linh kiện AI vs kỹ sư, lỗi DRC vs đã sửa), hoặc bài **đối chiếu 2 thiết bị đo thật** (máy đo BK 530 + màn hình Oscilloscope 3 MHz).
   * **Cấu hình:** Lấy `cover_config.image_source` làm ảnh chính và `cover_config.secondary_image` làm ảnh phụ xếp lớp ở góc dưới (nếu không khai báo sẽ tự lấy ảnh tiếp theo trong bài).

4. **`hero_overlay` — Ảnh thật Full-Bleed 16:9 + Dải chuyển sắc mượt theo `palette`**
   * **Khi dùng:** Bài có ảnh toàn khung ấn tượng (màn hình oscilloscope tối màu, dây chuyền hàn SMT, bo mạch chụp macro toàn cảnh).
   * **Đặc điểm:** Phủ ảnh thật trọn `1280×720`, phủ dải chuyển sắc mượt từ màu `palette` ở vùng chữ sang trong suốt ở vùng hình (hỗ trợ cả chuyển sắc sáng lẫn `deep_navy`).

### Ma trận chọn nhanh phong cách & quy tắc tránh lặp trên blog:
| Loại bài | Template ưu tiên | Palette gợi ý | Đảo bố cục (`text_side`) |
| :--- | :--- | :--- | :--- |
| **Case 1** (AI EDA / Công cụ CAD / Tin công nghệ) | `bright_card` hoặc `bright_hero` | `cool_slate` / `deep_navy` | Luân phiên `"left"` / `"right"` |
| **Case 2** (Mẹo PCB / Sửa lỗi DFM / Before–After) | `bright_layered` | `hatakey_mint` / `warm_sand` | `"left"` |
| **Case 3** (Linh kiện / Đo kiểm / Vật liệu / SMT) | `bright_hero` hoặc `bright_layered` hoặc `hero_overlay` | `hatakey_mint` / `warm_sand` | Luân phiên `"left"` / `"right"` |
| **Case 4** (Đặt mạch / Tối ưu chi phí / Thị trường) | `bright_card` | `hatakey_mint` | `"left"` hoặc `"right"` |

> **Quy tắc đa dạng hóa trang chủ:** Hai bài đăng liên tiếp **không dùng trùng đồng thời cả `template`, `palette` và `text_side`**.

### Quy tắc chọn & crop ảnh khớp chủ đề:
* **Không cắt mù 38% bên trái** ảnh ngang. Chỉ bật `crop_mode: "right_banner"` khi dùng ảnh banner gốc có chữ tiếng Anh ở nửa trái.
* Cấm chọn ảnh có bàn tay che chủ thể hoặc sổ ghi chép lộn xộn làm ảnh bìa.

---

## 3. CẤU HÌNH `cover_config` TRONG `article_data.json`

```json
"cover_config": {
  "badge": "Linh kiện bán dẫn",
  "title": "Tần số chuyển tiếp fT của Transistor",
  "subtitle": "",
  "template": "auto",
  "palette": "hatakey_mint",
  "text_side": "left",
  "image_source": "orig_02.png",
  "secondary_image": "orig_03.png",
  "hero_image": "hero_clean.png",
  "crop_mode": "cover",
  "highlight_token": "fT"
}
```
*(Mọi trường mở rộng như `template`, `palette`, `text_side`, `subtitle`, `secondary_image`, `hero_image`, `crop_mode`, `highlight_token` đều **tùy chọn** — nếu lược bỏ, `build_docx.py` vẫn chạy tương thích ngược 100%.)*

---

## 4. VIỆT HÓA SƠ ĐỒ KHỐI VÀ BIỂU ĐỒ KỸ THUẬT

1. **Nhận diện sơ đồ có chú thích tiếng Anh:** Các sơ đồ luồng dữ liệu thường có dải chú thích tiếng Anh ở đáy ảnh.
2. **Cơ chế Việt hóa tự động:**
   * **Cách 1 (Vẽ đè thanh chú thích):** Dùng Pillow vẽ dải nền xanh Navy đậm `#0F3D5E` kèm viền điểm nhấn ở đáy ảnh và viết lại câu giải thích chuẩn thuật ngữ `hatakey-pcb-terminology`.
   * **Cách 2 (Tái tạo sơ đồ tiếng Việt):** Với sơ đồ khối đơn giản, dựng sơ đồ khối tiếng Việt 100%.
