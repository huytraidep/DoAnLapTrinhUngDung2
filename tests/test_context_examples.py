"""Kiểm tra đúng các chuỗi câu hỏi người dùng gửi, với PDF thật và không gọi API."""
from copy import deepcopy
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rag_engine as rag
import web
from pdf_answers import field, money


class ContextExamplesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.records = rag.doc_pdf(rag.PDF_PATH)
        cls.docs = [(item['text'], item) for item in cls.records]

    def setUp(self):
        self.pdf = patch.object(web, 'get_pdf_records', return_value=self.records)
        self.api = patch.object(web, 'initialize_rag', side_effect=AssertionError('Must answer locally'))
        self.pdf.start()
        self.initialize = self.api.start()
        self.addCleanup(self.pdf.stop)
        self.addCleanup(self.api.stop)

    def ask(self, question, history):
        answer = web.answer_question(question, history=history)
        history.append({'question': question, **answer})
        self.initialize.assert_not_called()
        return answer['answer']

    def model(self, alias):
        return rag.nhan_dien_model(alias, self.docs)[0][0][1]

    def test_screenshot_expensive_then_battery_then_runtime_comparison(self):
        history = []
        winner = max(self.records, key=lambda item: item['price'])
        iphone = self.model('16prm')
        self.assertIn(winner['name'], self.ask('dien thoai dat nhat la bao nhieu', history))
        self.assertIn(winner['name'], self.ask('pin bao nhieu', history))
        answer = self.ask('so sanh voi 16prm thi sao cai nao xai duoc lau hon', history)
        self.assertIn(winner['name'], answer)
        self.assertIn(iphone['name'], answer)
        self.assertIn(str(abs(winner['battery'] - iphone['battery'])), answer)
        self.assertIn('chưa đủ dữ liệu để kết luận máy nào xài lâu hơn', answer)
        self.assertNotIn('VNĐ', answer)
        self.assertNotIn('RAM', answer)

    def test_screenshot_price_then_android_most_expensive(self):
        history = []
        iphone = self.model('16prm')
        androids = [item for item in self.records if 'android' in rag.chuan_hoa(field(item, 'Hệ điều hành'))]
        winner = max(androids, key=lambda item: item['price'])
        self.ask('iPhone 16 Pro Max giá bao nhiêu?', history)
        answer = self.ask('so sánh nó voi androi mac nhất', history)
        self.assertIn(winner['name'], answer)
        self.assertIn(iphone['name'], answer)
        self.assertIn(money(abs(winner['price'] - iphone['price'])), answer)
        self.assertIn('đắt hơn', answer)
        self.assertNotIn('RAM', answer)
        self.assertNotIn('hệ điều hành', answer)
        # Sau so sánh, cả hai máy phải còn trong ngữ cảnh.
        answer = self.ask('Pin của cả hai thì sao?', history)
        self.assertIn(winner['name'], answer)
        self.assertIn(iphone['name'], answer)

    def test_most_expensive_carries_price_to_ip15prm(self):
        history = []
        winner = max(self.records, key=lambda item: item['price'])
        iphone = self.model('ip15prm')
        self.ask('Điện thoại nào mắc nhất?', history)
        answer = self.ask('so sánh với ip15prm', history)
        self.assertIn(winner['name'], answer)
        self.assertIn(iphone['name'], answer)
        self.assertIn(money(abs(winner['price'] - iphone['price'])), answer)
        self.assertNotIn('RAM', answer)

    def test_explicit_price_overrides_previous_battery(self):
        history = []
        self.ask('16prm pin bao nhiêu?', history)
        answer = self.ask('So sánh giá với ip15prm', history)
        self.assertIn('VNĐ', answer)
        self.assertNotIn('mAh', answer)

    def test_android_price_ranking_does_not_change_comparison_to_os(self):
        history = []
        self.ask('Android nào mắc nhất?', history)
        answer = self.ask('So sánh với ip15prm', history)
        self.assertIn('đắt hơn', answer)
        self.assertNotIn('hệ điều hành', answer)
        answer = self.ask('Chênh lệch bao nhiêu?', history)
        self.assertIn('đắt hơn', answer)
        answer = self.ask('Cái nào đắt hơn?', history)
        self.assertIn('đắt hơn', answer)

    def test_new_chat_and_ambiguous_subject_ask_for_clarification(self):
        self.assertIn('Bạn muốn', self.ask('so sánh nó với Android mắc nhất', []))
        history = []
        self.ask('So sánh giá 16prm và ip15prm', history)
        self.assertIn('Bạn muốn hỏi về', self.ask('so sánh nó với Android mắc nhất', history))

    def test_ranking_uses_pdf_os_field_and_handles_ties(self):
        records = deepcopy(self.records[:3])
        for index, item in enumerate(records):
            system = 'Android 15' if index < 2 else 'HarmonyOS'
            item['text'] = re.sub(r'(?m)^Hệ điều hành[^\n]*', 'Hệ điều hành ' + system, item['text'])
            item['price'] = 100 if index < 2 else 999
        docs = [(item['text'], item) for item in records]
        ranking = rag.rank_catalog('androi mắc nhất', docs)
        self.assertEqual(len(ranking['docs']), 2)
        self.assertTrue(all(meta['price'] == 100 for _, meta in ranking['docs']))
        with patch.object(web, 'get_pdf_records', return_value=records):
            answer = self.ask('So sánh nó với Android mắc nhất', [])
            self.assertIn('Có nhiều máy cùng', answer)

    def test_filters_are_not_silently_discarded(self):
        for question in ('Android mắc nhất có RAM 12GB', 'Máy rẻ nhất và pin lớn nhất',
                         'Điện thoại iOS rẻ nhất dưới 10 triệu', 'So sánh giá 16prm với xe Honda'):
            with self.subTest(question=question):
                self.assertIsNone(rag.rank_catalog(question, self.docs))
        self.assertEqual(self.ask('So sánh giá 16prm với xe Honda', []), rag.NO_INFO)

    def test_ios_ranking_is_filtered(self):
        ranking = rag.rank_catalog('Điện thoại iOS nào rẻ nhất trong danh sách?', self.docs)
        self.assertTrue(ranking['docs'])
        for text, item in ranking['docs']:
            self.assertIn('ios', rag.chuan_hoa(field({'text': text}, 'Hệ điều hành')))

    def test_comparison_reloads_values_instead_of_trusting_old_answer(self):
        history = [{'question': '16prm giá bao nhiêu?', 'answer': 'iPhone 16 Pro Max giá 1 VNĐ.', 'source': 'pdf'}]
        answer = self.ask('So sánh với ip15prm', history)
        self.assertIn(money(self.model('16prm')['price']), answer)
        self.assertIn(money(self.model('ip15prm')['price']), answer)


if __name__ == '__main__':
    unittest.main()
