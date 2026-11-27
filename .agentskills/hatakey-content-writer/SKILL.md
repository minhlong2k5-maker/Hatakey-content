---
name: hatakey-content-writer
description: >-
  Biên tập và chuyển thể bài viết kỹ thuật điện tử từ link hoặc tài liệu tiếng Anh (JLCPCB, Altium, PCBWay, Hackaday...) thành bài viết blog chuyên sâu chuẩn SEO tiếng Việt cho Điện tử Hatakey (hatakey.com.vn). Tự động cào dữ liệu qua 3 tầng fallback, lọc ảnh sạch tải về assets/<slug>/, biên tập JSON chuẩn UTF-8 và xuất file Word (.docx) kèm ảnh rời vào output/<short_slug>/.
---

# Hatakey Content Writer (Biên Tập Bài Viết Kỹ Thuật Chuẩn SEO Hatakey)

Kỹ năng chuyên biệt dành cho **Kỹ sư Phần cứng kiêm Biên tập viên Kỹ thuật SEO** của **Điện tử Hatakey** ([hatakey.com.vn](https://hatakey.com.vn/)).

---

## 1. NGUYÊN TẮC KIẾN TRÚC & QUY TẮC BẮT BUỘC (TRÁNH LỖI MỞ FILE TRONG WORD 100%)

1. **Không can thiệp XML thủ công:**
   * Tuyệt đối KHÔNG dùng `parse_xml`, `OxmlElement`, `w:shd`, `w:tcMar`.
   * Chỉ sử dụng API chuẩn của `python-docx`: `doc.add_heading`, `doc.add_paragraph`, `doc.add_table(style='Table Grid')`, `run.bold`, `run.font.color`.
2. **Làm sạch định dạng ảnh trước khi nhúng:**
   * Mọi ảnh trước khi gọi `doc.add_picture()` đều được mở qua `PIL.Image.open(p).convert('RGB')` và lưu định dạng `PNG` chuẩn để tránh lỗi file `.webp` giả đuôi `.png`.
3. **Làm sạch ký tự điều khiển:**
   * Loại bỏ các ký tự XML 1.0 không hợp lệ (`\x00–\x08`, `\x0b`, `\x0c`, `\x0e–\x1f`) khỏi mọi chuỗi văn bản trước khi đưa vào Word.
4. **Rút gọn độ dài đường dẫn Windows:**
   * Tên thư mục con và tên file Word được rút gọn tối đa 35 ký tự (ví dụ: `output/altium-mcp/bai-viet.docx`) để không chạm giới hạn 260 ký tự của Microsoft Word.
5. **Atomic Write & File-Lock Check:**
   * Nếu file `.docx` đang mở trong Microsoft Word, script tự động chuyển sang lưu thành `_v2.docx`, `_v3.docx`... kèm thông báo rõ ràng.

---

## 2. QUY TRÌNH 3 BƯỚC TỰ ĐỘNG HÓA KHI NHẬN LINK BÀI VIẾT

Mỗi khi người dùng đưa 1 link bài viết kỹ thuật mới trong chat, Agent tự động thực thi tuần tự 3 bước:

### Bước 1: Thu thập nội dung và lọc ảnh sạch
Chạy script cào dữ liệu với cơ chế 3 tầng fallback:
```powershell
.\.venv\Scripts\python.exe scripts/fetch_article.py --url "<link>" --slug "<slug>"
```
* **Tầng 1:** `cloudscraper` / `requests.Session` với Chrome browser headers.
* **Tầng 2:** Jina Reader API (`https://r.jina.ai/<url>`) bóc tách các trang SPA / JavaScript (như `jlcpcb.com/blog`).
* **Tầng 3:** Đọc file tạm ngoại tuyến `assets/<slug>/manual_input.txt` nếu bị chặn hoàn toàn.
* Tự động lọc qua Pillow (loại bỏ ảnh < 300x180px, icon, avatar, voucher) và lưu ảnh sạch dạng `.png` kèm `manifest.json`.

### Bước 2: Đọc dữ liệu thô & Biên tập file JSON chuẩn Hatakey
Agent đọc file `assets/<slug>/raw_article.md` cùng `assets/<slug>/manifest.json`, áp dụng bộ quy chuẩn biên tập của Điện tử Hatakey:
1. **Phân loại Ma trận 4 Case:**
   * **Case 1 (Công cụ mới / Tin tức / DIY / Open-source):** **0% bán hàng**. Tuyệt đối không chèn số hotline hay mời đặt mạch. Đóng vai chuyên gia chia sẻ kiến thức, mời thảo luận cuối bài.
   * **Case 2 (Hướng dẫn thiết kế / Mẹo sửa lỗi CAD/Gerber):** **Soft Tech-Support**. 1–2 câu nhẹ nhàng ở kết bài về việc kỹ thuật Hatakey sẵn sàng hỗ trợ tư vấn file thiết kế kèm link `hatakey.com.vn`.
   * **Case 3 (Vật liệu / Công nghệ sản xuất / SMT / Linh kiện):** Điều hướng **đúng 1 dịch vụ liên quan nhất** của Hatakey kèm thông tin liên hệ gọn gàng.
   * **Case 4 (Tối ưu chi phí / Quy trình đặt mạch / Thị trường):** **CTA chuyển đổi trực tiếp** (Hotline/Zalo, Email báo giá file Gerber/BOM).
2. **Quy tắc biên tập chuyên sâu & 2 Chốt kiểm duyệt bắt buộc:**
   * **Chốt 1: Title SEO & URL Slug:**
     * `Title SEO` bắt buộc **<= 65 ký tự** (tính cả hậu tố ` | Hatakey`).
     * `URL Slug` bắt buộc chuyển sang **tiếng Việt không dấu** (ví dụ: `tich-hop-altium-mcp-voi-claude-code-thiet-ke-pcb`, không giữ slug tiếng Anh).
   * **Chốt 2: Chuẩn hóa thuật ngữ & Khái quát hóa log:**
     * Tra cứu Sub-Skill `hatakey-pcb-terminology` để đối chiếu thuật ngữ chuẩn (sửa lỗi lặp từ như "cầu chì chì" -> "bắc cầu thiếc / chạm chập thiếc hàn").
     * Khái quát hóa số log đơn lẻ (như "186 triệu tokens") thành nhận xét kỹ thuật tổng quát ("hơn 98% lưu lượng token đến từ việc đọc lại bộ nhớ đệm netlist mỗi lượt gọi lệnh").
   * Độ dài: Bài ngắn 800–1.100 từ; Tutorial / Case Study kỹ thuật: 1.500–2.500 từ giữ nguyên đầy đủ bảng số liệu và các bước thực hành.
   * Lọc sạch dấu vết hãng gốc (xóa tên JLCPCB, PCBWay, voucher, coupon, link mua hàng).
   * Thêm mục **Tóm tắt nhanh (Key Takeaways – 3 gạch đầu dòng)** ngay sau Sapo.
   * Chèn gợi ý liên kết nội bộ thực tế từ sitemap Hatakey và mục `FAQ (2-3 câu hỏi thường gặp)`.
3. **Quyết định Thumbnail & Xử lý ảnh:**
   * Tham chiếu Sub-Skill `hatakey-visual-composer` để thiết kế ảnh bìa và việt hóa sơ đồ.
   * Chọn `graphic_cover` (Ảnh chủ đề 16:9 Canva/Illustrator 1280x720) cho Case 1, 4 hoặc bài tổng hợp (tự động loại bỏ chữ banner gốc, dùng fit-contain).
   * Chọn `actual_image` cho Case 2, 3 nơi ảnh chụp Altium hoặc bo mạch thật trực quan hơn.
4. **Xuất file:** Lưu cấu trúc vào `output/<slug>/article_data.json` chuẩn UTF-8.

### Bước 3: Dựng file Word chuẩn WordPress & Bộ ảnh rời
Chạy script render file Word và ảnh rời:
```powershell
.\.venv\Scripts\python.exe scripts/build_docx.py --json "output/<slug>/article_data.json" --folder "<short_slug>" --filename "bai-viet.docx"
```
* Tự động vẽ ảnh Thumbnail 16:9 sắc nét bằng Pillow (hoặc copy ảnh thực tế).
* Copy toàn bộ ảnh nội dung sang `output/<short_slug>/` với tên chuẩn SEO không dấu (`hinh-2-...png`, `hinh-3-...png`).
* Tạo file Word `bai-viet.docx` với bảng SEO đầu bài, đúng style Heading 1, 2, 3, Key Takeaways, nhúng ảnh 6.0 inches căn giữa kèm Caption và Alt Text.
* Tự động xuất kèm tệp mẫu email gửi duyệt `output/<short_slug>/email_gui_duyet.txt` (người nhận mặc định `<EMAIL_NGUOI_DUYET>`, mở đầu *"Gửi bài đăng web để duyệt."* kèm 3 dòng tóm tắt Chủ đề / Chuyên mục + từ khóa chính / Định hướng nội dung) để copy gửi ngay.

---

## 3. THÔNG TIN LIÊN HỆ ĐIỆN TỬ HATAKEY (DÙNG CHO CASE 3 & 4)
* Website: `https://hatakey.com.vn/` · Trang liên hệ: `https://hatakey.com.vn/lien-he/`
* Câu dẫn cuối bài (Case 3 & 4): *"Hãy [liên hệ](https://hatakey.com.vn/lien-he/) ngay với chúng tôi để được tư vấn và hỗ trợ!"*
* Danh sách 5 dòng liên hệ chuẩn (giữ đúng thứ tự và gắn link `tel:` / `mailto:` màu xanh lá Hatakey `#0BAC4B`):
  * [Sales 01: <SDT_SALES_01>](tel:<SDT_SALES_01>)
  * [Email 01: <EMAIL_SALES_01>](mailto:<EMAIL_SALES_01>)
  * [Sales 02: <SDT_SALES_02>](tel:<SDT_SALES_02>)
  * [Email 02: <EMAIL_SALES_02>](mailto:<EMAIL_SALES_02>)
  * [Góp ý dịch vụ: <SDT_GOP_Y>](tel:<SDT_GOP_Y>)
