# h4wk v2 — Kiến trúc và kiểm thử

Đích triển khai cho [nghiệp vụ v2](product.md). Giữ FastAPI, Pydantic, SQLModel/SQLite, Huey và React. Không yêu cầu đọc dữ liệu v1 hoặc duy trì API cũ. Không tự xóa dữ liệu trên máy; dùng kho trống khi phát triển và kiểm thử v2.

## Ranh giới module

Một ứng dụng chia module theo nghiệp vụ (Modular Monolith). API và worker dùng chung mã và kho dữ liệu. Module gọi hàm trực tiếp; Huey nhận công việc dài. Không gọi HTTP nội bộ giữa các module, không tạo dịch vụ mới cho từng bước. Server OneJev là dịch vụ bên ngoài do người vận hành quản lý.

| Module | Chịu trách nhiệm | Không làm |
|---|---|---|
| `core` | Đường dẫn, thời gian, DB, xác thực, secrets và audit | Không chứa quy tắc Alert |
| `collection` | Adapter, chuẩn hóa, chọn nguồn theo loại dữ liệu, phân trang và quota | Không quyết định vi phạm |
| `evidence` | Bản thu, manifest, SHA-256, kiểm tra toàn vẹn, truy xuất file | Không sửa bản thu đã chốt |
| `processing` | Proxy, audio, STT, cảnh, ảnh, OCR, đối chiếu ảnh, timeline | Không chọn AI provider |
| `entities` | Hồ sơ cá nhân/tổ chức, ảnh mẫu và xác định ứng viên | Không tạo Finding từ một lần khớp |
| `analysis` | Dựng ngữ cảnh, câu hỏi, gọi provider, kiểm tra câu trả lời, sinh Finding | Không quản lý lịch hay quyết định của analyst |
| `alerts` | Một Alert mỗi video, severity, quyết định, lịch sử và quy tắc mở lại | Không xử lý media |
| `monitor` | Kênh, ba lịch độc lập, phát hiện video và thay đổi | Không đợi AI để hẹn lượt sau |
| `jobs` | Thứ tự các bước, giới hạn tài nguyên, trạng thái, lỗi, phục hồi | Không chứa prompt hay thuật toán xử lý ảnh |
| `api` | Xác thực, kiểm tra đầu vào, gọi nghiệp vụ và trả kết quả | Không ghép lại nghiệp vụ ở route |

Đây là ranh giới trách nhiệm, không bắt buộc đổi tên thư mục hoặc tạo đủ tầng cho mỗi module. Giữ code còn dùng được. Bỏ `VideoVerdict`, quyết định Confirm từng Finding, hàng đợi duyệt kép, đường chạy theo mức thu và đồng bộ hai chiều TOML–DB khi phần thay thế qua kiểm thử.

## Dữ liệu và tính nhất quán

**SQLite** là nguồn chuẩn cho kênh, lịch, video, bình luận hiện hành, chỉ số mới nhất, entity, cấu hình và ưu tiên không bí mật, job/task, bản ghi capture/run, Finding, Alert, quyết định và lịch sử. Truy vấn theo chỉ mục và phân trang ngay trong DB. Không quét `data/videos/**` hoặc nạp toàn bộ Finding vào Python cho mỗi màn hình. Không lưu thêm bản sao trạng thái vận hành trong TOML hay JSONL để đọc ngược vào DB.

**Filesystem** lưu bằng chứng gốc, phản hồi nguồn, manifest, ảnh mẫu và tệp xử lý theo run. DB giữ định danh và tham chiếu, không sao chép toàn bộ payload. Ví dụ:

```text
data/videos/<video_id>/
  captures/<YYYYMMDDTHHMMSS>/    manifest.json, normalized.json, sources/
  runs/<run_id>/                 proxy, audio, transcripts, frames, OCR, timeline
```

- Mọi thời điểm có múi giờ `+07:00`. Capture ghi qua thư mục tạm, tính SHA-256, chốt bằng đổi tên và khóa chỉ đọc. Không dùng lại tên đã tồn tại. Nếu trùng giây hoặc lượt thu cũ công bố muộn, ID tăng theo thứ tự công bố; `collected_at` trong manifest vẫn giữ thời điểm thu thực tế. Snapshot đồng bộ lưu nguồn, thời điểm và nội dung cần để tái hiện bằng chứng thay đổi, không nhân bản media. Không lưu chuỗi thời gian thống kê.
- Giữ duy nhất một video theo YouTube ID và một Alert hiện hành theo video. Phân biệt ID của nguồn, phiên bản nội dung và run. Không dùng ID ngẫu nhiên của Finding mới để nhận diện lại bằng chứng cũ; so theo nguồn, vị trí/nội dung, đối tượng và loại vi phạm. Không chuyển quyết định thủ công khi căn cứ đã đổi.
- Run chốt đầu vào, phiên bản entity, model, bộ câu hỏi và cấu hình không chứa khóa. Ghi provider thực tế từng request. Ghi file riêng xong mới công bố tham chiếu trong giao dịch ngắn. Apply và duyệt kiểm tra phiên bản hiện hành; nếu đã đổi trả `409` để tải lại. Không để một run chậm ghi đè cập nhật bình luận mới hơn.
- Khóa nằm trong `.env` hoặc kho secrets cục bộ quyền `0600` được ưu tiên hơn `.env`. Không ghi khóa vào DB, log, snapshot, URL, thông báo lỗi hay response. Chỉ gửi khóa tới endpoint của đúng provider. Test dùng thư mục tạm và thông tin giả.

