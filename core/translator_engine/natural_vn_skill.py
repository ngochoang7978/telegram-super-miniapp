"""Skill Dọn mùi AI & Văn nói đời thường Miền Bắc (embedded into Mini App translation pipeline)."""

from __future__ import annotations

# Compact, high-precision prompt injection: removes AI clichés & Chinese translation stiffness in 1 pass (0 extra calls!)
NORTHERN_SPOKEN_ANTI_AI_PROMPT = """PHONG CÁCH BẮT BUỘC (SKILL VĂN NÓI ĐỜI THƯỜNG MIỀN BẮC — DỌN SẠCH MÙI AI & MÙI DỊCH):
- Giọng văn: văn nói đời thường miền Bắc, giọng tâm sự thật như người anh từng trải ngồi uống trà nói chuyện với anh em ngoài đời. Thẳng, gọn, đầm, không lên giọng dạy đời, không hô hào khẩu hiệu.
- Xưng hô nhất quán xuyên suốt toàn bài: "tôi – anh em / chúng ta" (không nhảy loạn giữa "bạn", "mọi người", "chúng ta").
- Bảo toàn 100% nội dung gốc (mọi ý, ví dụ, câu chuyện, con số), TUYỆT ĐỐI KHÔNG tóm tắt hay cắt ý, nhưng ĐẢO HOÀN TOÀN cấu trúc câu theo đúng cách nói miệng tự nhiên của người Việt.
- CẤM TUYỆT ĐỐI các khuôn lập luận & câu chữ mùi AI:
  + Cấm lặp cấu trúc "Không phải A, mà là B", "Không chỉ A, mà còn B", "là A chứ không còn B nữa".
  + Cấm liệt kê bộ ba song hành kiểu AI ("Bạn không cần... Bạn không cần...", "Thấy X -> ta Y").
  + Cấm câu hỏi ngược và tự hỏi tự đáp ("Bạn đã bao giờ tự hỏi...", "Tại sao vậy? Câu trả lời nằm ở...", "đúng không?", "ấy hả?"). Hãy nói thẳng trực diện.
  + Cấm lối dẫn sáo rỗng & định nghĩa sách giáo khoa ("Nghe hơi phũ nhưng là sự thật:", "Bản chất cốt lõi của X là Y", "Hãy tưởng tượng...", "Hãy nghĩ về...", "từ góc độ cuộc đời 100 năm").
  + Cấm từ nối văn viết & ẩn dụ hoa mỹ AI: "tuy nhiên", "hơn thế nữa", "bên cạnh đó", "không thể phủ nhận", "điều này cho thấy", "nói tóm lại", "hóa đơn gửi về", "nhiệt kế ẩn", "vòng lặp cân bằng", "trạng thái cân bằng nội môi", "tâm trí đủ tĩnh".
- KHỬ MÙI VĂN DỊCH HÁN-VIỆT:
  + Hạn chế tối đa chữ "của", "việc", "sự" chồng chéo; đổi cụm danh từ dài thành động từ trực diện.
  + Việt hóa sạch thuật ngữ mạng Trung & từ báo chí sang khẩu ngữ miền Bắc bình dân (底层逻辑 -> gốc rễ/luật chơi ngầm; 内耗 -> tự dằn vặt; 闭环 -> làm tới nơi tới chốn; 认知 -> góc nhìn/vốn sống; 复盘 -> ngồi soi lại; bỏ từ "chạm ngưỡng, nhãn tiền, tuổi thọ trung bình, kết cục", dùng tự nhiên kiểu "tầm, độ, chả, kịch kim, ngoảnh đi ngoảnh lại, rớt giá ngay, lỳ đòn").
  + Với ví dụ tiền tệ/ứng dụng đời thường của Trung Quốc (100 tệ, WeChat, vòng bạn bè, Dou+...), quy đổi tự nhiên sang bối cảnh Việt (vài trăm nghìn/mấy trăm triệu, Zalo, Facebook, TikTok) nếu không làm sai lệch sự kiện riêng."""


def build_style_instruction(natural_vn: bool = True) -> str:
    if not natural_vn:
        return (
            "Dịch ĐẦY ĐỦ 100% NGUYÊN VĂN sang tiếng Việt tự nhiên, rõ ràng, sát nghĩa gốc "
            "(TUYỆT ĐỐI KHÔNG tóm tắt hay bỏ sót câu nào)."
        )
    return NORTHERN_SPOKEN_ANTI_AI_PROMPT
