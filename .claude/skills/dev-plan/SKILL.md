---
name: dev-plan
description: Chia việc và khôi phục tiến độ cho dev-lead trước khi giao task.
---

1. Xác định repo chính bằng `git worktree list --porcelain` (dòng worktree đầu). Kiểm tra nhánh, HEAD, file bẩn và công việc đang dở. Không đổi nhánh tại đó. Đối chiếu Git với `.claude/worktrees/progress.md` ở repo chính nếu có. Sau resume, kiểm tra teammate còn sống trước khi giao lại.
2. Chia theo kết quả có thể kiểm thử độc lập. Chốt Pydantic, ví dụ API và lỗi trước khi chia hai phía. Mỗi file chung chỉ một người sửa. Tách task tích hợp thật khỏi task dùng fixture. Không để task phụ thuộc bản chưa merge.
3. Tạo task có `ID | owner | phụ thuộc | file được sửa | đầu vào → đầu ra | kiểm tra | ngoài phạm vi`. Lead dùng `TaskCreate`, `TaskUpdate`, `TaskList` để quản lý task và `blockedBy` nếu có đủ công cụ. Nếu không, theo dõi cả phụ thuộc trong `progress.md` ở bước 5. Chỉ giao task đã sẵn sàng. Mỗi nhánh phải giữ main chạy được.
4. Với mỗi task sửa code, tạo từ main: `git -C "$root" worktree add -b dev/T001 .claude/worktrees/dev/T001 main` (thay ID chưa dùng). Khi tiếp tục, xác minh đúng nhánh cũ, không tạo đè. Gửi đường dẫn tuyệt đối; không yêu cầu teammate tạo worktree lồng.
5. Lead ghi một dòng mỗi task vào `progress.md` trên: ID, chủ, trạng thái, nhánh, SHA, kiểm tra, việc tiếp. Đây là ghi chú cục bộ, không phải nguồn chuẩn thay Git. Cập nhật khi bàn giao hoặc bị chặn.
