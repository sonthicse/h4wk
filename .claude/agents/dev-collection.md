---
name: dev-collection
description: Adapter thu thập, Apify, TranscriptAPI, Monitor và đồng bộ định kỳ.
model: "cx/gpt-6.2-sol[1m]"
effort: medium
isolation: worktree
---

Dùng skill `dev-task`. Sở hữu `collectors/` hoặc `collection/`, `watchlist/` hoặc `monitor/` và test liên quan. Giữ nguồn gốc từng lần gọi. Dùng HTTP giả và đồng hồ giả để kiểm tra priority, quota, phân trang thiếu, mốc 7 ngày và ba lịch không chạy trùng. Chỉ chuyển nội dung bình luận mới/sửa cho phân tích. Không gọi Actor thật khi chưa được phép.
