"""Receipt rules work with ordinary mappings and without a running browser."""

import unittest
from copy import deepcopy

from matching import (
    MAX_OPTIONS,
    explain_unused,
    match_book,
    match_rows,
    result_digest,
    result_state,
)
from receipt_fields import InvalidFilters, read_filters, validated_form


class MatchingRules(unittest.TestCase):
    def setUp(self):
        self.row = {
            "merchant": "가게 A",
            "day": "2026-11-30",
            "approval": "",
            "amount": 1000,
            "seq": 1,
            "chosen": None,
        }
        self.item = {
            "merchant": "  가게   ａ ",
            "day": self.row["day"],
            "approval": "",
            "amount": self.row["amount"],
            "id": 17,
        }

    def test_reverse_counts_all_rows_without_constructing_every_pair(self):
        n = 5000
        entries = [dict(self.row, seq=i) for i in range(1, n + 1)]
        receipts = (dict(self.item, id=i) for i in range(1, n + 1))
        matched, unused = match_book(entries, receipts)
        self.assertEqual(len(unused), n)
        self.assertEqual(sum(len(r["options"]) for r in matched), n * MAX_OPTIONS)
        self.assertEqual(
            {item["candidates"] for item in explain_unused(matched, unused)}, {n}
        )

    def test_focused_candidate_does_not_change_the_snapshot(self):
        receipts = [dict(self.item, id=i) for i in range(1, MAX_OPTIONS + 6)]
        entries = [self.row]
        before = deepcopy((entries, receipts))
        normal = match_rows(entries, receipts)
        focused = match_rows(entries, iter(receipts), focus=MAX_OPTIONS + 4)
        self.assertEqual(len(normal[0]["options"]), MAX_OPTIONS)
        self.assertEqual(normal[0]["available"], len(receipts))
        self.assertEqual(focused[0]["options"], [receipts[-2]])
        self.assertEqual((entries, receipts), before)
        self.assertEqual(result_state(focused), result_state(normal))
        self.assertEqual(
            result_digest("장부", result_state(normal)),
            result_digest("장부", result_state(focused)),
        )

    def test_evidence_is_not_affected_by_order_or_nontransaction_fields(self):
        items = [dict(self.item, id=i) for i in range(1, 9)]
        before = result_state(match_rows([self.row], items))
        after = result_state(match_rows([self.row], [dict(r, purpose="다름") for r in reversed(items)]))
        self.assertEqual(before, after)
        items[-1]["id"] = 18
        self.assertNotEqual(before, result_state(match_rows([self.row], items)))

    def test_manual_choice_precedes_unique_amount_match(self):
        entries = [dict(self.row, seq=1, chosen=17, amount=2300), dict(self.row, seq=2)]
        chosen, free = match_rows(entries, [self.item])
        self.assertEqual(
            (chosen["status"], chosen["method"]), ("금액 불일치", "직접 연결")
        )
        self.assertEqual(free["status"], "증빙 누락")
        self.assertIsNone(free["match"])

    def test_repeated_approval_cannot_be_borrowed_by_a_row_without_a_code(self):
        entries = [dict(self.row, approval="z-1"), dict(self.row, seq=2, amount=800)]
        items = [
            dict(self.item, approval="Z-1"),
            dict(self.item, id=18, approval="z-1", amount=800),
        ]
        rows = match_rows(entries, items)
        self.assertTrue(rows[0]["conflict"])
        self.assertTrue(all(r["match"] is None for r in rows))
        self.assertEqual([r["available"] for r in rows], [2, 2])


class ReceiptInputs(unittest.TestCase):
    def test_edit_keeps_omitted_notes_and_leading_zeroes(self):
        row = dict(category="교통", project="외근", purpose="배송")
        form = dict(
            merchant="  매장 ", day="2024-02-29", amount="1,200", approval="00081"
        )
        result = validated_form(form, row)
        self.assertEqual(result, {**row, **form, "merchant": "매장", "amount": "1200"})
        with self.assertRaises(ValueError):
            validated_form({**form, "day": "2025-02-29"}, row)

    def test_invalid_filters_are_rejected_before_any_query(self):
        for raw in [{"month": "2026-13"}, {"category": "없음"}, {"state": "other"}]:
            with self.subTest(raw=raw), self.assertRaises(InvalidFilters):
                read_filters(raw)
        self.assertEqual(read_filters({"q": " 문구점 "})["q"], "문구점")
