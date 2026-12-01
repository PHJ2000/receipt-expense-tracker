"""Local receipt review workspace. Run with python review_app.py."""
import csv
import hashlib
import io
import re
import sqlite3
import secrets
from datetime import date
from pathlib import Path

from flask import Flask, Response, abort, flash, redirect, render_template, request, url_for
from PIL import Image, ImageOps, UnidentifiedImageError
from tesserocr import PyTessBaseAPI, PSM
from ledger import ledger_routes

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".local-review"
DATA.mkdir(exist_ok=True)
app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=10 * 1024 * 1024, DATABASE=DATA / "review.sqlite3",
                  SECRET_KEY=secrets.token_bytes(32))
Image.MAX_IMAGE_PIXELS = 16_000_000


def db():
    con = sqlite3.connect(app.config["DATABASE"])
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS receipts (
        id INTEGER PRIMARY KEY, digest TEXT UNIQUE NOT NULL, image BLOB NOT NULL,
        raw_text TEXT NOT NULL, merchant TEXT NOT NULL, day TEXT NOT NULL,
        amount TEXT NOT NULL, approval TEXT NOT NULL DEFAULT '', confirmed INTEGER NOT NULL DEFAULT 0)""")
    return con


def extract(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    merchant = next((re.sub(r"^(상호명?|가맹점명?)\s*[:：]?\s*", "", s)
                     for s in lines if re.match(r"^(상호명?|가맹점명?)\s*[:： ]", s)), "")
    when = re.search(r"\b(20\d\d)[./-]\s*(\d{1,2})[./-]\s*(\d{1,2})\b", text)
    day = ""
    if when:
        try:
            day = date(*map(int, when.groups())).isoformat()
        except ValueError:
            pass
    amount = ""
    for line in lines:
        match = re.search(r"(?:결제\s*금액|총\s*금액|합\s*계)\s*[:：]?\s*[₩￦]?\s*([\d,]+)\s*원?\s*$", line)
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
        rows = con.execute("SELECT id,merchant,day,amount,confirmed FROM receipts ORDER BY id DESC").fetchall()
    return render_template("receipts.html", rows=rows)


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
        found = con.execute("SELECT id FROM receipts WHERE digest=?", (digest,)).fetchone()
        if found:
            flash("이미 등록된 파일입니다. 기존 기록을 열었습니다.")
            return redirect(url_for("review", rid=found[0]))
    try:
        with Image.open(io.BytesIO(content)) as source:
            if source.format not in {"PNG", "JPEG"} or source.width * source.height > Image.MAX_IMAGE_PIXELS:
                raise ValueError
            img = ImageOps.exif_transpose(source).convert("RGB")
    except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        flash("16메가픽셀 이하의 PNG 또는 JPG 이미지를 선택하세요.")
        return redirect(url_for("index"))
    try:
        with PyTessBaseAPI(path=str(DATA / "tessdata"), lang="kor+eng", psm=PSM.SINGLE_BLOCK) as api:
            api.SetImage(img)
            raw = api.GetUTF8Text()
    except RuntimeError:
        flash("OCR 언어 파일을 확인하세요. 설치 방법은 README에 있습니다.")
        return redirect(url_for("index"))
    preview = io.BytesIO()
    img.thumbnail((1800, 2400))
    img.save(preview, format="JPEG", quality=90)
    with db() as con:
        con.execute("""INSERT INTO receipts(digest,image,raw_text,merchant,day,amount,approval)
                       VALUES(?,?,?,?,?,?,?) ON CONFLICT(digest) DO NOTHING""",
                    (digest, preview.getvalue(), raw, *extract(raw)))
        rid = con.execute("SELECT id FROM receipts WHERE digest=?", (digest,)).fetchone()[0]
    return redirect(url_for("review", rid=rid))


@app.get("/receipt/<int:rid>")
def review(rid):
    with db() as con:
        row = get_row(con, rid)
    return render_template("receipt_review.html", row=row, values=row)


@app.get("/receipt/<int:rid>/image")
def receipt_image(rid):
    with db() as con:
        row = get_row(con, rid)
    return Response(row["image"], mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/receipt/<int:rid>/confirm")
def confirm(rid):
    values = {k: request.form.get(k, "").strip() for k in ("merchant", "day", "amount", "approval")}
    with db() as con:
        row = get_row(con, rid)
        if row["confirmed"]:
            return redirect(url_for("review", rid=rid))
        try:
            if values["approval"] and not re.fullmatch(r"[0-9A-Za-z-]{1,30}", values["approval"]):
                raise ValueError
            if not 1 <= len(values["merchant"]) <= 120 or not re.fullmatch(r"[0-9]{1,12}", values["amount"]):
                raise ValueError
            if int(values["amount"]) <= 0 or date.fromisoformat(values["day"]).isoformat() != values["day"]:
                raise ValueError
        except ValueError:
            flash("가맹점명, 유효한 거래일, 0보다 큰 원 단위 금액, 승인번호(영문·숫자·하이픈)를 확인하세요.")
            return render_template("receipt_review.html", row=row, values=values), 422
        changed = con.execute("""UPDATE receipts SET merchant=?,day=?,amount=?,approval=?,confirmed=1
                                  WHERE id=? AND confirmed=0""", (*values.values(), rid)).rowcount
    flash("확정 내역에 저장했습니다." if changed else "이미 확정된 내역입니다.")
    return redirect(url_for("index"))


@app.get("/export.csv")
def export():
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["가맹점", "거래일", "금액(원)", "승인번호"])
    with db() as con:
        for merchant, day, amount, approval in con.execute("SELECT merchant,day,amount,approval FROM receipts WHERE confirmed=1 ORDER BY day,id"):
            writer.writerow([("'" + merchant) if merchant.lstrip().startswith(("=", "+", "-", "@")) else merchant, day, int(amount), ("'" + approval) if approval.startswith("-") else approval])
    return Response(buf.getvalue().encode("utf-8-sig"), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=reviewed-receipts.csv"})


app.register_blueprint(ledger_routes(db))

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5087)
