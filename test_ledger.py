import csv
import io
import re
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
        image = re.search(r'name="snapshot" value="(\w+)"', self.client.get(url).text)[1]
        self.client.post(url + "/1", data={"receipt": "1", "snapshot": image})
        self.client.post(url + "/2", data={"receipt": "1"})
        self.assertEqual(self.upload(lines).location, url)
        self.assertEqual([r["대조결과"] for r in self.results(url)][:2], ["일치", "증빙 누락"])
        self.client.post(url + "/1", data={"receipt": "0", "old": "1"})
        self.assertEqual(self.results(url)[0]["대조결과"], "수동 확인")

    def test_unique_match_and_invalid_file(self):
        url = self.upload('문구점,2026-11-28,"8,000",\n').location
        self.assertEqual(self.results(url)[0]["연결된 영수증"], "1")
        self.assertIn("2행".encode(), self.upload("문구점,2026-13-99,8000,\n").data)
        with db() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM ledger_rows").fetchone()[0], 1)

    def test_shared_code_cannot_be_resolved_by_amount_alone(self):
        url = self.upload("문구점,2026-11-28,4500,A123\n문구점,2026-11-28,4700,a123\n").location
        rows = self.results(url)
        self.assertEqual([r["대조결과"] for r in rows], ["수동 확인"] * 2)
        self.assertTrue(all(not r["연결된 영수증"] for r in rows))
        self.assertIn("승인번호 중복", self.client.get(url).text)
        with db() as con:
            con.execute("UPDATE receipts SET approval='A123' WHERE id=1")
        url = self.upload("문구점,2026-11-28,4500,A123\n문구점,2026-11-28,8000,\n").location
        self.assertTrue(all(not r["연결된 영수증"] for r in self.results(url)))

    def test_stale_or_missing_choice_cannot_overwrite_a_decision(self):
        url = self.upload("문구점,2026-11-28,8000,\n" * 2).location
        stale = re.search(r'name="snapshot" value="(\w+)"', self.client.get(url).text)[1]
        with db() as con:
            con.execute("UPDATE receipts SET amount='8100' WHERE id=1")
        for form in ({"receipt": "1"}, {"receipt": "1", "snapshot": stale}):
            self.client.post(url + "/1", data=form)
            self.assertEqual(self.results(url)[0]["연결된 영수증"], "")

    def test_save_reopen_compare_and_restore_encrypted_backup(self):
        from vault import decrypt, encrypt

        url = self.upload("문구점,2026-11-28,8000,\n" + "다른점,2026-11-28,9000,\n" * 35).location
        original = self.results(url)
        view = self.client.get(url + "?result=일치").text
        fingerprint = re.search(r'name="fingerprint" value="(\w+)"', view)[1]
        data = {"fingerprint": fingerprint}
        saved = self.client.post(url + "/results", data=data).location
        self.assertEqual(self.client.post(url + "/results", data=data).location, saved)
        self.assertIn("달라진 행 0건", self.client.get(saved).text)
        self.assertIn("36", self.client.get(saved + "?page=2").text)
        with db() as con:
            con.execute("DELETE FROM receipts WHERE id=1")
        self.assertEqual(self.client.post(url + "/results", data=data).status_code, 409)
        self.assertNotEqual(original, self.results(url))
        path = app.config["DATABASE"]
        secret = "분리한 로컬 테스트 장부 암호"
        archive = path.with_suffix(".rsn")
        with encrypt(path, secret) as backup:
            archive.write_bytes(backup.read())
        restored = path.with_name("new.db")
        decrypt(archive, restored, secret)
        app.config["DATABASE"] = restored
        self.client = app.test_client()
        self.assertEqual(original, self.results(saved))
        self.assertIn("저장한 결과 1개", self.client.get(url).text)
        diff = self.client.get(saved + "?changed=1").text
        self.assertIn("달라진 행 1건", diff)
        self.assertNotIn("다른점", diff)
        self.assertIn("금액 차이 후보", diff)
        other = self.upload("다른점,2026-11-28,9000,\n").location
        self.assertEqual(self.client.get(saved.replace(url, other)).status_code, 404)
        self.assertEqual(self.client.post(saved + "/delete").status_code, 400)
        self.assertEqual(self.client.post(saved + "/delete", data={"confirm": fingerprint}).status_code, 302)
        self.assertEqual(self.client.get(saved).status_code, 404)
        self.assertEqual(len(self.results(url)), 36)
