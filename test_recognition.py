import itertools
import unittest

from recognition import extract, suggestions


class RecognitionTests(unittest.TestCase):
    def test_korean_english_and_won(self):
        for label, amount, sep in itertools.product(
            [
                "결제 금액",
                "실제 결제액",
                "승인금액",
                "합 계",
                "총 합계",
                "Total",
                "Grand Total",
                "Amount Paid",
            ],
            ["1,508원", "1,508", "1508", "KRW 1508", "₩1,508", "￦ 1508"],
            [": ", "  ", "\n", "："],
        ):
            raw = f"Merchant: A Shop\nTransaction Date 2026/3/2\n{label}{sep}{amount}\n승인번호: 0001-89"
            self.assertEqual(
                extract(raw), ("A Shop", "2026-03-02", "1508", "0001-89"), raw
            )

    def test_local_prints(self):
        raw = "가 맹 점 명 : 하늘 상점  대표자: 김예시\n거래일시 2024년 2월 29일 12:00\n유효기간 2026-08-03\n승 인 번 호 00159200\n공급가액 5000\n부가세 500\n합계 5500\n할인금액 500\n실결제금액 5,000"
        self.assertEqual(extract(raw), ("하늘 상점", "2024-02-29", "5000", "00159200"))
        self.assertEqual(
            suggestions(raw)["candidates"]["amount"][0]["source"], "실결제금액 5,000"
        )
        self.assertTrue(suggestions(raw)["warnings"])

    def test_ambiguity_and_cancellations(self):
        for raw in (
            "매출취소\n합계: 99",
            "결제금액: 45\n결제금액: 55",
            "TOTAL: 1000\nUSD 0.8",
        ):
            self.assertFalse(extract(raw)[2])
            self.assertTrue(suggestions(raw)["warnings"])
        self.assertFalse(extract("2026-02-29\n유효기간: 2028-06-30")[1])
        self.assertFalse(extract("거래일 2026-08-01\n결제일 2026-08-02")[1])

    def test_unknowns_are_not_autofilled(self):
        for raw in [
            "Subtotal 12,000",
            "과세합계 3,000",
            "공급가액 90,000",
            "부가세 55",
            "총금액 -6000",
            "합계:\n-6000",
            "합계 1,00원",
            "합계 0",
            "결제금액 1,200.99",
            "합계 KRW 1000000000000",
        ]:
            self.assertEqual(extract(raw)[2], "", raw)
