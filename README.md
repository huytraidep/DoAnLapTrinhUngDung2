# CHATBOT TƯ VẤN ĐIỆN THOẠI — TUẦN 13–14

Chatbot hỏi đáp dựa trên file PDF 50 điện thoại. Backend viết bằng Python; giao diện dùng HTML, CSS và JavaScript; tài khoản và lịch sử lưu bằng SQLite + SQLAlchemy.

## Ba chức năng chính

1. **Hỏi đáp theo PDF:** nhập câu hỏi theo cách tự nhiên, ví dụ “giá 16prm bao nhiêu?”. Sáu câu mẫu trong code chỉ là gợi ý. Tên máy, giá và thông số đều lấy từ PDF.
2. **Chat có ngữ cảnh:** sau “iPhone 16 Pro Max giá bao nhiêu?”, có thể hỏi “Pin của nó thì sao?” hoặc “RAM thì sao?”. Chatbot đọc các lượt gần đây trong đúng cuộc trò chuyện để hiểu đang hỏi máy nào. Nếu chưa rõ, chatbot hỏi lại.
3. **Quản lý lịch sử:** tạo cuộc trò chuyện mới, mở cuộc cũ để xem và hỏi tiếp, xóa cuộc do mình chọn. Mỗi tài khoản có lịch sử riêng; tải lại trang hoặc đăng nhập lại vẫn xem được.

Khi câu hỏi nằm ngoài PDF hoặc PDF không đủ thông tin, chatbot trả đúng câu: **“Tôi không có thông tin về vấn đề này.”** Ví dụ hỏi giá nhà, xe hoặc thông số không có trong tài liệu sẽ không được tự suy đoán từ kiến thức bên ngoài.

Phân chia nội dung theo tuần:

| Giai đoạn | Nội dung |
|---|---|
| Tuần 9–10 | Đăng ký, đăng nhập, đổi tên, đổi mật khẩu và quản lý phiên |
| Tuần 11–12 | Cho tự nhập nhiều câu hỏi độc lập; lưu và xem lịch sử theo tài khoản |
| Tuần 13–14 | Hoàn thiện ba chức năng trên: hỏi theo PDF, chat có ngữ cảnh, quản lý lịch sử; tối ưu tốc độ và kết nối giao diện với backend |

Kiểm thử là công việc kiểm tra chương trình, không phải một chức năng riêng trên giao diện.

## Cách chạy

Mở đúng thư mục chứa `web.py`. Nếu chưa có `.env`, sao chép `.env.example` thành `.env`, rồi điền `GEMINI_API_KEY`. Khi cập nhật code, giữ nguyên `.env` và `accounts.sqlite3` đang dùng.

Cài thư viện một lần:

```powershell
python -m pip install "SQLAlchemy>=2,<3" "google-genai>=1,<2" "pypdf>=5,<7" "python-dotenv>=1,<2"
```

Chạy chương trình:

```powershell
python web.py
```

Mở **http://localhost:3000**, hoặc nhấp đúp `CHAY_WEB.bat`. Đây là server Python, không chạy bằng Streamlit. Khi không cài ChromaDB, chương trình dùng kho vector SQLite có sẵn trong `sqlite_vectors.py`.

Nếu đang chạy bản cũ, nhấn **Ctrl+C**, chạy lại `python web.py`, rồi nhấn **Ctrl+F5** trên trình duyệt.

## Dùng chat và lịch sử

1. Đăng nhập hoặc đăng ký. Giao diện mở cuộc trò chuyện được cập nhật gần nhất, nếu có.
2. Nhập câu hỏi tối đa **1.000 ký tự**. Câu đầu nên ghi rõ tên điện thoại; câu sau có thể hỏi ngắn nếu đối tượng đã rõ.
3. Bấm **Cuộc trò chuyện mới** để bắt đầu với ngữ cảnh rỗng. Cuộc mới chỉ được lưu khi gửi câu đầu tiên thành công; các cuộc cũ vẫn còn ở bên trái.
4. Bấm một cuộc bên trái để xem lại và hỏi tiếp. Chatbot chỉ lấy ngữ cảnh của cuộc đang chọn, không lấy từ cuộc khác hay tài khoản khác.
5. Bấm **Xóa** cạnh cuộc cần bỏ, rồi xác nhận. Toàn bộ lượt hỏi–đáp của cuộc đó bị xóa; bấm hủy sẽ giữ nguyên. Xóa cuộc đang mở sẽ trở về màn hình cuộc mới.

Ví dụ thử trong cùng một cuộc:

```text
Bạn: giá 16prm bao nhiêu?
Bạn: Pin của nó thì sao?
Bạn: So với S24 Ultra thì sao?
```

Chatbot dùng tối đa **6 lượt gần nhất**. Khi “nó” có thể chỉ nhiều máy, hãy ghi rõ tên máy. Bộ xử lý hiểu các cách hỏi thông dụng, chưa đảm bảo hiểu mọi cách diễn đạt.

