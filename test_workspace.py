import csv
import io
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backup import snapshot
from review_app import app, db


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "review.db"
        app.config.update(TESTING=True, DATABASE=self.path)
        self.client = app.test_client()
        with db() as con:
            con.executemany(
                "INSERT INTO receipts VALUES(?,?,X'00','',?,?,?,?,?)",
                [
                    (1, "one", "문구점", "2026-11-28", "8000", "A001", 1),
                    (2, "two", "문구점", "2026-12-01", "2000", "A002", 1),
                    (3, "three", "문구점", "2026-11-28", "1000", "", 0),
                    (4, "four", "=SUM(1)", "2026-11-28", "2000", "-123", 1),
                ],
            )

    def test_filter_totals_and_export_include_only_confirmed_matches(self):
        query = "?month=2026-11&q=a001"
        page = self.client.get("/" + query).text
        self.assertIn("8,000", page)
        self.assertNotIn("A002", page)
        data = self.client.get("/export.csv" + query).data.decode("utf-8-sig")
        self.assertEqual(
            list(csv.reader(io.StringIO(data)))[1:],
            [["문구점", "2026-11-28", "8000", "A001"]],
        )
        self.assertIn("'=SUM(1)", self.client.get("/export.csv").text)
        self.assertNotIn("문구점", self.client.get("/export.csv?q=%25").text)
        self.assertNotIn("문구점", self.client.get("/export.csv?state=open").text)
        self.assertEqual(self.client.get("/?month=2026-13").status_code, 400)

    def test_correction_and_stale_form(self):
        with db() as con:
            con.execute(
                "INSERT INTO ledger_rows VALUES('a',1,'문구점','2026-11-28',8000,'',1)"
            )
        form = {
            "merchant": "문구점",
            "day": "2026-11-28",
            "amount": "9,500",
            "approval": "A001",
            "revision": "0",
        }

        def send():
            return self.client.post("/receipt/1/correct", data=form)

        self.assertEqual(send().status_code, 422)
        form["reason"] = "원본 금액 확인"
        self.assertEqual(send().status_code, 302)
        form["amount"] = "9000"
        self.assertEqual(send().status_code, 409)
        with db() as con:
            self.assertEqual(
                con.execute("SELECT amount FROM receipts WHERE id=1").fetchone()[0],
                "9500",
            )
            self.assertEqual(
                con.execute("SELECT amount FROM revisions").fetchone()[0], "8000"
            )
            self.assertIsNone(
                con.execute("SELECT chosen FROM ledger_rows").fetchone()[0]
            )
        self.assertIn("원본 금액 확인", self.client.get("/receipt/1").text)

    def test_duplicate_requires_explicit_decision_for_the_same_values(self):
        form = {
            "merchant": "문구점",
            "day": "2026-11-28",
            "amount": "8000",
            "approval": "",
        }

        def send():
            return self.client.post("/receipt/3/confirm", data=form)

        warn = send()
        self.assertEqual(warn.status_code, 409)
        form["distinct"] = re.search(r'name="distinct" value="(\w+)"', warn.text)[1]
        form["approval"] = "B212"
        self.assertEqual(send().status_code, 409)
        form["approval"] = ""
        self.assertEqual(send().status_code, 302)

    def test_snapshot_restores_and_never_overwrites(self):
        target = self.path.with_name("backup.db")
        self.assertEqual(snapshot(self.path, target), 4)
        with self.assertRaises(FileExistsError):
            snapshot(self.path, target)
        self.assertEqual(snapshot(target, self.path.with_name("restore.db")), 4)
        invalid = self.path.with_name("invalid.db")
        invalid.write_bytes(b"invalid input")
        with self.assertRaises(sqlite3.DatabaseError):
            snapshot(invalid, invalid.with_suffix(".out"))
        self.assertFalse(invalid.with_suffix(".out").exists())

    def test_cross_site_and_invalid_input(self):
        self.assertEqual(
            self.client.post(
                "/upload", headers={"Origin": "https://example.invalid"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/", headers={"Host": "example.invalid"}).status_code, 400
        )
        self.assertEqual(self.client.get("/").headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get("/receipt/999").status_code, 404)
        invalid = self.client.post(
            "/ledger", data={"ledger": (io.BytesIO(b"\xff"), "a.csv")}
        )
        self.assertIn("다시 저장", invalid.text)

    def test_pagination_keeps_filter_and_export_includes_all_pages(self):
        with db() as con:
            con.executemany(
                "INSERT INTO receipts VALUES(?,?,X'00','','대량','2026-11-01','1','',1)",
                [(i, str(i)) for i in range(5, 35)],
            )
        self.assertIn("2 / 2", self.client.get("/?q=대량&page=2").text)
        self.assertEqual(
            len(self.client.get("/export.csv?q=대량").text.splitlines()), 31
        )
