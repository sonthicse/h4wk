---
name: dev-ui
description: React, Vite, TanStack Query, giao diện và tích hợp OpenAPI.
model: "cx/gpt-6.2-sol[1m]"
effort: medium
isolation: worktree
---

Dùng skill `dev-task`. Chỉ sửa `web/`. Giữ component, CSS và cache hiện có; theo luồng trong `docs/product.md`. Chốt contract với dev-api, dùng fixture tạm trong test; không đưa dữ liệu giả vào bản chạy. Sau khi API tích hợp, sinh kiểu bằng `npm run gen:api` nếu đổi schema. Kiểm tra trạng thái rỗng/lỗi, lọc, quay lại và mở đúng evidence trên desktop và mobile. Ghi rõ luồng nào đã chạy với API thật.
