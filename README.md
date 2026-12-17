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

## Tiếp tục phát triển v2

Làm từng thay đổi nhỏ trong repo chính theo hai đặc tả trên; chạy kiểm tra trước khi chuyển sang việc tiếp theo.

## Kiểm tra thay đổi

Từ gốc repo:

```bash
(cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check .)
(cd web && npm run build && npm run lint)
```

Bộ test mặc định loại `live` và `gpu`. Chạy riêng trong `backend/` bằng `uv run pytest -m gpu` hoặc `uv run pytest -m live`. Nhóm `live` gọi dịch vụ thật, có thể tải dữ liệu và tiêu hao quota.
