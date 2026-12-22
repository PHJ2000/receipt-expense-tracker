"""Parse card statements and expense ledgers without accepting executable spreadsheet cells."""

from __future__ import annotations

import csv
import io
import math
import os
import re
import zipfile
from datetime import date, datetime

from recognition import clean, money_text
from receipt_fields import key

HEADERS = ("가맹점", "거래일", "금액(원)", "승인번호")
COLUMNS = ("merchant", "day", "amount", "approval")
ALIASES = {
    "merchant": (
        "가맹점",
        "가맹점명",
        "사용처",
        "거래처",
        "상호",
        "상호명",
        "이용가맹점",
        "가맹점(명)",
        "merchant",
        "store",
    ),
    "day": (
        "거래일",
        "거래일자",
        "이용일",
        "이용일자",
        "사용일",
        "사용일자",
        "승인일",
        "승인일자",
        "결제일",
        "일자",
        "date",
    ),
    "amount": (
        "금액(원)",
        "금액",
        "결제금액",
        "이용금액",
        "청구금액",
        "승인금액",
        "사용금액",
        "지출금액",
        "합계",
        "amount",
        "amount(krw)",
    ),
    "approval": (
        "승인번호",
        "카드승인번호",
        "승인no",
        "승인코드",
        "auth",
        "approval",
        "approvalcode",
    ),
}
MAX_ROWS = 5000
MAX_COLS = 64
MAX_ARCHIVE = 32 * 1024**2


def canonical(value):
    return key(str(value or "")).replace(" ", "").replace(".", "")


def columns(first, mapping):
    labels = list(map(canonical, first))
    selected = []
    for name, label in zip(COLUMNS, HEADERS):
        requested = canonical(mapping.get(name))
        if name == "approval" and requested == "-":
            selected.append(None)
            continue
        names = {requested} if requested else set(ALIASES[name])
        found = [i for i, h in enumerate(labels) if h in names]
        if not found and not requested and name == "approval":
            selected.append(None)
            continue
        if len(found) != 1 or found[0] in selected:
            raise ValueError(
                f"‘{label}’에 해당하는 열을 하나만 선택하세요. 첫 줄의 열 이름을 직접 지정할 수 있습니다."
            )
        selected.append(found[0])
    return selected


def date_text(v):
    if isinstance(v, datetime):
        v = v.date()
    if isinstance(v, date):
        return v.isoformat()
    match = re.fullmatch(
        r"([0-9]{4})([-./]?)([0-9]{2})\2([0-9]{2})(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?",
        clean(str(v).strip()),
    )
    if not match:
        raise ValueError
    y, _, m, d = match.groups()
    return date(int(y), int(m), int(d)).isoformat()


def string(value):
    if value is None:
        return ""
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_rows(source, mapping):
    first = next(source, [])
    if len(first) > MAX_COLS:
        raise ValueError("대장에 64개 이하의 열을 사용하세요.")
    selected = columns(first, mapping)
    data = []
    for seq, record in enumerate(source, 2):
        if seq > MAX_ROWS + 1:
            raise ValueError(
                "한 번에 5,000행까지 대조할 수 있습니다. 대장을 나눠 주세요."
            )
        if not any(string(v) for v in record):
            continue
        try:
            if len(record) > len(first):
                raise ValueError
            values = [
                record[i] if i is not None and i < len(record) else None
                for i in selected
            ]
            merchant, _, amount, approval = map(string, values)
            day = date_text(values[1])
            amount = int(money_text(clean(amount).removesuffix("원").strip()))
            if not 1 <= len(merchant) <= 120 or any(ord(c) < 32 for c in merchant):
                raise ValueError
            if approval and not re.fullmatch("[A-Za-z0-9-]{1,30}", approval):
                raise ValueError
        except ValueError:
            raise ValueError(
                f"{seq}행의 가맹점·날짜·금액·승인번호를 확인하세요. 양수 원화 거래만 올릴 수 있습니다."
            ) from None
        data.append((merchant, day, amount, approval))
    if not data:
        raise ValueError("거래 행이 없습니다.")
    return data


