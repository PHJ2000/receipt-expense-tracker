"""Receipt input, search and CSV rules shared by the web and import paths."""

import re
from datetime import date
from unicodedata import normalize

from recognition import FIELDS, money_text

CATEGORIES = (
    "미분류",
    "식비",
    "교통",
    "숙박",
    "사무용품",
    "통신",
    "도서·교육",
    "회의·행사",
    "온라인 서비스",
    "기타",
)
DETAILS = ("category", "project", "purpose")
LABELS = (*FIELDS, *DETAILS)


def key(text):
    return " ".join(normalize("NFKC", text).casefold().split())


def quote_cell(value):
    if isinstance(value, str) and (
        value[:1] in ("\t", "\n", "\r")
        or normalize("NFKC", value)
        .lstrip(" \r\t\n\ufeff\u200b")
        .startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def validated_form(form, row=None):
    values = {k: normalize("NFC", form.get(k, "").strip()) for k in FIELDS}
    if values["approval"] and not re.fullmatch(
        r"[0-9A-Za-z-]{1,30}", values["approval"]
    ):
        raise ValueError("승인번호에는 영문, 숫자, 하이픈만 사용할 수 있습니다.")
    if not 1 <= len(values["merchant"]) <= 120 or any(
        ord(c) < 32 for c in values["merchant"]
    ):
        raise ValueError("가맹점명은 1~120자로 입력해 주세요.")
    values["amount"] = money_text(values["amount"])
    try:
        if date.fromisoformat(values["day"]).isoformat() != values["day"]:
            raise ValueError
    except ValueError:
        raise ValueError("거래일을 연도, 월, 일 순서로 확인해 주세요.") from None
    for k, length, label in (
        ("category", 30, "분류"),
        ("project", 60, "프로젝트"),
        ("purpose", 250, "용도"),
    ):
        v = normalize("NFC", form.get(k, row[k] if row else "").strip())
        if len(v) > length or any(ord(c) < 32 for c in v):
            raise ValueError(f"{label} 항목을 한 줄로 {length}자 이내로 작성해 주세요.")
        values[k] = v
    if values["category"] not in CATEGORIES:
        raise ValueError("분류를 목록에서 선택해 주세요.")
    return values


class InvalidFilters(ValueError):
    """Untrusted filters are rejected before they reach the database."""


def read_filters(params):
    month = params.get("month", "").strip()
    q = params.get("q", "").strip()
    state = params.get("state", "")
    category = params.get("category", "")
    project = params.get("project", "")
    if (
        state not in ("", "open", "done", "archive")
        or len(q) > 100
        or len(project) > 60
        or (category and category not in CATEGORIES)
    ):
        raise InvalidFilters
    if month and not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
        raise InvalidFilters
    return {
        "month": month,
        "q": q,
        "state": state,
        "category": category,
        "project": project,
    }
