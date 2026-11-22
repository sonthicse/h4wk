# h4wk

Bản demo SOCMINT cho YouTube.

## Yêu cầu

- WSL2 (Ubuntu hoặc Kali) trên Linux x86_64, **bắt buộc có GPU NVIDIA** với driver hỗ trợ CUDA 12.6. Không chạy trên CPU.
- [uv](https://docs.astral.sh/uv/)
- Node 20.19+ hoặc 22.12+ (khuyên dùng bản trong `web/.nvmrc`) và npm.
- `ffmpeg` và `ffprobe`.
- [Deno](https://deno.land). Cài bằng `curl -fsSL https://deno.land/install.sh | sh` rồi thêm `~/.deno/bin` vào PATH.

## Cài đặt

```bash
git clone https://github.com/sonthicse/h4wk.git
cd h4wk

# Backend
cd backend
uv sync                 # tạo .venv và cài toàn bộ dependency (kể cả torch, thư viện CUDA)
cd ..

# Frontend
cd web
npm install
cd ..
```

Mọi cấu hình người dùng nằm trong `config/`: `sources.toml` (nguồn thu), `entities.toml` (đối tượng cần bảo vệ), `watchlist.toml` (kênh theo dõi). Secret nằm trong `.env` hoặc nhập ở Settings.

## Chạy

Script `run.sh` ở gốc repo bật API (:8000, tự bật worker mặc định và worker GPU làm tiến trình con) và giao diện (:3000, `/api` được proxy sang :8000), chạy ngầm và ghi log vào `data/run.log`:

```bash
./run.sh                  # = ./run.sh start: chạy ngầm, chế độ dev (sửa code web tự cập nhật)
./run.sh start --prod     # build giao diện rồi phục vụ bản đã nén, tải nhanh hơn nhiều khi truy cập từ xa
./run.sh logs             # xem log (Ctrl+C chỉ thoát xem log)
./run.sh status
./run.sh stop
./run.sh restart [--prod]
./run.sh fg [--prod]      # chạy ở terminal hiện tại, Ctrl+C để tắt
```

Ở chế độ `--prod`, sửa code trong `web/` thì phải `./run.sh restart --prod` để build lại. Dừng bằng `./run.sh stop` hoặc Ctrl+C (với `fg`), đừng dùng Ctrl+Z: tiến trình bị treo vẫn giữ cổng 8000 và 3000.

Tắt API là hai worker dừng theo, kể cả job GPU đang chạy; job dở được chạy lại ở lần bật sau. Log của worker in chung với log API. API chạy với `--reload`, nên mỗi lần sửa code backend thì worker cũng khởi động lại.

Các bước chạy thử 3 màn demo nằm ở [docs/demo-checklist.md](docs/demo-checklist.md).

Mở http://localhost:3000 và đăng nhập bằng `USERNAME`, `PASSWORD` trong `.env`.

Worker GPU dùng model STT Whisper `large-v3`. Phân tích bằng Jev cần `TYPESAFE_API_KEY` trong `.env` hoặc nhập ở Settings → Jev; thiếu key thì chỉ chạy tầng tĩnh.

## Kiểm tra trước khi commit

```bash
cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check .
cd web && npm run build && npm run lint
```

Test gọi mạng thật (yt-dlp tải một video khoảng 20 MB) chạy riêng: `cd backend && uv run pytest -m live`. Test chạy model thật trên GPU: `uv run pytest -m gpu`.


## Không commit

- `config/*.toml`: cấu hình thật của từng máy. Chỉ commit bản mẫu `*.toml.example`.
- `data/`: dữ liệu thu thập và bằng chứng.
- `.env` và mọi API key.

Các đường dẫn trên đã có trong `.gitignore`.
