---
name: dev-task
description: Nhận task, kiểm thử và bàn giao thay đổi trong một worktree riêng.
---

Nhận việc theo brief của lead, không cần `TaskList`. Dùng `SendMessage` gửi ID và trạng thái cho lead (`main`) khi nhận việc, bị chặn hoặc bàn giao. Lead cập nhật task.

1. Tại thư mục khởi chạy, kiểm tra `git rev-parse --show-toplevel`, `git status -sb`, `git branch --show-current` và `git rev-parse HEAD`. Khi mới nhận việc phải ở worktree riêng (`.git` là file), nhánh khác main, sạch và đúng SHA gốc; khi tiếp tục phải khớp nhánh và trạng thái đã báo. Sai hoặc thiếu contract thì dừng, báo lead, không tự cấp worktree. Gửi ID, nhánh và SHA thực tế. Chỉ dùng file trong worktree của mình. Nhắn thẳng chủ module nếu cần đổi giao diện chung.
2. Đọc đúng phần liên quan, viết test tái hiện hoặc ví dụ nghiệm thu, sửa tối thiểu. Dùng cache uv/npm mặc định, không chia sẻ `.venv`, `node_modules`, `.env` hay DB giữa worktree.
3. Chạy test đích trước; sau đó chạy `make check-backend` hoặc `make check-web` tại gốc worktree của mình theo phạm vi. Nếu thiếu dependency, `uv sync --locked` trong backend hoặc `npm ci` trong web. Không dùng API tính phí hay dữ liệu thật. Reviewer chỉ đọc và chạy kiểm tra, không commit.
4. Xem `git diff`, kiểm tra cả file mới. Khi được phép commit, chỉ stage đường dẫn thuộc brief, `git diff --cached --check`, commit tiếng Việt có ID. Không merge, push hoặc xóa nhánh.
5. Gửi lead: `ID | nhánh | SHA đầy đủ hoặc chưa commit | git status --short | thay đổi | test đã chạy + kết quả | phần chưa kiểm tra`. Giữ task đang làm tới khi lead tích hợp; không tự nhận task bị chặn.
