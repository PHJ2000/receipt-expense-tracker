"""Local receipt review workspace. Run with python review_app.py."""

import csv
import hashlib
import io
import os
import secrets
import sqlite3
import sys
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from werkzeug.exceptions import SecurityError

from ledger import ledger_routes
from recognition import NAMES, extract, suggestions
from scanner import ScanError, scan
from statements import report_routes
from vault import vault_routes
from workspace import (
    CATEGORIES,
    FIELDS,
    LABELS,
    allocate_id,
    by_id,
    confirmed,
    correct,
    dashboard,
    database,
    detail,
    duplicates,
    history,
    projects,
    quote_cell,
    release,
    remember,
    validated_form,
)

ROOT = Path(__file__).resolve().parent


def default_data():
    if getattr(sys, "frozen", False):
        if os.name == "nt":
            return Path(os.getenv("LOCALAPPDATA", Path.home())) / "ReceiptNotes"
        return (
            Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            / "ReceiptNotes"
        )
    return ROOT / ".local-review"


DATA = Path(os.getenv("REVIEW_DATA", default_data()))
app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=11 * 1024 * 1024,
    DATABASE=DATA / "review.sqlite3",
    SECRET_KEY=secrets.token_bytes(32),
    SESSION_COOKIE_SAMESITE="Strict",
    TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
)
app.jinja_env.globals.update(categories=CATEGORIES, fields=NAMES)
app.jinja_env.filters["won"] = lambda n: f"{int(n):,}원" if n not in (None, "") else "—"


def db():
    Path(app.config["DATABASE"]).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return database(app.config["DATABASE"])


@app.before_request
def local_browser():
    if request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
        abort(403)
    if request.method == "POST":
        origin = request.headers.get("Origin")
        if origin is not None and origin != request.host_url.rstrip("/"):
            abort(403)


@app.after_request
def privacy(response):
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    return response


@app.errorhandler(sqlite3.OperationalError)
def busy(error):
    if getattr(error, "sqlite_errorcode", None) in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    ):
        return render_template(
            "problem.html",
            message="다른 작업이 끝나면 다시 시도하세요. 변경을 저장하지 못했습니다.",
        ), 503
    return render_template(
        "problem.html",
        message="장부를 열 수 없습니다. 저장 공간과 폴더 쓰기 권한, 백업을 확인하세요.",
    ), 500


@app.errorhandler(409)
@app.errorhandler(413)
@app.errorhandler(404)
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(422)
def problem(error):
    if isinstance(error, SecurityError):
        return "허용되지 않은 주소입니다.", 400
    messages = {
        413: "파일이 너무 큽니다. 10MB보다 작은 파일을 올려 주세요.",
        409: error.description
        if error.description.startswith(("저장한 대조 결과", "대조 결과가"))
        else "목록이 변경되었습니다. 다시 조회한 뒤 진행하세요.",
        404: "해당 자료를 찾을 수 없습니다.",
        400: "검색 조건이나 주소를 확인해 주세요.",
        403: "영수증 검토 화면에서 다시 시도해 주세요.",
        422: error.description,
    }
    return render_template("problem.html", message=messages[error.code]), error.code


@app.get("/")
def index():
    with db() as con:
        return render_template("receipts.html", **dashboard(con))


def existing(con, digest):
    rows = con.execute(
        """SELECT receipts.id, n.pages FROM receipts LEFT JOIN receipt_notes n ON n.receipt_id=receipts.id
        WHERE n.document=? OR digest=? ORDER BY n.page,id""",
        (digest, digest),
    ).fetchall()
    if rows and len(rows) == (rows[0]["pages"] or 1):
        return [r["id"] for r in rows]
    return []


def upload_document(content):
    doc = hashlib.sha256(content).hexdigest()
    with db() as con:
        ids = existing(con, doc)
        if ids:
            return ids, 0
    pages = scan(content)
    ids = []
    created = 0
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        for page, (jpeg, raw) in enumerate(pages, 1):
            digest = (
                doc
                if len(pages) == 1
                else hashlib.sha256((doc + ":" + str(page)).encode("ascii")).hexdigest()
            )
            prior = con.execute(
                "SELECT id FROM receipts WHERE digest=?", (digest,)
            ).fetchone()
            if prior:
                ids.append(prior[0])
                continue
            rid = allocate_id(con)
            con.execute(
                """INSERT INTO receipts(id,digest,image,raw_text,merchant,day,amount,approval)
                       VALUES(?,?,?,?,?,?,?,?)""",
                (rid, digest, jpeg, raw, *extract(raw)),
            )
            con.execute(
                "INSERT INTO receipt_notes(receipt_id,document,page,pages) VALUES(?,?,?,?)",
                (rid, doc, page, len(pages)),
            )
            ids.append(rid)
            created += 1
    return ids, created


