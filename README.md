# h4wk

Công cụ SOCMINT cho YouTube. Người phân tích thu video, theo dõi kênh và đối chiếu nghi vấn với lời nói, hình ảnh, bình luận và bản thu gốc.

## Chạy bản hiện tại

Dùng Linux x86_64 hoặc WSL2, Bash ≥ 4.3, GNU Make, [uv](https://docs.astral.sh/uv/), Node.js 20.19+ hoặc 22.12+ kèm npm, Deno, FFmpeg và ffprobe. Backend dùng Python 3.12. Để xử lý video cần GPU NVIDIA với driver hỗ trợ CUDA 12.6. Chuẩn bị dung lượng cho PyTorch, thư viện CUDA và model tải ở lần dùng đầu.

1. Ở gốc repo, chạy `make setup` một lần. Lệnh cài dependency theo hai tệp khóa và tạo `.env` nếu chưa có. Chạy lại khi dependency đổi.
2. Mở `.env`, đặt `USERNAME` và `PASSWORD`. Không để trống. Khóa tùy nguồn hiện có: `YOUTUBE_API_KEY`, `SUPADATA_API_KEY`, `TYPESAFE_API_KEY`. Khóa nhập ở Settings được ưu tiên hơn `.env`.
3. Chạy **`make`**, mở [localhost:3000](http://localhost:3000) và đăng nhập. Nhấn `Ctrl+C` để dừng.

`make` chạy ở terminal hiện tại, không chạy ngầm. Vite chuyển `/api` tới FastAPI trên `127.0.0.1:8000`; API tự mở hai worker. Web tự cập nhật khi sửa mã. Sau khi đổi backend hoặc `.env`, dừng và chạy lại `make`. Đây là cách chạy cục bộ, không phải máy chủ triển khai công khai.

Nếu không vào được: đọc lỗi trong terminal, kiểm tra hai cổng còn trống và thử [API health](http://127.0.0.1:8000/api/health). Health không kiểm tra GPU hay khóa nhà cung cấp. Mỗi worktree có `.env`, `config/` và `data/` riêng. Không đưa chúng vào Git.

## Thiết kế v2

Hai tài liệu sau quy định **đích triển khai**, không phải danh sách tính năng đã chạy được:

- [Nghiệp vụ và giao diện](docs/product.md): Monitor, đồng bộ, bằng chứng, Alert và rà soát.
- [Kiến trúc và kiểm thử](docs/architecture.md): trách nhiệm module, lưu trữ, nguồn thu, AI, GPU và tiêu chí nghiệm thu.

Bản hiện tại vẫn dùng Jev, các mức thu cũ và hai luồng review. Chưa có OneJev, Apify, TranscriptAPI hay quy tắc Alert v2. Không dùng cấu hình v2 để chạy bản hiện tại.

## Chạy nhóm phát triển v2

Từ terminal mới ở repo chính, sau khi các file harness và đặc tả đã nằm trên `main`, chạy **`make team`**. Cần CLI `claude` đã đăng nhập và hỗ trợ Agent Teams, Git, Python 3 và Make. Không cần tmux. Đây là lệnh **triển khai**, không phải chỉ lập kế hoạch: cho phép nhóm commit cục bộ và lead merge fast-forward sau review, không cho phép push. CLI vẫn có thể hỏi quyền. Dùng `claude --agent dev-lead` nếu chỉ muốn thảo luận.

Lead đọc hai đặc tả, tạo task có phụ thuộc và giao cho các vai trò `dev-*` cần thiết. Teammate rảnh được tái sử dụng tối đa 2 task (1 lần tái dùng) qua `SendMessage` khi cùng vai trò/module, task trước đã merge và worktree sạch; quá giới hạn thì spawn mới. Mỗi task sửa code dùng worktree `.claude/worktrees/dev/<ID>`. Khi phiên cũ đã dừng, chạy lại `make team` để đối chiếu Git với `.claude/worktrees/progress.md` và dựng lại nhóm; không mở hai lead cùng lúc. Claude Code 2.1.347 dùng team mặc định của phiên. Lead cần `Agent` và `SendMessage` để giao việc và nhận báo cáo. Teammate không cần `TaskList`; lead quản lý task, dùng `progress.md` để theo dõi phụ thuộc nếu chính lead thiếu công cụ Task.

`make team` và cấu hình mặc định của repo dùng quyền `auto`. Lead dùng `cx/gpt-6.2-sol` ở effort `high`; các vai trò còn lại dùng `cx/gpt-6.2-sol[1m]` ở effort `medium`. Lead không truyền `model`/`effort` khi gọi `Agent` để agent con giữ frontmatter. Hook kiểm tra đường dẫn cho Edit, Write và NotebookEdit, không cô lập Bash hay thay thế kiểm tra diff. Xem `/agents`, `/skills` và `/hooks` trong phiên mới để kiểm tra cấu hình.

## Kiểm tra thay đổi

Từ gốc repo:

```bash
(cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check .)
(cd web && npm run build && npm run lint)
```

Bộ test mặc định loại `live` và `gpu`. Chạy riêng trong `backend/` bằng `uv run pytest -m gpu` hoặc `uv run pytest -m live`. Nhóm `live` gọi dịch vụ thật, có thể tải dữ liệu và tiêu hao quota.
