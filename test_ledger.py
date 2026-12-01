import csv
import io
import tempfile
import unittest
from pathlib import Path

from review_app import app, db


class ReconciliationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app.config.update(TESTING=True, DATABASE=Path(tmp.name) / "review.db")
        self.client = app.test_client()
        with db() as con:
            for i, (amount, approval, confirmed) in enumerate([
                    (8000, "", 1), (4500, "A123", 1), (1500, "", 0)], 1):
                con.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?,?)",
                            (i, str(i), b"img", "", "문구점", "2026-11-28", str(amount), approval, confirmed))

    def upload(self, lines):
        content = ("가맹점,거래일,금액(원),승인번호\n" + lines).encode("utf-8-sig")
        return self.client.post("/ledger", data={"ledger": (io.BytesIO(content), "예산.csv")})

    def results(self, url):
        data = self.client.get(url + "/result.csv").data.decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(data)))

    def test_ambiguity_manual_resolution_mismatch_missing_and_reimport(self):
        lines = ("문구점,2026-11-28,8000,\n" * 2 +
                 "문구점,2026-11-28,5000,A123\n다른점,2026-11-28,1500,\n")
        url = self.upload(lines).location
        self.assertEqual(self.client.get(url).status_code, 200)
        rows = self.results(url)
        self.assertEqual([r["대조결과"] for r in rows], ["수동 확인", "수동 확인", "금액 불일치", "증빙 누락"])
        self.assertEqual(rows[2]["금액차이(영수증-대장)"], "-500")
        self.client.post(url + "/1", data={"receipt": "1"})
        self.client.post(url + "/2", data={"receipt": "1"})
        self.assertEqual(self.upload(lines).location, url)
        self.assertEqual([r["대조결과"] for r in self.results(url)][:2], ["일치", "증빙 누락"])
        self.client.post(url + "/1", data={"receipt": "0"})
        self.assertEqual(self.results(url)[0]["대조결과"], "수동 확인")

    def test_unique_match_and_invalid_file(self):
        url = self.upload('문구점,2026-11-28,"8,000",\n').location
        self.assertEqual(self.results(url)[0]["연결된 영수증"], "1")
        self.assertIn("2행".encode(), self.upload("문구점,2026-13-99,8000,\n").data)
        with db() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM ledger_rows").fetchone()[0], 1)
