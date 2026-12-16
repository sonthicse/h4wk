---
name: dev-plan
description: Chia việc và khôi phục tiến độ cho dev-lead trước khi giao task.
---

1. Kiểm tra `git status -sb` và `git rev-parse HEAD` tại chỗ. Nếu không ở main, dừng và yêu cầu khởi chạy lại từ main. Không đổi nhánh. Đối chiếu Git với `.claude/worktrees/progress.md` ở repo chính nếu có. Sau resume, kiểm tra teammate còn sống trước khi giao lại.
2. Chia theo kết quả có thể kiểm thử độc lập. Chốt Pydantic, ví dụ API và lỗi trước khi chia hai phía. Mỗi file chung chỉ một người sửa. Tách task tích hợp thật khỏi task dùng fixture. Không để task phụ thuộc bản chưa merge.
3. Tạo task có `ID | owner | phụ thuộc | file được sửa | đầu vào → đầu ra | kiểm tra | ngoài phạm vi`. Lead dùng `TaskCreate`, `TaskUpdate`, `TaskList` để quản lý task và `blockedBy` nếu có đủ công cụ. Nếu không, theo dõi cả phụ thuộc trong `progress.md` ở bước 5. Chỉ giao task đã sẵn sàng. Mỗi nhánh phải giữ main chạy được.
4. Giao việc bằng `Agent` với `isolation: "worktree"`, không truyền `model` hoặc `effort` để dùng frontmatter của vai trò (agent con `effort: medium`). Tái sử dụng teammate rảnh theo chính sách ở `dev-lead` (tối đa 2 task/teammate, cùng vai trò/module, task trước đã merge và worktree sạch); luân chuyển bằng `SendMessage` kèm brief mới và base SHA mới, cập nhật số task đã làm trong `progress.md`. Ghi nhận nhánh thực tế do teammate báo, không đặt trước tên nhánh hay đường dẫn. Khi tiếp tục, đối chiếu SHA với Git và hỏi chủ task về phần chưa commit. Nếu mất liên lạc, không tự vào worktree cũ hoặc giao trùng.
5. Lead ghi một dòng mỗi task vào `progress.md` trên: ID, chủ, trạng thái, nhánh, SHA, kiểm tra, việc tiếp. Đây là ghi chú cục bộ, không phải nguồn chuẩn thay Git. Cập nhật khi bàn giao hoặc bị chặn.
