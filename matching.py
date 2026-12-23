"""Deterministic ledger rules. No SQL, OCR or HTTP state is required."""

import hashlib
import json
from collections import defaultdict

from receipt_fields import key

MAX_OPTIONS = 15


class Buckets:
    def __init__(self, rows):
        self.all = defaultdict(list)
        self.by_code = defaultdict(list)
        self._signatures = {}
        for row in rows:
            group = (row["day"], key(row["merchant"]))
            code = row["approval"].upper()
            for amount in (None, row["amount"]):
                self.all[group, amount].append(row)
                self.by_code[group, amount, code].append(row)

    def find(self, row, match):
        group = (row["day"], key(row["merchant"]))
        code = row["approval"].upper()
        if match == "승인번호":
            return (self.by_code.get((group, None, code), ()),) if code else ()
        amount = row["amount"] if match == "금액" else None
        if not code:
            return (self.all.get((group, amount), ()),)
        return (
            self.by_code.get((group, amount, code), ()),
            self.by_code.get((group, amount, ""), ()),
        )

    def signature(self, groups):
        # The lists belong to this immutable index. Compute each list once
        # even when thousands of entries have the same merchant or code.
        parts = []
        for group in groups:
            if not group:
                continue
            token = id(group)
            if token not in self._signatures:
                self._signatures[token] = _digest(
                    [receipt_proof(r) for r in sorted(group, key=lambda x: x["id"])]
                )
            parts.append(self._signatures[token])
        return _digest(parts) if parts else None

    def has_merchant(self, row):
        return ((row["day"], key(row["merchant"])), None) in self.all

    def unique(self, row, match):
        lists = self.find(row, match)
        if sum(map(len, lists)) == 1:
            return next(items[0] for items in lists if items)
        return None


def compatible(a, b):
    return (
        a["day"] == b["day"]
        and key(a["merchant"]) == key(b["merchant"])
        and (
            not a["approval"]
            or not b["approval"]
            or a["approval"].upper() == b["approval"].upper()
        )
    )


def approval_key(row):
    return row["day"], key(row["merchant"]), row["approval"].upper()


def match_rows(entries, receipts, focus=None):
    return match_book(entries, receipts, focus)[0]


def match_book(entries, receipts, focus=None):
    """Match ordered ledger entries to active receipts without changing either input.

    A manual link wins, followed by unique approvals and then amounts.
    A focused receipt changes the options shown, never the full result.
    """
    rows = [dict(r) for r in entries]
    items = {r["id"]: dict(r) for r in receipts}
    used = set()
    for r in rows:
        candidate = items.get(r["chosen"])
        valid = candidate and compatible(r, candidate)
        r["match"] = candidate if valid else None
        r["method"] = "직접 연결" if valid else ""
        if valid:
            used.add(candidate["id"])
    conflicts = _match_remaining(rows, items, used)
    _describe(rows, items, used, conflicts, focus)
    return rows, [item for rid, item in items.items() if rid not in used]


def explain_unused(rows, unused):
    """Reuse the forward matcher's compatibility rules, including candidates beyond the screen limit."""
    remaining = Buckets(r for r in rows if not r["match"])
    assigned = Buckets(r for r in rows if r["match"])
    for item in unused:
        count = sum(map(len, remaining.find(item, "후보")))
        if count:
            reason = "연결 후보 있음"
        elif any(assigned.find(item, "후보")):
            reason = "다른 증빙 연결"
        elif remaining.has_merchant(item) or assigned.has_merchant(item):
            reason = "승인번호 다름"
        else:
            reason = "동일 거래처 없음"
        yield {**item, "reason": reason, "candidates": count}


def _match_remaining(rows, items, used):
    # A candidate must be unique on both sides within the same pass.
    conflicts = set()
    for method in ("승인번호", "금액"):
        free = [r for r in rows if not r["match"]]
        left = Buckets(free)
        right = Buckets(x for i, x in items.items() if i not in used)
        for row in free:
            item = right.unique(row, method)
            if method == "승인번호" and row["approval"]:
                matches = right.find(row, method)[0]
                if matches and (not item or left.unique(item, method) is not row):
                    # A repeated approval may refer to a correction. Never break
                    # the tie by amount or lend its receipt to an uncoded row.
                    conflicts.add(approval_key(row))
            if method == "금액" and (
                approval_key(row) in conflicts
                or (item and approval_key(item) in conflicts)
            ):
                continue
            if item and left.unique(item, method) is row:
                row["match"] = item
                row["method"] = method
                used.add(item["id"])
    return conflicts


def _describe(rows, items, used, conflicts, focus):
    open_items = Buckets(x for i, x in items.items() if i not in used)
    for row in rows:
        row["options"] = []
        row["available"] = 0
        if row["match"]:
            row["evidence"] = receipt_proof(row["match"])
            row["status"] = (
                "일치" if row["amount"] == row["match"]["amount"] else "금액 불일치"
            )
            continue
        row["conflict"] = approval_key(row) in conflicts
        candidates = open_items.find(row, "후보")
        count = sum(map(len, candidates))
        row["available"] = count
        row["evidence"] = open_items.signature(candidates)
        if row["conflict"]:
            row["status"] = "수동 확인"
        elif not count:
            row["status"] = "증빙 누락"
        elif count == 1 and open_items.unique(row, "후보")["amount"] != row["amount"]:
            row["status"] = "금액 차이 후보"
        else:
            row["status"] = "수동 확인"
        if focus is not None:
            item = items.get(focus)
            if item and focus not in used and compatible(row, item):
                row["options"] = [item]
        else:
            for group in candidates:
                row["options"].extend(group[: MAX_OPTIONS - len(row["options"])])


def result_state(rows):
    """Only immutable ledger row numbers and the displayed result, never images."""
    return [
        {
            "seq": r["seq"],
            "status": r["status"],
            "method": r["method"],
            "receipt": r["match"]["id"] if r["match"] else None,
            "amount": r["match"]["amount"] if r["match"] else None,
            "available": r["available"],
            "evidence": r["evidence"],
            "conflict": bool(r.get("conflict")),
        }
        for r in rows
    ]


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def receipt_proof(item):
    return _digest(
        {k: item[k] for k in ("id", "day", "merchant", "approval", "amount")}
    )


def result_digest(book, state):
    return _digest([book, state])


def changes_since(old, current):
    """Earlier snapshots know the count, not which candidates were available."""
    fields = {
        "status": "대조 결과",
        "receipt": "연결 영수증",
        "method": "연결 근거",
        "amount": "영수증 금액",
        "available": "후보 수",
        "conflict": "승인번호 중복",
    }
    changes = [name for field, name in fields.items() if old[field] != current[field]]
    if (
        "evidence" in old
        and old["evidence"] != current["evidence"]
        and old["receipt"] == current["receipt"]
        and old["amount"] == current["amount"]
        and old["available"] == current["available"]
    ):
        changes.append(
            "연결 증빙 정보" if current["receipt"] else "후보 구성 또는 정보"
        )
    return changes
