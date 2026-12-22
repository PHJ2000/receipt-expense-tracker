"""Queries for the personal receipt workspace. Keep the original receipts table intact."""

import sqlite3
from contextlib import contextmanager

from receipt_fields import DETAILS, FIELDS, key

PER_PAGE = 25
JOINED = "receipts left join receipt_notes n on n.receipt_id=receipts.id"
NOTES = "coalesce(n.category,'미분류') as category, coalesce(n.project,'') as project, coalesce(n.purpose,'') as purpose,coalesce(n.archived,0) as archived, n.page, n.pages"
ACTIVE = "coalesce(n.archived,0)=0"


@contextmanager
def database(path):
    con = sqlite3.connect(path, timeout=8)
    con.row_factory = sqlite3.Row
    con.create_function("matchkey", 1, key, deterministic=True)
    con.execute("PRAGMA foreign_keys=ON")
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
            con.execute("""CREATE TABLE IF NOT EXISTS receipt_notes (
                receipt_id INTEGER PRIMARY KEY REFERENCES receipts(id) ON DELETE CASCADE,
                category TEXT NOT NULL DEFAULT '미분류',project TEXT NOT NULL DEFAULT '',
                purpose TEXT NOT NULL DEFAULT '',archived INTEGER NOT NULL DEFAULT 0,
                document TEXT, page INTEGER, pages INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(document,page)
            )""")
            con.execute("""CREATE TABLE IF NOT EXISTS revision_notes (
                receipt_id INTEGER NOT NULL, revision INTEGER NOT NULL, category TEXT NOT NULL,
                project TEXT NOT NULL,purpose TEXT NOT NULL,action TEXT NOT NULL,
                PRIMARY KEY(receipt_id, revision),
                FOREIGN KEY(receipt_id,revision) REFERENCES revisions(receipt_id,revision) ON DELETE CASCADE)""")
            con.execute("""CREATE TABLE IF NOT EXISTS receipt_highwater (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),last_id INTEGER NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS ledger_info (
                book TEXT PRIMARY KEY, label TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            con.execute(
                "CREATE INDEX IF NOT EXISTS manual_links ON ledger_rows(chosen) WHERE chosen IS NOT NULL"
            )
            con.execute("""CREATE TABLE IF NOT EXISTS ledger_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT, book TEXT NOT NULL,
                saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                fingerprint TEXT NOT NULL, payload TEXT NOT NULL,
                UNIQUE(book,fingerprint))""")
            con.execute("""CREATE INDEX IF NOT EXISTS results_by_book
                        ON ledger_results(book,id DESC)""")
            yield con
    finally:
        con.close()


def find_receipt(con, rid):
    return con.execute(
        f"SELECT receipts.*, {NOTES} FROM {JOINED} WHERE id=?", (rid,)
    ).fetchone()


def allocate_id(con):
    # Never reassign an old receipt URL after a permanent removal.
    con.execute("""INSERT INTO receipt_highwater(singleton,last_id) VALUES(1,(SELECT coalesce(max(id),0) FROM receipts))
        ON CONFLICT(singleton) DO UPDATE SET last_id=max(last_id,excluded.last_id)""")
    return con.execute(
        "UPDATE receipt_highwater SET last_id=last_id+1 RETURNING last_id"
    ).fetchone()[0]


def search(filters):
    state = filters["state"]
    month = filters["month"]
    q = filters["q"]
    project = filters["project"]
    category = filters["category"]
    clauses, args = ["n.archived=1" if state == "archive" else ACTIVE], []
    if month:
        clauses.append("day BETWEEN ? AND ?")
        args.extend([month + "-01", month + "-31"])
    if q:
        clauses.append(
            "(instr(matchkey(merchant),?) OR instr(matchkey(approval),?) OR instr(matchkey(coalesce(n.purpose,'')),?))"
        )
        args.extend([key(q)] * 3)
    if state in ("open", "done"):
        clauses.append("confirmed=?")
        args.append(int(state == "done"))
    if project:
        clauses.append("n.project=?")
        args.append(project)
    if category:
        clauses.append("coalesce(n.category,'미분류')=?")
        args.append(category)
    return " AND ".join(clauses), args


def projects(con):
    return [
        r[0]
        for r in con.execute(
            "SELECT DISTINCT project FROM receipt_notes WHERE project<>'' ORDER BY project"
        )
    ]


def dashboard(con, filters, page):
    condition, args = search(filters)
    con.execute("BEGIN")
    totals = con.execute(
        f"""
        SELECT count(*) AS total, count(*) FILTER (WHERE confirmed=0) AS pending,
               count(*) FILTER (WHERE confirmed=1) AS done,
               coalesce(sum(CAST(amount AS INTEGER)) FILTER (WHERE confirmed=1), 0) AS amount
        FROM {JOINED} WHERE {condition}""",
        args,
    ).fetchone()
    pages = max(1, (totals["total"] + PER_PAGE - 1) // PER_PAGE)
    page = min(pages, max(1, page))
    rows = con.execute(
        f"""SELECT id,merchant,day,amount,approval,confirmed,{NOTES}
                FROM {JOINED} WHERE {condition}
                ORDER BY confirmed,day DESC,id DESC LIMIT ? OFFSET ?""",
        [*args, PER_PAGE, (page - 1) * PER_PAGE],
    ).fetchall()
    return {
        "rows": rows,
        "totals": totals,
        "filters": filters,
        "page": page,
        "pages": pages,
        "projects": projects(con),
        "archived": con.execute(
            "SELECT count(*) FROM receipt_notes WHERE archived=1"
        ).fetchone()[0],
    }


def confirmed(con, filters):
    where, args = search(filters)
    return con.execute(
        f"""SELECT id,merchant,day,cast(amount AS INTEGER) AS amount,approval,{NOTES}
                         FROM {JOINED} WHERE {ACTIVE} AND confirmed=1 AND {where} ORDER BY day,id""",
        args,
    )


def duplicates(con, rid, values):
    return con.execute(
        f"""SELECT id,merchant,day,amount,approval FROM {JOINED}
        WHERE {ACTIVE} AND confirmed=1 AND id<>? AND day=? AND matchkey(merchant)=?
        AND (CAST(amount AS INTEGER)=? OR (approval<>'' AND upper(approval)=upper(?)))
        ORDER BY id DESC""",
        (
            rid,
            values["day"],
            key(values["merchant"]),
            int(values["amount"]),
            values["approval"],
        ),
    ).fetchall()


def history(con, rid):
    return con.execute(
        """SELECT r.*,coalesce(n.category,'미분류') category,coalesce(n.project,'') project,
             coalesce(n.purpose,'') purpose,coalesce(n.action,'정정') action,datetime(r.changed_at,'+9 hours') AS kst
             FROM revisions r LEFT JOIN revision_notes n USING(receipt_id,revision)
             WHERE r.receipt_id=? ORDER BY r.revision DESC""",
        (rid,),
    ).fetchall()


def remember(con, row, revision, reason, action):
    con.execute(
        """INSERT INTO revisions
        (receipt_id,revision,merchant,day,amount,approval,reason) VALUES(?,?,?,?,?,?,?)""",
        (row["id"], revision + 1, *(row[k] for k in FIELDS), reason),
    )
    con.execute(
        """INSERT INTO revision_notes
        (receipt_id,revision,category,project,purpose,action) VALUES(?,?,?,?,?,?)""",
        (row["id"], revision + 1, *(row[k] for k in DETAILS), action),
    )


def detail(con, rid, values):
    con.execute(
        """INSERT INTO receipt_notes(receipt_id,category,project,purpose) VALUES(?,?,?,?)
       ON CONFLICT(receipt_id) DO UPDATE SET category=excluded.category,project=excluded.project,purpose=excluded.purpose""",
        (rid, *(values[k] for k in DETAILS)),
    )


def release(con, rid):
    return con.execute(
        "UPDATE ledger_rows SET chosen=NULL WHERE chosen=?", (rid,)
    ).rowcount


def correct(con, row, values, revision, reason):
    remember(con, row, revision, reason, "정정")
    detail(con, row["id"], values)
    if all(values[k] == row[k] for k in FIELDS):
        return 0
    con.execute(
        "UPDATE receipts SET merchant=?,day=?,amount=?,approval=? WHERE id=?",
        (*(values[k] for k in FIELDS), row["id"]),
    )
    return release(con, row["id"])


def confirm_receipt(con, rid, values):
    con.execute(
        """UPDATE receipts SET merchant=?,day=?,amount=?,approval=?,confirmed=1
                   WHERE id=? AND confirmed=0""",
        (*(values[k] for k in FIELDS), rid),
    )
    detail(con, rid, values)


def purge_receipt(con, rid):
    allocate_id(con)
    release(con, rid)
    con.execute("DELETE FROM revisions WHERE receipt_id=?", (rid,))
    con.execute("DELETE FROM receipts WHERE id=?", (rid,))


def set_archived(con, row, revision, reason, archived):
    rid = row["id"]
    remember(
        con,
        row,
        revision,
        reason if archived else "보관함에서 되돌림",
        "보관" if archived else "복원",
    )
    con.execute(
        """INSERT INTO receipt_notes(receipt_id,archived) VALUES(?,?)
     ON CONFLICT(receipt_id) DO UPDATE SET archived=excluded.archived""",
        (rid, int(archived)),
    )
    return release(con, rid) if archived else 0