@app.post("/upload")
@app.post("/intake")
def upload():
    is_json = request.path == "/intake"
    try:
        if request.form.get("sample") == "1":
            content = (ROOT / "samples" / "demo.png").read_bytes()
        elif request.files.get("receipt"):
            content = request.files["receipt"].read()
        else:
            raise ScanError("영수증 파일을 선택하세요.")
        ids, created = upload_document(content)
    except ScanError as e:
        if is_json:
            return {"error": str(e)}, 422
        flash(str(e))
        return redirect(url_for("index"))
    if is_json:
        return {"ids": ids, "created": created}
    if not created:
        flash("이미 등록된 파일입니다. 기존 기록을 열었습니다.")
    elif len(ids) > 1:
        flash(f"총 {len(ids)}쪽 중 {created}쪽을 추가했습니다.")
    return redirect(url_for("review", rid=ids[0]))


def review_page(con, row, **kwargs):
    args = {
        "row": row,
        "values": row,
        "changes": history(con, row["id"]),
        "reading": suggestions(row["raw_text"]),
        "projects": projects(con),
        "editing": False,
    }
    args.update(kwargs)
    return render_template("receipt_review.html", **args)


@app.get("/receipt/<int:rid>")
def review(rid):
    with db() as con:
        con.execute("BEGIN")
        row = by_id(con, rid)
        return review_page(
            con,
            row,
            editing=not row["archived"]
            and row["confirmed"]
            and request.args.get("edit") == "1",
        )


@app.get("/receipt/<int:rid>/image")
def receipt_image(rid):
    with db() as con:
        row = by_id(con, rid)
    return Response(
        row["image"], mimetype="image/jpeg", headers={"Cache-Control": "no-store"}
    )


def require_distinct(con, row, values, **kwargs):
    matches = duplicates(con, row["id"], values)
    if matches:
        # Approval applies to what the user actually reviewed, including changes
        # to an existing candidate between the warning and resubmission.
        fingerprint = hashlib.sha256(
            repr(
                (
                    row["id"],
                    tuple(values[k] for k in LABELS),
                    [tuple(r) for r in matches],
                )
            ).encode()
        ).hexdigest()
        if request.form.get("distinct") != fingerprint:
            return review_page(
                con,
                row,
                values=values,
                matches=matches[:10],
                match_count=len(matches),
                fingerprint=fingerprint,
                **kwargs,
            ), 409
    return None


def stale(con, row, changes):
    # Accept an original (pre-versioning) confirmation only before the first change.
    submitted = request.form.get("revision", type=int)
    if row["confirmed"] or changes or "revision" in request.form:
        return submitted != len(changes)
    return False


def next_page(con, rid):
    if request.form.get("next") == "1":
        other = con.execute(
            """SELECT id FROM receipts LEFT JOIN receipt_notes ON receipt_id=id
            WHERE coalesce(archived,0)=0 AND confirmed=0 ORDER BY (id>?) DESC,id LIMIT 1""",
            (rid,),
        ).fetchone()
        if other:
            return redirect(url_for("review", rid=other[0]))
        flash("대기 중인 영수증을 모두 확인했습니다.")
    return redirect(url_for("index"))


