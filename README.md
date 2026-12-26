---
title: Siêu Trợ Lý Video & TikTok MiniApp
emoji: 🎬
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# 🎬 Telegram Super Bot & Mini App (Hugging Face Spaces — 0đ/tháng, 24/7)

Gộp trọn bộ 3 hệ thống vào **1 Siêu Bot Telegram + Mini App** chạy 100% trên đám mây Hugging Face Spaces (không cần bật máy tính, không cần thẻ Visa):

1. **🎬 Dịch Video 5 Nền Tảng:** Bilibili · Douyin · YouTube · TikTok · Facebook → lọc trùng 3 lớp → **Groq Whisper Turbo** → **Gemini Flash** → xuất file **Word `.docx` báo chí 3 cột 11pt** kèm khung **Tóm tắt sơ lược nội dung** ở đầu bài.
2. **📊 Quét Kênh Bilibili:** Quét toàn bộ video kênh → dịch tiêu đề tiếng Việt → xuất Excel `.xlsx` và hỗ trợ bấm **Dịch ngay 1 chạm** từng video trong bảng.
3. **📅 Trợ Lý Kênh TikTok:** Lịch quay theo tuần (nhịp 1–5 video/ngày), 20 chủ đề khởi nghiệp 30–45 tuổi & 200 từ khóa săn Bilibili, đổi trạng thái trực tiếp trên điện thoại.

---

## Hướng dẫn đưa lên Hugging Face Spaces (5 phút, 100% miễn phí)

### Bước 1: Tạo Space trên Hugging Face (không cần thẻ Visa)
1. Đăng ký / đăng nhập miễn phí tại [huggingface.co](https://huggingface.co).
2. Vào **Spaces → Create new Space**:
   - **Space name:** ví dụ `video-research-miniapp`
   - **SDK:** chọn **Docker** → chọn mẫu **Blank**
   - **Visibility:** chọn **Public** *(để Telegram Webhook & Mini App truy cập trực tiếp HTTPS miễn phí; mọi API đều khóa bảo mật bằng `TELEGRAM_ALLOWED_USER_IDS` và chữ ký HMAC `initData` của Telegram nên người lạ không dùng được!)*.
   - **Hardware:** giữ nguyên **CPU basic (2 vCPU · 16 GB RAM · Free)**.

### Bước 2: Tải mã nguồn lên Space
Upload toàn bộ thư mục dự án này lên Space (qua giao diện web `Files → Add file → Upload files` hoặc `git push`). **Không upload file `.env` hay thư mục `data/` có chứa key.**

### Bước 3: Điền Secrets trong Hugging Face Space
Vào tab **Settings → Variables and secrets → New secret** và thêm các biến sau:

| Tên Secret | Bắt buộc | Giá trị |
| :--- | :---: | :--- |
| `TELEGRAM_BOT_TOKEN` | ✅ | Token từ `@BotFather` *(khuyên tạo 1 bot mới riêng cho Cloud để không đụng với bot chạy máy tính)* |
| `TELEGRAM_ALLOWED_USER_IDS` | ✅ | User ID Telegram của bạn (`1751670999`) |
| `GEMINI_API_KEY` | ✅ | API key Google Gemini |
| `GROQ_API_KEY` | ⭐ | API key Groq miễn phí (`gsk_...`, giảm 90% token cho Douyin/TikTok/FB) |
| `BILIBILI_COOKIES_JSON` | ⭐ | Nội dung JSON của `bilibili_cookies.json` (chạy `export_hf_secrets.py` trên máy để copy nhanh 1 dòng) |
| `SPACE_URL` | Tùy chọn | `https://<username>-<space-name>.hf.space` *(thường tự nhận diện từ `SPACE_HOST`)* |
| `YOUTUBE_COOKIES_B64` | Tùy chọn | Base64 của file `youtube_cookies.txt` nếu YouTube hỏi xác minh IP Cloud |

### Bước 4: Mở trên Telegram (Điện thoại)
- Chờ Space build xong (~2 phút, hiện trạng thái **Running**).
- Server sẽ **tự động đăng ký Telegram Webhook** và **gắn nút `Mở Mini App`** ngay góc trái khung nhập chat của Bot!
- Mở Telegram trên điện thoại → vào Bot → gõ `/start` hoặc bấm nút **`Mở Mini App`** để dùng cả 4 tab mượt mà!

### Bước 5: Giữ Space thức 24/7 (tùy chọn, miễn phí)
- Hugging Face Space Free ngủ sau **48 giờ không có ai truy cập**.
- Tạo 1 monitor miễn phí tại [uptimerobot.com](https://uptimerobot.com) ping URL `https://<username>-<space-name>.hf.space/health` mỗi 30 phút → Space thức **24/7 quanh năm, 0đ**!