Khi đang chờ câu trả lời, nút gửi tạm khóa để tránh gửi lặp. Nếu mất kết nối, bấm tải lại lịch sử trước khi gửi lại vì server có thể đã lưu câu trả lời. Nếu xóa bị lỗi, mục lịch sử được giữ trên giao diện để bạn kiểm tra lại. Đăng xuất không xóa lịch sử đã lưu.

## Vì sao trả lời nhanh hơn?

Luồng xử lý có ba bước đơn giản:

1. **Làm rõ câu hỏi:** chuẩn hóa tên viết tắt; nếu hỏi tiếp thì bổ sung tên máy từ lịch sử của cuộc đó.
2. **Thử trả lời trực tiếp từ PDF:** với câu tra cứu đơn giản về giá, dung lượng pin, RAM, bộ nhớ, hệ điều hành hoặc bảo hành của máy đã rõ tên, chương trình đọc dữ liệu và trả ngay nếu có đủ thông tin, không gọi Gemini. Sáu câu mẫu đúng nội dung trong code cũng đi theo nhánh này; có thể khác chữ hoa/thường hoặc dấu tiếng Việt. Câu trả lời không được viết sẵn giá cố định trong code.
3. **Dùng Gemini khi cần:** các câu diễn đạt phức tạp hơn được tìm tài liệu rồi gửi Gemini. Nếu đã rõ tên máy, lấy thẳng đoạn PDF của máy đó, bỏ bước embedding câu hỏi; nếu cần tìm kiếm rộng thì dùng kho vector.

Ví dụ “iPhone 16 Pro Max giá bao nhiêu?” và “giá 16prm bao nhiêu?” đều có thể được trả trực tiếp. Câu hỏi chi tiết camera ngoài mẫu, tư vấn lựa chọn hoặc có thêm điều kiện phức tạp vẫn dùng Gemini. Không lấy một thông số để trả thay cho phần còn thiếu.

Nếu Gemini lỗi, thiếu khóa API hoặc hết quota, chương trình vẫn thử trả lời dự phòng từ PDF với các dạng đã hỗ trợ. Trên giao diện, **Nguồn: PDF** là câu trực tiếp; **trả lời dự phòng** cho biết đã chuyển sang nhánh dự phòng. Nếu Gemini lỗi và cũng không có câu trả lời dự phòng có căn cứ, server báo lỗi để bạn thử lại, không lưu lỗi thành lượt chat. Lỗi đọc file hoặc lưu database cũng được báo lỗi. Câu hỏi đã xác định ngoài phạm vi hoặc thiếu dữ liệu giữ câu từ chối ở trên.

Dữ liệu PDF và kết nối API được dùng lại để giảm việc khởi tạo; khi file PDF thay đổi, dữ liệu được đọc lại. Câu cần Gemini vẫn phụ thuộc mạng và quota, nên không đảm bảo một số giây cố định.

## Ví dụ ngữ cảnh và so sánh

- Hỏi “điện thoại đắt nhất là bao nhiêu” → bot tìm trong toàn bộ PDF. Hỏi tiếp “so sánh với ip15prm” → bot giữ máy vừa tìm được, so sánh **giá** và tính chênh lệch tiền.
- Sau khi hỏi giá iPhone 16 Pro Max, nhập “so sánh nó với Android mắc nhất” (cả cách gõ “androi”) → bot lọc theo dòng **Hệ điều hành** trong PDF, chọn máy Android đắt nhất và so giá hai máy.
- Hỏi tiếp “pin bao nhiêu” rồi “so sánh với 16prm thì sao, cái nào xài được lâu hơn” → bot nêu dung lượng pin của cả hai, tính chênh lệch mAh và giải thích chưa thể suy ra thời gian dùng thực tế nếu PDF không có số liệu đó.
- “So với”, “so sánh với”, “so sánh nó với” đều giữ đối tượng trước đó. Tiêu chí mới được nói rõ (ví dụ “so sánh giá”) sẽ thay tiêu chí cũ.

Các dạng trên xử lý trực tiếp từ PDF, không cần đợi Gemini. Giá, pin và phép trừ đều dùng dữ liệu hiện tại trong PDF, không lấy số liệu trong câu trả lời cũ. Bộ lọc chưa hỗ trợ (chẳng hạn thêm RAM 12GB hoặc ngân sách) vẫn chuyển sang RAG; không bỏ điều kiện để lấy máy toàn danh sách. Nếu nhiều máy đồng hạng, bot liệt kê và hỏi chọn máy trước khi so sánh. Ngữ cảnh mới hoặc “nó” có thể chỉ nhiều máy thì hỏi lại.

## Đọc code theo thứ tự nào?