@app.post("/receipt/<int:rid>/confirm")
@app.post("/receipt/<int:rid>/correct")
def confirm(rid):
    editing = request.path.endswith("/correct")
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = by_id(con, rid)
        changes = history(con, rid)
        if row["confirmed"] and not editing:
            return redirect(url_for("review", rid=rid))
        if (
            row["archived"]
            or (editing and not row["confirmed"])
            or stale(con, row, changes)
        ):
            flash(
                "다른 화면에서 변경되었습니다. 최신 내역을 확인한 뒤 다시 수정하세요."
            )
            return review_page(con, row), 409
        reason = request.form.get("reason", "").strip()
        try:
            values = validated_form(row)
            if editing and not 1 <= len(reason) <= 250:
                raise ValueError("정정 사유를 1~250자로 입력해 주세요.")
            if editing and all(values[k] == row[k] for k in LABELS):
                raise ValueError("변경한 내용이 없습니다.")
        except ValueError as error:
            flash(str(error))
            return review_page(
                con,
                row,
                values={**dict(row), **request.form.to_dict()},
                editing=editing,
                reason=reason,
            ), 422
        if not editing or any(values[k] != row[k] for k in FIELDS):
            warn = require_distinct(con, row, values, editing=editing, reason=reason)
            if warn:
                return warn
        if editing:
            released = correct(con, row, values, len(changes), reason)
            flash(
                "정정했습니다."
                + (
                    f" 대장 수동 연결 {released}건을 해제했습니다. 대조 결과를 확인하세요."
                    if released
                    else ""
                )
            )
            return redirect(url_for("review", rid=rid))
        con.execute(
            """UPDATE receipts SET merchant=?,day=?,amount=?,approval=?,confirmed=1
                       WHERE id=? AND confirmed=0""",
            (*(values[k] for k in FIELDS), rid),
        )
        detail(con, rid, values)
        flash("확정 내역에 저장했습니다.")
        return next_page(con, rid)


@app.post("/receipt/<int:rid>/archive")
def archive(rid):
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = by_id(con, rid)
        changes = history(con, rid)
        mode = request.form.get("action")
        if request.form.get("revision", type=int) != len(changes) or mode not in (
            "remove",
            "restore",
            "purge",
        ):
            abort(409)
        if bool(row["archived"]) != (mode != "remove"):
            abort(409)
        if mode == "purge":
            if request.form.get("confirm") != f"삭제 {rid}":
                flash(f"영구 삭제하려면 삭제 {rid} 문구를 정확히 입력하세요.")
                return review_page(con, row), 422
            allocate_id(con)
            release(con, rid)
            con.execute("DELETE FROM revisions WHERE receipt_id=?", (rid,))
            con.execute("DELETE FROM receipts WHERE id=?", (rid,))
            flash(
                f"영수증 #{rid}과 이력을 장부에서 삭제했습니다. 다운로드 파일과 별도 백업은 유지됩니다."
            )
            return redirect(url_for("index", state="archive"))
        if mode == "restore" and row["confirmed"]:
            warn = require_distinct(con, row, row, restoring=True)
            if warn:
                return warn
        reason = request.form.get("reason", "").strip()
        if mode == "remove" and not 1 <= len(reason) <= 250:
            flash("보관 사유를 1~250자로 입력해 주세요.")
            return review_page(con, row), 422
        remember(
            con,
            row,
            len(changes),
            reason if mode == "remove" else "보관함에서 되돌림",
            "보관" if mode == "remove" else "복원",
        )
        con.execute(
            """INSERT INTO receipt_notes(receipt_id,archived) VALUES(?,?)
         ON CONFLICT(receipt_id) DO UPDATE SET archived=excluded.archived""",
            (rid, int(mode == "remove")),
        )
        if mode == "remove":
            released = release(con, rid)
            flash(f"보관함으로 이동했습니다. 수동 연결 {released}건을 해제했습니다.")
            return redirect(url_for("index"))
        flash("영수증을 복원했습니다. 필요한 경우 대장 연결을 다시 확인하세요.")
        return redirect(url_for("review", rid=rid))


@app.get("/export.csv")
def export():
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["가맹점", "거래일", "금액(원)", "승인번호"])
    with db() as con:
        for row in confirmed(con):
            writer.writerow([quote_cell(row[k]) for k in FIELDS])
    return Response(
        buf.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=reviewed-receipts.csv"},
    )


app.register_blueprint(ledger_routes(db))
app.register_blueprint(report_routes(db))
app.register_blueprint(vault_routes(db))

if __name__ == "__main__":
    from waitress import serve

    print("정산 노트 · http://127.0.0.1:5087", flush=True)
    serve(
        app, host="127.0.0.1", port=5087, threads=4, max_request_body_size=12 * 1024**2
    )
