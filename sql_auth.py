"""SQL cho tài khoản, phiên đăng nhập và lịch sử hỏi–đáp tuần 11–12.

Lịch sử thuộc từng tài khoản; chỉ lấy số lượt gần nhất làm ngữ cảnh hội thoại.
Băm mật khẩu PBKDF2-HMAC-SHA256 với salt độc lập từng tài khoản.
Chỉ lưu SHA-256 của session token, không lưu token nguyên bản trong DB.
"""
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, create_engine, event, select, delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv('SQLITE_DB_FILE', str(ROOT / 'accounts.sqlite3'))).expanduser().resolve()
COOKIE_NAME = 'rag_session'
SESSION_DAYS = 7
PBKDF2_ITERATIONS = 600_000
MEMORY_TURN_LIMIT = 6

# SQLite lưu tài khoản và lịch sử. CSDL vector của RAG vẫn nằm riêng.
engine = create_engine(f'sqlite:///{DB_PATH.as_posix()}', connect_args={'timeout': 15})


@event.listens_for(engine, 'connect')
def _foreign_keys_on(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute('PRAGMA foreign_keys = ON')
    cursor.close()


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True, nullable=False)
    password_salt: Mapped[str] = mapped_column(String(32), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)


class LoginSession(Base):
    __tablename__ = 'sessions'
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False, index=True)


class Conversation(Base):
    __tablename__ = 'conversations'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    title: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False, index=True)


