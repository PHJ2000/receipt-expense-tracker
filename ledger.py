import csv
import hashlib
import io
import re
from collections import Counter, defaultdict
from datetime import date

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

HEADERS = ("가맹점", "거래일", "금액(원)", "승인번호")


def parse_ledger(content):
    reader = csv.DictReader(
        io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True
    )
    headers = reader.fieldnames or []
    if not set(HEADERS[:3]).issubset(headers) or len(headers) != len(set(headers)):
        raise ValueError("필수 열: 가맹점, 거래일, 금액(원). 선택 열: 승인번호.")
    rows = []
    for row in reader:
        if len(rows) >= 5000:
            raise ValueError(
                "한 번에 5,000행까지 대조할 수 있습니다. 대장을 나눠 주세요."
            )
        merchant, day, amount, approval = [(row.get(k) or "").strip() for k in HEADERS]
        try:
            day = date.fromisoformat(day).isoformat()
            if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", amount):
                raise ValueError
            amount = int(amount.replace(",", ""))
            if None in row or not (
                0 < amount < 10**12 and 0 < len(merchant) <= 120 and len(approval) <= 30
            ):
                raise ValueError
        except ValueError:
            raise ValueError(
                f"{reader.line_num}행의 가맹점·날짜·금액·승인번호를 확인하세요."
            ) from None
        rows.append((merchant, day, amount, approval))
    if not rows:
        raise ValueError("거래 행이 없습니다.")
    return rows


def reconcile(con, book):
    rows = [
        dict(r)
        for r in con.execute(
            "SELECT * FROM ledger_rows WHERE book=? ORDER BY seq", (book,)
        )
    ]
    if not rows:
        abort(404)
    groups = defaultdict(list)
    for r in con.execute(
        "SELECT id, merchant, day, CAST(amount AS INTEGER) AS amount, approval FROM receipts WHERE confirmed=1"
    ):
        groups[(r["day"], r["merchant"].strip().casefold())].append(dict(r))
    used = {r["chosen"] for r in rows if r["chosen"] is not None}
    comparisons = 0
    for r in rows:
        group = groups[r["day"], r["merchant"].casefold()]
        comparisons += len(group)
        if comparisons > 50000:
            abort(422, "같은 날 동일 가맹점의 거래가 많습니다. 대장을 나눠 주세요.")
        r["options"] = [
            x
            for x in group
            if not (
                r["approval"]
                and x["approval"]
                and r["approval"].upper() != x["approval"].upper()
            )
        ]
        r["match"] = next((x for x in group if x["id"] == r["chosen"]), None)
    # An approval match takes precedence over another row's amount-only match.
    for check_approval in (True, False):
        edges = {}
        for r in rows:
            if r["match"]:
                continue
            options = [x for x in r["options"] if x["id"] not in used]
            if check_approval:
                options = [
                    x
                    for x in options
                    if r["approval"] and x["approval"].upper() == r["approval"].upper()
                ]
            else:
                options = [x for x in options if x["amount"] == r["amount"]]
            edges[r["seq"]] = options
        counts = Counter(x["id"] for options in edges.values() for x in options)
        for r in rows:
            options = edges.get(r["seq"], [])
            if len(options) == 1 and counts[options[0]["id"]] == 1:
                r["match"] = options[0]
                used.add(options[0]["id"])
    for r in rows:
        r["options"] = [x for x in r["options"] if x["id"] not in used]
        if r["match"]:
            r["status"] = (
                "일치" if r["amount"] == r["match"]["amount"] else "금액 불일치"
            )
        elif not r["options"]:
            r["status"] = "증빙 누락"
        elif len(r["options"]) == 1 and r["options"][0]["amount"] != r["amount"]:
            r["status"] = "금액 차이 후보"
        else:
            r["status"] = "수동 확인"
    return rows


def ledger_routes(db):
    bp = Blueprint("ledger", __name__)

    @bp.route("/ledger", methods=["GET", "POST"])
    def upload():
        with db() as con:
            if request.method == "POST":
                file = request.files.get("ledger")
                if file:
                    content = file.read()
                    try:
                        rows = parse_ledger(content)
                    except UnicodeDecodeError:
                        flash("대장을 UTF-8 CSV로 다시 저장해 주세요.")
                    except (ValueError, csv.Error) as error:
                        flash(str(error))
                    else:
                        book = hashlib.sha256(content).hexdigest()
                        con.executemany(
                            "INSERT OR IGNORE INTO ledger_rows VALUES(?,?,?,?,?,?,NULL)",
                            ((book, i, *row) for i, row in enumerate(rows, 1)),
                        )
                        return redirect(url_for(".show", book=book))
                else:
                    flash("CSV 파일을 선택하세요.")
            books = con.execute(
                "SELECT book,count(*) AS n,min(day) AS start,max(day) AS end FROM ledger_rows GROUP BY book ORDER BY max(rowid) DESC"
            ).fetchall()
        return render_template("ledger.html", books=books)

    @bp.get("/ledger/<book>")
    def show(book):
        with db() as con:
            rows = reconcile(con, book)
        return render_template(
            "reconciliation.html",
            book=book,
            rows=rows,
            counts=Counter(r["status"] for r in rows),
        )

    @bp.post("/ledger/<book>/<int:seq>")
    def choose(book, seq):
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            row = next((r for r in reconcile(con, book) if r["seq"] == seq), None)
            if row is None:
                abort(404)
            rid = request.form.get("receipt", type=int)
            if rid == 0 and row["chosen"]:
                con.execute(
                    "UPDATE ledger_rows SET chosen=NULL WHERE book=? AND seq=?",
                    (book, seq),
                )
            elif rid in {x["id"] for x in row["options"]} and not row["match"]:
                con.execute(
                    "UPDATE ledger_rows SET chosen=? WHERE book=? AND seq=?",
                    (rid, book, seq),
                )
            else:
                flash("후보 상태가 변경되었습니다. 새 목록을 확인하세요.")
        return redirect(url_for(".show", book=book))

    @bp.get("/ledger/<book>/result.csv")
    def download(book):
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                *HEADERS,
                "대조결과",
                "연결된 영수증",
                "영수증 금액(원)",
                "금액차이(영수증-대장)",
            ]
        )
        with db() as con:
            for row in reconcile(con, book):
                match = row["match"]
                fields = [
                    row["merchant"],
                    row["day"],
                    row["amount"],
                    row["approval"],
                    row["status"],
                    match["id"] if match else "",
                    match["amount"] if match else "",
                    match["amount"] - row["amount"] if match else "",
                ]
                writer.writerow(
                    [
                        "'" + v
                        if isinstance(v, str)
                        and v.lstrip().startswith(("=", "+", "-", "@"))
                        else v
                        for v in fields
                    ]
                )
        return Response(
            output.getvalue().encode("utf-8-sig"),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=reconciliation.csv"},
        )

    return bp
