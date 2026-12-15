"""Đặt cạnh web.py, chạy python chup_minh_chung.py hoặc thêm số hình.
Không khởi động server, không tạo lại chỉ mục, không gọi Gemini.
"""
import ast
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PDF = ROOT / "danh_sach_50_dien_thoai_clean.pdf"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.dont_write_bytecode = True

def read_db(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))

def pdf_data():
    from rag_engine import doc_pdf
    pages, records = doc_pdf(PDF)
    print(PDF.name)
    print(f"Số trang đọc được    {pages}")
    print(f"Số bản ghi           {len(records)}")
    for row in records[:2]:
        print(f"• {row['name']}  |  {row['price']:,} VNĐ  |  {row['battery']} mAh".replace(",", "."))

def presets():
    tree = ast.parse((ROOT / 'web.py').read_text(encoding='utf-8-sig'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == 'PRESET_QUESTIONS' for t in node.targets
        ):
            items = ast.literal_eval(node.value)
            print(f"web.py  •  PRESET_QUESTIONS  •  {len(items)} câu")
            for i, item in enumerate(items, 1):
                print(f"{i}. {item['message']}")
            return
    print("Không tìm thấy PRESET_QUESTIONS trong web.py.")

def check_questions():
    import rag_engine as rag
    _, rows = rag.doc_pdf(PDF)
    docs = [(row['text'], row) for row in rows]
    for question, expected in [('Giá 16prm bao nhiêu?', True),
                               ('Samsung Galaxy Z999 giá bao nhiêu?', False),
                               ('Giá ô tô Toyota bao nhiêu?', False)]:
        actual = bool(rag.cau_hoi_thuoc_pdf(question, docs))
        print(question)
        print('  ', 'Trong phạm vi' if actual else 'Ngoài phạm vi',
              '–', 'Đạt' if actual == expected else 'Chưa đạt')

def indexes():
    for name, db_name in [('chroma_db_gemini_free', 'chroma.sqlite3'),
                          ('vector_sqlite_315', 'vectors.sqlite3')]:
        folder = ROOT / name
        db_path = folder / db_name
        meta_path = folder / 'index_meta.json'
        if db_path.is_file() or meta_path.is_file():
            yield folder, db_path, meta_path

def metadata():
    for folder, _, path in indexes():
        print(folder.name)
        if not path.exists():
            print("Chưa có index_meta.json")
            continue
        meta = json.loads(path.read_text(encoding="utf-8-sig"))
        print("Tệp dữ liệu      ", meta.get("file"))
        print("Mô hình embedding", meta.get("embedding_model"))
        print("Số chiều vector  ", meta.get("embedding_dim"))
        if PDF.is_file() and meta.get("sha256"):
            same = hashlib.sha256(PDF.read_bytes()).hexdigest() == meta["sha256"]
            print("Đối chiếu PDF    ", "Trùng khớp" if same else "Không khớp")
    if not list(indexes()):
        print("Chưa tìm thấy thư mục lưu vector của dự án.")

def vector_store():
    for folder, path, _ in indexes():
        print(f"{folder.name}/{path.name}")
        if not path.is_file():
            print("Chưa có tệp lưu vector.")
            continue
        with read_db(path) as db:
            if path.name == "chroma.sqlite3":
                results = db.execute("""SELECT c.name, c.dimension, COUNT(e.id)
                    FROM collections c LEFT JOIN segments s ON c.id = s.collection
                    LEFT JOIN embeddings e ON s.id = e.segment_id GROUP BY c.id""").fetchall()
                for name, dim, count in results:
                    print(f"ChromaDB  •  {name}")
                    print(f"Số bản ghi embedding    {count}    |    Số chiều    {dim}")
                if not results:
                    print("Chưa có collection.")
            else:
                count = db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
                print(f"SQLite dự phòng  •  Số bản ghi vector    {count}")
    if not list(indexes()):
        print("Chưa tìm thấy kho vector trong thư mục dự án.")

def account_schema():
    path = ROOT / "accounts.sqlite3"
    if not path.is_file():
        print("Chưa tìm thấy accounts.sqlite3 cạnh web.py. Kiểm tra đường dẫn CSDL.")
        return
    print("accounts.sqlite3  •  SQLite")
    with read_db(path) as db:
        for table in ('users', 'sessions', 'conversations', 'chat_history'):
            cols = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            print(table)
            print("   " + (", ".join(cols) if cols else "Chưa có bảng"))

PANELS = {
    '1': ('Dữ liệu đọc từ PDF', pdf_data),
    '2': ('Câu hỏi gợi ý trong mã Python', presets),
    '3': ('Kiểm tra phạm vi câu hỏi bằng Python, không gọi API', check_questions),
    '4': ('Cấu hình chỉ mục đã lưu', metadata),
    '6': ('Kho vector trên máy', vector_store),
    '8': ('Cấu trúc các bảng SQL', account_schema),
}

if __name__ == "__main__":
    for key in sys.argv[1:] or PANELS:
        if key not in PANELS:
            print("Chọn hình 1, 2, 3, 4, 6 hoặc 8. Các hình còn lại chụp trên web.")
            continue
        title, action = PANELS[key]
        print(f"\nHình {key}  •  {title}")
        print("─" * 62)
        try:
            action()
        except ModuleNotFoundError as err:
            print(f"Thiếu {err.name}. Hãy dùng môi trường Python của chatbot.")
        except Exception as err:
            print(f"Chưa đọc được dữ liệu ({type(err).__name__}). Kiểm tra phiên bản và vị trí tệp.")
