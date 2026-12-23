"""Reports are always rebuilt from confirmed, active records in one SQLite read transaction."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import tempfile
from collections import defaultdict
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import xlsxwriter
from flask import Blueprint, abort, render_template, request, send_file

from downloads import csv_attachment
from receipt_fields import quote_cell, read_filters
from workspace import confirmed, projects

LIMIT = 50000
MAX_IMAGES = 250
MAX_BYTES = 256 * 1024**2
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def group(rows, field):
    grouped = defaultdict(lambda: [0, 0])
    for item in rows:
        label = item["day"][:7] if field == "month" else item[field] or "지정 안 함"
        current = grouped[label]
        current[0] += 1
        current[1] += item["amount"]
    total = sum(item["amount"] for item in rows)
    parts = [
        {
            "label": name,
            "n": n,
            "amount": amount,
            "share": amount / total if total else 0,
        }
        for name, (n, amount) in grouped.items()
    ]
    return sorted(
        parts,
        key=lambda d: d["label"] if field == "month" else (-d["amount"], d["label"]),
    )


def report_rows(con, filters):
    if filters["state"] not in ("", "done"):
        abort(400)
    rows = confirmed(con, filters).fetchmany(LIMIT + 1)
    if len(rows) > LIMIT:
        abort(
            422, "보고서는 확정 50,000건까지 만듭니다. 기간이나 프로젝트를 좁혀 주세요."
        )
    return rows


def statement(con):
    filters = read_filters(request.args)
    rows = report_rows(con, filters)
    summary = {
        "categories": group(rows, "category"),
        "months": group(rows, "month"),
        "teams": group(rows, "project"),
    }
    digest = hashlib.sha256()
    for r in rows:
        digest.update(json.dumps(tuple(r), ensure_ascii=False).encode())
        digest.update(b"\n")
    return {
        "fingerprint": digest.hexdigest(),
        "rows": rows,
        "total": sum(r["amount"] for r in rows),
        "n": len(rows),
        "first": rows[0]["day"] if rows else "",
        "last": rows[-1]["day"] if rows else "",
        "filters": filters,
        "summary": summary,
    }


def sheet_bytes(report, private=False, images=False):
    output = io.BytesIO()
    wb = xlsxwriter.Workbook(
        output,
        {
            "strings_to_formulas": False,
            "strings_to_urls": False,
            "constant_memory": True,
        },
    )
    wb.set_properties({"title": "정산 노트 · 지출 보고서", "author": "정산 노트"})
    cover = wb.add_worksheet("지출 요약")
    table = wb.add_worksheet("영수증 목록")

    def fmt(**props):
        return wb.add_format(
            {
                "font_name": "맑은 고딕",
                "font_size": 10,
                "font_color": "#183835",
                "valign": "vcenter",
                **props,
            }
        )

    heading = fmt(
        font_size=17, bold=True, bg_color="#104C44", font_color="#FFFFFF", indent=1
    )
    small = fmt(font_color="#406963", bg_color="#E6F2EE", indent=1)
    head = fmt(bold=True, bg_color="#C9E6DB", font_color="#133E36", align="center")
    cells = []
    for bg in ["#FFFFFF", "#F0F7F4"]:
        cells.append(
            {
                "text": fmt(bg_color=bg, indent=1),
                "num": fmt(bg_color=bg, num_format="#,##0", align="right", indent=1),
                "central": fmt(bg_color=bg, align="center"),
                "note": fmt(bg_color=bg, text_wrap=True, indent=1),
                "share": fmt(bg_color=bg, num_format="0.0%", align="right", indent=1),
            }
        )

    def banner(sheet, end, title, second):
        sheet.hide_gridlines(2)
        sheet.set_paper(9)
        sheet.set_margins(0.35, 0.35, 0.58, 0.52)
        sheet.set_footer("&L정산 노트  /  확정한 지출만 포함&R&P / &N")
        sheet.fit_to_pages(1, 0)
        sheet.set_row(0, 43)
        sheet.merge_range(0, 0, 0, end, title, heading)
        sheet.set_row(1, 30)
        sheet.merge_range(1, 0, 1, end, second, small)

    period = report["first"] + " ~ " + report["last"]
    totals = f"{report['n']:,}건    ·    {report['total']:,}원"
    banner(cover, 3, "정산 노트    지출 보고서", f"{period}      /      {totals}")
    cover.set_column("A:A", 42)
    cover.set_column("B:B", 11)
    cover.set_column("C:C", 25)
    cover.set_column("D:D", 15)
    cover.freeze_panes(2, 0)
    cover.repeat_rows(0, 1)
    cursor = 3
    for target, label in [
        ("categories", "분류"),
        ("teams", "프로젝트"),
        ("months", "거래 월"),
    ]:
        cover.set_row(cursor, 26)
        cover.write_row(cursor, 0, [label, "건수", "합계 (원)", "비중"], head)
        for i, item in enumerate(report["summary"][target]):
            cursor += 1
            style = cells[i % 2]
            cover.set_row(cursor, 38 if len(item["label"]) > 19 else 23)
            cover.write_string(cursor, 0, item["label"], style["note"])
            cover.write_number(cursor, 1, item["n"], style["num"])
            write_amount(cover, cursor, 2, item["amount"], style)
            cover.write_number(cursor, 3, item["share"], style["share"])
        cursor += 2

    headers = ["번호", "거래일", "가맹점", "분류", "프로젝트", "결제 금액 (원)"]
    widths = [11, 15, 29, 17, 23, 22]
    if private:
        headers += ["승인번호", "용도"]
        widths += [20, 40]
    if images:
        headers.append("사진 파일")
        widths.append(27)
    end = len(headers) - 1
    banner(
        table,
        end,
        "영수증 목록",
        f"{totals}     /     "
        + ("승인번호·용도 포함" if private else "승인번호·용도 제외"),
    )
    table.set_landscape()
    table.freeze_panes(4, 2)
    table.repeat_rows(0, 3)
    for n, width in enumerate(widths):
        table.set_column(n, n, width)
    table.set_row(3, 28)
    table.write_row(3, 0, headers, head)
    for i, r in enumerate(report["rows"]):
        style = cells[i % 2]
        line = i + 4
        lines = max(
            1,
            (len(r["merchant"]) + 11) // 12,
            (len(r["project"]) + 9) // 10,
            (len(r["purpose"]) + 16) // 17 if private else 1,
        )
        table.set_row(line, max(24, lines * 18))
        table.write_string(line, 0, str(r["id"]), style["central"])
        table.write_string(line, 1, r["day"], style["central"])
        for x, k in enumerate(("merchant", "category", "project"), 2):
            table.write_string(line, x, r[k], style["note"])
        write_amount(table, line, 5, r["amount"], style)
        if private:
            table.write_string(line, 6, r["approval"], style["text"])
            table.write_string(line, 7, r["purpose"], style["note"])
        if images:
            table.write_string(line, end, image_name(r), style["text"])
    table.autofilter(3, 0, len(report["rows"]) + 3, end)
    wb.close()
    return output.getvalue()


def write_amount(sheet, row, column, amount, style):
    if amount > 999_999_999_999_999:
        sheet.write_string(row, column, str(amount), style["text"])
    else:
        sheet.write_number(row, column, amount, style["num"])


def image_name(row):
    return f"images/{row['id']:07d}.jpg"


def packet(con, report, private):
    if report["n"] > MAX_IMAGES:
        abort(
            422,
            "증빙 ZIP은 한 번에 250장까지 가능합니다. 월·분류·프로젝트로 범위를 좁혀 주세요.",
        )
    output = tempfile.SpooledTemporaryFile(max_size=6 * 1024**2, mode="w+b")  # noqa: SIM115 - the response owns the stream on success
    manifest = {}
    size = 0
    try:
        with ZipFile(output, "w") as bundle:

            def add(name, data, method=ZIP_DEFLATED):
                manifest[name] = hashlib.sha256(data).hexdigest()
                bundle.writestr(name, data, compress_type=method)

            add("receipts.xlsx", sheet_bytes(report, private, images=True))
            for r in report["rows"]:
                data = con.execute(
                    "select image from receipts where id=?", (r["id"],)
                ).fetchone()[0]
                size += len(data)
                if size > MAX_BYTES:
                    abort(
                        422, "사진 용량이 256MiB를 넘습니다. 조회 범위를 좁혀 주세요."
                    )
                add(image_name(r), data, ZIP_STORED)
            add(
                "report.json",
                json.dumps(
                    {
                        "version": 1,
                        "first": report["first"],
                        "last": report["last"],
                        "count": report["n"],
                        "total_krw": report["total"],
                        "approval_and_purpose": private,
                        "images": "JPEG previews",
                    },
                    ensure_ascii=False,
                    indent=2,
                ).encode(),
            )
            bundle.writestr(
                "SHA256SUMS.txt", "".join(f"{v}  {k}\n" for k, v in manifest.items())
            )
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise


def previous_month(month):
    if not month or month < "0001-02":
        return None
    year, number = map(int, month.split("-"))
    return f"{year - 1:04d}-12" if number == 1 else f"{year:04d}-{number - 1:02d}"


def compare_months(con, filters):
    month = filters["month"]
    previous = previous_month(month)
    if not previous:
        abort(400, "비교할 거래 월을 선택해 주세요.")

    def totals(period):
        rows = report_rows(con, dict(filters, month=period))
        return {g["label"]: g for g in group(rows, "category")}

    before, now = totals(previous), totals(month)
    items = []
    for label in before.keys() | now.keys():
        a, b = before.get(label, {}), now.get(label, {})
        amounts = a.get("amount", 0), b.get("amount", 0)
        items.append(
            {
                "label": label,
                "before": amounts[0],
                "now": amounts[1],
                "before_n": a.get("n", 0),
                "now_n": b.get("n", 0),
                "change": amounts[1] - amounts[0],
            }
        )
    items.sort(key=lambda item: (-abs(item["change"]), item["label"]))
    total = {
        key: sum(row[key] for row in items)
        for key in ("before", "now", "change", "before_n", "now_n")
    }
    content = json.dumps([month, items], sort_keys=True).encode()
    return {
        "previous": previous,
        "month": month,
        "items": items,
        "total": total,
        "fingerprint": hashlib.sha256(content).hexdigest(),
    }


def monthly_csv(data):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "분류",
            "전월",
            "전월 건수",
            "전월 금액(원)",
            "선택 월",
            "선택 월 건수",
            "선택 월 금액(원)",
            "증감(원)",
        ]
    )
    for row in [*data["items"], dict(data["total"], label="합계")]:
        writer.writerow(
            [
                quote_cell(row["label"]),
                data["previous"],
                row["before_n"],
                row["before"],
                data["month"],
                row["now_n"],
                row["now"],
                row["change"],
            ]
        )
    return csv_attachment(out, "monthly-change-" + data["month"])


def report_routes(db):
    bp = Blueprint("statements", __name__)

    @bp.get("/report")
    def summary():
        with db() as con:
            con.execute("BEGIN")
            report = statement(con)
            teams = projects(con)
        page_size = 40
        pages = max(1, (report["n"] + page_size - 1) // page_size)
        page = max(1, min(pages, request.args.get("page", 1, type=int)))
        if request.args.get("print") == "1":
            if report["n"] > 500:
                abort(
                    422,
                    "인쇄용 내역은 500건까지 열 수 있습니다. 엑셀을 받거나 범위를 좁혀 주세요.",
                )
            return render_template("print.html", **report)
        report["rows"] = report["rows"][(page - 1) * page_size : page * page_size]
        return render_template(
            "report.html",
            **report,
            projects=teams,
            page=page,
            pages=pages,
            comparison_month=report["filters"]["month"] or report["last"][:7],
        )

    @bp.route("/report/compare", methods=["GET", "POST"])
    def compare():
        filters = read_filters(request.args)
        with db() as con:
            con.execute("BEGIN")
            data = compare_months(con, filters)
        if request.method == "POST":
            if request.form.get("fingerprint") != data["fingerprint"]:
                abort(
                    409,
                    "두 달의 지출 집계가 바뀌었습니다. 다시 조회한 뒤 저장해 주세요.",
                )
            return monthly_csv(data)
        return render_template("month_compare.html", filters=filters, **data)

    @bp.post("/report/download")
    def download():
        mode = request.form.get("format")
        private = request.form.get("private") == "1"
        if mode not in {"xlsx", "zip"}:
            abort(400)
        with db() as con:
            con.execute("BEGIN")
            report = statement(con)
            if (
                request.form.get("fingerprint", report["fingerprint"])
                != report["fingerprint"]
            ):
                return render_template(
                    "problem.html",
                    message="조회한 내역이 바뀌었습니다. 확인 후 다시 내려받으세요.",
                ), 409
            if not report["n"]:
                abort(422, "저장할 확정 내역이 없습니다.")
            if mode == "zip":
                if request.form.get("images") != "1":
                    abort(
                        422,
                        "사진에 개인정보가 포함될 수 있습니다. 포함 여부를 확인하세요.",
                    )
                data = packet(con, report, private)
            else:
                data = io.BytesIO(sheet_bytes(report, private))
            period = f"{report['first']}_{report['last']}"
        return send_file(
            data,
            mimetype=XLSX if mode == "xlsx" else "application/zip",
            as_attachment=True,
            download_name=f"receipts_{period}.{mode}",
            conditional=False,
        )

    return bp
