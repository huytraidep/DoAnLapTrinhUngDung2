"""Tra nhanh thông số và trả lời dự phòng từ PDF (không gọi AI).

Chỉ trả lời khi nhận ra thông tin rõ ràng; không đoán khi thiếu dữ liệu.
"""
import re

import rag_engine as rag


# Từ thường gặp trong câu hỏi tra thông số. Từ/điều kiện khác để Gemini xử lý.
SIMPLE_WORDS = set(('gia tien ram pin mah gb bo nho rom luu tru he dieu hanh bao '
                    'dung luong tham khao nhieu may bn ban cua co thi sao la '
                    'cho minh toi xin xem biet hoi ve thong tin can va voi '
                    'duoc dien thoai no do nay con chiec mau the vay nhe nha a oi '
                    'so sanh giua hon kem chenh lech nhau cai nao ca hai nhung cac').split())

RUNTIME = re.compile(r'\b(?:xai|dung|su dung)(?: duoc)? lau(?: hon)?\b')


def without_models(question, docs):
    """Bỏ tên máy, giữ phần yêu cầu để kiểm tra có xử lý trực tiếp được không."""
    q = rag.chuan_hoa_cau_hoi(question, docs)
    models, _ = rag.nhan_dien_model(question, docs)
    names = [normalized(meta.get('model') or meta.get('name', '')) for _, meta in models]
    for name in sorted(names, key=len, reverse=True):
        q = re.sub(r'\b' + re.escape(name) + r'\b', ' ', q)
    return q.strip()


def field(record, label):
    match = re.search(r'(?m)^' + re.escape(label) + r'[ \t]+([^\r\n]+)', record['text'])
    return match.group(1).strip() if match else ''


def money(value):
    return f'{value:,}'.replace(',', '.') + ' VNĐ'


def normalized(s):
    return rag.chuan_hoa(s)


def matches_model(question, records):
    found, _ = rag.nhan_dien_model(question, [(record['text'], record) for record in records])
    return [record for _, record in found]


def ranking_answer(ranking):
    if not ranking['docs']:
        return rag.NO_INFO
    lines = []
    for _, item in ranking['docs']:
        value = (money(item['price']) if ranking['field'] == 'price'
                 else f"{item['battery']:,} mAh".replace(',', '.'))
        lines.append(f"{item['name']}: {value} (PDF trang {item['page']}).")
    title = 'Các máy cùng' if len(lines) > 1 else 'Máy'
    return f"{title} {ranking['label']} trong phạm vi được hỏi:\n" + '\n'.join(lines)


def quick_answer(question, records, presets):
    """Trả đáp án nếu câu hỏi đơn giản; trả None nếu cần nhờ Gemini đọc hiểu."""
    # Câu gợi ý có dạng đã biết, nhưng đáp án luôn đọc từ PDF hiện tại.
    if normalized(question) in [normalized(item['message']) for item in presets]:
        answer = answer_from_pdf(question, records)
        return answer if answer != rag.NO_INFO else None

    docs = [(record['text'], record) for record in records]
    ranking = rag.rank_catalog(question, docs)
    if ranking is not None:
        return ranking_answer(ranking)
    models, missing = rag.nhan_dien_model(question, docs)
    if missing or not models or not rag.cau_hoi_thuoc_pdf(question, docs):
        return None
    q = without_models(question, docs)
    if len(models) == 2 and (re.search(r'\b(?:so sanh|so voi|chenh lech)\b', q) or RUNTIME.search(q)):
        answer = answer_from_pdf(question, records)
        return answer if answer != rag.NO_INFO else None

    fields = r'gia|tien|ram|pin|mah|bo nho|rom|luu tru|he dieu hanh|bao hanh'
    if not re.search(r'\b(?:' + fields + r')\b', q):
        return None
    # Chỉ nhận từ của câu tra thông số thông thường. Điều kiện như "dưới
    # 15 triệu", "256GB", "rẻ hơn", "màu sắc" sẽ chuyển sang Gemini.
    if not set(q.split()).issubset(SIMPLE_WORDS):
        return None
    answer = answer_from_pdf(question, records)
    return answer if answer != rag.NO_INFO else None


