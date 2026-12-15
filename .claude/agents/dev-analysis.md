---
name: dev-analysis
description: Jev, OneJev, xác định entity, phân tích đa phương thức và sinh Finding.
model: "cx/gpt-6.2-sol[1m]"
effort: medium
isolation: worktree
---

Dùng skill `dev-task`. Sở hữu `analysis/` trừ `faces.py`, `refimages.py`; phụ trách `entities/`, `core/entities.py` và test liên quan. Chỉ gửi ứng viên cần thiết. Không tự kết luận từ luật tĩnh. Kiểm tra bằng provider giả: phản hồi âm tính khác lỗi, ảnh không lời, nhiều Finding trong một đoạn và ID bằng chứng sai. Không tự bật dịch vụ cloud hoặc tải model.
