# h4wk — quy ước chung

Công cụ SOCMINT cho YouTube. `docs/product.md` chốt nghiệp vụ v2, `docs/architecture.md` chốt kỹ thuật và nghiệm thu. Đây là đích, không phải hiện trạng. Cách chạy ở `README.md`.

## Cách làm

- Trước khi sửa: nói giả định và cách kiểm chứng. Việc nhiều bước cần kế hoạch ngắn. Khi có lựa chọn ảnh hưởng sản phẩm, hỏi kèm ví dụ, hệ quả và đề xuất.
- Chỉ sửa đúng phạm vi, giữ phong cách xung quanh. Ưu tiên cách đơn giản, không thêm tầng dự phòng. Dọn phần chính thay đổi này làm thừa. Viết test tái hiện lỗi trước khi sửa; refactor kiểm tra trước và sau.
- Nếu thư mục làm việc hiện tại có `graphify-out/graph.json`, chạy `graphify query "câu hỏi"` trước grep/đọc để khám phá code. Dùng `path`, `explain`, `section` khi phù hợp. Nếu thiếu graph, dùng kết quả lead gửi trong brief và đọc mã tại chỗ. Graph phản ánh main, đọc trực tiếp phần mới trên nhánh. Chỉ xem GRAPH_REPORT khi cần tổng quan. Nhắc lại quy tắc này trong brief. Chỉ `graphify update .` ở repo chính sau khi merge vào main.

## Quy ước kỹ thuật

- Tên code, giao diện và lỗi hiện cho người dùng bằng tiếng Anh. Giao tiếp, comment, docstring, tài liệu, commit bằng tiếng Việt. File văn bản dùng `encoding="utf-8"`, kể cả test.
- Thời gian có múi giờ Việt Nam `+07:00`, chuyển UTC khi nhập. Capture `YYYYMMDDTHHMMSS`. Model quy ước kế thừa `Contract`, cấm trường lạ. Khi đổi, thêm mẫu hợp lệ và mẫu bị chặn đúng lý do vào `backend/tests/unit/test_contracts.py`.
- Dùng `config_dir()` và `data_dir()`. Đọc `.env` qua `h4wk.core.config.dotenv()`, không dùng biến môi trường cho tài khoản/API key. Đọc khóa qua `h4wk.core.secrets`; `data/secrets.json` quyền 0600 ưu tiên hơn `.env`. Không ghi secret vào TOML. Không commit `.env`, `config/*.toml`, `data/`.
- Test dùng fixture `dotenv`, `data_dir`, `config_dir` và `backend/tests/fixtures/`; không đọc dữ liệu thật. STT và khớp ảnh mẫu dùng NVIDIA CUDA. Tách kiểm tra GPU và live khỏi `make check`.