def excel_rows(content):
    # Limit the actual expansion and ignore external links. Do not execute macros
    # or use cached formula results as evidence.
    os.environ["OPENPYXL_LXML"] = "False"
    import defusedxml.ElementTree as xml
    import openpyxl

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            members = archive.infolist()
            if len(members) > 300 or sum(v.file_size for v in members) > MAX_ARCHIVE:
                raise ValueError
            if len({x.filename for x in members}) != len(members) or any(
                v.filename.lower().endswith(".bin") for v in members
            ):
                raise ValueError
            sheets = [
                v
                for v in members
                if v.filename.startswith("xl/worksheets/")
                and v.filename.endswith(".xml")
            ]
            if len(sheets) != 1:
                raise ValueError
            with archive.open(sheets[0]) as f:
                last_row = 0
                last_col = 0
                for _, element in xml.iterparse(f):
                    if element.tag.endswith("}row"):
                        n = int(element.get("r", last_row + 1))
                        if not last_row < n <= MAX_ROWS + 1:
                            raise ValueError
                        last_row = n
                        last_col = 0
                    if element.tag.endswith("}c"):
                        ref = element.get("r", "")
                        col = re.match(r"([A-Z]+)", ref)
                        n = (
                            openpyxl.utils.column_index_from_string(col[1])
                            if col
                            else last_col + 1
                        )
                        if not last_col < n <= MAX_COLS:
                            raise ValueError
                        last_col = n
                    element.clear()
            expected_path = sheets[0].filename
        workbook = openpyxl.load_workbook(
            io.BytesIO(content), read_only=True, data_only=False, keep_links=False
        )
    except Exception as error:
        raise ValueError(
            "XLSX를 열 수 없습니다. 값만 남긴 한 시트에 최대 5,000행·64열, 압축 해제 후 32MiB 이하로 저장하세요."
        ) from error
    try:
        sheets = [s for s in workbook.worksheets if s.sheet_state == "visible"]
        if (
            len(sheets) != 1
            or len(workbook.worksheets) != 1
            or sheets[0]._worksheet_path != expected_path
        ):
            raise ValueError("대상 시트 한 개로 새 XLSX 파일을 저장하세요.")
        sheet = sheets[0]
        sheet.reset_dimensions()
        try:
            for seq, row in enumerate(sheet.iter_rows(), 1):
                if seq > MAX_ROWS + 1:
                    if any(v.value is not None for v in row):
                        raise ValueError("한 번에 5,000행까지 대조할 수 있습니다.")
                    break
                result = []
                for cell in row:
                    if cell.data_type in {"f", "e"}:
                        raise ValueError(
                            f"{seq}행에 수식 또는 오류가 있습니다. 값만 붙여넣은 파일로 준비하세요."
                        )
                    v = cell.value
                    if (
                        isinstance(v, int)
                        and not isinstance(v, bool)
                        and re.fullmatch(r"0{2,30}", cell.number_format or "")
                    ):
                        v = str(v).zfill(len(cell.number_format))
                    result.append(v)
                while result and result[-1] is None:
                    result.pop()
                yield result
        except ValueError:
            raise
        except Exception as error:
            raise ValueError("시트의 날짜와 셀 서식을 확인하세요.") from error
    finally:
        workbook.close()


def parse_ledger(content, mapping=None):
    if len(content) > 10 * 1024 * 1024:
        raise ValueError("지출대장은 10MiB 이하로 준비해 주세요.")
    if content.startswith(b"PK"):
        data = excel_rows(content)
        try:
            return parse_rows(data, mapping or {})
        finally:
            data.close()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp949")
    if "\x00" in text:
        raise ValueError("CSV는 UTF-8 또는 CP949로 다시 저장하세요.")
    return parse_rows(
        csv.reader(io.StringIO(text, newline=""), strict=True), mapping or {}
    )
