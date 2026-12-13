"""One-to-one reconciliation without enumerating every pair in a busy shop."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict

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

from imports import COLUMNS, HEADERS, parse_ledger
from workspace import ACTIVE, JOINED, key, quote_cell

STATES = ("일치", "금액 불일치", "수동 확인", "금액 차이 후보", "증빙 누락")
PER_PAGE = 32
MAX_OPTIONS = 15


class Buckets:
    def __init__(self, rows):
        self.all = defaultdict(list)
        self.by_code = defaultdict(list)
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


def reconcile(con, book, focus=None):
    rows = [
        dict(r)
        for r in con.execute(
            "SELECT * FROM ledger_rows WHERE book=? ORDER BY seq", (book,)
        )
    ]
    if not rows:
        abort(404)
    items = {
        r["id"]: dict(r)
        for r in con.execute(
            f"""
        SELECT id, merchant, day, CAST(amount AS INTEGER) AS amount, approval FROM {JOINED}
          WHERE confirmed=1 AND {ACTIVE} AND day BETWEEN ? AND ? ORDER BY id""",
            (min(r["day"] for r in rows), max(r["day"] for r in rows)),
        )
    }
    used = set()
    for r in rows:
        candidate = items.get(r["chosen"])
        valid = candidate and compatible(r, candidate)
        r["match"] = candidate if valid else None
        r["method"] = "직접 연결" if valid else ""
        if valid:
            used.add(candidate["id"])
    # A candidate must be unique on both sides within the same pass.
    for method in ("승인번호", "금액"):
        free = [r for r in rows if not r["match"]]
        left = Buckets(free)
        right = Buckets(x for i, x in items.items() if i not in used)
        for row in free:
            item = right.unique(row, method)
            if item and left.unique(item, method) is row:
                row["match"] = item
                row["method"] = method
                used.add(item["id"])
    open_items = Buckets(x for i, x in items.items() if i not in used)
    for row in rows:
        row["options"] = []
        row["available"] = 0
        if row["match"]:
            row["status"] = (
                "일치" if row["amount"] == row["match"]["amount"] else "금액 불일치"
            )
            continue
        candidates = open_items.find(row, "후보")
        count = sum(map(len, candidates))
        row["available"] = count
        if not count:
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
    return rows


def choose_filters():
    status = request.args.get("result", "")
    q = request.args.get("q", "").strip()
    page = max(1, request.args.get("page", 1, type=int))
    evidence = request.args.get("evidence", "").strip()
    if (
        status
        and status not in STATES
        or len(q) > 100
        or (
            evidence
            and (
                not evidence.isascii() or not evidence.isdecimal() or len(evidence) > 16
            )
        )
    ):
        abort(400)
    return {"result": status, "q": q, "page": page, "evidence": evidence}


def ledger_routes(db):
    bp = Blueprint("ledger", __name__)

    @bp.route("/ledger", methods=["GET", "POST"])
    def upload():
        with db() as con:
            if request.method == "POST":
                file = request.files.get("ledger")
                if file:
                    try:
                        raw = file.read()
                        label = request.form.get("label", "").strip()
                        if len(label) > 80 or any(ord(c) < 32 for c in label):
                            raise ValueError("대장 이름은 80자까지 입력하세요.")
                        mapping = {
                            v: request.form.get(v, "").strip()
                            for v in COLUMNS
                            if request.form.get(v, "").strip()
                        }
                        rows = parse_ledger(raw, mapping)
                    except UnicodeDecodeError:
                        flash("대장을 UTF-8 CSV로 다시 저장해 주세요.")
                    except (ValueError, csv.Error) as error:
                        flash(str(error))
                    else:
                        digest = hashlib.sha256(raw)
                        if mapping:
                            digest.update(
                                b"\0columns\0"
                                + json.dumps(mapping, sort_keys=True).encode()
                            )
                        book = digest.hexdigest()
                        con.execute("BEGIN IMMEDIATE")
                        if con.execute(
                            "select 1 from ledger_rows where book=? limit 1", (book,)
                        ).fetchone():
                            flash(
                                "이미 등록한 대장입니다. 기존 대조 결과를 열었습니다."
                            )
                        else:
                            con.executemany(
                                "INSERT INTO ledger_rows VALUES(?,?,?,?,?,?,NULL)",
                                ((book, i, *row) for i, row in enumerate(rows, 1)),
                            )
                            con.execute(
                                "INSERT INTO ledger_info(book,label) VALUES(?,?)",
                                (book, label),
                            )
                        return redirect(url_for(".show", book=book))
                else:
                    flash("대장 파일을 선택하세요.")
            books = con.execute("""SELECT l.book,count(*) n,min(day) start,max(day) end,
               sum(amount) total, count(chosen) linked,coalesce(i.label,'') label FROM ledger_rows l LEFT JOIN ledger_info i ON l.book=i.book
                GROUP BY l.book ORDER BY max(l.rowid) DESC""").fetchall()
        return render_template("ledger.html", books=books)

    @bp.get("/ledger/<book>")
    def show(book):
        filters = choose_filters()
        focus = filters["evidence"]
        with db() as con:
            con.execute("BEGIN")
            rows = reconcile(con, book, int(focus) if focus else None)
            meta = con.execute(
                "select label from ledger_info where book=?", (book,)
            ).fetchone()
        counts = Counter(r["status"] for r in rows)
        q = key(filters["q"])
        found = [
            r
            for r in rows
            if (not filters["result"] or r["status"] == filters["result"])
            and (
                not q
                or any(
                    q in key(str(r[k]))
                    for k in ("merchant", "day", "approval", "amount")
                )
            )
        ]
        pages = max(1, (len(found) + PER_PAGE - 1) // PER_PAGE)
        page = min(filters.pop("page"), pages)
        return render_template(
            "reconciliation.html",
            book=book,
            label=meta[0] if meta else "",
            counts=counts,
            rows=found[(page - 1) * PER_PAGE : page * PER_PAGE],
            page=page,
            pages=pages,
            states=STATES,
            n=len(rows),
            found=len(found),
            total=sum(r["amount"] for r in rows),
            matched=sum(r["amount"] for r in rows if r["status"] == "일치"),
            filters=filters,
        )

    @bp.post("/ledger/<book>/<int:seq>")
    def choose(book, seq):
        rid = request.form.get("receipt", type=int)
        filters = choose_filters()
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            row = next((r for r in reconcile(con, book, rid) if r["seq"] == seq), None)
            if row is None:
                abort(404)
            if (
                rid == 0
                and row["chosen"]
                and request.form.get("old", row["chosen"], type=int) == row["chosen"]
            ):
                con.execute(
                    "UPDATE ledger_rows SET chosen=NULL WHERE book=? AND seq=?",
                    (book, seq),
                )
                flash("수동 연결을 해제하고 다시 대조했습니다.")
            elif rid in {x["id"] for x in row["options"]} and not row["match"]:
                current = row["options"][0]
                if request.form.get("snapshot", proof(current)) != proof(current):
                    flash("영수증이 변경됐습니다. 원본과 금액을 다시 확인하세요.")
                else:
                    con.execute(
                        "UPDATE ledger_rows SET chosen=? WHERE book=? AND seq=?",
                        (rid, book, seq),
                    )
                    flash(f"{seq}행에 영수증 #{rid}을 연결했습니다.")
            else:
                flash("후보 상태가 변경되었습니다. 새 목록을 확인하세요.")
        return redirect(url_for(".show", book=book, **filters))

    @bp.get("/ledger/<book>/result.csv")
    def download(book):
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                *HEADERS,
                "대조결과",
                "연결된 영수증",
                "영수증 금액(원)",
                "금액차이(영수증-대장)",
                "연결 근거",
            ]
        )
        with db() as con:
            con.execute("BEGIN")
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
                    row["method"],
                ]
                writer.writerow(list(map(quote_cell, fields)))
        return Response(
            out.getvalue().encode("utf-8-sig"),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=reconciliation.csv"},
        )

    @bp.app_template_global()
    def proof(item):
        return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()

    return bp
