"""Hiểu câu hỏi tiếp theo bằng tên máy và thông tin vừa hỏi trong lịch sử.

Chỉ dùng lịch sử của đúng cuộc trò chuyện, theo thứ tự cũ đến mới.
Giữ câu hỏi gốc để hiển thị; câu đã bổ sung tên máy dùng để tra lại PDF.
Không lấy đáp án cũ làm dữ liệu PDF và không cần gọi thêm Gemini.
"""
import re

import rag_engine as rag


MAX_HISTORY_TURNS = 6
_MAX_HISTORY_TEXT = 4000
_SINGULAR = re.compile(
    r'\b(?:no|may do|con do|chiec do|dien thoai do|mau do|san pham do|'
    r'may nay|con nay|chiec nay|dien thoai nay)\b'
)
_PLURAL = re.compile(r'\b(?:ca hai|hai may|hai con|hai chiec|nhung may do|cac may do)\b')
_COMPARE = re.compile(r'\b(?:so voi|so sanh|hon kem|chenh lech|'
                      r'(?:cai|may|con) nao (?:dat|mac|re|(?:xai|dung)(?: duoc)? lau) hon)\b')
_SUMMARY = re.compile(r'\b(?:tom tat|tong ket|nhac lai)\b')
_FACETS = (
    ('giá', r'gia|tien|dat nhat|mac nhat|re nhat|dat hon|mac hon|re hon'),
    ('RAM', r'ram'),
    ('pin', r'pin|mah|(?:xai|dung|su dung)(?: duoc)? lau(?: hon)?'),
    ('bộ nhớ', r'bo nho|rom|luu tru'),
    ('camera', r'camera|chup anh|chup hinh|quay phim'),
    ('màn hình', r'man hinh|tan so quet|do phan giai'),
    ('chip và hiệu năng', r'chip|cpu|hieu nang|choi game|fps'),
    ('hệ điều hành', r'he dieu hanh|android|ios'),
    ('sạc', r'sac'),
    ('bảo hành', r'bao hanh'),
    ('thiết kế', r'thiet ke|ngoai hinh|mau sac|trong luong|kich thuoc'),
    ('khả năng chống nước', r'chong nuoc|ip6[789]'),
    ('cấu hình', r'cau hinh|thong so'),
)
_BROAD_QUESTION = re.compile(
    r'\b(?:may nao|mau nao|con nao|loai nao|dien thoai nao|'
    r're nhat|dat nhat|mac nhat|lon nhat|tot nhat|duoi|tren|tam|khoang)\b'
)


def _models(text, all_docs):
    found, missing = rag.nhan_dien_model(text, all_docs)
    return [meta for _, meta in found], missing


def _name(model):
    return model.get('model') or model.get('name', '')


def _identity(model):
    return rag.chuan_hoa(_name(model))


def _facets(question):
    q = rag.chuan_hoa(question)
    return [label for label, pattern in _FACETS
            if re.search(r'\b(?:' + pattern + r')\b', q)]


def _relative_comparison(question):
    # Nhận cả "so với", "so sánh với" và "so sánh nó với".
    return bool(_COMPARE.search(question) and
                (re.search(r'\bvoi\b', question) or _SINGULAR.search(question)))


def _ranked_target(question, docs):
    """Tách đối tượng như 'Android mắc nhất' sau từ 'với'."""
    q = rag.chuan_hoa(question)
    target = re.search(r'\bvoi\s+(.+)$', q)
    if not _COMPARE.search(q) or not target:
        return None
    ranking = rag.rank_catalog(target.group(1), docs)
    if ranking is None:
        return None
    return target, ranking


def _kind(question):
    q = rag.chuan_hoa(question)
    if _SUMMARY.search(q):
        return 'summary'
    if _PLURAL.search(q):
        return 'plural'
    if _SINGULAR.search(q):
        return 'singular'
    if _COMPARE.search(q):
        return 'compare'
    # Câu tìm máy mới ("máy nào rẻ nhất?") không dùng tên máy trước đó.
    if _BROAD_QUESTION.search(q):
        return ''
    if _facets(q) and (re.search(r'\b(?:thi sao|the nao|ra sao)\b', q)
                       or any(re.fullmatch(r'(?:vay |the |con |the con |vay con )?(?:'
                                           + pattern + r')(?: bao nhieu(?: gb| mah)?| may gb)?', q)
                              for _, pattern in _FACETS)):
        return 'facet'
    return ''


def _usable(turn):
    if turn.get('source', 'rag') not in ('rag', 'pdf', 'pdf-fallback'):
        return False
    answer = turn.get('answer')
    return (isinstance(answer, str) and bool(answer.strip())
            and rag.chuan_hoa(rag.NO_INFO) not in rag.chuan_hoa(answer[:_MAX_HISTORY_TEXT]))


