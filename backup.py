"""Copy a verified local review database into a new file, never over an existing one."""

import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


def snapshot(source: Path, target: Path) -> int:
    source = source.resolve(strict=True)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        temp = Path(folder) / "snapshot.db"
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(temp)) as dst,
        ):
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("무결성 검사 실패")
            count = dst.execute(
                "SELECT count(id) FROM receipts WHERE digest IS NOT NULL"
            ).fetchone()[0]
            dst.execute(
                "SELECT merchant,day,amount,approval,confirmed,image,raw_text FROM receipts LIMIT 0"
            )
        temp.chmod(0o600)
        os.link(temp, target)
        return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    try:
        num = snapshot(args.source, args.target)
    except (sqlite3.Error, OSError, ValueError) as error:
        parser.error(str(error))
    print(f"검증 완료 · 영수증 {num}건 · {args.target}")
