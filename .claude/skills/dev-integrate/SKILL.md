---
name: dev-integrate
description: dev-lead kiểm soát review, tích hợp tuần tự và mở khóa công việc tiếp theo.
---

1. Tích hợp tuần tự từ main. Yêu cầu tác giả xác nhận cây sạch và ngừng sửa. Đối chiếu `git rev-parse "refs/heads/$branch"` với SHA đầy đủ, kiểm tra `git diff main..."$sha"` và test theo brief. Nếu main không còn là tổ tiên, yêu cầu tác giả rebase trên nhánh sạch khi được phép rồi chạy lại test.
2. Gọi `dev-reviewer` với `isolation: "worktree"`, gửi SHA gốc của main, SHA cần duyệt, brief và tiêu chí. Reviewer checkout đúng commit trong worktree riêng và chạy `make check`. Với UI/API thử luồng thật; với GPU báo số đo hoặc lý do chưa đo.
3. Lỗi trả đúng tác giả trên cùng nhánh. Mọi SHA mới cần duyệt lại. Chỉ nhận APPROVE đúng SHA, đủ kiểm tra bắt buộc và cây sạch.
4. Xác minh lại quyền theo CLAUDE.md, main sạch, SHA nhánh không đổi và `git merge-base --is-ancestor main "$sha"` đạt rồi chạy `git merge --ff-only "$sha"`. Nếu thất bại, kiểm tra lại từ đầu. Không force, không push.
5. Ghi tiến độ, đóng task, mở phụ thuộc. Để Claude Code quản lý vòng đời worktree. Chỉ dọn nhánh bằng `git branch -d` khi đã được giải phóng, đã merge đúng SHA và có quyền. Cập nhật graph tại repo chính sau merge nếu có.
