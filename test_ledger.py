import csv
import io
from html import unescape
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

    def save_form(self, url):
        match = re.search(r'name="fingerprint" value="(\w+)"', self.client.get(url).text)
        return {"fingerprint": match[1]}

    def test_change_beyond_page_and_old_list_cannot_save_or_export(self):
        with db() as con:
            for i in range(4, 24):
                con.execute(
                    "INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?,?)",
                    (i, str(i), b"img", "", "문구점", "2026-11-28", "8000", "", 1),
                )
        url = self.upload("문구점,2026-11-28,8000,\n" * 40).location
        initial = self.save_form(url)
        saved = self.client.post(url + "/results", data=initial).location
        self.assertIn("달라진 행 0건", self.client.get(saved).text)
        with db() as con:
            con.execute("UPDATE receipts SET amount='7999' WHERE id=23")
        self.assertEqual(self.client.post(url + "/results", data=initial).status_code, 409)
        diff = self.client.get(saved + "?changed=1&page=2").text
        self.assertIn("달라진 행 40건", diff)
        self.assertIn("후보 구성 또는 정보", diff)
        self.assertIn('?page=2#row-40', diff)
        self.assertIn('id="row-40"', self.client.get(url + "?page=2").text)
        link = unescape(re.search(r'href="([^"]+/changes\.csv\?[^"]+)"', diff)[1])
        response = self.client.get(link)
        self.assertEqual(response.status_code, 200)
        lines = list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(len(lines), 40)
        self.assertEqual([r["대장 행"] for r in lines], [str(i) for i in range(1, 41)])
        self.assertEqual(lines[0]["현재 후보 수"], lines[0]["저장 당시 후보 수"])
        self.assertEqual(lines[0]["달라진 항목"], "후보 구성 또는 정보")
        self.assertNotIn(b"A123", response.data)
        self.assertNotIn(b"7999", response.data)
        with db() as con:
            con.execute("UPDATE receipts SET id=24 WHERE id=23")
        self.assertEqual(self.client.get(link).status_code, 409)
        self.assertEqual(self.client.get(saved + "/changes.csv").status_code, 409)
        again = self.client.post(url + "/results", data=self.save_form(url))
        self.assertNotEqual(saved, again.location)

    def test_legacy_snapshot_compares_only_known_fields(self):
        import json
        from matching import result_digest

        url = self.upload("문구점,2026-11-28,8000,\n").location
        saved = self.client.post(url + "/results", data=self.save_form(url)).location
        with db() as con:
            row = con.execute("SELECT * FROM ledger_results").fetchone()
            state = json.loads(row["payload"])
            state[0].pop("evidence")
            con.execute("UPDATE ledger_results SET fingerprint=?, payload=?",
                        (result_digest(row["book"], state), json.dumps(state)))
        view = self.client.get(saved).text
        self.assertIn("이전 저장본", view)
        self.assertIn("달라진 행 0건", view)
        with db() as con:
            con.execute("UPDATE receipts SET amount='7000' WHERE id=1")
        self.assertIn("달라진 행 1건", self.client.get(saved).text)
        self.assertEqual(self.results(saved)[0]["영수증 금액(원)"], "8000")

    def test_matched_receipt_details_changed_without_changing_count(self):
        url = self.upload("문구점,2026-11-28,8000,\n").location
        saved = self.client.post(url + "/results", data=self.save_form(url)).location
        with db() as con:
            con.execute("UPDATE receipts SET approval='000016' WHERE id=1")
        view = self.client.get(saved).text
        self.assertIn("달라진 행 1건", view)
        self.assertIn("연결 증빙 정보", view)
        self.assertNotIn("000016", view)

    def unused_csv(self, url, query=""):
        page = self.client.get(url + "/unlinked" + query)
        self.assertEqual(page.status_code, 200)
        link = unescape(re.search(r'href="([^"]+/unlinked\.csv\?[^"]+)"', page.text)[1])
        result = self.client.get(link)
        self.assertEqual(result.status_code, 200)
        data = result.data.decode("utf-8-sig")
        return link, list(csv.DictReader(io.StringIO(data)))

    def test_reverse_view_explains_only_active_receipts_within_the_book_dates(self):
        with db() as con:
            for rid, shop, date, code in [
                (4, "기간전", "2026-11-27", ""),
                (5, "기간후", "2026-11-30", ""),
                (6, "=네거리", "2026-11-29", "+10"),
                (7, "보관함", "2026-11-28", ""),
            ]:
                con.execute("INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?,?)",
                            (rid, str(rid), b"photo", "scan", shop, date, "4500", code, 1))
            con.execute("INSERT INTO receipt_notes(receipt_id, archived) VALUES(7,1)")
        url = self.upload("문구점,2026-11-28,8000,A900\n카페,2026-11-29,1000,\n").location
        link, items = self.unused_csv(url)
        self.assertEqual([i["영수증 번호"] for i in items], ["2", "6"])
        self.assertEqual([i["미연결 구분"] for i in items], ["승인번호 다름", "동일 거래처 없음"])
        self.assertEqual(items[1]["가맹점"], "'=네거리")
        self.assertEqual(items[1]["승인번호"], "'+10")
        self.assertNotIn("photo", str(items))
        self.assertNotIn("scan", str(items))
        self.assertEqual(len(self.unused_csv(url, "?q=a123")[1]), 1)
        self.assertEqual(self.client.get(url + "/unlinked?reason=없음").status_code, 400)
        self.assertEqual(self.client.get(url + "/unlinked?q="+"x"*101).status_code, 400)
        self.assertEqual(self.client.get(url + "/unlinked.csv").status_code, 409)
        with db() as con:
            con.execute("UPDATE receipts SET amount='100' WHERE id=2")
        self.assertEqual(self.client.get(link).status_code, 409)

    def test_unlinked_pages_include_candidates_beyond_fifteen_and_keep_old_results(self):
        with db() as con:
            con.executemany("INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?,?)", [
                (rid, str(rid), b"photo", "", "문구점", "2026-11-28", "8000", "", 1)
                for rid in range(4, 44)
            ])
        url = self.upload("문구점,2026-11-28,8000,\n기타,2026-11-28,700,\n").location
        self.assertNotIn("영수증 43번 연결", self.client.get(url).text)
        self.assertIn("#43 사진", self.client.get(url + "/unlinked?page=2").text)
        link, items = self.unused_csv(url, "?reason=연결+후보+있음&page=2")
        self.assertEqual(len(items), 42)
        self.assertEqual(items[-1]["후보 행 수"], "1")
        view = self.client.get(url + "?evidence=43&candidates=1").text
        self.assertIn("영수증 43번 연결", view)
        self.assertNotIn(">기타<", view)
        proof = re.search(r'name="snapshot" value="(\w+)"', view)[1]
        self.client.post(url + "/1", data={"receipt": "43", "snapshot": proof})
        self.assertEqual(self.results(url)[0]["연결된 영수증"], "43")
        self.assertEqual(self.client.get(link).status_code, 409)
        other = self.unused_csv(url)[1]
        self.assertEqual(len(other), 41)
        self.assertEqual({r["미연결 구분"] for r in other}, {"다른 증빙 연결"})
        self.assertNotIn("43", [r["영수증 번호"] for r in other])
