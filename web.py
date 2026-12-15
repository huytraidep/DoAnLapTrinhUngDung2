"""Chatbot RAG có ngữ cảnh hội thoại và lịch sử SQL theo từng tài khoản."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
import rag_engine as rag
from pdf_answers import answer_from_pdf, quick_answer
from conversation_memory import resolve_question

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')
import sql_auth as auth  # Module tài khoản SQL: SQLite + SQLAlchemy
HOST, PORT = 'localhost', 3000
# Đổi các câu hỏi demo tại đây; giao diện lấy gợi ý qua /api/chat-config.
# Các câu này chỉ là gợi ý; người dùng được nhập câu hỏi khác.
PRESET_QUESTIONS = [
    {
        'id': 'iphone-price',
        'category': 'Giá bán',
        'title': 'Giá iPhone 16 Pro Max',
        'message': 'iPhone 16 Pro Max giá bao nhiêu?',
        'description': 'Xem giá tham khảo của iPhone 16 Pro Max trong tài liệu.',
    },
    {
        'id': 'samsung-ram',
        'category': 'Cấu hình',
        'title': 'RAM Galaxy S24 Ultra',
        'message': 'Samsung Galaxy S24 Ultra có bao nhiêu RAM?',
        'description': 'Tra nhanh dung lượng RAM của Galaxy S24 Ultra.',
    },
    {
        'id': 'largest-battery',
        'category': 'Gợi ý',
        'title': 'Điện thoại pin lớn nhất',
        'message': 'Điện thoại nào có dung lượng pin lớn nhất trong danh sách?',
        'description': 'Tìm mẫu máy có dung lượng pin cao nhất trong PDF.',
    },
    {
        'id': 'lowest-price',
        'category': 'Gợi ý',
        'title': 'Lựa chọn tiết kiệm',
        'message': 'Điện thoại nào có giá rẻ nhất trong danh sách?',
        'description': 'Khám phá mẫu điện thoại có giá tham khảo thấp nhất.',
    },
    {
        'id': 'flagship-comparison',
        'category': 'So sánh',
        'title': 'iPhone hay Samsung?',
        'message': 'So sánh cấu hình iPhone 16 Pro Max và Samsung Galaxy S24 Ultra.',
        'description': 'Đối chiếu cấu hình hai mẫu điện thoại trong tài liệu.',
    },
    {
        'id': 'iphone-camera',
        'category': 'Cấu hình',
        'title': 'Camera iPhone 16 Pro Max',
        'message': 'iPhone 16 Pro Max có những tính năng camera nào?',
        'description': 'Xem các tính năng chụp ảnh được đề cập trong PDF.',
    },
]

_lock = threading.RLock()
_client = None
_types = None
_collection = None
_records = None
_pdf_version = None


def get_pdf_records():
    """Đọc một lần, tự làm mới khi PDF thay đổi."""
    global _records, _pdf_version, _collection
    pdf = rag.PDF_PATH
    if not pdf.is_file():
        raise FileNotFoundError(f'Không tìm thấy file PDF: {pdf.name}')
    stat = pdf.stat()
    version = (stat.st_mtime_ns, stat.st_size)
    if _records is None or _pdf_version != version:
        _, data = rag.doc_pdf(pdf)
        if not data:
            raise ValueError('PDF không có dữ liệu văn bản.')
        _records, _pdf_version = data, version
        _collection = None  # Buộc đối chiếu lại kho vector nếu PDF thay đổi
    return _records


def initialize_rag(*, needs_vectors=True):
    """Chỉ mở kho vector khi cần tìm rộng; tái sử dụng client cho câu rõ model."""
    global _client, _types, _collection
    if _client is None:
        key = os.getenv('GEMINI_API_KEY', '').strip()
        if not key or key.startswith('YOUR_'):
            raise RuntimeError('Bạn chưa điền GEMINI_API_KEY trong file .env.')
        _client, _types = rag._api_client()
    if needs_vectors and _collection is None:
        _collection = rag.mo_hoac_tao_chromadb(_client, _types)


def notice_for_exception(exc):
    message = str(exc).lower()
    if '503' in message or 'unavailable' in message or 'overloaded' in message:
        return 'Gemini đang quá tải (503); đang dùng câu trả lời dự phòng từ PDF.'
    if '429' in message or 'resource_exhausted' in message:
        return 'Gemini đang giới hạn lượt gọi (429); đang dùng câu trả lời dự phòng từ PDF.'
    if 'gemini_api_key' in message or 'api key' in message:
        return 'Chưa cấu hình API key hợp lệ; đang dùng câu trả lời dự phòng từ PDF.'
    return 'Chưa kết nối được Gemini; đang sử dụng dữ liệu PDF để trả lời nếu có đủ thông tin.'


def answer_question(question, history=None):
    """Làm rõ câu hỏi từ lịch sử đã phân quyền, rồi chỉ dùng PDF làm nguồn đáp án."""
    with _lock:
        records = get_pdf_records()
    all_docs = [(r['text'], r) for r in records]
    history = list(history or [])[-6:]
    if rag.cau_hoi_ngoai_pham_vi(question, all_docs):
        return {'answer': rag.NO_INFO, 'source': 'pdf', 'notice': ''}
    resolved = resolve_question(question, history, all_docs)
    if resolved['clarification']:
        source = 'pdf' if resolved['clarification'] == rag.NO_INFO else 'clarification'
        return {'answer': resolved['clarification'], 'source': source, 'notice': ''}
    lookup_question = resolved['question']
    if not rag.cau_hoi_thuoc_pdf(lookup_question, all_docs):
        return {'answer': rag.NO_INFO, 'source': 'pdf', 'notice': ''}
    # Tra giá/RAM/pin rõ ràng ngay từ PDF, không chờ mạng hay gọi Gemini.
    quick = quick_answer(lookup_question, records, PRESET_QUESTIONS)
    if quick is not None:
        return {'answer': quick, 'source': 'pdf', 'notice': ''}
    lookup_question = rag.chuan_hoa_cau_hoi(lookup_question, all_docs)
    fallback = answer_from_pdf(lookup_question, records)
    direct_docs = rag.tai_lieu_truc_tiep(lookup_question, all_docs)
    try:
        # Chỉ khóa lúc khởi tạo trạng thái dùng chung, không khóa lúc chờ đáp án.
        with _lock:
            initialize_rag(needs_vectors=not bool(direct_docs))
            client, types, collection = _client, _types, _collection
        docs = direct_docs
        if not docs:
            docs, _ = rag.tim_tai_lieu(collection, client, types, lookup_question)
        if not docs:
            return {
                'answer': fallback,
                'source': 'pdf-fallback',
                'notice': 'Không tìm thấy đoạn PDF phù hợp theo ngưỡng tìm kiếm; thử câu hỏi rõ hơn.'
            }
        answer = rag.hoan_thanh_tra_loi(
            client, types, lookup_question, docs, stream=False, history=history
        ).strip()
        if not answer:
            raise RuntimeError('Gemini không trả về nội dung.')
        if answer == rag.NO_INFO and fallback != rag.NO_INFO:
            return {
                'answer': fallback, 'source': 'pdf-fallback',
                'notice': 'Gemini chưa đưa ra đáp án; hiển thị thông tin trích trực tiếp từ PDF.'
            }
        return {'answer': answer, 'source': 'rag', 'notice': ''}
    except Exception as exc:
        print(f'[RAG API ERROR] {type(exc).__name__}: {str(exc)[:300]}', flush=True)
        if fallback == rag.NO_INFO:
            # Lỗi kết nối không có nghĩa PDF không chứa thông tin.
            raise ConnectionError('Chưa kết nối được Gemini để xử lý câu hỏi này. '
                                  'Bạn hãy thử lại sau nhé.') from exc
        return {'answer': fallback, 'source': 'pdf-fallback',
                'notice': notice_for_exception(exc)}


def process_chat(payload, user_id):
    if not isinstance(payload, dict) or not isinstance(payload.get('message'), str):
        return 400, {'error': 'Thiếu nội dung câu hỏi.'}
    question = payload['message'].strip()
    if not question:
        return 400, {'error': 'Vui lòng nhập câu hỏi.'}
    if len(question) > 1000:
        return 400, {'error': 'Câu hỏi chỉ được tối đa 1.000 ký tự.'}
    value = payload.get('conversation_id')
    existing = None
    history = []
    if value is not None:
        # Chỉ tin lịch sử SQL đã kiểm tra chủ sở hữu; bỏ qua history từ trình duyệt.
        memory = auth.read_conversation_memory(user_id, value)
        existing, history = memory['conversation'], memory['turns']
    try:
        result = answer_question(question, history=history)
    except ConnectionError as exc:
        return 503, {'error': str(exc)}
    except Exception as exc:
        print(f'[RAG DATA ERROR] {type(exc).__name__}: {str(exc)[:300]}', flush=True)
        return 503, {'error': 'Không đọc được PDF hoặc dữ liệu chưa sẵn sàng. Xem Terminal.'}
    saved = auth.save_chat_turn(user_id, value, question, result,
                               expected_created_at=existing['created_at'] if existing else None)
    return 200, {'question': question, **result,
                 'conversation_id': saved['conversation']['id'],
                 'conversation': saved['conversation'],
                 'turn_id': saved['turn']['id'], 'created_at': saved['turn']['created_at']}


class ChatHandler(BaseHTTPRequestHandler):
    def reply_json(self, code, data, cookie=None):
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if cookie is not None:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def reply_file(self, path, mime):
        try:
            content = path.read_bytes()
        except OSError:
            return self.reply_json(404, {'error': 'Không tìm thấy file.'})
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def current_user(self):
        return auth.authenticated_user(self.headers.get('Cookie', ''))

    @staticmethod
    def cookie_header(token=None):
        if token is None:
            return f'{auth.COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0'
        # Website chạy http://localhost:3000; khi triển khai HTTPS, thêm Secure.
        return (f'{auth.COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; '
                f'Path=/; Max-Age={auth.SESSION_DAYS * 86400}')

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/':
            return self.reply_file(ROOT / 'templates' / 'index.html', 'text/html; charset=utf-8')
        if path == '/static/style.css':
            return self.reply_file(ROOT / 'static' / 'style.css', 'text/css; charset=utf-8')
        if path == '/static/app.js':
            return self.reply_file(ROOT / 'static' / 'app.js', 'text/javascript; charset=utf-8')
        if path == '/api/chat-config':
            return self.reply_json(200, {'questions': PRESET_QUESTIONS})
        if path == '/api/conversations' or path.startswith('/api/conversations/'):
            try:
                user = self.current_user()
                if not user:
                    return self.reply_json(401, {'error': 'Bạn cần đăng nhập để xem lịch sử.'})
                if path == '/api/conversations':
                    return self.reply_json(200, {'conversations': auth.list_conversations(user['id'])})
                return self.reply_json(200, auth.read_conversation(
                    user['id'], path.removeprefix('/api/conversations/')))
            except auth.AuthError as exc:
                return self.reply_json(exc.status, {'error': exc.message})
            except Exception as exc:
                print(f'[SQL HISTORY ERROR] {type(exc).__name__}: {str(exc)[:240]}', flush=True)
                return self.reply_json(503, {'error': 'Không đọc được lịch sử. Vui lòng thử lại.'})
        if path == '/api/me':
            try:
                user = self.current_user()
                return self.reply_json(200, {'user': user})
            except Exception as exc:
                print(f'[SQL ERROR] {type(exc).__name__}: {exc}', flush=True)
                return self.reply_json(503, {'error': 'Không đọc được SQL database tài khoản. Xem Terminal.'})
        if path == '/api/db-status':
            try:
                return self.reply_json(200, auth.status())
            except Exception:
                return self.reply_json(503, {'sql': 'disconnected', 'error': 'Không đọc được SQL database.'})
        return self.reply_json(404, {'error': 'Không tìm thấy đường dẫn.'})

    def do_DELETE(self):
        path = urlsplit(self.path).path
        if not path.startswith('/api/conversations/'):
            return self.reply_json(404, {'error': 'Không tìm thấy API.'})
        origin = self.headers.get('Origin', '')
        if origin and origin not in ('http://localhost:3000', 'http://127.0.0.1:3000'):
            return self.reply_json(403, {'error': 'Nguồn yêu cầu không hợp lệ.'})
        try:
            user = self.current_user()
            if not user:
                return self.reply_json(401, {'error': 'Bạn cần đăng nhập để xóa cuộc trò chuyện.'})
            version = self.headers.get('If-Match')
            if version is not None:
                if len(version) < 3 or not (version.startswith('"') and version.endswith('"')):
                    raise auth.AuthError('Phiên bản cuộc trò chuyện không hợp lệ.')
                version = version[1:-1]
            identifier = auth.delete_conversation(user['id'], path.removeprefix('/api/conversations/'),
                                                  expected_created_at=version)
            return self.reply_json(200, {'ok': True, 'conversation_id': identifier})
        except auth.AuthError as exc:
            return self.reply_json(exc.status, {'error': exc.message})
        except Exception as exc:
            print(f'[SQL DELETE ERROR] {type(exc).__name__}: {str(exc)[:240]}', flush=True)
            return self.reply_json(503, {'error': 'Chưa xóa được cuộc trò chuyện. Vui lòng thử lại.'})

    def do_POST(self):
        path = urlsplit(self.path).path
        permitted = {'/api/register', '/api/login', '/api/logout', '/api/account/name',
                     '/api/account/password', '/api/chat'}
        if path not in permitted:
            return self.reply_json(404, {'error': 'Không tìm thấy API.'})
        # Chặn POST khác origin khi browser có gửi header Origin.
        origin = self.headers.get('Origin', '')
        if origin and origin not in ('http://localhost:3000', 'http://127.0.0.1:3000'):
            return self.reply_json(403, {'error': 'Nguồn yêu cầu không hợp lệ.'})
        if self.headers.get('Content-Type', '').split(';')[0].strip().lower() != 'application/json':
            return self.reply_json(415, {'error': 'Cần gửi JSON.'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            return self.reply_json(400, {'error': 'Content-Length không hợp lệ.'})
        # Đủ cho 1.000 ký tự Unicode kể cả JSON dùng escape, cộng mã cuộc chat.
        if size < 1 or size > 16384:
            return self.reply_json(413, {'error': 'Yêu cầu quá dài hoặc bị trống.'})
        try:
            payload = json.loads(self.rfile.read(size).decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return self.reply_json(400, {'error': 'JSON không hợp lệ.'})
        if not isinstance(payload, dict):
            return self.reply_json(400, {'error': 'Dữ liệu phải là đối tượng JSON.'})

        try:
            if path == '/api/register':
                auth.register(payload.get('name'), payload.get('email'), payload.get('password'))
                user, token = auth.login(payload.get('email'), payload.get('password'))
                return self.reply_json(201, {'user': user}, self.cookie_header(token))

            if path == '/api/login':
                user, token = auth.login(payload.get('email'), payload.get('password'))
                return self.reply_json(200, {'user': user}, self.cookie_header(token))

            user = self.current_user()
            if not user:
                return self.reply_json(401, {'error': 'Bạn cần đăng nhập trước khi sử dụng chức năng này.'})

            if path == '/api/logout':
                auth.logout(self.headers.get('Cookie', ''))
                return self.reply_json(200, {'ok': True}, self.cookie_header())

            if path == '/api/account/name':
                updated = auth.update_name(user['id'], payload.get('name'))
                return self.reply_json(200, {'user': updated})

            if path == '/api/account/password':
                auth.update_password(user['id'], payload.get('old_password'), payload.get('new_password'))
                return self.reply_json(200, {'ok': True}, self.cookie_header())

            code, response = process_chat(payload, user['id'])
            return self.reply_json(code, response)
        except auth.AuthError as exc:
            return self.reply_json(exc.status, {'error': exc.message})
        except Exception as exc:
            print(f'[SQL ERROR] {type(exc).__name__}: {str(exc)[:240]}', flush=True)
            return self.reply_json(503, {'error': 'Có lỗi khi truy cập SQLite database. Xem Terminal.'})

    def log_message(self, fmt, *args):
        # Tránh ghi dữ liệu tài khoản vào log.
        pass


def main():
    server = ThreadingHTTPServer((HOST, PORT), ChatHandler)
    print('\nCHATBOT RAG – NGỮ CẢNH HỘI THOẠI / LỊCH SỬ SQL THEO TÀI KHOẢN')
    print(f'Mở trình duyệt: http://{HOST}:{PORT}')
    try:
        auth.initialize()
        print(f'[SQL] Sẵn sàng, file = {auth.DB_PATH.name} '
              '(users, sessions, conversations, chat_history)')
    except Exception as exc:
        print(f'[SQL] Không tạo được database: {type(exc).__name__}: {exc}')
        print('Hãy kiểm tra quyền ghi file trong thư mục project.')
    print('Nhấn Ctrl+C để tắt máy chủ.\n')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nĐã tắt website.')
    finally:
        server.server_close()
        auth.close()
        if _client is not None:
            _client.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
