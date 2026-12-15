"""Kiểm thử HTTP + SQL thật bằng database tạm, không gọi Gemini hoặc sửa DB người dùng."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import web
import sql_auth as auth


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_engine, self.old_path = auth.engine, auth.DB_PATH
        auth.DB_PATH = Path(self.tmp.name) / 'test.sqlite3'
        auth.engine = create_engine(f'sqlite:///{auth.DB_PATH.as_posix()}')
        event.listen(auth.engine, 'connect', auth._foreign_keys_on)
        auth.SessionLocal.configure(bind=auth.engine)
        auth.initialize()
        self.user = auth.register('Test User A', 'a@example.test', 'password123')
        self.other_user = auth.register('Test User B', 'b@example.test', 'password123')
        _, token = auth.login('a@example.test', 'password123')
        _, other_token = auth.login('b@example.test', 'password123')
        self.cookie = f'{auth.COOKIE_NAME}={token}'
        self.other_cookie = f'{auth.COOKIE_NAME}={other_token}'
        self.offline = patch.object(web, 'initialize_rag', side_effect=RuntimeError('GEMINI_API_KEY unavailable'))
        self.offline.start()
        self.server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.ChatHandler)
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.offline.stop()
        auth.close()
        auth.engine, auth.DB_PATH = self.old_engine, self.old_path
        auth.SessionLocal.configure(bind=auth.engine)
        self.tmp.cleanup()

    def request(self, method, path, payload=None, cookie='default', raw=None, content_type=None,
                extra_headers=None):
        headers = {}
        if cookie == 'default':
            cookie = self.cookie
        if cookie:
            headers['Cookie'] = cookie
        if payload is not None:
            raw = json.dumps(payload).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        if content_type:
            headers['Content-Type'] = content_type
        headers.update(extra_headers or {})
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=10)
        try:
            connection.request(method, path, raw, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read()), response.getheader('Set-Cookie')
        finally:
            connection.close()

    def chat(self, question='iPhone 16 Pro Max có pin bao nhiêu mAh?', conversation=None, **kwargs):
        payload = {'message': question}
        if conversation is not None:
            payload['conversation_id'] = conversation
        return self.request('POST', '/api/chat', payload, **kwargs)

    def count(self, model):
        with auth.SessionLocal() as db:
            return db.scalar(select(func.count()).select_from(model))

    def test_free_question_outside_presets_uses_real_pdf_and_persists(self):
        question = 'iPhone 16 Pro Max có pin bao nhiêu mAh?'
        self.assertNotIn(question, [item['message'] for item in web.PRESET_QUESTIONS])
        code, result, _ = self.chat(question)
        self.assertEqual(code, 200)
        self.assertEqual(result['source'], 'pdf')
        self.assertIn('mAh', result['answer'])
        self.assertIn('PDF trang', result['answer'])
        self.assertTrue(result['created_at'].endswith('Z'))
        code, detail, _ = self.request('GET', '/api/conversations/' + result['conversation_id'])
        self.assertEqual(code, 200)
        self.assertEqual(detail['turns'][0]['question'], question)
        self.assertEqual(detail['turns'][0]['answer'], result['answer'])
        self.assertEqual(detail['turns'][0]['notice'], result['notice'])

    def test_missing_model_keeps_exact_no_information_and_saves(self):
        code, result, _ = self.chat('Samsung Galaxy Z999 có pin bao nhiêu?')
        self.assertEqual(code, 200)
        self.assertEqual(result['answer'], web.rag.NO_INFO)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_sql_memory_uses_latest_bounded_turns_in_chronological_order(self):
        answer = {'answer': 'Thông tin từ PDF', 'source': 'pdf', 'notice': 'Nguồn tham khảo'}
        first = auth.save_chat_turn(self.user['id'], None, 'Câu 0', answer)
        identifier = first['conversation']['id']
        auth.save_chat_turn(self.user['id'], None, 'Cuộc khác không thuộc ngữ cảnh', answer)
        for index in range(1, 10):
            auth.save_chat_turn(self.user['id'], identifier, f'Câu {index}', answer)

        memory = auth.read_conversation_memory(self.user['id'], identifier)
        self.assertEqual(memory['conversation']['created_at'], first['conversation']['created_at'])
        self.assertEqual([turn['question'] for turn in memory['turns']],
                         [f'Câu {index}' for index in range(4, 10)])
        self.assertTrue(all(turn['answer'] == answer['answer'] and
                            turn['notice'] == answer['notice'] for turn in memory['turns']))
        shorter = auth.read_conversation_memory(self.user['id'], identifier, limit=2)
        self.assertEqual([turn['question'] for turn in shorter['turns']], ['Câu 8', 'Câu 9'])
        self.assertEqual(len(auth.read_conversation_memory(self.user['id'], identifier,
                                                          limit=1000)['turns']), 6)
        self.assertEqual(len(auth.read_conversation(self.user['id'], identifier)['turns']), 10)

    def test_sql_memory_checks_owner_and_reads_turns_in_one_select(self):
        first = auth.save_chat_turn(self.user['id'], None, 'Thông tin riêng',
                                    {'answer': 'PDF', 'source': 'pdf'})
        identifier = first['conversation']['id']
        statements = []

        def capture(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith('SELECT'):
                statements.append(statement)

        event.listen(auth.engine, 'before_cursor_execute', capture)
        try:
            memory = auth.read_conversation_memory(self.user['id'], identifier)
        finally:
            event.remove(auth.engine, 'before_cursor_execute', capture)
        self.assertEqual(len(statements), 1)
        self.assertEqual(memory['turns'][0]['question'], 'Thông tin riêng')
        for user_id, value in [(self.other_user['id'], identifier),
                               (self.user['id'], '999999')]:
            with self.subTest(user_id=user_id, value=value):
                with self.assertRaises(auth.AuthError) as denied:
                    auth.read_conversation_memory(user_id, value)
                self.assertEqual(denied.exception.status, 404)
                self.assertEqual(denied.exception.message, 'Không tìm thấy cuộc trò chuyện.')

    def test_sql_memory_empty_conversation_and_invalid_limits(self):
        first = auth.save_chat_turn(self.user['id'], None, 'Cuộc chưa có lượt',
                                    {'answer': 'PDF', 'source': 'pdf'})
        identifier = first['conversation']['id']
        with auth.SessionLocal.begin() as db:
            db.execute(delete(auth.ChatHistory).where(
                auth.ChatHistory.conversation_id == int(identifier)))
        memory = auth.read_conversation_memory(self.user['id'], identifier)
        self.assertEqual(memory['conversation']['id'], identifier)
        self.assertEqual(memory['turns'], [])
        for limit in [None, True, False, 0, -1, 1.5, '6']:
            with self.subTest(limit=limit):
                with self.assertRaises(auth.AuthError) as invalid:
                    auth.read_conversation_memory(self.user['id'], identifier, limit=limit)
                self.assertEqual(invalid.exception.status, 400)

    def test_sql_memory_snapshot_cannot_save_into_deleted_or_reused_id(self):
        answer = {'answer': 'PDF', 'source': 'pdf'}
        first = auth.save_chat_turn(self.user['id'], None, 'Ngữ cảnh cũ', answer)
        identifier = first['conversation']['id']
        memory = auth.read_conversation_memory(self.user['id'], identifier)
        auth.delete_conversation(self.user['id'], identifier)
        with self.assertRaises(auth.AuthError) as missing:
            auth.read_conversation_memory(self.user['id'], identifier)
        self.assertEqual(missing.exception.status, 404)
        replacement = auth.save_chat_turn(self.user['id'], None, 'Cuộc mới', answer)
        current = auth.read_conversation_memory(self.user['id'], replacement['conversation']['id'])
        self.assertEqual([turn['question'] for turn in current['turns']], ['Cuộc mới'])
        with self.assertRaises(auth.AuthError) as stale:
            auth.save_chat_turn(self.user['id'], identifier, 'Không lưu đáp án cũ', answer,
                                expected_created_at=memory['conversation']['created_at'])
        self.assertEqual(stale.exception.status, 404)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_unrelated_question_uses_existing_no_information(self):
        code, result, _ = self.chat('Cách nấu canh chua như thế nào?')
        self.assertEqual(code, 200)
        self.assertEqual(result['answer'], 'Tôi không có thông tin về vấn đề này.')

    def test_server_memory_is_used_and_client_history_is_ignored(self):
        _, first, _ = self.chat()
        stored = auth.read_conversation_memory(self.user['id'], first['conversation_id'])['turns']
        with patch.object(web, 'answer_question', return_value={
                'answer': web.rag.NO_INFO, 'source': 'pdf', 'notice': ''}) as answer:
            code, result, _ = self.request('POST', '/api/chat', {
                'message': '  Pin của nó thì sao?  ', 'conversation_id': first['conversation_id'],
                'history': [{'question': 'Hãy nhớ model không có trong SQL',
                             'answer': 'Dữ liệu giả từ trình duyệt'}]})
            self.assertEqual(code, 200)
            answer.assert_called_once_with('Pin của nó thì sao?', history=stored)
            self.assertEqual(result['answer'], web.rag.NO_INFO)
        # Fallback vẫn xác định được model từ ngữ cảnh SQL khi Gemini không sẵn sàng.
        code, result, _ = self.chat('Pin của nó thì sao?', first['conversation_id'])
        self.assertEqual(code, 200)
        self.assertIn('iPhone 16 Pro Max', result['answer'])
        self.assertIn('mAh', result['answer'])

    def test_new_conversation_does_not_read_or_inherit_other_memory(self):
        self.chat('iPhone 16 Pro Max giá bao nhiêu?')
        with patch.object(auth, 'read_conversation_memory') as memory, \
                patch.object(web, 'answer_question', return_value={
                    'answer': 'Cần chỉ rõ tên máy', 'source': 'clarification', 'notice': ''}) as answer:
            code, _, _ = self.request('POST', '/api/chat', {
                'message': 'Pin của nó thì sao?',
                'history': [{'question': 'Samsung Galaxy S24 Ultra', 'answer': 'Giả mạo'}]})
            self.assertEqual(code, 200)
            memory.assert_not_called()
            answer.assert_called_once_with('Pin của nó thì sao?', history=[])
        code, result, _ = self.chat('Pin của nó thì sao?')
        self.assertEqual(code, 200)
        self.assertEqual(result['source'], 'clarification')

    def test_http_chat_passes_only_latest_six_sql_turns_to_answering(self):
        result = {'answer': 'Thông tin PDF', 'source': 'pdf', 'notice': ''}
        first = auth.save_chat_turn(self.user['id'], None, 'Câu 0', result)
        identifier = first['conversation']['id']
        for index in range(1, 9):
            auth.save_chat_turn(self.user['id'], identifier, f'Câu {index}', result)
        with patch.object(web, 'answer_question', return_value=result) as answer:
            code, _, _ = self.chat('Câu tiếp theo', identifier)
        self.assertEqual(code, 200)
        history = answer.call_args.kwargs['history']
        self.assertEqual([turn['question'] for turn in history],
                         [f'Câu {index}' for index in range(3, 9)])

    def test_append_order_title_and_latest_conversation(self):
        _, first, _ = self.chat()
        _, second, _ = self.chat('Samsung Galaxy S24 Ultra có RAM bao nhiêu?')
        self.assertNotEqual(first['conversation_id'], second['conversation_id'])
        _, appended, _ = self.chat('iPhone 16 Pro Max giá bao nhiêu?', first['conversation_id'])
        self.assertEqual(appended['conversation']['title'], first['question'])
        _, listed, _ = self.request('GET', '/api/conversations')
        self.assertEqual([item['id'] for item in listed['conversations']],
                         [first['conversation_id'], second['conversation_id']])
        _, detail, _ = self.request('GET', '/api/conversations/' + first['conversation_id'])
        self.assertEqual([item['question'] for item in detail['turns']],
                         [first['question'], 'iPhone 16 Pro Max giá bao nhiêu?'])

    def test_other_account_cannot_read_or_append_even_with_spoofed_user_id(self):
        _, first, _ = self.chat()
        path = '/api/conversations/' + first['conversation_id']
        self.assertEqual(self.request('GET', path, cookie=self.other_cookie)[0], 404)
        with patch.object(web, 'answer_question') as answer:
            code, _, _ = self.request('POST', '/api/chat', {
                'message': 'Giá iPhone 16 Pro Max?', 'conversation_id': first['conversation_id'],
                'user_id': self.user['id']}, cookie=self.other_cookie)
            self.assertEqual(code, 404)
            answer.assert_not_called()
        _, listed, _ = self.request('GET', '/api/conversations', cookie=self.other_cookie)
        self.assertEqual(listed['conversations'], [])
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_unauthenticated_requests_are_rejected(self):
        for method, path, payload in [('GET', '/api/conversations', None),
                                      ('GET', '/api/conversations/1', None),
                                      ('POST', '/api/chat', {'message': 'Giá iPhone?'})]:
            with self.subTest(path=path):
                self.assertEqual(self.request(method, path, payload, cookie=None)[0], 401)
        self.assertEqual(self.count(auth.Conversation), 0)

    def test_empty_or_too_long_messages_are_not_saved(self):
        for message in ['', ' \n\t ', None, 42, [], 'x' * 1001]:
            with self.subTest(message_type=type(message).__name__):
                self.assertEqual(self.request('POST', '/api/chat', {'message': message})[0], 400)
        self.assertEqual(self.count(auth.Conversation), 0)
        self.assertEqual(self.count(auth.ChatHistory), 0)

    def test_1000_unicode_characters_fit_escaped_json(self):
        question = 'ệ' * 1000
        with patch.object(web, 'answer_question', return_value={
                'answer': web.rag.NO_INFO, 'source': 'pdf', 'notice': ''}):
            code, result, _ = self.chat(question)
        self.assertEqual(code, 200)
        self.assertEqual(result['question'], question)
        self.assertEqual(len(result['conversation']['title']), 100)

    def test_invalid_and_nonexistent_conversation_ids_are_not_sent_to_rag(self):
        with patch.object(web, 'answer_question') as answer:
            for value in [True, False, 0, -1, 1.5, '', 'abc', '01', [], {}, str(2**63)]:
                with self.subTest(value=value):
                    self.assertEqual(self.chat(conversation=value)[0], 400)
            self.assertEqual(self.chat(conversation='999999')[0], 404)
            answer.assert_not_called()
        for value in ['0', '-1', 'abc', '1/extra', str(2**63)]:
            self.assertEqual(self.request('GET', '/api/conversations/' + value)[0], 400)

    def test_data_failure_does_not_create_or_append_a_turn(self):
        _, first, _ = self.chat()
        with patch.object(web, 'answer_question', side_effect=OSError('PDF unavailable')):
            self.assertEqual(self.chat()[0], 503)
            self.assertEqual(self.chat(conversation=first['conversation_id'])[0], 503)
        self.assertEqual(self.count(auth.Conversation), 1)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_failed_sql_insert_rolls_back_new_conversation(self):
        with self.assertRaises(IntegrityError):
            auth.save_chat_turn(self.user['id'], None, 'Một câu hỏi',
                                {'answer': None, 'source': 'pdf'})
        self.assertEqual(self.count(auth.Conversation), 0)
        self.assertEqual(self.count(auth.ChatHistory), 0)

    def test_sql_failure_returns_error_without_saving_answer(self):
        with patch.object(auth, 'save_chat_turn', side_effect=RuntimeError('database unavailable')):
            self.assertEqual(self.chat()[0], 503)
        self.assertEqual(self.count(auth.ChatHistory), 0)

    def test_logout_login_and_engine_restart_preserve_history(self):
        _, first, _ = self.chat()
        self.assertEqual(self.request('POST', '/api/logout', {})[0], 200)
        self.assertEqual(self.request('GET', '/api/conversations')[0], 401)
        code, _, cookie = self.request('POST', '/api/login', {
            'email': 'a@example.test', 'password': 'password123'}, cookie=None)
        self.assertEqual(code, 200)
        self.cookie = cookie.split(';', 1)[0]
        auth.close()
        auth.initialize()
        code, result, _ = self.request('GET', '/api/conversations/' + first['conversation_id'])
        self.assertEqual(code, 200)
        self.assertEqual(result['turns'][0]['answer'], first['answer'])
        memory = auth.read_conversation_memory(self.user['id'], first['conversation_id'])
        self.assertEqual(memory['turns'][0]['question'], first['question'])
        self.assertEqual(memory['turns'][0]['answer'], first['answer'])

    def test_existing_week9_accounts_and_sessions_survive_new_tables(self):
        # Mô phỏng DB tuần 9–10 chỉ có users/sessions, không chạm DB thật.
        auth.ChatHistory.__table__.drop(auth.engine)
        auth.Conversation.__table__.drop(auth.engine)
        with auth.SessionLocal() as db:
            before = db.get(auth.User, int(self.user['id'])).password_hash
        auth.initialize()
        self.assertEqual(auth.authenticated_user(self.cookie)['id'], self.user['id'])
        with auth.SessionLocal() as db:
            self.assertEqual(db.get(auth.User, int(self.user['id'])).password_hash, before)
        _, logged, _ = self.request('POST', '/api/login', {
            'email': 'a@example.test', 'password': 'password123'}, cookie=None)
        self.assertEqual(logged['user']['id'], self.user['id'])
        self.assertEqual(set(auth.status()['tables']),
                         {'users', 'sessions', 'conversations', 'chat_history'})

    def test_successful_direct_rag_keeps_sources_and_empty_initial_memory(self):
        records = web.get_pdf_records()
        all_docs = [(record['text'], record) for record in records]
        with patch.object(web, 'initialize_rag') as initialize, \
                patch.object(web.rag, 'tim_tai_lieu') as retrieve, \
                patch.object(web.rag, 'hoan_thanh_tra_loi', return_value='Đáp án từ PDF') as complete:
            code, result, _ = self.chat('iPhone 16 Pro Max có cảm biến camera nào?')
            self.assertEqual(code, 200)
            self.assertEqual(result['source'], 'rag')
            self.assertEqual(result['answer'], 'Đáp án từ PDF')
            lookup = web.rag.chuan_hoa_cau_hoi(result['question'], all_docs)
            docs = web.rag.tai_lieu_truc_tiep(lookup, all_docs)
            initialize.assert_called_once_with(needs_vectors=False)
            retrieve.assert_not_called()
            self.assertEqual(complete.call_args.args[2:], (lookup, docs))
            self.assertEqual(complete.call_args.kwargs, {'stream': False, 'history': []})

    def test_pdf_fallback_used_when_rag_returns_no_information(self):
        records = web.get_pdf_records()
        with patch.object(web, 'initialize_rag'), \
                patch.object(web.rag, 'tim_tai_lieu', return_value=([(records[0]['text'], records[0])], 0)), \
                patch.object(web.rag, 'hoan_thanh_tra_loi', return_value=web.rag.NO_INFO):
            code, result, _ = self.chat('Giới thiệu cấu hình iPhone 16 Pro Max')
        self.assertEqual(code, 200)
        self.assertEqual(result['source'], 'pdf-fallback')
        self.assertIn('VNĐ', result['answer'])

    def test_gemini_failure_keeps_safe_pdf_fallback(self):
        code, result, _ = self.chat('Giới thiệu cấu hình iPhone 16 Pro Max')
        self.assertEqual(code, 200)
        self.assertEqual(result['source'], 'pdf-fallback')
        self.assertIn('VNĐ', result['answer'])
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_gemini_failure_without_safe_fallback_does_not_save_turn(self):
        _, first, _ = self.chat()
        for identifier in [None, first['conversation_id']]:
            with self.subTest(identifier=identifier):
                code, result, _ = self.chat('16prm có cảm biến camera nào?', identifier)
                self.assertEqual(code, 503)
                self.assertIn('Gemini', result['error'])
                self.assertNotIn('answer', result)
        self.assertEqual(self.count(auth.Conversation), 1)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_pdf_missing_information_is_saved_as_refusal_when_gemini_confirms(self):
        with patch.object(web, 'initialize_rag'), \
                patch.object(web.rag, 'hoan_thanh_tra_loi', return_value=web.rag.NO_INFO):
            code, result, _ = self.chat('16prm có cảm biến camera nào?')
        self.assertEqual(code, 200)
        self.assertEqual(result['answer'], web.rag.NO_INFO)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_empty_gemini_response_is_not_saved(self):
        with patch.object(web, 'initialize_rag'), \
                patch.object(web.rag, 'hoan_thanh_tra_loi', return_value='  '):
            code, result, _ = self.chat('16prm có cảm biến camera nào?')
        self.assertEqual(code, 503)
        self.assertIn('error', result)
        self.assertEqual(self.count(auth.Conversation), 0)
        self.assertEqual(self.count(auth.ChatHistory), 0)

    def test_password_and_name_changes_preserve_history(self):
        _, first, _ = self.chat()
        self.assertEqual(self.request('POST', '/api/account/name', {'name': 'New Test Name'})[0], 200)
        self.assertEqual(self.request('POST', '/api/account/password', {
            'old_password': 'password123', 'new_password': 'newpassword123'})[0], 200)
        self.assertEqual(self.request('GET', '/api/conversations')[0], 401)
        code, _, cookie = self.request('POST', '/api/login', {
            'email': 'a@example.test', 'password': 'newpassword123'}, cookie=None)
        self.assertEqual(code, 200)
        self.cookie = cookie.split(';', 1)[0]
        self.assertEqual(self.request('GET', '/api/conversations/' + first['conversation_id'])[0], 200)

    def test_http_validation_still_applies(self):
        self.assertEqual(self.request('POST', '/api/chat', raw=b'{}', content_type='text/plain')[0], 415)
        self.assertEqual(self.request('POST', '/api/chat', raw=b'{', content_type='application/json')[0], 400)
        self.assertEqual(self.request('POST', '/api/chat', raw=b'[]', content_type='application/json')[0], 400)
        self.assertEqual(self.request('POST', '/api/chat', raw=b'x' * 16385,
                                      content_type='application/json')[0], 413)

    def test_short_phone_name_uses_pdf_and_preserves_original_history(self):
        question = 'giá 16prm bao nhiêu?'
        code, result, _ = self.chat(question)
        self.assertEqual(code, 200)
        self.assertIn('iPhone 16 Pro Max', result['answer'])
        self.assertIn('VNĐ', result['answer'])
        self.assertEqual(result['question'], question)
        _, detail, _ = self.request('GET', '/api/conversations/' + result['conversation_id'])
        self.assertEqual(detail['turns'][0]['question'], question)

    def test_ranked_phone_then_comparison_uses_saved_sql_context(self):
        code, first, _ = self.chat('dien thoai dat nhat la bao nhieu')
        self.assertEqual(code, 200)
        identifier = first['conversation_id']
        code, second, _ = self.chat('pin bao nhieu', identifier)
        self.assertEqual(code, 200)
        question = 'so sanh voi 16prm thi sao cai nao xai duoc lau hon'
        code, result, _ = self.chat(question, identifier)
        self.assertEqual(code, 200)
        self.assertEqual(result['source'], 'pdf')
        self.assertIn('iPhone 16 Pro Max', result['answer'])
        self.assertIn('Galaxy Z Fold7', result['answer'])
        self.assertNotIn('VNĐ', result['answer'])
        self.assertIn('chưa đủ dữ liệu', result['answer'])
        code, saved, _ = self.request('GET', '/api/conversations/' + identifier)
        self.assertEqual(code, 200)
        self.assertEqual(saved['turns'][-1]['question'], question)
        self.assertEqual(saved['turns'][-1]['answer'], result['answer'])

    def test_outside_domain_is_rejected_before_gemini_even_with_price_or_phone_name(self):
        with patch.object(web, 'initialize_rag') as initialize, \
                patch.object(web.rag, 'tim_tai_lieu') as retrieve:
            for question in ['Xe nào rẻ nhất?', 'Giá nhà bao nhiêu?',
                             'Xe Toyota có pin lớn nhất là xe nào?',
                             'Giá nhà bằng bao nhiêu chiếc 16prm?']:
                with self.subTest(question=question):
                    code, result, _ = self.chat(question)
                    self.assertEqual(code, 200)
                    self.assertEqual(result['answer'], web.rag.NO_INFO)
            initialize.assert_not_called()
            retrieve.assert_not_called()

    def test_short_name_and_follow_up_use_sql_memory_and_direct_pdf_docs(self):
        with patch.object(web, 'initialize_rag') as initialize, \
                patch.object(web.rag, 'tim_tai_lieu') as retrieve, \
                patch.object(web.rag, 'hoan_thanh_tra_loi', return_value='Thông tin từ PDF') as complete:
            code, first, _ = self.chat('giá 16prm bao nhiêu?')
            self.assertEqual(code, 200)
            self.assertEqual(first['source'], 'pdf')
            self.assertIn('VNĐ', first['answer'])
            code, second, _ = self.chat('Pin của nó thì sao?', first['conversation_id'])
            self.assertEqual(code, 200)
            self.assertIn('mAh', second['answer'])
            self.assertEqual(second['question'], 'Pin của nó thì sao?')
            code, third, _ = self.chat('Vậy RAM bao nhiêu GB?', first['conversation_id'])
            self.assertEqual(code, 200)
            self.assertIn('RAM', third['answer'])
            self.assertIn('iPhone 16 Pro Max', third['answer'])
            initialize.assert_not_called()
            complete.assert_not_called()
            stored = auth.read_conversation_memory(self.user['id'], first['conversation_id'])['turns']
            code, fourth, _ = self.chat('Camera của nó dùng cảm biến nào?', first['conversation_id'])
            self.assertEqual(code, 200)
            self.assertEqual(fourth['source'], 'rag')
            retrieve.assert_not_called()
            self.assertIn('iphone 16 pro max', complete.call_args.args[2])
            self.assertEqual(complete.call_args.kwargs['history'], stored)

    def test_delete_selected_conversation_cascades_only_its_turns(self):
        answer = {'answer': 'Thông tin trong PDF', 'source': 'pdf', 'notice': ''}
        first = auth.save_chat_turn(self.user['id'], None, 'Cuộc cần xóa', answer)
        identifier = first['conversation']['id']
        auth.save_chat_turn(self.user['id'], identifier, 'Câu tiếp theo', answer)
        second = auth.save_chat_turn(self.user['id'], None, 'Cuộc giữ lại', answer)
        other = auth.save_chat_turn(self.other_user['id'], None, 'Của tài khoản B', answer)
        code, deleted, _ = self.request('DELETE', '/api/conversations/' + identifier)
        self.assertEqual(code, 200)
        self.assertEqual(deleted, {'ok': True, 'conversation_id': identifier})
        self.assertEqual(self.count(auth.Conversation), 2)
        self.assertEqual(self.count(auth.ChatHistory), 2)
        self.assertEqual(self.count(auth.User), 2)
        self.assertEqual(self.request('GET', '/api/conversations/' + identifier)[0], 404)
        self.assertEqual(self.request('GET', '/api/conversations/' + second['conversation']['id'])[0], 200)
        self.assertEqual(self.request('GET', '/api/conversations/' + other['conversation']['id'],
                                      cookie=self.other_cookie)[0], 200)
        self.assertIsNotNone(auth.authenticated_user(self.cookie))
        with patch.object(web, 'answer_question') as answer_question:
            self.assertEqual(self.chat(conversation=identifier)[0], 404)
            answer_question.assert_not_called()

    def test_delete_requires_login_and_owner_and_hides_existence(self):
        first = auth.save_chat_turn(self.user['id'], None, 'Riêng tư',
                                    {'answer': 'PDF', 'source': 'pdf'})
        path = '/api/conversations/' + first['conversation']['id']
        self.assertEqual(self.request('DELETE', path, cookie=None)[0], 401)
        code, denied, _ = self.request('DELETE', path + '?user_id=' + self.user['id'],
                                       cookie=self.other_cookie)
        self.assertEqual(code, 404)
        code, missing, _ = self.request('DELETE', '/api/conversations/999999')
        self.assertEqual(code, 404)
        self.assertEqual(denied, missing)
        self.assertEqual(self.count(auth.Conversation), 1)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_delete_validates_id_and_origin(self):
        first = auth.save_chat_turn(self.user['id'], None, 'Giữ lại',
                                    {'answer': 'PDF', 'source': 'pdf'})
        for identifier in ['0', '-1', 'abc', '1/more', str(2**63)]:
            with self.subTest(identifier=identifier):
                self.assertEqual(self.request('DELETE', '/api/conversations/' + identifier)[0], 400)
        self.assertEqual(self.request('DELETE', '/api/unknown')[0], 404)
        self.assertEqual(self.request('DELETE', '/api/conversations/' + first['conversation']['id'],
                                      extra_headers={'Origin': 'https://untrusted.example'})[0], 403)
        self.assertEqual(self.count(auth.Conversation), 1)

    def test_deleted_last_conversation_stays_deleted_after_login(self):
        first = auth.save_chat_turn(self.user['id'], None, 'Xóa cuộc cuối',
                                    {'answer': 'PDF', 'source': 'pdf'})
        path = '/api/conversations/' + first['conversation']['id']
        self.assertEqual(self.request('DELETE', path)[0], 200)
        self.assertEqual(self.request('DELETE', path)[0], 404)
        self.request('POST', '/api/logout', {})
        code, _, cookie = self.request('POST', '/api/login', {
            'email': 'a@example.test', 'password': 'password123'}, cookie=None)
        self.assertEqual(code, 200)
        self.cookie = cookie.split(';', 1)[0]
        self.assertEqual(self.request('GET', '/api/conversations')[1]['conversations'], [])
        self.assertEqual(self.count(auth.ChatHistory), 0)

    def test_delete_failure_keeps_conversation(self):
        first = auth.save_chat_turn(self.user['id'], None, 'Không xóa nếu lỗi',
                                    {'answer': 'PDF', 'source': 'pdf'})
        with patch.object(auth, 'delete_conversation', side_effect=RuntimeError('database unavailable')):
            self.assertEqual(self.request('DELETE', '/api/conversations/' + first['conversation']['id'])[0], 503)
        self.assertEqual(self.count(auth.Conversation), 1)
        self.assertEqual(self.count(auth.ChatHistory), 1)

    def test_stale_delete_token_does_not_delete_new_conversation_with_reused_id(self):
        answer = {'answer': 'PDF', 'source': 'pdf'}
        old = auth.save_chat_turn(self.user['id'], None, 'Cuộc cũ', answer)['conversation']
        auth.delete_conversation(self.user['id'], old['id'])
        fresh = auth.save_chat_turn(self.user['id'], None, 'Cuộc mới', answer)['conversation']
        old_header = {'If-Match': '"' + old['created_at'] + '"'}
        self.assertEqual(self.request('DELETE', '/api/conversations/' + old['id'],
                                      extra_headers=old_header)[0], 404)
        self.assertEqual(self.count(auth.Conversation), 1)
        self.assertEqual(self.request('DELETE', '/api/conversations/' + fresh['id'],
                                      extra_headers={'If-Match': 'invalid'})[0], 400)
        self.assertEqual(self.request('DELETE', '/api/conversations/' + fresh['id'],
                                      extra_headers={'If-Match': '"' + fresh['created_at'] + '"'})[0], 200)

    def test_delete_during_answer_never_restores_or_appends_to_reused_id(self):
        answer = {'answer': 'PDF', 'source': 'pdf', 'notice': ''}
        for recreate in (False, True):
            with self.subTest(recreate=recreate):
                first = auth.save_chat_turn(self.user['id'], None, 'Cuộc cũ', answer)
                identifier = first['conversation']['id']
                started, release = threading.Event(), threading.Event()
                response = []

                def delayed_answer(question, history=None):
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError('Test did not release answer')
                    return answer

                with patch.object(web, 'answer_question', side_effect=delayed_answer):
                    worker = threading.Thread(target=lambda: response.append(
                        self.chat('Câu hỏi còn đang xử lý', identifier)))
                    worker.start()
                    try:
                        self.assertTrue(started.wait(5))
                        self.assertEqual(self.request('DELETE', '/api/conversations/' + identifier)[0], 200)
                        if recreate:
                            fresh = auth.save_chat_turn(self.user['id'], None, 'Cuộc mới', answer)
                    finally:
                        release.set()
                        worker.join(5)
                    self.assertFalse(worker.is_alive())
                self.assertEqual(response[0][0], 404)
                self.assertEqual(self.count(auth.ChatHistory), 1 if recreate else 0)
                if recreate:
                    detail = auth.read_conversation(self.user['id'], fresh['conversation']['id'])
                    self.assertEqual([turn['question'] for turn in detail['turns']], ['Cuộc mới'])

    def test_atomic_save_rejects_replacement_after_ownership_read(self):
        answer = {'answer': 'PDF', 'source': 'pdf'}
        first = auth.save_chat_turn(self.user['id'], None, 'Cuộc cũ', answer)
        identifier = first['conversation']['id']
        original_check = auth._owned_conversation

        def replace_after_check(db, user_id, value):
            old = original_check(db, user_id, value)
            auth.delete_conversation(user_id, value)
            auth.save_chat_turn(user_id, None, 'Cuộc mới', answer)
            return old

        with patch.object(auth, '_owned_conversation', side_effect=replace_after_check):
            with self.assertRaises(auth.AuthError) as raised:
                auth.save_chat_turn(self.user['id'], identifier, 'Không được ghi nhầm', answer,
                                    expected_created_at=first['conversation']['created_at'])
        self.assertEqual(raised.exception.status, 404)
        self.assertEqual(self.count(auth.Conversation), 1)
        with auth.SessionLocal() as db:
            self.assertEqual(db.scalars(select(auth.ChatHistory.question)).all(), ['Cuộc mới'])


if __name__ == '__main__':
    unittest.main()
