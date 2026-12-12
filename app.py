"""Optional local API for the Azure-backed dashboard. Local OCR lives in review_app.py."""

import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from io import BytesIO
from pathlib import Path

from azure.ai.formrecognizer import FormRecognizerClient
from azure.core.credentials import AzureKeyCredential
from azure.core.exceptions import AzureError
from dotenv import load_dotenv
from flask import Flask, jsonify, request
from matplotlib.figure import Figure

load_dotenv()
app = Flask(__name__)
app.config.update(
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    TRUSTED_HOSTS=["localhost", "127.0.0.1"],
    DATA_PATH=Path(os.getenv("AZURE_RECEIPT_DATA", ".local-azure")),
)


def connection():
    folder = app.config["DATA_PATH"]
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "expenses.db")
    db.execute("""CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY, merchant TEXT, date TEXT, total REAL, items TEXT)""")
    return db


@app.before_request
def local_only():
    if request.headers.get("Origin") not in (None, request.host_url.rstrip("/")):
        return jsonify(error="허용되지 않은 요청입니다."), 403


@app.after_request
def privacy(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="파일은 10MB 미만이어야 합니다."), 413


def field(fields, key):
    item = fields.get(key)
    return item.value if item else None


def analyze_receipt(content, endpoint, key):
    with FormRecognizerClient(endpoint, AzureKeyCredential(key)) as client:
        docs = client.begin_recognize_receipts(BytesIO(content)).result(timeout=90)
        if not docs or len(docs) != 1:
            return None
        fields = docs[0].fields
        total = field(fields, "Total")
        merchant = field(fields, "MerchantName")
        day = field(fields, "TransactionDate")
        if not merchant or not day or total is None:
            return None
        return {
            "Merchant Name": merchant,
            "Transaction Date": day.isoformat(),
            "Total": total,
            "Items": [
                {
                    "name": field(item.value, "Name"),
                    "price": field(item.value, "TotalPrice"),
                }
                for item in field(fields, "Items") or []
                if item.value
            ],
        }


@app.post("/upload")
def upload_receipt():
    file = request.files.get("file")
    if not file:
        return jsonify(error="파일을 선택해 주세요."), 400
    content = file.read()
    if not content.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"%PDF-")):
        return jsonify(error="JPG, PNG, PDF 파일을 선택해 주세요."), 415
    endpoint = os.getenv("AZURE_FORM_RECOGNIZER_ENDPOINT", "")
    key = os.getenv("AZURE_FORM_RECOGNIZER_KEY")
    if not endpoint.startswith("https://") or not key:
        return jsonify(error="Azure 연결 설정을 확인해 주세요."), 503
    try:
        receipt = analyze_receipt(content, endpoint, key)
    except (AzureError, ValueError, TimeoutError):
        return jsonify(
            error="인식 서비스에 연결할 수 없습니다. 잠시 후 다시 시도하세요."
        ), 502
    if not receipt:
        return jsonify(error="거래 한 건의 상호, 날짜, 금액을 확인할 수 없습니다."), 422
    with closing(connection()) as db, db:
        db.execute(
            "INSERT INTO expenses(merchant,date,total,items) VALUES (?,?,?,?)",
            (
                receipt["Merchant Name"],
                receipt["Transaction Date"],
                receipt["Total"],
                json.dumps(receipt["Items"], ensure_ascii=False),
            ),
        )
    return jsonify(receipt)


@app.get("/report")
def report():
    month, year = request.args.get("month", ""), request.args.get("year", "")
    if not re.fullmatch(r"0[1-9]|1[0-2]", month) or not re.fullmatch(r"[0-9]{4}", year):
        return jsonify(error="연도와 월을 확인해 주세요."), 400
    with closing(connection()) as db:
        rows = db.execute(
            """SELECT merchant,date,total,items FROM expenses
            WHERE strftime('%m',date)=? AND strftime('%Y',date)=? ORDER BY date,id""",
            (month, year),
        ).fetchall()
    merchants = {}
    for merchant, _, total, _ in rows:
        name = merchant or "Unknown"
        merchants[name] = merchants.get(name, 0) + (total or 0)
    fig = Figure(figsize=(10, 5))
    ax = fig.subplots()
    ax.bar(merchants.keys(), merchants.values(), color="#175746")
    ax.tick_params(axis="x", rotation=35)
    ax.set_title(f"Expenses {year}-{month}")
    fig.tight_layout()
    folder = app.config["DATA_PATH"]
    path = folder / f"report_{year}_{month}.png"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        try:
            fig.savefig(tmp, format="png")
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return jsonify(
        total_expense=sum(merchants.values()),
        expense_by_merchant=merchants,
        details=rows,
        report_image=str(path),
    )


if __name__ == "__main__":
    from waitress import serve

    serve(app, host="127.0.0.1", port=5000)