## Chọn nguồn và AI

**Priority** là thứ tự người dùng đặt trong Settings. **Fallback** là tự thử mục tiếp theo khi mục trước không thể xử lý. Dùng cùng quy tắc cho nguồn thu và AI; không có công tắc fallback riêng.

1. Theo từng loại dữ liệu hoặc request AI, chỉ xét provider đang bật, hỗ trợ đúng đầu vào và không bị tạm ngừng. Không tự hạ ảnh thành văn bản khi đổi provider.
2. Thử theo thứ tự. Retry lỗi tạm thời có giới hạn, tôn trọng `Retry-After`. Hết quota, thiếu khả năng hoặc hết lượt thử thì chuyển tiếp. Không nối kết quả từ hai nguồn như thể một lần thu đầy đủ. Không tạo trùng lượt Apify trả phí khi đã có ID run.
3. Dừng ở phản hồi hợp lệ đầu tiên. Không có vi phạm hoặc độ tin cậy thấp không phải lỗi. Phân biệt dữ liệu rỗng hợp lệ với nguồn lỗi, trả thiếu trang hoặc chỉ trả bản ghi lỗi.
4. Hết nguồn thì báo phần thiếu, lưu lỗi và nguồn đã thử. Nếu AI thất bại, không tạo Finding từ từ điển. Không công bố kết quả trống thay cho kết quả hợp lệ cũ.

**Chi phí:** khi bật Jev sau OneJev, lỗi local có thể khiến dữ liệu được gửi lên cloud và phát sinh phí. Muốn chạy thuần local hoặc benchmark một model thì chỉ bật provider đó. OneJev dùng endpoint do người dùng nhập trên cùng máy hoặc trong LAN, không tự tải hay khởi động server. Nhập đầy đủ URL POST OneJev, ví dụ `http://localhost:8000/v1/systemone`. API h4wk dùng cổng `8001` khi chạy bằng `make`.

### Nguồn thu

| Nguồn | Phạm vi tích hợp |
|---|---|
| yt-dlp | Video, kênh, playlist, thumbnail, phụ đề, bình luận và media. |
| YouTube Data API | Metadata, danh sách video, thumbnail, bình luận/reply, chỉ số kênh và video. RSS dùng để phát hiện video mới. |
| Supadata | Metadata và transcript. |
| Apify | Một provider, hai Actor cố định theo loại dữ liệu, xem dưới đây. |
| TranscriptAPI | Transcript có timestamp; không dùng thay nguồn tải media. |

Chọn hai Actor do Apify duy trì, không xây hệ thống quản lý Actor tổng quát:

- [streamers/youtube-scraper](https://apify.com/streamers/youtube-scraper/output-schema): danh sách video và metadata. Ánh xạ `id`, `channelId`, `viewCount`, `likes`, `commentsCount`, `numberOfSubscribers` khi có. Không yêu cầu dịch vụ STT trả phí của Actor.
- [streamers/youtube-comments-scraper](https://apify.com/streamers/youtube-comments-scraper/api/openapi): lấy bình luận và reply. Ánh xạ `cid`, `replyToCid`, `comment`, `voteCount`. Kiểm tra mục `error` trong dataset ngay cả khi HTTP thành công. Kết quả bị giới hạn không đủ để kết luận bình luận biến mất.
- [TranscriptAPI](https://transcriptapi.com/docs/api/): `GET https://transcriptapi.com/api/v2/youtube/transcript`, Bearer token, `video_url`, `format=json`, `include_timestamp=true`. Đối chiếu video và ngôn ngữ, giữ `text`, `start`, tính `end = start + duration` theo giây. Không gán nhãn phụ đề tác giả nếu nguồn không xác nhận.

Các tích hợp mới được chọn theo tài liệu công khai, chưa xác minh bằng tài khoản thật. [YouTube Data API](https://developers.google.com/youtube/v3/docs/videos#statistics) hạn chế `dislikeCount` với người không phải chủ video; lượt chia sẻ không phải trường thống kê video công khai tiêu chuẩn. Không yêu cầu OAuth chủ kênh. Số người đăng ký có thể bị ẩn hoặc làm tròn. Chỉ lưu giá trị có căn cứ và giữ `null` khác `0`.

### Phân tích đa phương thức

- Jev và [OneJev](https://github.com/OmniJev/OneJev) cùng dùng câu hỏi có kiểu trên `/v1/systemone`. Giữ logic nghiệp vụ chung; adapter chịu trách nhiệm payload, xác thực, ảnh và giải mã kết quả. Jev hiện dùng `assets`, OneJev dùng `media` và tham chiếu ảnh. Kiểm tra bằng cả văn bản lẫn ảnh; endpoint chat thông thường không mặc nhiên tương thích. Có thể phục vụ OneJev bằng Flide hoặc `qev` với llama.cpp.
- Quét tên, biệt danh, viết tắt, chữ trên ảnh, khuôn mặt và ảnh mẫu cục bộ. Lập ứng viên cấp video từ metadata và nội dung video; bổ sung ứng viên tại đoạn, comment và comment cha. Không lấy mọi tên trong bình luận làm ngữ cảnh chung. Không gửi toàn bộ danh bạ ở lượt đầu hay lặp mô tả ở nhiều trường. Không có ứng viên vẫn kiểm tra vi phạm nội dung, cho phép đối tượng rỗng.
- Segment là ngữ cảnh, không phải vị trí mặc định của Finding. Giữ ID và thời gian gốc của từng câu/cụm lời nói, từng ảnh và dòng OCR. Ghép lời nói, khung hình, OCR và ngữ cảnh lân cận; giữ cả cảnh không lời. Chỉ highlight tới độ chính xác mà nguồn cung cấp.
- Lượt đầu dùng câu hỏi theo ID bằng chứng để tìm nghi vấn trong cùng ngữ cảnh. Nếu cần, lượt sau chỉ hỏi chi tiết về loại, đối tượng và mức độ cho phần nghi vấn. Không dùng từ khóa làm cổng loại bỏ nội dung. Cho phép nhiều Finding trong một đoạn, một Finding có nhiều căn cứ. Backend kiểm tra ID, trích nguyên văn và lấy timestamp từ nguồn, không để model tự đặt thời gian.
- Lưu provider, model, phiên bản câu hỏi, số request, token nếu nguồn trả, thời gian và lỗi. So sánh cùng bộ đầu vào tiếng Việt trước khi chốt ngưỡng và kích thước đoạn. Đo cả bỏ sót khi rút gọn danh sách entity, không chỉ đo tốc độ.

## Tài nguyên và nghiệm thu

Giữ CUDA cho Whisper và DINOv2. Đo PaddleOCR GPU, nhận diện khuôn mặt bằng CUDA, NVENC/NVDEC so với đường CPU trên cùng dữ liệu. Chỉ chuyển khi tổng thời gian tốt hơn, chất lượng đạt yêu cầu và đủ VRAM. Đo cả khi OneJev cùng GPU và khi ở máy khác. Giới hạn song song theo tài nguyên, xử lý ảnh theo lô và tái sử dụng model trong worker. Không lấy kết quả run cũ để bỏ bước Reanalyze.

Các tình huống bắt buộc trước khi thay luồng cũ:

| Tình huống | Kết quả cần kiểm chứng |
|---|---|
| Hai kênh, ba lịch, restart, video đúng 7 ngày tuổi | Không chạy trùng, không chạy bù hàng loạt; dừng sync video đúng hạn, vẫn cập nhật subscriber. |
| Comment mới, sửa, trùng, chỉ đổi like, thiếu trang | Chỉ nội dung mới/sửa gọi AI, không nhân đôi Finding, không suy ra xóa khi quét thiếu. |
| OneJev lỗi rồi Jev thành công; cả hai lỗi; AI trả âm tính | Chuyển theo priority và ghi đúng model; lỗi không thành kết luận sạch; âm tính hợp lệ không chuyển nguồn. |
| Đoạn có nhiều câu, ảnh không lời và comment không có entity | Mở đúng bằng chứng từng Finding, không ép chọn người, không lấy cả segment làm trích dẫn. |
| Alert HIGH đã bác bỏ, thêm MEDIUM rồi CRITICAL | Chỉ CRITICAL mở lại; không tạo Alert thứ hai; giữ quyết định cũ. |
| Reanalyze sau khi đổi ảnh mẫu; lỗi giữa chừng; Apply bản cũ | Tất cả bước chạy lại mà không thu lại; giữ run hiện hành nếu lỗi; từ chối ghi đè phiên bản mới hơn. |
| UI lọc, mở video, quay lại, làm mới nền | Giữ bộ lọc và vị trí; không tải lại toàn trang; danh sách và chi tiết cùng phiên bản. |

Dùng fixture và đồng hồ giả cho kiểm thử mặc định. Tách kiểm thử GPU và dịch vụ thật có tính phí; không dùng secrets hoặc dữ liệu vận hành trong test mặc định.