class ChatHistory(Base):
    """Một hàng là một lượt hỏi–đáp hoàn chỉnh, không lưu lỗi kỹ thuật."""
    __tablename__ = 'chat_history'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey('conversations.id', ondelete='CASCADE'), index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    notice: Mapped[str] = mapped_column(Text, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class AuthError(Exception):
    def __init__(self, message, status=400):
        self.message = message
        self.status = status
        super().__init__(message)


def initialize():
    """Chỉ tạo các bảng còn thiếu; giữ nguyên tài khoản và phiên hiện có."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)


def close():
    engine.dispose()


def public_user(user):
    return {'id': str(user.id), 'name': user.name, 'email': user.email}


def check_name(name):
    if not isinstance(name, str):
        raise AuthError('Tên hiển thị không hợp lệ.')
    name = ' '.join(name.strip().split())
    if not 2 <= len(name) <= 60:
        raise AuthError('Tên hiển thị phải có từ 2 đến 60 ký tự.')
    return name


def check_email(email):
    if not isinstance(email, str):
        raise AuthError('Email không hợp lệ.')
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise AuthError('Vui lòng nhập đúng định dạng email.')
    return email


def check_password(password):
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise AuthError('Mật khẩu phải có từ 8 đến 128 ký tự.')
    return password


def make_hash(password):
    salt = secrets.token_bytes(16)
    hashed = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITERATIONS)
    return salt.hex(), hashed.hex()


def verify_password(password, user):
    try:
        salt = bytes.fromhex(user.password_salt)
        expected = bytes.fromhex(user.password_hash)
        candidate = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, PBKDF2_ITERATIONS)
        return hmac.compare_digest(candidate, expected)
    except (TypeError, ValueError, AttributeError):
        return False


def register(name, email, password):
    name, email, password = check_name(name), check_email(email), check_password(password)
    salt, hashed = make_hash(password)
    initialize()
    with SessionLocal.begin() as db:
        user = User(name=name, email=email, password_salt=salt, password_hash=hashed,
                    created_at=datetime.now(timezone.utc).replace(tzinfo=None))
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            raise AuthError('Email này đã được đăng ký.', 409)
        return public_user(user)


def login(email, password):
    email = check_email(email)
    if not isinstance(password, str):
        raise AuthError('Email hoặc mật khẩu không đúng.', 401)
    initialize()
    with SessionLocal.begin() as db:
        user = db.scalar(select(User).where(User.email == email))
        if not user or not verify_password(password, user):
            raise AuthError('Email hoặc mật khẩu không đúng.', 401)
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        db.add(LoginSession(token_hash=digest, user_id=user.id, created_at=now,
                            expires_at=now + timedelta(days=SESSION_DAYS)))
        return public_user(user), token


def parse_session_token(cookie_header):
    try:
        jar = SimpleCookie()
        jar.load(cookie_header or '')
        return jar[COOKIE_NAME].value if COOKIE_NAME in jar else None
    except Exception:
        return None


def authenticated_user(cookie_header):
    token = parse_session_token(cookie_header)
    if not token:
        return None
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
    with SessionLocal() as db:
        session = db.get(LoginSession, digest)
        if not session or session.expires_at <= datetime.now(timezone.utc).replace(tzinfo=None):
            return None
        user = db.get(User, session.user_id)
        return public_user(user) if user else None


def logout(cookie_header):
    token = parse_session_token(cookie_header)
    if token:
        digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
        with SessionLocal.begin() as db:
            db.execute(delete(LoginSession).where(LoginSession.token_hash == digest))


def update_name(user_id, name):
    name = check_name(name)
    with SessionLocal.begin() as db:
        user = db.get(User, int(user_id))
        if not user:
            raise AuthError('Không tìm thấy tài khoản.', 404)
        user.name = name
        db.flush()
        return public_user(user)


def update_password(user_id, old_password, new_password):
    new_password = check_password(new_password)
    with SessionLocal.begin() as db:
        user = db.get(User, int(user_id))
        if not user or not isinstance(old_password, str) or not verify_password(old_password, user):
            raise AuthError('Mật khẩu hiện tại không đúng.', 400)
        salt, hashed = make_hash(new_password)
        user.password_salt, user.password_hash = salt, hashed
        # Hủy tất cả phiên (bao gồm phiên hiện tại): phải đăng nhập lại.
        db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))


def conversation_id(value):
    """Chấp nhận ID số hoặc chuỗi số, không nhận bool/float hay số ngoài SQLite."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise AuthError('Mã cuộc trò chuyện không hợp lệ.')
    text = str(value)
    if not re.fullmatch(r'[1-9][0-9]{0,18}', text) or int(text) > 2**63 - 1:
        raise AuthError('Mã cuộc trò chuyện không hợp lệ.')
    return int(text)


def _owned_conversation(db, user_id, value):
    item = db.scalar(select(Conversation).where(
        Conversation.id == conversation_id(value), Conversation.user_id == int(user_id)))
    if item is None:
        # Không tiết lộ cuộc trò chuyện có tồn tại ở tài khoản khác hay không.
        raise AuthError('Không tìm thấy cuộc trò chuyện.', 404)
    return item


def _iso_utc(value):
    return value.replace(tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z')


def public_conversation(item):
    return {'id': str(item.id), 'title': item.title,
            'created_at': _iso_utc(item.created_at), 'updated_at': _iso_utc(item.updated_at)}


def public_turn(item):
    return {'id': str(item.id), 'question': item.question, 'answer': item.answer,
            'source': item.source, 'notice': item.notice, 'created_at': _iso_utc(item.created_at)}


def list_conversations(user_id):
    with SessionLocal() as db:
        items = db.scalars(select(Conversation).where(Conversation.user_id == int(user_id))
                           .order_by(Conversation.updated_at.desc(), Conversation.id.desc()))
        return [public_conversation(item) for item in items]


def require_conversation(user_id, value):
    """Kiểm tra chủ sở hữu trước khi gọi RAG, không đọc các lượt chat cũ."""
    with SessionLocal() as db:
        return public_conversation(_owned_conversation(db, user_id, value))


def read_conversation(user_id, value):
    with SessionLocal() as db:
        item = _owned_conversation(db, user_id, value)
        turns = db.scalars(select(ChatHistory).where(ChatHistory.conversation_id == item.id)
                           .order_by(ChatHistory.id))
        return {'conversation': public_conversation(item),
                'turns': [public_turn(turn) for turn in turns]}


def read_conversation_memory(user_id, value, limit=MEMORY_TURN_LIMIT):
    """Đọc quyền sở hữu và tối đa sáu lượt mới nhất trong cùng một câu SQL."""
    identifier = conversation_id(value)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise AuthError('Giới hạn ngữ cảnh hội thoại không hợp lệ.')
    limit = min(limit, MEMORY_TURN_LIMIT)
    recent_ids = (select(ChatHistory.id)
                  .where(ChatHistory.conversation_id == identifier)
                  .order_by(ChatHistory.id.desc()).limit(limit).correlate(None))
    with SessionLocal() as db:
        # Một SELECT giữ cùng ảnh chụp dữ liệu cho cuộc và các lượt, kể cả lúc xóa.
        rows = db.execute(select(Conversation, ChatHistory).outerjoin(
            ChatHistory, (ChatHistory.conversation_id == Conversation.id) &
            ChatHistory.id.in_(recent_ids)).where(
                Conversation.id == identifier, Conversation.user_id == int(user_id))
            .order_by(ChatHistory.id)).all()
        if not rows:
            raise AuthError('Không tìm thấy cuộc trò chuyện.', 404)
        return {'conversation': public_conversation(rows[0][0]),
                'turns': [public_turn(turn) for _, turn in rows if turn is not None]}


def delete_conversation(user_id, value, expected_created_at=None):
    """Xóa đúng cuộc của user; SQLite cascade xóa các lượt trong cùng transaction."""
    identifier = conversation_id(value)
    conditions = [Conversation.id == identifier, Conversation.user_id == int(user_id)]
    if expected_created_at is not None:
        try:
            expected = datetime.fromisoformat(expected_created_at.replace('Z', '+00:00'))
            if expected.tzinfo is None:
                raise ValueError('UTC time required')
            conditions.append(Conversation.created_at == expected.astimezone(timezone.utc).replace(tzinfo=None))
        except (ValueError, TypeError, AttributeError):
            raise AuthError('Phiên bản cuộc trò chuyện không hợp lệ.')
    with SessionLocal.begin() as db:
        removed = db.execute(delete(Conversation).where(*conditions))
        if removed.rowcount != 1:
            raise AuthError('Không tìm thấy cuộc trò chuyện.', 404)
    return str(identifier)


def save_chat_turn(user_id, value, question, result, expected_created_at=None):
    """Lưu cả cặp hỏi–đáp và cuộc mới trong một transaction, sau khi RAG xong."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal.begin() as db:
        if value is None:
            title = ' '.join(question.split())[:100]
            item = Conversation(user_id=int(user_id), title=title,
                                created_at=now, updated_at=now)
            db.add(item)
            db.flush()
        else:
            item = _owned_conversation(db, user_id, value)
            # SQLite có thể dùng lại ID đã xóa. Câu trả lời cũ không được ghi
            # vào một cuộc mới tình cờ có cùng ID trong lúc chờ Gemini.
            if expected_created_at is not None and _iso_utc(item.created_at) != expected_created_at:
                raise AuthError('Không tìm thấy cuộc trò chuyện.', 404)
            changed = db.execute(update(Conversation).where(
                Conversation.id == item.id, Conversation.user_id == int(user_id),
                Conversation.created_at == item.created_at).values(updated_at=now))
            if changed.rowcount != 1:
                raise AuthError('Không tìm thấy cuộc trò chuyện.', 404)
        turn = ChatHistory(conversation_id=item.id, question=question,
                           answer=result['answer'], source=result['source'],
                           notice=result.get('notice', ''), created_at=now)
        db.add(turn)
        db.flush()
        return {'conversation': public_conversation(item), 'turn': public_turn(turn)}


def status():
    initialize()
    with SessionLocal() as db:
        db.scalar(select(User.id).limit(1))
    return {'sql': 'connected', 'database': 'SQLite', 'file': DB_PATH.name,
            'tables': list(Base.metadata.tables)}
