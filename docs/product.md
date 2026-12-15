# h4wk v2 — Nghiệp vụ và giao diện

Đây là đặc tả sản phẩm đích. [README](../README.md) hướng dẫn chạy bản hiện tại. [Kiến trúc](architecture.md) mô tả cách hiện thực hóa các quy tắc dưới đây.

## Đơn vị làm việc

Toàn bộ hệ thống là một case. Không có bộ chọn case hoặc workspace. Một video YouTube có một hồ sơ dù được nhập trực tiếp, qua playlist hay qua kênh. Hồ sơ có thể có nhiều bản thu và nhiều lần phân tích, nhưng chỉ có **tối đa một Alert hiện hành**.

- **Capture** là dữ liệu gốc của một lần thu, có nguồn và thời điểm. Không sửa bản thu cũ khi nguồn thay đổi.
- **Run** là một lần xử lý và phân tích trên đầu vào xác định. Đổi model không làm phát sinh bản thu.
- **Evidence** là đơn vị có thể mở để kiểm chứng: câu nói có thời gian, ảnh, dòng OCR, thumbnail, tiêu đề, mô tả hoặc bình luận có ID.
- **Finding** là một nghi vấn AI phát hiện, trỏ tới ít nhất một bằng chứng. Khớp tên hay khuôn mặt chưa phải vi phạm.
- **Alert** gom các Finding của video, kể cả bình luận. Alert không quy trách nhiệm của người bình luận cho chủ kênh. Không có kết luận `VideoVerdict` riêng.

## Từ thu thập đến rà soát

| Thao tác | Đầu vào và kết quả |
|---|---|
| Collect | Nhập link/ID video hoặc playlist. Tạo công việc theo từng video, thu metadata, thumbnail, transcript nguồn, bình luận, reply và media có thể lấy được. Không tự theo dõi kênh của video nhập tay. |
| Analyze | Xử lý lần đầu trên bản thu đã lưu. Luồng thông thường tự nối Collect → Analyze, kể cả khi Monitor phát hiện video mới. |
| Recollect | Đọc lại nguồn, tạo bản thu mới ngay cả khi vừa thu xong. Không ghi đè bản thu cũ. Phân tích trên bản mới là công việc riêng. |
| Reanalyze | Không gọi lại nguồn YouTube. Dùng bản thu đã chọn cùng dữ liệu đồng bộ hiện hành được chốt lúc bắt đầu. Chạy lại toàn bộ xử lý, kể cả proxy, STT, cắt cảnh, khung hình, OCR, đối chiếu ảnh/khuôn mặt, timeline và AI. Không bỏ bước vì còn cache từ run cũ. |

Không còn lựa chọn Metadata/Text/Full. Giao diện nêu rõ phần dữ liệu thiếu. Phân biệt `Pending`, `Running`, `Completed`, `Partial`, `Failed` với trạng thái duyệt Alert. Không có Alert khi thiếu dữ liệu hoặc AI lỗi không có nghĩa video đã được xác nhận an toàn.

Reanalyze tạo phiên bản riêng. So sánh bản hiện hành và bản mới theo bằng chứng, Finding, severity, model, thời gian và mức sử dụng. `Apply` thay kết quả hiện hành, lưu lịch sử; `Discard` giữ nguyên. Không áp dụng kết quả lỗi hoặc để run cũ ghi đè dữ liệu mới hơn. Không có chế độ chỉ chạy lại AI hoặc một Finding. Lịch sử vẫn mở đúng ảnh, lời nói và bình luận của lần phân tích đó.

## Monitor và đồng bộ tự động

Một kênh đang theo dõi có ba lịch độc lập. Đặt chu kỳ theo kênh tại Monitor. Không có thao tác Update thủ công. Archive ngừng lịch nhưng giữ dữ liệu và lịch sử; Restore bật lại. Không đồng nhất Archive với xóa dữ liệu.

| Lịch | Dữ liệu | Khi nào chạy AI? |
|---|---|---|
| New videos | Khi thêm kênh, thu số video gần nhất theo cấu hình, ghi nhận các ID đã biết. Sau đó phát hiện ID mới qua RSS hoặc danh sách kênh. | Video mới đi qua Collect → Analyze một lần. |
| Comments | Bình luận và reply mới, nội dung sửa, quan hệ cha–con, số lượt thích, tình trạng còn quan sát được. | Chỉ phân tích nội dung mới hoặc đã sửa. Không gọi AI chỉ vì số like đổi. |
| Statistics | Số người đăng ký của kênh; lượt xem, thích, số bình luận, dislike và lượt chia sẻ của video nếu nguồn thực sự cung cấp. | Không. |

- Chỉ đồng bộ bình luận và chỉ số video thuộc kênh đang theo dõi trong **7 ngày từ lúc đăng**: `published_at ≤ now < published_at + 7 ngày`. Không tính lại bảy ngày khi thu lại. Thiếu ngày đăng thì cần lấy metadata trước khi xếp lịch. Không giới hạn tuổi với lần thu đầu, thao tác phân tích lại hay số người đăng ký kênh.
- Đồng bộ xong không đợi AI mới hẹn lượt tiếp. Tính từ lúc lượt cùng loại kết thúc cộng chu kỳ. Không chạy chồng cùng kênh và cùng loại. Sau restart, mỗi lịch quá hạn chạy tối đa một lượt, không chạy bù liên tiếp.
- Tách việc lưu bình luận khỏi phân tích phần thay đổi. AI lỗi thì giữ phần cần thử lại, không thu lại cả video. Dùng ID và phiên bản nội dung để không tạo Finding trùng. Với bình luận đã sửa, thay kết quả của phiên bản cũ khi phân tích mới thành công, giữ bằng chứng cũ trong lịch sử.
- Chỉ đối soát sự biến mất sau khi đọc đủ các trang từ nguồn có phạm vi tương đương. Thiếu quyền, giới hạn kết quả, bình luận bị tắt hoặc nguồn lỗi không chứng minh bình luận đã bị xóa. Không xóa bằng chứng đã lưu.
- Chỉ số hiện hành lưu giá trị gần nhất, nguồn và thời điểm. Không dựng chuỗi thời gian. Không có số liệu thì hiển thị `—`, không suy diễn `0` hay dùng số ước tính thay số thật. Nếu đồng bộ lỗi, giữ giá trị hợp lệ trước đó và thời điểm cũ.

