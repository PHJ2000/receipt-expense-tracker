"""Queries for the personal receipt workspace. Keep the original receipts table intact."""

import re
import sqlite3
from contextlib import contextmanager
from datetime import date

from flask import abort, request

PER_PAGE = 25
FIELDS = ("merchant", "day", "amount", "approval")


@contextmanager
def database(path):
    con = sqlite3.connect(path, timeout=8)
    con.row_factory = sqlite3.Row
    try:
        with con:
            con.execute("""CREATE TABLE IF NOT EXISTS receipts (
                id INTEGER PRIMARY KEY, digest TEXT UNIQUE NOT NULL, image BLOB NOT NULL,
                raw_text TEXT NOT NULL, merchant TEXT NOT NULL, day TEXT NOT NULL,
                amount TEXT NOT NULL, approval TEXT NOT NULL DEFAULT '',
                confirmed INTEGER NOT NULL DEFAULT 0)""")
            con.execute("""CREATE TABLE IF NOT EXISTS revisions (
                receipt_id INTEGER NOT NULL, revision INTEGER NOT NULL,
                merchant TEXT NOT NULL, day TEXT NOT NULL, amount TEXT NOT NULL,
                approval TEXT NOT NULL, reason TEXT NOT NULL,
                changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(receipt_id, revision))""")
            con.execute("""CREATE TABLE IF NOT EXISTS ledger_rows (
                book TEXT, seq INTEGER, merchant TEXT, day TEXT, amount INTEGER, approval TEXT,
                chosen INTEGER, PRIMARY KEY(book,seq), UNIQUE(book,chosen))""")
            con.execute(
                "CREATE INDEX IF NOT EXISTS receipt_dates ON receipts(confirmed,day)"
            )
            yield con
    finally:
        con.close()


def search():
    month = request.args.get("month", "").strip()
    q = request.args.get("q", "").strip()
    state = request.args.get("state", "")
    if state not in ("", "open", "done") or len(q) > 100:
        abort(400)
    if month and not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
        abort(400)
    clauses, args = ["1=1"], []
    if month:
        clauses.append("day BETWEEN ? AND ?")
        args.extend([month + "-01", month + "-31"])
    if q:
        clauses.append(
            "(instr(lower(merchant),lower(?)) OR instr(lower(approval),lower(?)))"
        )
        args.extend([q, q])
    if state:
        clauses.append("confirmed=?")
        args.append(int(state == "done"))
    return " AND ".join(clauses), args, {"month": month, "q": q, "state": state}


def dashboard(con):
    condition, args, filters = search()
    con.execute("BEGIN")
    totals = con.execute(
        f"""
        SELECT count(*) AS total, count(*) FILTER (WHERE confirmed=0) AS pending,
               count(*) FILTER (WHERE confirmed=1) AS done,
               coalesce(sum(CAST(amount AS INTEGER)) FILTER (WHERE confirmed=1), 0) AS amount
        FROM receipts WHERE {condition}""",
        args,
    ).fetchone()
    pages = max(1, (totals["total"] + PER_PAGE - 1) // PER_PAGE)
    page = min(pages, max(1, request.args.get("page", 1, type=int)))
    rows = con.execute(
        f"""SELECT id,merchant,day,amount,approval,confirmed
                          FROM receipts WHERE {condition}
                          ORDER BY confirmed,day DESC,id DESC LIMIT ? OFFSET ?""",
        [*args, PER_PAGE, (page - 1) * PER_PAGE],
    ).fetchall()
    return {"rows": rows, "totals": totals, "filters": filters, "page": page, "pages": pages}


def validated_form():
    values = {k: request.form.get(k, "").strip() for k in FIELDS}
    if values["approval"] and not re.fullmatch(
        r"[0-9A-Za-z-]{1,30}", values["approval"]
    ):
        raise ValueError("승인번호에는 영문, 숫자, 하이픈만 사용할 수 있습니다.")
    if not 1 <= len(values["merchant"]) <= 120 or any(
        ord(c) < 32 for c in values["merchant"]
    ):
        raise ValueError("가맹점명은 1~120자로 입력해 주세요.")
    if not re.fullmatch(
        r"(?:[0-9]{1,12}|[0-9]{1,3}(?:,[0-9]{3}){1,3})", values["amount"]
    ):
        raise ValueError("금액은 원 단위 숫자로 최대 12자리까지 입력해 주세요.")
    amount = int(values["amount"].replace(",", ""))
    if amount <= 0:
        raise ValueError("금액은 0원보다 커야 합니다.")
    values["amount"] = str(amount)
    try:
        if date.fromisoformat(values["day"]).isoformat() != values["day"]:
            raise ValueError
    except ValueError:
        raise ValueError("거래일을 연도, 월, 일 순서로 확인해 주세요.") from None
    return values


def duplicates(con, rid, values):
    return con.execute(
        """
        SELECT id,merchant,day,amount,approval FROM receipts
        WHERE confirmed=1 AND id<>? AND day=? AND lower(merchant)=lower(?)
        AND (CAST(amount AS INTEGER)=? OR (approval<>'' AND upper(approval)=upper(?)))
        ORDER BY id DESC LIMIT 5""",
        (
            rid,
            values["day"],
            values["merchant"],
            int(values["amount"]),
            values["approval"],
        ),
    ).fetchall()


def history(con, rid):
    return con.execute(
        """SELECT *, datetime(changed_at,'+9 hours') AS kst
        FROM revisions WHERE receipt_id=? ORDER BY revision DESC""",
        (rid,),
    ).fetchall()


def correct(con, row, values, revision, reason):
    con.execute(
        """INSERT INTO revisions
        (receipt_id,revision,merchant,day,amount,approval,reason) VALUES(?,?,?,?,?,?,?)""",
        (row["id"], revision + 1, *(row[k] for k in FIELDS), reason),
    )
    con.execute(
        "UPDATE receipts SET merchant=?,day=?,amount=?,approval=? WHERE id=?",
        (*(values[k] for k in FIELDS), row["id"]),
    )
    # A manual choice was made against the previous evidence. Reconcile on the next view.
    return con.execute(
        "UPDATE ledger_rows SET chosen=NULL WHERE chosen=?", (row["id"],)
    ).rowcount
