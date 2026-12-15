"""Kiểm tra đường truy xuất nhanh và prompt ngữ cảnh, không gọi API thật."""
from copy import deepcopy
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rag_engine as rag
import web
from pdf_answers import answer_from_pdf, money, quick_answer


class RagPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.records = rag.doc_pdf(rag.PDF_PATH)
        cls.iphone = next(record for record in cls.records
                          if rag.chuan_hoa(record['model']) == 'iphone 16 pro max')

    def test_six_presets_answer_from_pdf_without_api_or_vectors(self):
        for preset in web.PRESET_QUESTIONS:
            with self.subTest(question=preset['message']), \
                    patch.object(web, 'get_pdf_records', return_value=self.records), \
                    patch.object(web, 'initialize_rag') as initialize, \
                    patch.object(rag, 'tim_tai_lieu') as search, \
                    patch.object(rag, '_embed') as embed, \
                    patch.object(rag, 'hoan_thanh_tra_loi') as generate:
                result = web.answer_question(preset['message'])
                self.assertEqual(result['source'], 'pdf')
                self.assertEqual(result['notice'], '')
                self.assertNotEqual(result['answer'], rag.NO_INFO)
                self.assertIn('PDF trang', result['answer'])
                initialize.assert_not_called()
                search.assert_not_called()
                embed.assert_not_called()
                generate.assert_not_called()

    def test_price_aliases_answer_quickly_from_same_pdf_value(self):
        for question in ('giá 16prm bao nhiêu?', 'ip16promax bán mấy tiền?',
                         'Cho mình xin giá ip 16 prm nha', '16pm giá bn?'):
            with self.subTest(question=question), \
                    patch.object(web, 'get_pdf_records', return_value=self.records), \
                    patch.object(web, 'initialize_rag') as initialize, \
                    patch.object(rag, 'hoan_thanh_tra_loi') as generate:
                result = web.answer_question(question)
                self.assertEqual(result['source'], 'pdf')
                self.assertIn(self.iphone['name'], result['answer'])
                self.assertIn(money(self.iphone['price']), result['answer'])
                initialize.assert_not_called()
                generate.assert_not_called()

    def test_price_battery_ram_followups_are_quick_and_new_chat_asks_for_model(self):
        history = []
        with patch.object(web, 'get_pdf_records', return_value=self.records), \
                patch.object(web, 'initialize_rag') as initialize, \
                patch.object(rag, 'hoan_thanh_tra_loi') as generate:
            for question, expected in (
                    ('giá 16prm bao nhiêu?', money(self.iphone['price'])),
                    ('Pin của nó thì sao?', 'mAh'),
                    ('Vậy RAM bao nhiêu GB?', 'RAM')):
                result = web.answer_question(question, history=history)
                self.assertEqual(result['source'], 'pdf')
                self.assertIn(self.iphone['name'], result['answer'])
                self.assertIn(expected, result['answer'])
                history.append({'question': question, **result})
            fresh = web.answer_question('Pin của nó thì sao?', history=[])
            self.assertEqual(fresh['source'], 'clarification')
            self.assertNotIn(self.iphone['name'], fresh['answer'])
            initialize.assert_not_called()
            generate.assert_not_called()

    def test_missing_requested_field_does_not_return_partial_quick_answer(self):
        cases = [
            ('Giá và RAM của 16prm bao nhiêu?', 'ram'),
            ('Giá và RAM của 16prm bao nhiêu?', 'empty_ram'),
            ('So sánh pin 16prm và Samsung Galaxy S24 Ultra', 'battery'),
        ]
        for question, missing in cases:
            with self.subTest(missing=missing):
                records = deepcopy(self.records)
                iphone = next(record for record in records if record['id'] == self.iphone['id'])
                if missing == 'ram':
                    iphone['text'] = re.sub(r'(?m)^RAM[^\n]*\n?', '', iphone['text'])
                elif missing == 'empty_ram':
                    iphone['text'] = re.sub(r'(?m)^RAM[^\n]*', 'RAM', iphone['text'])
                else:
                    iphone['battery'] = 0
                self.assertEqual(answer_from_pdf(question, records), rag.NO_INFO)
                self.assertIsNone(quick_answer(question, records, web.PRESET_QUESTIONS))

    def test_preset_comparison_requires_complete_basic_fields_for_both_models(self):
        question = next(preset['message'] for preset in web.PRESET_QUESTIONS
                        if preset['id'] == 'flagship-comparison')
        for missing in ('ram', 'battery'):
            with self.subTest(missing=missing):
                records = deepcopy(self.records)
                iphone = next(record for record in records if record['id'] == self.iphone['id'])
                if missing == 'ram':
                    iphone['text'] = re.sub(r'(?m)^RAM[^\n]*\n?', '', iphone['text'])
                else:
                    iphone['battery'] = 0
                self.assertEqual(answer_from_pdf(question, records), rag.NO_INFO)
                self.assertIsNone(quick_answer(question, records, web.PRESET_QUESTIONS))

    def test_unsupported_properties_and_conditions_use_reading_path(self):
        questions = [
            'Giá và màu sắc của 16prm',
            'Giá và chứng chỉ XYZ của 16prm',
            'giá 16prm và xuất xứ',
            '16prm bản 256GB giá bao nhiêu?',
            '16prm 512GB giá bao nhiêu',
            'Giá 16prm có dưới 15 triệu không?',
            'Giá 16prm có rẻ hơn Samsung Galaxy S24 Ultra không?',
            'iPhone 16 Pro Max dùng cảm biến camera nào?',
        ]
        for question in questions:
            with self.subTest(question=question):
                self.assertIsNone(quick_answer(question, self.records, web.PRESET_QUESTIONS))
                self.assertEqual(answer_from_pdf(question, self.records), rag.NO_INFO)

    def test_ranking_does_not_ignore_additional_conditions(self):
        for question in ('Điện thoại giá rẻ nhất và pin lớn nhất?',
                         'Điện thoại giá rẻ nhất có 12GB RAM?',
                         'So sánh 16prm với điện thoại rẻ nhất',
                         'Giá máy pin lớn nhất bao nhiêu?'):
            with self.subTest(question=question):
                self.assertEqual(answer_from_pdf(question, self.records), rag.NO_INFO)
                self.assertIsNone(quick_answer(question, self.records, web.PRESET_QUESTIONS))

    def test_api_failure_without_safe_pdf_answer_is_technical_error(self):
        with patch.object(web, 'get_pdf_records', return_value=self.records), \
                patch.object(web, 'initialize_rag', side_effect=RuntimeError('API unavailable')), \
                patch.object(rag, 'hoan_thanh_tra_loi') as generate:
            with self.assertRaises(ConnectionError):
                web.answer_question('16prm 512GB giá bao nhiêu?')
            generate.assert_not_called()

    def test_new_pdf_price_is_used_for_preset_and_alias(self):
        records = deepcopy(self.records)
        iphone = next(record for record in records if record['id'] == self.iphone['id'])
        iphone['price'] += 123456
        with patch.object(web, 'get_pdf_records', return_value=records), \
                patch.object(web, 'initialize_rag') as initialize:
            for question in (web.PRESET_QUESTIONS[0]['message'], 'giá 16prm bao nhiêu?'):
                with self.subTest(question=question):
                    result = web.answer_question(question)
                    self.assertEqual(result['source'], 'pdf')
                    self.assertIn(money(iphone['price']), result['answer'])
                    self.assertNotIn(money(self.iphone['price']), result['answer'])
            initialize.assert_not_called()

    def test_changed_pdf_refreshes_records_and_invalidates_vector_collection(self):
        changed = deepcopy(self.records)
        changed[0]['price'] += 123456
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / 'test.pdf'
            pdf.write_bytes(b'first PDF revision')
            with patch.object(rag, 'PDF_PATH', pdf), \
                    patch.object(rag, 'doc_pdf', side_effect=[('', self.records), ('', changed)]) as read, \
                    patch.multiple(web, _records=None, _pdf_version=None, _collection=None):
                self.assertEqual(web.get_pdf_records()[0]['price'], self.records[0]['price'])
                self.assertEqual(web.get_pdf_records()[0]['price'], self.records[0]['price'])
                read.assert_called_once_with(pdf)
                web._collection = object()
                pdf.write_bytes(b'second PDF revision with a different size')
                self.assertEqual(web.get_pdf_records()[0]['price'], changed[0]['price'])
                self.assertEqual(read.call_count, 2)
                self.assertIsNone(web._collection)

    def test_cached_name_patterns_follow_current_catalog_names(self):
        # Ghi nhớ cách nhận tên máy không được giữ lại model đã bị bỏ khỏi PDF.
        old = deepcopy(self.iphone)
        old_docs = [(old['text'], old)]
        self.assertTrue(rag.nhan_dien_model('giá 16prm bao nhiêu?', old_docs)[0])
        replacement = deepcopy(old)
        replacement['name'] = replacement['model'] = 'iPhone 17 Pro Max'
        new_docs = [(replacement['text'], replacement)]
        found, missing = rag.nhan_dien_model('giá 17prm bao nhiêu?', new_docs)
        self.assertFalse(missing)
        self.assertEqual([record['model'] for _, record in found], ['iPhone 17 Pro Max'])
        found, missing = rag.nhan_dien_model('giá 16prm bao nhiêu?', new_docs)
        self.assertEqual(found, [])
        self.assertTrue(missing)

    def test_known_model_uses_one_generation_without_vector_initialization(self):
        with patch.object(web, 'get_pdf_records', return_value=self.records), \
                patch.object(web, 'initialize_rag') as initialize, \
                patch.object(rag, 'tim_tai_lieu') as search, \
                patch.object(rag, '_embed') as embed, \
                patch.object(rag, 'hoan_thanh_tra_loi', return_value='Đáp án trong PDF') as generate:
            result = web.answer_question('iPhone 16 Pro Max dùng cảm biến camera nào?')
        self.assertEqual(result['source'], 'rag')
        initialize.assert_called_once_with(needs_vectors=False)
        search.assert_not_called()
        embed.assert_not_called()
        generate.assert_called_once()
        self.assertIn('iphone 16 pro max', generate.call_args.args[2])

    def test_known_model_does_not_build_vector_index_on_cold_start(self):
        client, types = Mock(), Mock()
        with patch.multiple(web, _client=None, _types=None, _collection=None), \
                patch.dict(web.os.environ, {'GEMINI_API_KEY': 'test-only-key'}), \
                patch.object(rag, '_api_client', return_value=(client, types)), \
                patch.object(rag, 'mo_hoac_tao_chromadb') as build:
            web.initialize_rag(needs_vectors=False)
            self.assertIs(web._client, client)
            build.assert_not_called()

    def test_recommendation_and_catalog_comparison_keep_vector_search(self):
        docs = [(record['text'], record) for record in self.records]
        for question in [
                'Gợi ý điện thoại tương tự iPhone 16 Pro Max dưới 15 triệu',
                'So sánh iPhone 16 Pro Max với điện thoại giá rẻ nhất',
                'Có điện thoại nào rẻ hơn iPhone 16 Pro Max?',
                'Đề xuất máy thay thế Samsung Galaxy S24 Ultra']:
            with self.subTest(question=question):
                self.assertEqual(rag.tai_lieu_truc_tiep(question, docs), [])

    def test_broad_recommendation_uses_vectors_and_generation(self):
        docs = [(record['text'], record) for record in self.records[:2]]
        with patch.object(web, 'get_pdf_records', return_value=self.records), \
                patch.object(web, 'initialize_rag') as initialize, \
                patch.object(rag, 'tim_tai_lieu', return_value=(docs, [])) as search, \
                patch.object(rag, 'hoan_thanh_tra_loi', return_value='Gợi ý trong PDF') as generate:
            result = web.answer_question('Gợi ý điện thoại tương tự iPhone 16 Pro Max dưới 15 triệu')
        self.assertEqual(result['source'], 'rag')
        initialize.assert_called_once_with(needs_vectors=True)
        search.assert_called_once()
        generate.assert_called_once()

    def test_outside_domain_is_rejected_before_memory_clarification(self):
        history = [{'question': 'So sánh iPhone 16 Pro Max và Samsung Galaxy S24 Ultra',
                    'answer': 'Thông tin PDF', 'source': 'rag'}]
        for question, memory in [('So sánh xe Honda', []),
                                 ('Pin của xe đó thì sao?', history)]:
            with self.subTest(question=question), \
                    patch.object(web, 'get_pdf_records', return_value=self.records), \
                    patch.object(web, 'resolve_question') as resolve, \
                    patch.object(web, 'initialize_rag') as initialize:
                self.assertEqual(web.answer_question(question, history=memory)['answer'], rag.NO_INFO)
                resolve.assert_not_called()
                initialize.assert_not_called()

    def test_generation_prompt_has_bounded_history_and_pdf_grounding(self):
        history = [{'question': 'old-question-' + str(i), 'answer': 'x' * 2000}
                   for i in range(12)]
        client, types = Mock(), Mock()
        client.models.generate_content.return_value.text = 'Đáp án PDF'
        record = self.records[0]
        answer = rag.hoan_thanh_tra_loi(client, types, 'Pin của máy?',
                                        [(record['text'], record)], stream=False, history=history)
        self.assertEqual(answer, 'Đáp án PDF')
        prompt = client.models.generate_content.call_args.kwargs['contents']
        self.assertIn(record['text'], prompt)
        self.assertIn('old-question-11', prompt)
        self.assertNotIn('old-question-0', prompt)
        self.assertNotIn('old-question-5', prompt)
        # PDF và JSON định dạng có thêm ký tự; nội dung lịch sử bị chặn ở 4.000.
        self.assertLess(len(prompt), len(record['text']) + 5500)
        instruction = types.GenerateContentConfig.call_args.kwargs['system_instruction']
        self.assertIn('thông tin sản phẩm phải lấy từ PDF', instruction)

    def test_empty_gemini_response_is_not_an_information_refusal(self):
        client, types = Mock(), Mock()
        for value in ('', '  ', None):
            with self.subTest(value=value):
                client.models.generate_content.return_value.text = value
                with self.assertRaises(RuntimeError):
                    rag.hoan_thanh_tra_loi(client, types, 'Thông tin camera?',
                                            [(self.iphone['text'], self.iphone)], stream=False)


if __name__ == '__main__':
    unittest.main()
