"""Authenticated backups for the personal workspace. Restore only to a new file."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from flask import Blueprint, abort, current_app, render_template, request, send_file

from backup import snapshot

HEADER = b"ReceiptNotes\n1\n"
TAG = 16
STEP = 1024 * 1024
GUARD = threading.Lock()


def derive(secret, salt):
    # Version 1 uses a fixed cost. Never accept a work factor from input.
    if not 12 <= len(secret) <= 256 or not secret.strip():
        raise ValueError(
            "백업 암호는 공백만으로 구성할 수 없으며 길이는 12~256자여야 합니다."
        )
    return Scrypt(salt=salt, length=32, n=32768, r=8, p=1).derive(secret.encode("utf8"))


def encrypt(source, secret):
    handle = tempfile.SpooledTemporaryFile(max_size=8 * STEP, mode="w+b")  # noqa: SIM115 - the response owns the stream on success
    try:
        salt, iv = os.urandom(16), os.urandom(12)
        header = HEADER + salt + iv
        enc = Cipher(algorithms.AES(derive(secret, salt)), modes.GCM(iv)).encryptor()
        enc.authenticate_additional_data(header)
        handle.write(header)
        with tempfile.TemporaryDirectory() as work:
            db = Path(work) / "checked.sqlite3"
            snapshot(Path(source), db)
            with db.open("rb") as src:
                for chunk in iter(lambda: src.read(STEP), b""):
                    handle.write(enc.update(chunk))
        handle.write(enc.finalize())
        handle.write(enc.tag)
        handle.seek(0)
        return handle
    except BaseException:
        handle.close()
        raise


def decrypt(backup, target, secret):
    target = Path(target)
    if target.exists():
        raise FileExistsError("대상 파일이 이미 있습니다. 새로운 경로를 선택하세요.")
    with Path(backup).open("rb") as source:
        size = source.seek(0, 2)
        source.seek(0)
        header = source.read(len(HEADER) + 28)
        if not header.startswith(HEADER) or size <= len(header) + TAG:
            raise ValueError("정산 노트의 암호화 백업 파일을 선택하세요.")
        source.seek(-TAG, 2)
        tag = source.read(TAG)
        source.seek(len(header))
        dec = Cipher(
            algorithms.AES(derive(secret, header[-28:-12])),
            modes.GCM(header[-12:], tag),
        ).decryptor()
        dec.authenticate_additional_data(header)
        left = size - len(header) - TAG
        with tempfile.TemporaryDirectory() as work:
            checked = Path(work) / "raw.sqlite3"
            with checked.open("xb") as tmp:
                while left:
                    chunk = source.read(min(STEP, left))
                    if not chunk:
                        raise ValueError("백업 파일이 중간에 끊겼습니다.")
                    left -= len(chunk)
                    tmp.write(dec.update(chunk))
                try:
                    tmp.write(dec.finalize())
                except InvalidTag:
                    raise ValueError(
                        "암호가 다르거나 백업 파일이 손상되었습니다. 복원하지 않았습니다."
                    ) from None
            # No SQLite call on the restored bytes before AES-GCM authentication.
            return snapshot(checked, target)


def vault_routes(db):
    bp = Blueprint("vault", __name__)

    @bp.get("/backup")
    def home():
        with db() as con:
            info = con.execute("""select (select count(*) from receipts) receipts,
                (select count(distinct book) from ledger_rows) books,
                (select count(*) from revisions) revisions""").fetchone()
        return render_template("backup.html", info=info)

    @bp.post("/backup")
    def save():
        if request.form.get("password") != request.form.get("again"):
            abort(422, "입력한 백업 암호 두 개가 다릅니다.")
        if not GUARD.acquire(blocking=False):
            abort(422, "이미 백업 중입니다. 완료 후 다시 시도하세요.")
        try:
            with db():
                pass
            data = encrypt(
                current_app.config["DATABASE"], request.form.get("password", "")
            )
        except ValueError as e:
            abort(422, str(e))
        except (OSError, sqlite3.Error):
            abort(
                422,
                "백업을 만들지 못했습니다. 저장 공간과 장부 파일의 상태를 확인하세요.",
            )
        finally:
            GUARD.release()
        stamp = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d-%H%M%S")
        return send_file(
            data,
            mimetype="application/octet-stream",
            as_attachment=True,
            download_name=f"receipt-notes-{stamp}.rsn",
            conditional=False,
        )

    return bp
