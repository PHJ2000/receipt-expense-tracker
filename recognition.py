"""Offline KRW receipt suggestions. Keep the line behind each suggestion for review."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

FIELDS = ("merchant", "day", "amount", "approval")
NAMES = {
    "merchant": "가맹점",
    "day": "거래일",
    "amount": "결제 금액",
    "approval": "승인번호",
}
_WHEN = re.compile(
    r"(?<!\d)((?:19|20)\d{2})\s*[./년-]\s*(\d{1,2})\s*[./월-]\s*(\d{1,2})(?!\d)"
)
_SHOP = re.compile(
    r"^(?:상\s*호(?:\s*명)?|가\s*맹\s*점(?:\s*명)?|업\s*체\s*명|매\s*장(?:\s*명)?|"
    r"판매자|merchant(?:\s*name)?|store(?:\s*name)?)\s*(?:[:=]\s*|\s+)(.+)$",
    re.IGNORECASE,
)
_APPROVAL = re.compile(
    r"(?:카드)?승인(?:번호|코드|no\.?)|(?:auth(?:ori[sz]ation)?|approval)(?:number|code|no\.?|#)",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})")
_AMOUNTS = (
    (
        3,
        r"(?:최종|실제|실|총)?(?:결제금액|결제액|청구금액|승인금액|받을금액|받을돈)|grandtotal|paidamount|amountpaid|totalpaid",
    ),
    (
        2,
        r"(?:카드|신용카드|현금)(?:결제|승인)(?:금액|액)?|총금액|합계금액|결제합계|매출금액|판매합계|총합계|amountdue",
    ),
    (1, r"합계|총액|총계|total(?:amount)?|sum"),
)
_STRIP = re.compile(r"^[\s·•*=_#<>|【】\[\]():.※☆★-]+|[\s·•*_#<>|【】\[\]():.※☆★]+$")
_MONEY = re.compile(
    r"(?:KRW|[₩￦])?([\d,]+)(?:원|KRW|[₩￦])?(?:\(?VAT포함\)?)?", re.IGNORECASE
)
_FLAGS = re.compile(
    r"거래취소|승인취소|매출취소|취소거래|반품영수증|환불금액|REFUNDED|VOIDED",
    re.IGNORECASE,
)
_FOREIGN = re.compile(r"\b(?:USD|JPY|EUR|CNY|GBP|AUD|SGD|CAD)\b|[$€¥£]", re.IGNORECASE)


def clean(value):
    return (
        unicodedata.normalize("NFKC", value).replace("\u200b", "").replace("\ufeff", "")
    )


def money_text(value):
    if not _NUMBER.fullmatch(value):
        raise ValueError("금액은 원 단위 숫자로 최대 12자리까지 입력해 주세요.")
    number = int(value.replace(",", ""))
    if number <= 0:
        raise ValueError("금액은 0원보다 커야 합니다.")
    return str(number)


def _total(line, following):
    for score, label in _AMOUNTS:
        match = re.fullmatch(rf"(?:\d+\.)?(?:{label})[:=·*]*(.*)", line, re.IGNORECASE)
        if not match:
            continue
        rest = match[1] or following
        found = _MONEY.fullmatch(rest)
        if found:
            try:
                return score, money_text(found[1]), not match[1]
            except ValueError:
                pass
    return None


def suggestions(text):
    """Do not pick the largest number or silently guess between equal labels."""
    lines = [clean(v).strip()[:500] for v in text[:40000].splitlines() if v.strip()][
        :400
    ]
    compact = [re.sub(r"\s+", "", _STRIP.sub("", line)) for line in lines]
    options = {k: {} for k in FIELDS}
    warnings = []

    def offer(key, score, value, line):
        if value and score > options[key].get(value, {}).get("score", 0):
            options[key][value] = {"score": score, "value": value, "source": line[:150]}

    for i, raw in enumerate(lines):
        line = compact[i]
        following = compact[i + 1] if i + 1 < len(lines) else ""
        shop = _SHOP.match(_STRIP.sub("", raw))
        if shop:
            value = re.split(
                r"\s+(?:대표자?|사업자번호|사업자등록번호|TEL)\s*[: ]",
                shop[1],
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip()
            if 1 <= len(value) <= 120 and not re.fullmatch(r"[\d-]+", value):
                offer("merchant", 2, value, raw)
        if not re.search(
            r"유효|만료|발행일|재출력|적립기한|사용기한|교환|expiry|validuntil",
            line,
            re.IGNORECASE,
        ):
            for result in _WHEN.finditer(raw):
                try:
                    day = date(*map(int, result.groups())).isoformat()
                except ValueError:
                    continue
                score = (
                    2
                    if re.search(
                        r"승인일|결제일|거래일|매출일|판매일|transactiondate|date:",
                        line,
                        re.IGNORECASE,
                    )
                    else 1
                )
                offer("day", score, day, raw)
        approval = _APPROVAL.search(line)
        if approval:
            value = line[approval.end() :].lstrip(":=#")
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{3,29}", value) and re.search(
                "[0-9]", value
            ):
                offer("approval", 2, value, raw)
        total = _total(line, following)
        if total:
            score, value, split = total
            if split and re.match(r"^\s*[-−]", lines[i + 1]):
                continue
            offer("amount", score, value, raw + (" · " + lines[i + 1] if split else ""))

    values = {}
    ordered = {}
    for key in FIELDS:
        candidates = sorted(options[key].values(), key=lambda item: -item["score"])
        ordered[key] = candidates[:8]
        ambiguous = (
            len(candidates) > 1 and candidates[0]["score"] == candidates[1]["score"]
        )
        values[key] = candidates[0]["value"] if candidates and not ambiguous else ""
        if ambiguous:
            warnings.append(f"{NAMES[key]} 후보가 여러 개입니다. 원본에서 확인하세요.")
        elif key == "amount" and len(candidates) > 1:
            warnings.append("합계와 결제 금액이 다릅니다. 실제 결제 금액을 확인하세요.")
    if any(_FLAGS.search(line) for line in compact):
        warnings.append("취소·반품 표시가 있습니다. 이 장부는 양수 지출만 집계합니다.")
        values["amount"] = ""
    if _FOREIGN.search(clean(text)):
        warnings.append("외화 표시가 있습니다. 원화로 결제한 건인지 확인하세요.")
        values["amount"] = ""
    return {"values": values, "candidates": ordered, "warnings": warnings}


def extract(text):
    data = suggestions(text)["values"]
    return tuple(data[key] for key in FIELDS)