def answer_from_pdf(question, records):
    """Trích dữ liệu có sẵn; thiếu một thông tin được yêu cầu thì không đoán."""
    docs = [(r['text'], r) for r in records]
    if not records or not rag.cau_hoi_thuoc_pdf(question, docs):
        return rag.NO_INFO
    q = rag.chuan_hoa_cau_hoi(question, docs)
    ranking = rag.rank_catalog(question, docs)
    if ranking is not None:
        return ranking_answer(ranking)
    # Có yêu cầu xếp hạng nhưng còn điều kiện chưa hỗ trợ: để Gemini đọc hiểu.
    if re.search(r'\b(?:re nhat|dat nhat|mac nhat|gia cao nhat|gia thap nhat|pin lon nhat|pin trau nhat)\b', q):
        return rag.NO_INFO
    wants_runtime = bool(RUNTIME.search(q))
    if wants_runtime:
        q += ' pin'

    # Dự phòng cũng phải hiểu đủ yêu cầu. Ví dụ không lấy giá bản đang có
    # để trả cho câu hỏi bản 512GB hoặc bỏ qua phần hỏi xuất xứ/chứng chỉ.
    remaining = without_models(question, docs)
    remaining = RUNTIME.sub('pin', remaining)
    brands = {normalized(r.get('brand', '')) for r in records}
    families = {'iphone', 'galaxy', 'redmi', 'pixel', 'poco', 'reno', 'realme', 'xperia'}
    for name in sorted((brands | families) - {''}, key=len, reverse=True):
        remaining = re.sub(r'\b' + re.escape(name) + r'\b', ' ', remaining)
    extra_words = set(('nao nhat re thap dat cao mac it lon trau trong danh sach '
                       'pdf tai lieu nhung tinh nang camera chup anh quay phim '
                       'android ios thiet ke ngoai hinh gioi thieu cau thong so '
                       'tu van gi').split())
    if not set(remaining.split()).issubset(SIMPLE_WORDS | extra_words):
        return rag.NO_INFO

    def has(*phrases):
        return any(re.search(r'\b' + re.escape(phrase) + r'\b', q) for phrase in phrases)

    # Fallback chỉ biết trích vài trường rõ ràng. Nếu hỏi chi tiết chưa được
    # xử lý thì không dùng giá/RAM thay thế; để RAG đọc PDF khi API hoạt động.
    if has('chip', 'cpu', 'hieu nang', 'fps', 'chong nuoc', 'ip67', 'ip68', 'ip69',
           'mau sac', 'mau gi', 'man hinh', 'tan so quet', 'do phan giai',
           'trong luong', 'kich thuoc', 'toc do sac', 'sac nhanh', 'nfc', 'esim'):
        return rag.NO_INFO

    models = matches_model(question, records)
    if not models:
        return rag.NO_INFO

    if len(models) > 3:
        return rag.NO_INFO
    responses = []
    for item in models:
        clauses = []
        requested = 0
        if has('gia', 'tien', 'bao nhieu tien', 'may tien', 'bao tien', 'muc gia', 'ban nhieu'):
            requested += 1
            if item.get('price'):
                clauses.append('giá tham khảo ' + money(item['price']))
        if has('pin', 'mah'):
            requested += 1
            if item.get('battery'):
                clauses.append('pin ' + f"{item['battery']:,}".replace(',', '.') + ' mAh')
        if has('ram'):
            requested += 1
            value = field(item, 'RAM')
            if value:
                clauses.append('RAM ' + value)
        if has('bo nho', 'luu tru', 'rom'):
            requested += 1
            value = field(item, 'Bộ nhớ')
            if value:
                clauses.append('bộ nhớ ' + value)
        if has('he dieu hanh', 'android', 'ios'):
            requested += 1
            value = field(item, 'Hệ điều hành')
            if value:
                clauses.append('hệ điều hành ' + value)
        if has('bao hanh'):
            requested += 1
            value = field(item, 'Bảo hành')
            if value:
                clauses.append('bảo hành: ' + value)
        if has('camera', 'chup anh', 'quay phim'):
            requested += 1
            if has('bao nhieu'):
                return rag.NO_INFO  # PDF có tính năng, chưa chắc có số lượng/độ phân giải.
            value = field(item, 'Quyền lợi / tính năng')
            if value:
                clauses.append('tính năng: ' + value)
        if has('thiet ke', 'ngoai hinh'):
            requested += 1
            value = field(item, 'Thiết kế')
            if value:
                clauses.append('thiết kế: ' + value)
        if len(clauses) != requested:
            return rag.NO_INFO  # Không trả thiếu ý hoặc bỏ qua máy thiếu dữ liệu.
        # Nếu người dùng hỏi chung về máy, đưa thông số nền tảng từ PDF.
        if not clauses and has('thong tin', 'gioi thieu', 'cau hinh', 'tu van', 'so sanh'):
            if not all((item.get('price'), item.get('battery'), field(item, 'RAM'), field(item, 'Bộ nhớ'))):
                return rag.NO_INFO
            if item.get('price'):
                clauses.append('giá tham khảo ' + money(item['price']))
            for label in ('RAM', 'Bộ nhớ'):
                val = field(item, label)
                if val:
                    clauses.append(label + ' ' + val)
            if item.get('battery'):
                clauses.append('pin ' + str(item['battery']) + ' mAh')
        if clauses:
            responses.append(f"{item['name']}: {', '.join(clauses)} (PDF trang {item['page']}).")
    # Chỉ so đúng tiêu chí đang hỏi; không tự đổ thêm cả bảng cấu hình.
    if len(models) == 2 and (has('so sanh', 'so voi', 'chenh lech') or wants_runtime):
        for key, requested, unit in [('price', has('gia', 'tien'), 'VNĐ'),
                                      ('battery', has('pin', 'mah'), 'mAh')]:
            if not requested:
                continue
            first, second = sorted(models, key=lambda item: item.get(key, 0), reverse=True)
            difference = first[key] - second[key]
            label = 'giá' if key == 'price' else 'dung lượng pin'
            if difference == 0:
                responses.append(f'Hai máy có {label} bằng nhau theo PDF.')
            else:
                amount = f'{difference:,}'.replace(',', '.')
                relation = 'đắt hơn' if key == 'price' else 'có dung lượng pin lớn hơn'
                responses.append(f"{first['name']} {relation} {second['name']} {amount} {unit}.")
    if wants_runtime and responses:
        responses.append('PDF chỉ có dung lượng pin, không có thời gian sử dụng thực tế; '
                         'chưa đủ dữ liệu để kết luận máy nào xài lâu hơn.')
    return '\n'.join(responses) if responses else rag.NO_INFO
