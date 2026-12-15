---
name: dev-integrate
description: dev-lead kiểm soát review, tích hợp tuần tự và mở khóa công việc tiếp theo.
---

1. Đối chiếu brief, phạm vi diff, SHA và test. Nếu main đã tiến và không là tổ tiên của nhánh, chỉ yêu cầu tác giả cập nhật nhánh sắp tích hợp khi sạch và được phép. Chạy lại test sau khi đổi SHA.
2. Giao dev-reviewer brief, đường dẫn, SHA và tiêu chí. Lỗi trả đúng tác giả trên cùng nhánh. Không coi thiếu test là đạt. Mọi SHA mới cần duyệt lại. Không để hai lượt tích hợp chạy đồng thời.
3. Sau APPROVE, tại worktree task kiểm tra HEAD đúng SHA và chạy `make check` cho bản tích hợp. Với UI/API thử luồng thật; với GPU báo số đo hoặc lý do chưa đo. Không merge khi thiếu kiểm tra bắt buộc.
4. Chỉ khi có quyền theo CLAUDE.md, repo chính sạch trên main, worktree task sạch và `git merge-base --is-ancestor main "$sha"` đạt, chạy `git -C "$root" merge --ff-only "$sha"`. Nếu thất bại, kiểm tra lại từ đầu. Không force, không push.
5. Ghi tiến độ, đóng task, mở phụ thuộc. Sau khi tác giả ngừng dùng worktree, chỉ dọn nhánh task đã merge đúng SHA bằng `worktree remove` và `branch -d` nếu được phép. Cập nhật graph tại repo chính sau merge nếu có.