## Quy tắc Alert

Mức độ: `LOW < MEDIUM < HIGH < CRITICAL`. Severity khác với xác suất phân loại. Mặc định chấp nhận severity của Finding. Analyst chỉ có thể đánh dấu `False Positive` hoặc bỏ đánh dấu để sửa nhầm; không có bước Confirm hay hàng đợi duyệt từng Finding.

1. Finding vi phạm đầu tiên tạo Alert `Pending`. Nhiều Finding, kể cả chỉ từ comment, vẫn cùng một Alert. Không tạo Alert khi phân tích đầy đủ không phát hiện vi phạm.
2. Severity hiện hành bằng mức cao nhất của các Finding chưa bị bác bỏ. Nếu tất cả đã bị bác bỏ, hiển thị không còn Finding hiệu lực, không tự chuyển quyết định Alert. Giữ bản ghi đã duyệt để tra cứu.
3. Analyst duyệt Alert bằng `Confirmed`, `False Positive` hoặc `Needs Evidence`. Confirmed không ghi thêm quyết định cho từng Finding. False Positive bác bỏ các Finding hiện có. Needs Evidence giữ nguyên Finding. Mỗi quyết định lưu người duyệt, thời điểm, ghi chú và mức severity **trước khi** áp dụng quyết định.
4. Khi có Finding mới, chỉ đưa Alert đã duyệt về `Pending` nếu severity mới **cao hơn mốc lúc duyệt**. Không so với mức đã giảm sau khi bác bỏ. Cùng mức, thấp hơn hoặc chỉ tăng số lượng thì giữ quyết định. Finding mới không tự kế thừa nhãn False Positive. Alert đã Pending vẫn chỉ có một dòng.
5. Áp dụng cùng quy tắc khi đồng bộ hoặc thay kết quả phân tích. Giữ đánh dấu thủ công cho bằng chứng và vi phạm không đổi. Nếu bản đầy đủ thay thế không còn Finding nào, rút Alert khỏi danh sách hiện hành, giữ lịch sử. Không rút chỉ vì một lần xử lý thiếu hoặc lỗi.

Ví dụ: Alert HIGH bị bác bỏ. Thêm 30 Finding MEDIUM không mở lại. Thêm một Finding CRITICAL đưa chính Alert đó về Pending. Sau khi duyệt ở mức CRITICAL, một Finding CRITICAL khác không mở lại.

## Giao diện

Giữ React, component, CSS và TanStack Query của h4wk. Lấy cách tổ chức công việc của SOCMINT, không sao chép fixture, hiệu ứng hay cơ chế lưu trạng thái mẫu. UI và thông báo lỗi bằng tiếng Anh.

| Màn hình | Công việc chính |
|---|---|
| Dashboard | Tổng quan kênh, video, Alert chờ duyệt, mức độ, tiến độ xử lý, job gần đây và tình trạng provider. Không đếm số Finding thay cho số Alert. |
| Alerts | Danh sách có tìm kiếm và lọc bên trái; preview, tóm tắt bằng chứng, quyết định và Open Video bên phải. Mặc định ưu tiên Pending và severity cao. |
| Monitor | Danh sách kênh Monitored/Archived, All Videos kể cả video nhập tay; bên cạnh là thông tin kênh, lịch, trạng thái đồng bộ và video. Đặt Collect ở đây. |
| Entities | Trang riêng cho cá nhân và tổ chức. Danh sách và chi tiết gồm tên, biệt danh, viết tắt, mô tả, ảnh khuôn mặt và ảnh tham chiếu/logo. |
| Jobs | Active, History, All Jobs. Chi tiết gồm Overview, Tasks, Logs, Errors. Hiển thị bước, nguồn thực dùng, lý do thử lại hoặc chuyển nguồn. |
| Reports | Vị trí dành cho giai đoạn sau; chưa yêu cầu xuất báo cáo. |
| Settings | Data Sources và AI Providers cùng cách bật/tắt, xếp ưu tiên, cấu hình và kiểm tra kết nối. Không đặt thêm công tắc fallback. |

**Video Detail** mở từ danh sách, không nằm trên sidebar. Đặt player, timeline, transcript, bình luận, khung hình, OCR, bản thu và lịch sử cạnh Alert và Finding. Chọn câu thì nhảy tới thời điểm và tô đúng câu; chọn ảnh thì mở đúng khung; chọn comment thì mở đúng hội thoại. Không gán timestamp giả cho comment hay metadata. Quay lại giữ bộ lọc, lựa chọn và vị trí cuộn.

Dùng cache cho dữ liệu đã tải, lọc tại chỗ nếu đủ dữ liệu, phân trang phía server khi cần. Không tải lại trang hoặc che danh sách bằng màn hình chờ khi làm mới nền. Bỏ các trang độc lập Collect, Videos, Findings và hai hàng đợi review cũ.