def _recent_focus(history, all_docs):
    focus, facets = [], []
    for turn in list(history or [])[-MAX_HISTORY_TURNS:]:
        if not isinstance(turn, dict) or not isinstance(turn.get('question'), str):
            continue
        question = turn['question'][:_MAX_HISTORY_TEXT]
        mentioned, missing = _models(question, all_docs)
        if missing:
            # An unsuccessful question about a new unknown phone is not about
            # the older known model, even if the next question says "nó".
            focus, facets = [], []
            continue
        if rag.cau_hoi_ngoai_pham_vi(question, all_docs):
            continue  # A refused house/car question cannot introduce a phone.
        if not _usable(turn):
            answer = turn.get('answer')
            known_subject_without_facts = (
                bool(mentioned) and turn.get('source', 'rag') in ('rag', 'pdf', 'pdf-fallback')
                and isinstance(answer, str)
                and rag.chuan_hoa(rag.NO_INFO) in rag.chuan_hoa(answer[:_MAX_HISTORY_TEXT]))
            if not known_subject_without_facts:
                if mentioned and {_identity(model) for model in mentioned} != {
                        _identity(model) for model in focus}:
                    focus, facets = [], []
                continue
            # "Chip của 16prm?" may lack a PDF answer, but the explicitly named
            # phone is still unambiguous for the next "Giá của nó?".
        kind = _kind(question)
        if mentioned and not kind and re.search(r'\bthi sao\b', rag.chuan_hoa(question)):
            kind = 'facet'
        new_facets = _facets(question)
        ranking = rag.rank_catalog(question, all_docs)
        if ranking is not None:
            new_facets = ['giá' if ranking['field'] == 'price' else 'pin']
        ranked = _ranked_target(question, all_docs)
        if ranked:
            # Android là điều kiện tìm máy so sánh, không phải yêu cầu hỏi HĐH.
            new_facets = _facets(rag.chuan_hoa(question)[:ranked[0].start()]) or facets
            answer_models, _ = _models(turn['answer'][:_MAX_HISTORY_TEXT], all_docs)
            if answer_models:
                focus, facets = answer_models, new_facets
                continue
        if mentioned:
            normalized = rag.chuan_hoa(question)
            relative_comparison = _relative_comparison(normalized)
            if relative_comparison and len(mentioned) == 1:
                candidates = [model for model in focus
                              if _identity(model) != _identity(mentioned[0])]
                if len(candidates) == 1:
                    mentioned = [candidates[0], *mentioned]
            focus = mentioned
            facets = new_facets or (facets if kind else [])
        elif kind and focus:
            facets = new_facets or facets
        else:
            # A successful recommendation may name its winner only in the
            # grounded answer, not in "Điện thoại nào rẻ nhất?".
            answer_models, _ = _models(turn['answer'][:_MAX_HISTORY_TEXT], all_docs)
            focus = answer_models
            facets = new_facets
    return focus, facets


def _clarification(question, focus, target=None):
    if target:
        text = f'Bạn muốn so sánh {_name(target)} với mẫu điện thoại nào?'
    elif len(focus) > 1:
        choices = ' hay '.join(_name(model) for model in focus[:3])
        text = f'Bạn muốn hỏi về {choices}? Hãy ghi rõ tên máy nhé.'
    else:
        text = 'Bạn muốn hỏi về mẫu điện thoại nào? Hãy ghi rõ tên máy để mình tra cứu PDF.'
    return {'question': question, 'clarification': text}


def resolve_question(question, history, all_docs):
    """Bổ sung tên máy cho câu hỏi tiếp theo, hoặc hỏi lại khi chưa rõ.

    Chỉ đọc tối đa MAX_HISTORY_TURNS lượt gần nhất, không sửa lịch sử đầu vào.
    Tên máy không có trong PDF được giữ nguyên để kiểm tra phạm vi dữ liệu.
    """
    result = {'question': question, 'clarification': ''}
    docs = list(all_docs)
    ranked = _ranked_target(question, docs)
    if ranked:
        target, ranking = ranked
        winners = [meta for _, meta in ranking['docs']]
        if not winners:
            return {'question': question, 'clarification': rag.NO_INFO}
        if len(winners) > 1:
            names = ', '.join(_name(model) for model in winners)
            return {'question': question, 'clarification':
                    f'Có nhiều máy cùng {ranking["label"]}: {names}. Bạn muốn so sánh với máy nào?'}
        # Thay mô tả bằng đúng tên máy trong PDF rồi dùng luồng ngữ cảnh bên dưới.
        question = rag.chuan_hoa(question)[:target.start(1)] + _name(winners[0])
        result['question'] = question
    mentioned, missing = _models(question, docs)
    if missing:
        return result
    kind = _kind(question)
    if mentioned and not kind and re.search(r'\bthi sao\b', rag.chuan_hoa(question)):
        kind = 'facet'
    if not kind:
        return result
    # Fully specified questions already supply their own subject(s).
    if len(mentioned) > 1:
        return result
    focus, previous_facets = _recent_focus(history, docs)
    current_facets = _facets(question)
    q = rag.chuan_hoa(question)
    is_comparison = bool(_COMPARE.search(q))
    if mentioned:
        if is_comparison and _relative_comparison(q):
            if _SINGULAR.search(q) and len(focus) != 1:
                return _clarification(question, focus)
            candidates = [model for model in focus
                          if _identity(model) != _identity(mentioned[0])]
            if len(candidates) != 1:
                return _clarification(question, candidates, mentioned[0])
            subjects = [candidates[0], mentioned[0]]
        else:
            # "Còn S24 Ultra thì sao?" switches to this phone. Only the last
            # requested facet is retained; old answers/prices are never copied.
            if not current_facets and previous_facets and kind == 'facet':
                result['question'] = question + '\nThông tin cần hỏi: ' + ', '.join(previous_facets) + '.'
            return result
    else:
        singular = bool(_SINGULAR.search(q)) and not _PLURAL.search(q)
        if not focus or (singular and len(focus) != 1) or (is_comparison and len(focus) < 2):
            return _clarification(question, focus)
        subjects = focus
    names = ' và '.join(_name(model) for model in subjects)
    if is_comparison:
        facet = ', '.join(current_facets or previous_facets) or 'cấu hình'
        suffix = f'So sánh {facet} giữa {names}.'
    elif kind == 'summary':
        suffix = f'Tóm tắt thông tin đã trao đổi về {names}.'
    else:
        suffix = f'Điện thoại được hỏi: {names}.'
    result['question'] = question + '\n' + suffix
    return result