Code tiếp tục dùng các hàm Python và JavaScript thông thường, không thêm framework giao diện hoặc LangChain. Có thể đọc lần lượt:

| File | Công việc chính |
|---|---|
| `templates/index.html` | Khung giao diện: đăng nhập, danh sách cuộc trò chuyện, ô nhập câu hỏi |
| `static/app.js` | Bắt sự kiện bấm/gửi, gọi API, hiển thị câu trả lời và lịch sử |
| `static/style.css` | Màu sắc, kích thước và bố cục |
| `web.py` | Nhận câu hỏi, kiểm tra tài khoản, gọi các hàm xử lý và lưu kết quả |
| `conversation_memory.py` | Dựa vào các lượt gần đây để hiểu câu hỏi tiếp nối |
| `pdf_answers.py` | Kiểm tra dạng câu hỏi và ghép câu trả lời từ dữ liệu PDF |
| `rag_engine.py` | Đọc PDF, nhận diện tên máy, tìm tài liệu và gọi Gemini |
| `sqlite_vectors.py` | Lưu và tìm vector bằng SQLite khi không dùng ChromaDB |
| `sql_auth.py` | Các bảng SQLAlchemy, đăng nhập, đọc/ghi/xóa lịch sử theo tài khoản |

Ví dụ luồng một câu hỏi: `app.js` gửi câu hỏi → `web.py` kiểm tra tài khoản → `conversation_memory.py` làm rõ ngữ cảnh → tra PDF hoặc gọi RAG → `sql_auth.py` lưu → `app.js` hiển thị.

## Database và API

Khởi động sẽ tự tạo bảng còn thiếu trong `accounts.sqlite3`, giữ tài khoản và lịch sử đang có. Không cần xóa database khi cập nhật.

| Bảng | Dữ liệu |
|---|---|
| `users` | Tài khoản; mật khẩu được băm |
| `sessions` | Phiên đăng nhập |
| `conversations` | Cuộc trò chuyện, chủ sở hữu, tiêu đề, thời gian |
| `chat_history` — model `ChatHistory` | Câu hỏi, câu trả lời, nguồn và thời gian của mỗi lượt |

| API | Công việc |
|---|---|
| `GET /api/chat-config` | Lấy câu gợi ý |
| `GET /api/conversations` | Lấy danh sách cuộc trò chuyện của người đăng nhập |
| `GET /api/conversations/{id}` | Lấy các lượt của một cuộc |
| `DELETE /api/conversations/{id}` | Xóa cuộc đó và các lượt bên trong |
| `POST /api/chat` | Nhận `message` và `conversation_id` tùy chọn; trả câu trả lời và mã cuộc trò chuyện |

Backend lấy tài khoản từ cookie đăng nhập, không nhận `user_id` hay lịch sử tự khai báo từ trình duyệt. Chưa đăng nhập trả **401**; cuộc không tồn tại hoặc thuộc người khác trả **404**. Nguồn `pdf`, `rag`, `pdf-fallback` hoặc `clarification` được lưu cùng câu trả lời.

Lịch sử chỉ giúp làm rõ câu hỏi, không được dùng để bịa thêm thông số ngoài PDF. Khi gọi Gemini, phần lịch sử gửi đi được giới hạn khoảng 4.000 ký tự. Xóa một cuộc cũng xóa ngữ cảnh của cuộc đó; câu trả lời đến muộn không được làm xuất hiện lại cuộc đã xóa.

## Kiểm tra chương trình

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
node --test tests/test_frontend.cjs
```

Các bài kiểm tra dùng database tạm và giả lập Gemini, không sửa tài khoản đang dùng hoặc tiêu quota API. Chúng kiểm tra câu ngoài mẫu, tên viết tắt, giới hạn PDF, nhánh trả lời nhanh, PDF dự phòng, ngữ cảnh, lịch sử, quyền sở hữu và xóa cuộc trò chuyện. Kiểm tra giao diện còn bao gồm đổi cuộc chat hoặc tài khoản trong khi phản hồi cũ chưa về.

Để tự kiểm tra trên trình duyệt: hỏi giá → hỏi tiếp pin → tạo cuộc mới → hỏi “pin của nó” để thấy cần nêu tên máy → mở cuộc cũ → tải lại trang → xóa một cuộc → đăng nhập tài khoản khác để kiểm tra lịch sử riêng.

Các bài kiểm tra tự động không xác nhận chất lượng hoặc tốc độ Gemini thật. Phần này cần chạy với khóa API của bạn và thử câu hỏi thực tế.

## Giới hạn bản học tập

Ứng dụng chạy tại `localhost:3000`; giá trong PDF là dữ liệu tham khảo/mô phỏng. Bản này chưa có đổi tên cuộc trò chuyện, khôi phục mật khẩu hay triển khai Internet. Giữ riêng `.env` và database có tài khoản thật khi chia sẻ bài.
