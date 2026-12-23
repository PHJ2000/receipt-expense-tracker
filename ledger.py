"""Ledger queries and browser endpoints for reconciliation, history and export."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import Counter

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
from matching import (
    changes_since,
    explain_unused,
    match_book,
    receipt_proof,
    result_digest,
    result_state,
)
from receipt_fields import key, quote_cell
from workspace import ACTIVE, JOINED

STATES = ("일치", "금액 불일치", "수동 확인", "금액 차이 후보", "증빙 누락")
PER_PAGE = 32
UNUSED = ("연결 후보 있음", "다른 증빙 연결", "승인번호 다름", "동일 거래처 없음")


def reconcile(con, book, focus=None):
    return ledger_data(con, book, focus)[0]


def ledger_data(con, book, focus=None):
    rows = con.execute(
        "SELECT * FROM ledger_rows WHERE book=? ORDER BY seq", (book,)
    ).fetchall()
    if not rows:
        abort(404)
    receipts = con.execute(
        f"""
        SELECT id, merchant, day, CAST(amount AS INTEGER) AS amount, approval
        FROM {JOINED}
        WHERE confirmed=1 AND {ACTIVE} AND day BETWEEN ? AND ? ORDER BY id""",
        (min(r["day"] for r in rows), max(r["day"] for r in rows)),
    )
    return match_book(rows, receipts, focus)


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
    filters = {"result": status, "q": q, "page": page, "evidence": evidence}
    if request.args.get("candidates") == "1" and evidence:
        filters["candidates"] = "1"
    return filters


def contains(row, term, fields):
    return not term or any(term in key(str(row[k])) for k in fields)


def select_page(found, page):
    pages = max(1, (len(found) + PER_PAGE - 1) // PER_PAGE)
    page = min(page, pages)
    return found[(page - 1) * PER_PAGE : page * PER_PAGE], page, pages


def csv_attachment(out, name):
    return Response(
        out.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={name}.csv"},
    )


def saved_result(con, book, saved_id):
    if saved_id > 2**63 - 1:
        abort(404)
    saved = con.execute(
        "SELECT *, datetime(saved_at,'localtime') stamp FROM ledger_results WHERE book=? AND id=?",
        (book, saved_id),
    ).fetchone()
    if saved is None:
        abort(404)
    try:
        state = json.loads(saved["payload"])
    except (ValueError, TypeError):
        abort(409, "저장한 대조 결과를 읽을 수 없습니다. 백업을 확인하세요.")
    if result_digest(book, state) != saved["fingerprint"]:
        abort(409, "저장한 대조 결과가 손상되었습니다. 백업을 확인하세요.")
    return saved, state


def changed_csv(changes, saved_id):
    out = io.StringIO()
    writer = csv.writer(out)
    fields = [
        "대조 결과",
        "영수증 번호",
        "금액(원)",
        "연결 근거",
        "후보 수",
        "승인번호 중복",
    ]
    writer.writerow(
        [
            "대장 행",
            "거래일",
            "가맹점",
            "대장 금액(원)",
            "달라진 항목",
            *(f"{when} {field}" for when in ("저장 당시", "현재") for field in fields),
        ]
    )
    for row, old, now, reasons in changes:
        values = [
            row["seq"],
            row["day"],
            row["merchant"],
            row["amount"],
            " · ".join(reasons),
        ]
        for state in (old, now):
            values.extend(
                [
                    state["status"],
                    state["receipt"],
                    state["amount"],
                    state["method"],
                    state["available"],
                    "예" if state["conflict"] else "아니요",
                ]
            )
        writer.writerow(map(quote_cell, values))
    return csv_attachment(out, f"reconciliation-changes-{saved_id}")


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
               sum(amount) total, (SELECT count(*) FROM ledger_results s WHERE s.book=l.book) saved,
               coalesce(i.label,'') label FROM ledger_rows l LEFT JOIN ledger_info i ON l.book=i.book
                GROUP BY l.book ORDER BY max(l.rowid) DESC""").fetchall()
        return render_template("ledger.html", books=books)

    @bp.get("/ledger/<book>")
    def show(book):
        filters = choose_filters()
        focus = filters["evidence"]
        with db() as con:
            con.execute("BEGIN")
            rows, unused = ledger_data(con, book, int(focus) if focus else None)
            meta = con.execute(
                "select label from ledger_info where book=?", (book,)
            ).fetchone()
            history = con.execute(
                "SELECT id, datetime(saved_at,'localtime') stamp FROM ledger_results "
                "WHERE book=? ORDER BY id DESC",
                (book,),
            ).fetchall()
        counts = Counter(r["status"] for r in rows)
        q = key(filters["q"])
        found = [
            r
            for r in rows
            if (not filters["result"] or r["status"] == filters["result"])
            and (not filters.get("candidates") or r["options"])
            and contains(r, q, ("merchant", "day", "approval", "amount"))
        ]
        visible, page, pages = select_page(found, filters.pop("page"))
        return render_template(
            "reconciliation.html",
            book=book,
            label=meta[0] if meta else "",
            history=history,
            fingerprint=result_digest(book, result_state(rows)),
            counts=counts,
            rows=visible,
            unused=len(unused),
            page=page,
            pages=pages,
            states=STATES,
            n=len(rows),
            found=len(found),
            total=sum(r["amount"] for r in rows),
            matched=sum(r["amount"] for r in rows if r["status"] == "일치"),
            filters=filters,
        )

    @bp.get("/ledger/<book>/unlinked")
    @bp.get("/ledger/<book>/unlinked.csv", endpoint="unlinked_csv")
    def unlinked(book):
        reason = request.args.get("reason", "")
        q = request.args.get("q", "").strip()
        if (reason and reason not in UNUSED) or len(q) > 100:
            abort(400)
        with db() as con:
            con.execute("BEGIN")
            rows, unused = ledger_data(con, book)
            label = con.execute(
                "SELECT label FROM ledger_info WHERE book=?", (book,)
            ).fetchone()
        term = key(q)
        counts = Counter()
        found = []
        for item in explain_unused(rows, unused):
            counts[item["reason"]] += 1
            if (not reason or item["reason"] == reason) and contains(
                item, term, ("id", "merchant", "day", "approval", "amount")
            ):
                found.append(item)
        found.sort(key=lambda x: (x["day"], x["id"]))
        fingerprint = result_digest(book, found)
        if request.endpoint == "ledger.unlinked_csv":
            if request.args.get("at") != fingerprint:
                abort(
                    409, "미연결 목록이 바뀌었습니다. 다시 조회하고 CSV를 내려받으세요."
                )
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow(["영수증 번호", *HEADERS, "미연결 구분", "후보 행 수"])
            for item in found:
                writer.writerow(
                    [
                        quote_cell(item[field])
                        for field in (
                            "id",
                            "merchant",
                            "day",
                            "amount",
                            "approval",
                            "reason",
                            "candidates",
                        )
                    ]
                )
            return csv_attachment(out, "unlinked-receipts")
        page = max(1, request.args.get("page", 1, type=int))
        visible, page, pages = select_page(found, page)
        return render_template(
            "unlinked.html",
            book=book,
            label=label[0] if label else "",
            fingerprint=fingerprint,
            start=min(r["day"] for r in rows),
            end=max(r["day"] for r in rows),
            rows=visible,
            found=len(found),
            total=sum(item["amount"] for item in found),
            count=len(unused),
            counts=counts,
            reasons=UNUSED,
            page=page,
            pages=pages,
            filters={"q": q, "reason": reason},
        )

    @bp.post("/ledger/<book>/results")
    def save(book):
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            state = result_state(reconcile(con, book))
            digest = result_digest(book, state)
            if request.form.get("fingerprint") != digest:
                abort(409, "대조 결과가 바뀌었습니다. 다시 조회하고 저장하세요.")
            cur = con.execute(
                "INSERT INTO ledger_results(book, fingerprint, payload) VALUES(?,?,?) "
                "ON CONFLICT(book, fingerprint) DO NOTHING",
                (book, digest, json.dumps(state, ensure_ascii=False)),
            )
            saved_id = con.execute(
                "SELECT id FROM ledger_results WHERE book=? AND fingerprint=?",
                (book, digest),
            ).fetchone()[0]
            flash(
                "전체 대조 결과를 저장했습니다."
                if cur.rowcount
                else "동일한 저장 결과를 열었습니다."
            )
        return redirect(url_for(".history", book=book, saved_id=saved_id))

    @bp.get("/ledger/<book>/results/<int:saved_id>/changes.csv", endpoint="changes_csv")
    @bp.get("/ledger/<book>/results/<int:saved_id>")
    def history(book, saved_id):
        with db() as con:
            con.execute("BEGIN")
            saved, state = saved_result(con, book, saved_id)
            rows = reconcile(con, book)
        current = result_state(rows)
        if [r["seq"] for r in current] != [r["seq"] for r in state]:
            abort(409)
        diff = request.args.get("changed") == "1"
        pairs = [
            (row, old, now, changes_since(old, now))
            for row, old, now in zip(rows, state, current, strict=True)
        ]
        changes = [entry for entry in pairs if entry[3]]
        fingerprint = result_digest(book, current)
        if request.endpoint == "ledger.changes_csv":
            if request.args.get("version") != fingerprint:
                abort(409, "대조 결과가 바뀌었습니다. 다시 비교하고 저장하세요.")
            return changed_csv(changes, saved_id)
        selected = changes if diff else pairs
        visible, page, pages = select_page(
            selected, max(1, request.args.get("page", 1, type=int))
        )
        return render_template(
            "ledger_history.html",
            book=book,
            saved=saved,
            page=page,
            pages=pages,
            changed=len(changes),
            diff=diff,
            total=len(rows),
            matched=sum(r["amount"] for r, old, _, _ in pairs if old["status"] == "일치"),
            pairs=visible,
            per_page=PER_PAGE,
            version=fingerprint,
            legacy=any("evidence" not in old for old in state),
        )

    @bp.post("/ledger/<book>/results/<int:saved_id>/delete")
    def remove_result(book, saved_id):
        with db() as con:
            con.execute("BEGIN IMMEDIATE")
            saved, _ = saved_result(con, book, saved_id)
            if request.form.get("confirm") != saved["fingerprint"]:
                abort(400)
            con.execute(
                "DELETE FROM ledger_results WHERE id=? AND book=?", (saved_id, book)
            )
            flash("선택한 저장본을 삭제했습니다. 현재 연결은 유지됩니다.")
        return redirect(url_for(".show", book=book))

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
                and request.form.get("old", type=int) == row["chosen"]
            ):
                con.execute(
                    "UPDATE ledger_rows SET chosen=NULL WHERE book=? AND seq=?",
                    (book, seq),
                )
                flash("수동 연결을 해제하고 다시 대조했습니다.")
            elif rid in {x["id"] for x in row["options"]} and not row["match"]:
                current = row["options"][0]
                if request.form.get("snapshot") != receipt_proof(current):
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
    @bp.get("/ledger/<book>/results/<int:saved_id>/result.csv")
    def download(book, saved_id=None):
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
            if saved_id is None:
                rows = reconcile(con, book)
                state = result_state(rows)
            else:
                _, state = saved_result(con, book, saved_id)
                rows = con.execute(
                    "SELECT * FROM ledger_rows WHERE book=? ORDER BY seq", (book,)
                ).fetchall()
                if [r["seq"] for r in rows] != [r["seq"] for r in state]:
                    abort(409)
            for row, result in zip(rows, state, strict=True):
                amount = result["amount"]
                fields = [
                    row["merchant"],
                    row["day"],
                    row["amount"],
                    row["approval"],
                    result["status"],
                    result["receipt"] or "",
                    amount if amount is not None else "",
                    amount - row["amount"] if amount is not None else "",
                    result["method"],
                ]
                writer.writerow(list(map(quote_cell, fields)))
        suffix = f"-saved-{saved_id}" if saved_id is not None else ""
        return csv_attachment(out, "reconciliation" + suffix)

    bp.add_app_template_global(receipt_proof, "proof")

    return bp
