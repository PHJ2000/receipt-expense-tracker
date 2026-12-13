"""Receipt Notes launcher. Works in a source checkout and in the portable bundle."""

import argparse
import getpass
import os
import sqlite3
import sys
import webbrowser
from datetime import datetime
from pathlib import Path


def main():
    # PyInstaller may ignore PYTHONUTF8 for redirected Windows output.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if sys.argv[1:] == ["--receipt-worker"]:
        from scanner import worker

        worker()
        return
    parser = argparse.ArgumentParser(
        description="정산 노트 1.2 · 한 사람을 위한 영수증 장부"
    )
    parser.add_argument("backup", nargs="?", type=Path, help="복원할 본인의 .rsn 백업")
    parser.add_argument(
        "--data", type=Path, help="장부 폴더. 복원 시 비어 있는 새 폴더만 사용하세요."
    )
    parser.add_argument("--restore-only", action="store_true", help="복원하고 종료")
    parser.add_argument(
        "--no-browser", action="store_true", help="기본 브라우저를 열지 않음"
    )
    parser.add_argument(
        "--port", type=int, default=0, help="로컬 웹 포트. 기본값 0은 자동 선택"
    )
    args = parser.parse_args()
    if args.port != 0 and not 1024 <= args.port <= 65535:
        parser.error("포트는 0 또는 1024~65535입니다.")
    if args.restore_only and not args.backup:
        parser.error("복원할 .rsn 파일을 지정하세요.")
    if args.data:
        os.environ["REVIEW_DATA"] = str(args.data.expanduser().resolve())
    from review_app import DATA, app, db

    if args.backup:
        from vault import decrypt

        folder = (
            DATA
            if args.data
            else DATA / "restored" / datetime.now().strftime("%Y%m%d-%H%M%S")
        )
        if folder.exists() and any(folder.iterdir()):
            parser.error("복원할 폴더가 비어 있지 않습니다. 새 폴더를 선택하세요.")
        if args.backup.suffix.lower() != ".rsn" or not args.backup.is_file():
            parser.error("정산 노트에서 발급한 본인의 .rsn 파일을 선택하세요.")
        print(f"복원할 새 장부 폴더 · {folder}", flush=True)
        target = folder / "review.sqlite3"
        count = decrypt(args.backup, target, getpass.getpass("백업 암호 입력 · "))
        app.config["DATABASE"] = target
        print(f"영수증 {count:,}건을 복원했습니다. 원본은 유지했습니다.", flush=True)
        if args.restore_only:
            return
    with db() as con:
        con.execute("SELECT merchant,day,amount,confirmed FROM receipts LIMIT 0")
    from waitress import create_server

    server = create_server(
        app,
        host="127.0.0.1",
        port=args.port,
        threads=4,
        max_request_body_size=12 * 1024**2,
    )
    url = f"http://127.0.0.1:{server.effective_port}/"
    print(
        f"\n정산 노트 1.2   ·   {url}\n장부 폴더   ·   {Path(app.config['DATABASE']).parent}\n종료하려면 이 창에서 Ctrl+C를 누르세요.\n",
        flush=True,
    )
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except (OSError, webbrowser.Error):
            pass
    try:
        server.run()
    finally:
        server.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, sqlite3.Error, EOFError) as exc:
        print(f"정산 노트 · {exc}", file=sys.stderr, flush=True)
        if getattr(sys, "frozen", False) and sys.stdin.isatty():
            input("Enter를 누르면 종료됩니다.")
        sys.exit(1)
