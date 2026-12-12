"""Local receipt review workspace. Run with python review_app.py."""

import csv
import hashlib
import io
import os
import re
import secrets
from datetime import date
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
from PIL import Image, ImageOps, UnidentifiedImageError
from tesserocr import PSM, PyTessBaseAPI
from werkzeug.exceptions import SecurityError

from ledger import ledger_routes
from workspace import (
    FIELDS,
    correct,
    dashboard,
    database,
    duplicates,
    history,
    search,
    validated_form,
)

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("REVIEW_DATA", ROOT / ".local-review"))
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    DATABASE=DATA / "review.sqlite3",
    SECRET_KEY=secrets.token_bytes(32),
    SESSION_COOKIE_SAMESITE="Strict",
    TRUSTED_HOSTS=["localhost", "127.0.0.1", "[::1]"],
)
Image.MAX_IMAGE_PIXELS = 16_000_000


def db():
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
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        }
    )
    return response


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
        404: "해당 자료를 찾을 수 없습니다.",
        400: "검색 조건이나 주소를 확인해 주세요.",
        403: "영수증 검토 화면에서 다시 시도해 주세요.",
        422: error.description,
    }
    return render_template("problem.html", message=messages[error.code]), error.code


def extract(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    merchant = next(
        (
            re.sub(r"^(상호명?|가맹점명?)\s*[:：]?\s*", "", s)
            for s in lines
            if re.match(r"^(상호명?|가맹점명?)\s*[:： ]", s)
        ),
        "",
    )
    when = re.search(r"\b(20\d\d)[./-]\s*(\d{1,2})[./-]\s*(\d{1,2})\b", text)
    day = ""
    if when:
        try:
            day = date(*map(int, when.groups())).isoformat()
        except ValueError:
            pass
    amount = ""
    for line in lines:
        match = re.search(
            r"(?:결제\s*금액|총\s*금액|합\s*계)\s*[:：]?\s*[₩￦]?\s*([\d,]+)\s*원?\s*$",
            line,
        )
        if match:
            amount = match[1].replace(",", "")
    approval = re.search(r"(?:승인\s*번호)\s*[:：]?\s*([0-9A-Za-z-]{4,30})\b", text)
    return merchant, day, amount, approval[1] if approval else ""


def get_row(con, rid):
    row = con.execute("SELECT * FROM receipts WHERE id=?", (rid,)).fetchone()
    if row is None:
        abort(404)
    return row


@app.get("/")
def index():
    with db() as con:
        return render_template("receipts.html", **dashboard(con))


@app.post("/upload")
def upload():
    if request.form.get("sample") == "1":
        content = (ROOT / "samples" / "demo.png").read_bytes()
    elif request.files.get("receipt"):
        content = request.files["receipt"].read()
    else:
        flash("영수증 이미지를 선택하세요.")
        return redirect(url_for("index"))
    digest = hashlib.sha256(content).hexdigest()
    with db() as con:
        found = con.execute(
            "SELECT id FROM receipts WHERE digest=?", (digest,)
        ).fetchone()
        if found:
            flash("이미 등록된 파일입니다. 기존 기록을 열었습니다.")
            return redirect(url_for("review", rid=found[0]))
    try:
        with Image.open(io.BytesIO(content)) as source:
            if (
                source.format not in {"PNG", "JPEG"}
                or source.width * source.height > Image.MAX_IMAGE_PIXELS
            ):
                raise ValueError
            img = ImageOps.exif_transpose(source).convert("RGB")
    except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        flash("16메가픽셀 이하의 PNG 또는 JPG 이미지를 선택하세요.")
        return redirect(url_for("index"))
    try:
        with PyTessBaseAPI(
            path=str(ROOT / ".local-review" / "tessdata"),
            lang="kor+eng",
            psm=PSM.SINGLE_BLOCK,
        ) as api:
            api.SetImage(img)
            raw = api.GetUTF8Text()
    except RuntimeError:
        flash("OCR 언어 파일을 확인하세요. 설치 방법은 README에 있습니다.")
        return redirect(url_for("index"))
    preview = io.BytesIO()
    img.thumbnail((1800, 2400))
    img.save(preview, format="JPEG", quality=90)
    with db() as con:
        con.execute(
            """INSERT INTO receipts(digest,image,raw_text,merchant,day,amount,approval)
                       VALUES(?,?,?,?,?,?,?) ON CONFLICT(digest) DO NOTHING""",
            (digest, preview.getvalue(), raw, *extract(raw)),
        )
        rid = con.execute(
            "SELECT id FROM receipts WHERE digest=?", (digest,)
        ).fetchone()[0]
    return redirect(url_for("review", rid=rid))


@app.get("/receipt/<int:rid>")
def review(rid):
    with db() as con:
        row = get_row(con, rid)
        return render_template(
            "receipt_review.html",
            row=row,
            values=row,
            changes=history(con, rid),
            editing=row["confirmed"] and request.args.get("edit") == "1",
        )


@app.get("/receipt/<int:rid>/image")
def receipt_image(rid):
    with db() as con:
        row = get_row(con, rid)
    return Response(
        row["image"], mimetype="image/jpeg", headers={"Cache-Control": "no-store"}
    )


@app.post("/receipt/<int:rid>/confirm")
@app.post("/receipt/<int:rid>/correct")
def confirm(rid):
    editing = request.path.endswith("/correct")
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = get_row(con, rid)
        changes = history(con, rid)
        if editing:
            if not row["confirmed"] or request.form.get("revision", type=int) != len(
                changes
            ):
                flash(
                    "다른 화면에서 변경되었습니다. 최신 내역을 확인한 뒤 다시 수정하세요."
                )
                return render_template(
                    "receipt_review.html", row=row, values=row, changes=changes
                ), 409
        elif row["confirmed"]:
            return redirect(url_for("review", rid=rid))
        reason = request.form.get("reason", "").strip()
        try:
            values = validated_form()
            if editing and not 1 <= len(reason) <= 250:
                raise ValueError("정정 사유를 1~250자로 입력해 주세요.")
            if editing and all(values[k] == row[k] for k in FIELDS):
                raise ValueError("변경한 내용이 없습니다.")
        except ValueError as error:
            flash(str(error))
            return render_template(
                "receipt_review.html",
                row=row,
                values=request.form,
                editing=editing,
                reason=reason,
                changes=changes,
            ), 422
        matches = duplicates(con, rid, values)
        if matches:
            # Confirmation only applies to the exact candidate set and form shown.
            fingerprint = hashlib.sha256(
                repr((rid, values, [r["id"] for r in matches])).encode()
            ).hexdigest()
            if request.form.get("distinct") != fingerprint:
                return render_template(
                    "receipt_review.html",
                    row=row,
                    values=values,
                    editing=editing,
                    reason=reason,
                    changes=changes,
                    matches=matches,
                    fingerprint=fingerprint,
                ), 409
        if editing:
            released = correct(con, row, values, len(changes), reason)
            flash(
                f"정정했습니다. 대장 수동 연결 {released}건을 해제했습니다. 대조 결과를 다시 확인하세요."
            )
            return redirect(url_for("review", rid=rid))
        con.execute(
            """UPDATE receipts SET merchant=?,day=?,amount=?,approval=?,confirmed=1
                       WHERE id=? AND confirmed=0""",
            (*(values[k] for k in FIELDS), rid),
        )
    flash("확정 내역에 저장했습니다.")
    return redirect(url_for("index"))


@app.get("/export.csv")
def export():
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["가맹점", "거래일", "금액(원)", "승인번호"])
    with db() as con:
        condition, args, _ = search()
        for merchant, day, amount, approval in con.execute(
            f"SELECT merchant,day,amount,approval FROM receipts WHERE confirmed=1 AND {condition} ORDER BY day,id",
            args,
        ):
            writer.writerow(
                [
                    ("'" + merchant)
                    if merchant.lstrip().startswith(("=", "+", "-", "@"))
                    else merchant,
                    day,
                    int(amount),
                    ("'" + approval) if approval.startswith("-") else approval,
                ]
            )
    return Response(
        buf.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=reviewed-receipts.csv"},
    )


app.register_blueprint(ledger_routes(db))

if __name__ == "__main__":
    from waitress import serve

    print("정산 노트 · http://127.0.0.1:5087", flush=True)
    serve(
        app, host="127.0.0.1", port=5087, threads=3, max_request_body_size=11 * 1024**2
    )
