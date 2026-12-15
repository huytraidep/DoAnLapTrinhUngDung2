"""Tên viết tắt/cách diễn đạt và giới hạn PDF; không kết nối Gemini."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rag_engine as rag
from pdf_answers import answer_from_pdf


class QuestionUnderstandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.records = rag.doc_pdf(ROOT / 'danh_sach_50_dien_thoai_clean.pdf')
        cls.docs = [(record['text'], record) for record in cls.records]
        cls.iphone = next(record for record in cls.records
                          if rag.chuan_hoa(record['model']) == 'iphone 16 pro max')

    def test_natural_price_paraphrases_use_same_pdf_value(self):
        expected = f"{self.iphone['price']:,}".replace(',', '.') + ' VNĐ'
        for question in ['giá 16prm bao nhiêu?', 'Gia 16PRM bao nhieu',
                         '16 Pro Max bán mấy tiền?', 'ip16promax giá sao?',
                         'iphone16promax bao nhiêu tiền?', '16pm giá bn?',
                         'Cho mình xin giá ip 16 prm nha', 'IP16PRM bao tiền?']:
            with self.subTest(question=question):
                self.assertTrue(rag.cau_hoi_thuoc_pdf(question, self.docs))
                answer = answer_from_pdf(question, self.records)
                self.assertIn(expected, answer)
                self.assertIn(self.iphone['name'], answer)

    def test_every_catalog_model_remains_recognizable_without_losing_variant(self):
        for record in self.records:
            with self.subTest(model=record['model']):
                found, missing = rag.nhan_dien_model(record['name'] + ' giá bao nhiêu?', self.docs)
                self.assertFalse(missing)
                self.assertEqual([meta['id'] for _, meta in found], [record['id']])

    def test_pro_max_does_not_match_base_or_pro(self):
        found, missing = rag.nhan_dien_model('16prm giá bao nhiêu?', self.docs)
        self.assertFalse(missing)
        self.assertEqual([meta['model'] for _, meta in found], [self.iphone['model']])
        found, _ = rag.nhan_dien_model('iPhone 16 Pro Max giá bao nhiêu?', self.docs)
        self.assertEqual([meta['model'] for _, meta in found], [self.iphone['model']])

    def test_other_available_iphone_variants_keep_their_own_price(self):
        for record in self.records:
            model = rag.chuan_hoa(record['model'])
            if model in ('iphone 16', 'iphone 16 pro', 'iphone 16 plus'):
                with self.subTest(model=model):
                    found, missing = rag.nhan_dien_model(model + ' giá bao nhiêu?', self.docs)
                    self.assertFalse(missing)
                    self.assertEqual([meta['id'] for _, meta in found], [record['id']])

    def test_short_samsung_name_uses_existing_model(self):
        for question in ['S24 Ultra ram bao nhiêu?', 's24ultra có RAM bao nhiêu?']:
            with self.subTest(question=question):
                answer = answer_from_pdf(question, self.records)
                self.assertIn('S24 Ultra', answer)
                self.assertIn('RAM', answer)

    def test_unknown_models_and_mixed_comparisons_are_refused(self):
        for question in ['giá 99prm bao nhiêu?', 'iPhone 16 Ultra giá bao nhiêu?',
                         'Samsung Galaxy Z999 giá bao nhiêu?', 'Redmi Note 16 Pro giá bao nhiêu?',
                         'So sánh giá 16prm và iPhone 99 Pro Max']:
            with self.subTest(question=question):
                self.assertFalse(rag.cau_hoi_thuoc_pdf(question, self.docs))
                self.assertEqual(answer_from_pdf(question, self.records), rag.NO_INFO)

    def test_price_and_battery_keywords_cannot_turn_cars_or_houses_into_phones(self):
        for question in ['Giá nhà bao nhiêu?', 'gia nha bao nhieu', 'Xe nào rẻ nhất?',
                         'Giá ô tô Toyota bao nhiêu?', 'Xe điện nào pin trâu nhất?',
                         'Nhà nào dưới 10 triệu?', 'Mua nhà bằng giá 16prm được không?',
                         'Nhà của Samsung rẻ nhất là nhà nào?',
                         '16prm giá bao nhiêu và xe Honda giá bao nhiêu?', 'Máy tính nào RAM lớn nhất?']:
            with self.subTest(question=question):
                self.assertFalse(rag.cau_hoi_thuoc_pdf(question, self.docs))
                self.assertEqual(answer_from_pdf(question, self.records), rag.NO_INFO)

    def test_phone_questions_without_exact_model_can_still_reach_rag(self):
        for question in ['Điện thoại nào rẻ nhất?', 'Mẫu nào RAM lớn nhất?',
                         'Máy nào chụp ảnh tốt?', 'Tầm 10tr mua máy gì?',
                         'Có con nào dưới hai chục triệu không?', 'Điện thoại nào chụp hình tốt?',
                         'iPhone 16 Pro Max 256GB giá bao nhiêu?', '16prm 8GB RAM giá bao nhiêu?',
                         'Samsung nào có pin trâu?', 'iPhone 16 Pro Max có chuẩn IP68 không?']:
            with self.subTest(question=question):
                self.assertTrue(rag.cau_hoi_thuoc_pdf(question, self.docs))

    def test_unsupported_properties_are_not_replaced_by_price_in_fallback(self):
        for question in ['16prm có chống nước IP68 không?', '16prm giám đốc là ai?',
                         '16prm có đạt chứng chỉ XYZ không?', 'Giới thiệu chip của 16prm',
                         'So sánh 16prm và S24 Ultra về độ chống nước IP68',
                         'Giá và màu sắc của 16prm', 'Điện thoại nào rẻ nhất có 16GB RAM?']:
            with self.subTest(question=question):
                self.assertEqual(answer_from_pdf(question, self.records), rag.NO_INFO)

    def test_generic_family_ranking_does_not_include_other_brands(self):
        iphones = [record for record in self.records if 'iphone' in rag.chuan_hoa(record['model'])]
        winner = min(iphones, key=lambda item: item['price'])
        self.assertIn(winner['name'], answer_from_pdf('iPhone nào rẻ nhất?', self.records))

    def test_existing_six_suggestions_still_have_pdf_fallback_answers(self):
        from web import PRESET_QUESTIONS
        for preset in PRESET_QUESTIONS:
            with self.subTest(question=preset['message']):
                self.assertNotEqual(answer_from_pdf(preset['message'], self.records), rag.NO_INFO)

    def test_retriever_blocks_other_domains_before_embedding(self):
        collection = Mock()
        collection.get.return_value = {'documents': [text for text, _ in self.docs],
                                       'metadatas': [meta for _, meta in self.docs]}
        with patch.object(rag, '_embed') as embed:
            result, _ = rag.tim_tai_lieu(collection, None, None, 'Xe nào rẻ nhất?')
            self.assertEqual(result, [])
            embed.assert_not_called()
            collection.query.assert_not_called()

    def test_exact_model_retrieval_skips_embedding_and_uses_pdf_record(self):
        collection = Mock()
        collection.get.return_value = {'documents': [text for text, _ in self.docs],
                                       'metadatas': [meta for _, meta in self.docs]}
        collection.count.return_value = len(self.docs)
        collection.query.return_value = {'documents': [[]], 'metadatas': [[]], 'distances': [[]]}
        with patch.object(rag, '_embed', return_value=[[0.1]]) as embed:
            selected, _ = rag.tim_tai_lieu(collection, None, None, 'giá 16prm bao nhiêu?')
            embed.assert_not_called()
            collection.query.assert_not_called()
            self.assertEqual([meta['model'] for _, meta in selected], [self.iphone['model']])

    def test_broad_question_still_embeds_normalized_query(self):
        collection = Mock()
        collection.get.return_value = {'documents': [text for text, _ in self.docs],
                                       'metadatas': [meta for _, meta in self.docs]}
        collection.count.return_value = len(self.docs)
        collection.query.return_value = {'documents': [[]], 'metadatas': [[]], 'distances': [[]]}
        with patch.object(rag, '_embed', return_value=[[0.1]]) as embed:
            rag.tim_tai_lieu(collection, None, None, 'Có điện thoại nào rẻ hơn 16prm?')
            self.assertIn('iphone 16 pro max', embed.call_args.args[2])
            collection.query.assert_called_once()

    def test_pronouns_do_not_implicitly_use_previous_turn(self):
        for question in ['Pin của nó thì sao?', 'Máy đó giá bao nhiêu?', 'Con đó có bao nhiêu RAM?']:
            with self.subTest(question=question):
                self.assertFalse(rag.cau_hoi_thuoc_pdf(question, self.docs))
                self.assertEqual(answer_from_pdf(question, self.records), rag.NO_INFO)


if __name__ == '__main__':
    unittest.main()
