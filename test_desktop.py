"""Real document, workbook, vault, concurrent review and migration exercises."""

import csv
import hashlib
import io
import json
import re
import secrets
import sqlite3
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path

import openpyxl
import xlsxwriter
from PIL import Image

from imports import parse_ledger
from ledger import reconcile
from review_app import ROOT, app, db, upload_document
from scanner import ScanError
from vault import decrypt
from workspace import database


def xlsx(rows, approval_column=None):
    target = io.BytesIO()
    wb = xlsxwriter.Workbook(target, {"in_memory": True})
    sheet = wb.add_worksheet()
    day = wb.add_format({"num_format": "yyyy-mm-dd"})
    code = wb.add_format({"num_format": "00000000"})
    for i, row in enumerate(rows):
        for j, item in enumerate(row):
            fmt = (
                day
                if isinstance(item, datetime)
                else code
                if j == approval_column and i
                else None
            )
            sheet.write(i, j, item, fmt)
    wb.close()
    return target.getvalue()


def pdf(n):
    original = Image.open(ROOT / "samples/demo.png").convert("RGB")
    out = io.BytesIO()
    original.save(
        out, "PDF", resolution=120, save_all=True, append_images=[original] * (n - 1)
    )
    return out.getvalue()


class StatementInputs(unittest.TestCase):
    def test_cp949_and_unique_mapping(self):
        raw = '사용처,이용일,승인금액,카드승인번호\n아침밥,20260301,"1,700원",0012'
        self.assertEqual(
            parse_ledger(raw.encode("cp949")), [("아침밥", "2026-03-01", 1700, "0012")]
        )
        amb = "사용처,거래일,승인금액,청구금액\n역전,2026/07/15,8000,2100".encode()
        with self.assertRaises(ValueError):
            parse_ledger(amb)
        self.assertEqual(
            parse_ledger(amb, {"amount": "청구금액"}),
            [("역전", "2026-07-15", 2100, "")],
        )

    def test_native_excel_types_and_missing_data(self):
        raw = xlsx(
            [
                ["식당", "발생일", "금액", "승인번호"],
                ["문구점", datetime(2024, 2, 29), 2400, 83],
            ],
            approval_column=3,
        )
        mapping = {"merchant": "식당", "day": "발생일"}
        self.assertEqual(
            parse_ledger(raw, mapping), [("문구점", "2024-02-29", 2400, "00000083")]
        )
        self.assertEqual(parse_ledger(raw, {**mapping, "approval": "-"})[0][3], "")
        for row in [
            ["x", "2026-01-02", "=1+1"],
            ["x", "2026-12-34", 10],
            ["x", "2026-01-01", -10],
            ["x", "2026-01-01", 1.5],
        ]:
            with self.assertRaises(ValueError):
                parse_ledger(xlsx([["가맹점", "거래일", "금액(원)"], row]))

    def test_repeated_or_malformed_columns(self):
        for content in [
            b"PK-not-excel",
            "가맹점,거래일,금액,금액\n곳,20260101,1,2".encode(),
            "가맹점,거래일,금액\n곳,20260101,1,2".encode(),
            ("가맹점,거래일,금액\n" + "문구,20261210,2\n" * 5001).encode(),
        ]:
            with self.assertRaises(ValueError):
                parse_ledger(content)

    def test_busy_shop_no_cross_product_or_guesses(self):
        with database(":memory:") as con:
            con.executemany(
                "INSERT into receipts VALUES(?,?,X'00','','가 맹점','2026-11-12','5200',?,1)",
                ((i, str(i), str(i).zfill(8)) for i in range(1, 5001)),
            )
            for codes in (True, False):
                book = str(codes)
                con.executemany(
                    "INSERT into ledger_rows VALUES(?,?,'가  맹점','2026-11-12',5200,?,NULL)",
                    (
                        (book, i, str(i).zfill(8) if codes else "")
                        for i in range(1, 5001)
                    ),
                )
                rows = reconcile(con, book)
                if codes:
                    self.assertEqual(
                        [r["match"]["id"] for r in rows], list(range(1, 5001))
                    )
                else:
                    self.assertTrue(
                        all(
                            r["status"] == "수동 확인" and r["available"] == 5000
                            for r in rows
                        )
                    )
                    self.assertEqual(
                        reconcile(con, book, 4999)[0]["options"][0]["id"], 4999
                    )


class DesktopFlow(unittest.TestCase):
    def test_stale_report_is_not_exported(self):
        page = self.client.get("/report").text
        current = re.search(r'name="fingerprint" value="(\w+)"', page)[1]
        self.client.post("/receipt/1/correct", data=dict(self.common, amount="4999"))
        result = self.client.post(
            "/report/download", data={"format": "xlsx", "fingerprint": current}
        )
        self.assertEqual(result.status_code, 409)
        self.assertIn("내역이 바뀌었습니다", result.text)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "개인 장부" / "review.sqlite3"
        app.config.update(TESTING=True, DATABASE=self.path)
        self.client = app.test_client()
        with db() as con:
            con.execute(
                "INSERT INTO receipts VALUES(1,'old',X'00','','책마을','2026-11-28','4500','000023',1)"
            )
            con.execute(
                "INSERT INTO ledger_rows VALUES('book',1,'책마을','2026-11-28',4500,'000023',1)"
            )
        self.common = {
            "merchant": "책마을",
            "day": "2026-11-28",
            "amount": "4500",
            "approval": "000023",
            "revision": "0",
            "reason": "업무 확인",
            "category": "도서·교육",
            "project": "가을 전시",
            "purpose": "교육 자료",
        }

    def monthly_form(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return {
            "fingerprint": re.search(
                r'name="fingerprint" value="(\w+)"', response.text
            )[1]
        }

    def test_compare_december_with_january_without_detail_leak(self):
        with db() as con:
            for i, day, kind, cost in [
                (2, "2026-12-31", "교통", "2000"),
                (3, "2026-12-01", "숙박", "30000"),
                (4, "2027-01-01", "교통", "1000"),
                (5, "2027-01-31", "식비", "5000"),
            ]:
                con.execute(
                    "INSERT INTO receipts VALUES(?,?,?,?,?,?,?,?,?)",
                    (i, str(i), b"img", "", "비공개 가맹점", day, cost, "000777", 1),
                )
                con.execute(
                    "INSERT INTO receipt_notes(receipt_id,category,project,purpose) VALUES(?,?,?,?)",
                    (i, kind, "봄 행사", "가족 메모"),
                )
        url = "/report/compare?month=2027-01&project=봄+행사&q=가족"
        response = self.client.post(url, data=self.monthly_form(url))
        table = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(
            [r[0] for r in table], ["분류", "숙박", "식비", "교통", "합계"]
        )
        self.assertEqual(
            table[-1][1:], ["2026-12", "2", "32000", "2027-01", "2", "6000", "-26000"]
        )
        for private in ["비공개", "가족", "봄", "000777"]:
            self.assertNotIn(private, response.text)
        response = self.client.get(url + "&category=교통")
        self.assertIn("-1,000원", response.text)
        self.assertNotIn("숙박", response.text)
        self.assertNotIn("교통", self.client.get(url.replace("봄", "다른")).text)
        self.assertNotIn("교통", self.client.get(url.replace("가족", "다른")).text)

    def test_monthly_compare_excludes_drafts_and_archives(self):
        with db() as con:
            con.execute(
                "INSERT INTO receipts VALUES(2,'d',X'00','','미확정','2026-12-01','5000','',0)"
            )
            con.execute(
                "INSERT INTO receipts VALUES(3,'e',X'00','','보관','2026-12-01','12000','',1)"
            )
            con.execute("INSERT INTO receipt_notes(receipt_id,archived) VALUES(3,1)")
        page = self.client.get("/report/compare?month=2026-12").text
        self.assertIn("-4,500원", page)
        self.assertIn("2026-12 · 0건", page)
        self.assertNotIn("12,000원", page)
        self.assertIn(
            "2026-12 전월과 비교", self.client.get("/report?month=2026-12").text
        )

    def test_monthly_compare_checks_both_months_before_export(self):
        url = "/report/compare?month=2026-12"
        stamp = self.monthly_form(url)
        with db() as con:
            con.execute("UPDATE receipts SET amount='4501' WHERE id=1")
        self.assertEqual(self.client.post(url, data=stamp).status_code, 409)
        stamp = self.monthly_form(url)
        with db() as con:
            con.execute(
                "INSERT INTO receipts VALUES(2,'d',X'00','','서점','2026-12-01','5000','',1)"
            )
        self.assertEqual(self.client.post(url, data=stamp).status_code, 409)
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertEqual(
            self.client.post(url, data=self.monthly_form(url)).status_code, 200
        )

    def test_monthly_compare_has_no_ambiguous_period(self):
        for query in [
            "",
            "month=0001-01",
            "month=2024-13",
            "month=2024-02&state=archive",
        ]:
            self.assertEqual(
                self.client.get("/report/compare?" + query).status_code, 400
            )
        self.assertIn(
            "두 달 모두 확정", self.client.get("/report/compare?month=2024-02").text
        )

    def test_document_roundtrip_duplicate_and_page_limits(self):
        raw = pdf(2)
        ids, created = upload_document(raw)
        self.assertEqual((ids, created), ([2, 3], 2))
        self.assertEqual(upload_document(raw), ([2, 3], 0))
        with self.assertRaises(ScanError):
            upload_document(pdf(13))
        with self.assertRaises(ScanError):
            upload_document(b"%PDF-invalid")
        with self.assertRaises(ScanError):
            upload_document(b"x" * (10 * 1024 * 1024 + 1))
        with db() as con:
            self.assertEqual(
                con.execute("SELECT count(*) FROM receipts").fetchone()[0], 3
            )
            for r in con.execute("SELECT image FROM receipts WHERE id>1"):
                with Image.open(io.BytesIO(r[0])) as img:
                    self.assertEqual(img.format, "JPEG")
                    self.assertFalse(img.getexif())
                    img.verify()

    def test_preview_metadata_does_not_leak(self):
        original = Image.open(ROOT / "samples/demo.png")
        exif = original.getexif()
        exif[270] = "internal-caption"
        exif[274] = 6
        binary = io.BytesIO()
        original.save(binary, format="JPEG", exif=exif.tobytes())
        ids, added = upload_document(binary.getvalue())
        self.assertEqual(added, 1)
        with db() as con:
            jpeg = con.execute("SELECT image FROM receipts WHERE id=?", ids).fetchone()[
                0
            ]
        self.assertNotIn(b"internal-caption", jpeg)
        img = Image.open(io.BytesIO(jpeg))
        self.assertEqual(img.size, (520, 840))

    def test_labels_keep_manual_match_and_activity(self):
        result = self.client.post("/receipt/1/correct", data=self.common)
        self.assertEqual(result.status_code, 302)
        self.assertIn(
            "4,500원",
            self.client.get("/report?project=가을+전시&category=도서·교육").text,
        )
        self.assertNotIn("책마을", self.client.get("/report?project=다른").text)
        self.assertIn("책마을", self.client.get("/?q=교육+자료").text)
        with db() as con:
            self.assertEqual(reconcile(con, "book")[0]["chosen"], 1)
            self.assertEqual(
                con.execute("select category from revision_notes").fetchone()[0],
                "미분류",
            )

    def test_archive_excludes_active_data_and_checks_revision(self):
        def request(rev, action):
            return self.client.post(
                "/receipt/1/archive",
                data={"revision": rev, "action": action, "reason": "잘못 올림"},
            )

        self.assertEqual(request(0, "remove").status_code, 302)
        self.assertEqual(request(0, "restore").status_code, 409)
        self.assertIn("책마을", self.client.get("/?state=archive").text)
        self.assertNotIn("책마을", self.client.get("/export.csv?state=archive").text)
        self.assertNotIn("책마을", self.client.get("/report").text)
        with db() as con:
            self.assertEqual(reconcile(con, "book")[0]["status"], "증빙 누락")
        self.assertEqual(request(1, "restore").status_code, 302)
        self.assertEqual(
            self.client.post("/receipt/1/correct", data=self.common).status_code, 409
        )
        self.assertIn("책마을", self.client.get("/export.csv").text)

    def test_discard_is_explicit_and_receipt_ids_are_not_reused(self):
        route = "/receipt/1/archive"
        purge = {"revision": "1", "action": "purge"}
        self.client.post(
            route, data={"revision": 0, "action": "remove", "reason": "중복"}
        )
        self.assertEqual(self.client.post(route, data=purge).status_code, 422)
        self.assertEqual(
            self.client.post(route, data=dict(purge, confirm="삭제 1")).status_code, 302
        )
        self.assertEqual(self.client.get("/receipt/1").status_code, 404)
        self.assertGreater(
            upload_document((ROOT / "samples/demo.png").read_bytes())[0][0], 1
        )
        with db() as con:
            for table in ("revisions", "revision_notes", "receipt_notes"):
                self.assertIsNone(
                    con.execute(f"select 1 from {table} where receipt_id=1").fetchone()
                )
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_same_revision_race(self):
        def post(n):
            with app.test_client() as client:
                return client.post(
                    "/receipt/1/correct", data=dict(self.common, amount=str(n + 4600))
                ).status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sorted(pool.map(post, range(6))), [302] + [409] * 5)
        with db() as con:
            self.assertEqual(
                con.execute("select count(*) from revisions").fetchone()[0], 1
            )

    def test_export_boundaries_workbook_and_photo_zip(self):
        self.client.post(
            "/receipt/1/correct",
            data=dict(
                self.common,
                merchant="=A1",
                purpose="=1+3",
                project="https://example.org",
            ),
        )

        def send(**params):
            return self.client.post("/report/download", data=params)

        self.assertEqual(send(format="zip").status_code, 422)
        self.assertEqual(send(format="xlsx-invalid").status_code, 400)
        data = send(format="xlsx")
        with data:
            t = openpyxl.load_workbook(io.BytesIO(data.data)).worksheets[1]
            self.assertEqual(
                (t["C5"].value, t["C5"].data_type, t["F5"].value), ("=A1", "s", 4500)
            )
            self.assertIsNone(t["E5"].hyperlink)
            self.assertEqual(t.max_column, 6)
        private = send(format="zip", images="1", private="1")
        with private, zipfile.ZipFile(io.BytesIO(private.data)) as archive:
            meta = json.loads(archive.read("report.json"))
            self.assertEqual(meta["total_krw"], 4500)
            t = openpyxl.load_workbook(
                io.BytesIO(archive.read("receipts.xlsx"))
            ).worksheets[1]
            self.assertEqual((t["G5"].value, t["H5"].data_type), ("000023", "s"))
            for line in archive.read("SHA256SUMS.txt").decode().splitlines():
                fingerprint, path = line.split("  ")
                self.assertEqual(
                    hashlib.sha256(archive.read(path)).hexdigest(), fingerprint
                )
        self.assertEqual(
            list(csv.reader(io.StringIO(self.client.get("/export.csv").text)))[1][0],
            "'=A1",
        )

    def test_restore_rejects_bad_keys_and_truncation(self):
        password = secrets.token_urlsafe(28)

        def send(p, q):
            return self.client.post("/backup", data={"password": p, "again": q})

        self.assertEqual(send("x", "x").status_code, 422)
        self.assertEqual(send(password, "other").status_code, 422)
        file = self.folder / "snapshot.rsn"
        target = self.folder / "복구" / "review.sqlite3"
        with send(password, password) as response:
            self.assertEqual(response.status_code, 200)
            raw = response.data
        self.assertNotIn("책마을".encode(), raw)
        for data, key in [
            (raw, password + "x"),
            (raw[:-1], password),
            (raw[:20], password),
            (raw[:52] + b"bad" + raw[55:], password),
        ]:
            file.write_bytes(data)
            with self.assertRaises(ValueError):
                decrypt(file, target, key)
            self.assertFalse(target.exists())
        file.write_bytes(raw)
        self.assertEqual(decrypt(file, target, password), 1)
        with self.assertRaises(FileExistsError):
            decrypt(file, target, password)
        with closing(sqlite3.connect(target)) as c:
            self.assertEqual(
                c.execute("select approval from receipts").fetchone()[0], "000023"
            )


class CrossCheck(unittest.TestCase):
    def test_index_matches_direct_pairwise_matching(self):
        from collections import Counter
        from random import Random

        rng = Random(8127)
        with database(":memory:") as con:
            for n in range(1000):

                def batch():
                    return {
                        i: (
                            rng.choice(["다온", "모아"]),
                            rng.choice([1100, 1100, 7200, 3000]),
                            rng.choice(["", "", "7777", "0808", "0009"]),
                        )
                        for i in range(1, rng.randint(2, 21))
                    }

                receipts = batch()
                ledger = batch()
                con.execute("DELETE FROM receipts")
                con.execute("DELETE FROM ledger_rows")
                con.executemany(
                    "INSERT INTO receipts VALUES(?,?,X'00','',?,'2026-03-01',?,?,1)",
                    ((i, str(i), *v) for i, v in receipts.items()),
                )
                con.executemany(
                    "INSERT INTO ledger_rows VALUES('b',?,?,'2026-03-01',?,?,null)",
                    ((i, *v) for i, v in ledger.items()),
                )
                paired = {}
                used = set()

                def same_store(items, receipts=receipts, used=used):
                    seller, _, number = items
                    return {
                        i
                        for i, (shop, _, approval) in receipts.items()
                        if seller == shop
                        and not (approval and number and approval != number)
                        and i not in used
                    }

                if n % 3 == 0:
                    choices = same_store(ledger[1])
                    if choices:
                        paired[1] = min(choices)
                        used.add(paired[1])
                        con.execute(
                            "UPDATE ledger_rows SET chosen=? WHERE seq=1", (paired[1],)
                        )
                disputed_rows, disputed_receipts = set(), set()
                for mode in [2, 1]:
                    links = {
                        seq: [
                            i
                            for i in same_store(row)
                            if row[mode] and receipts[i][mode] == row[mode]
                        ]
                        for seq, row in ledger.items()
                        if seq not in paired
                    }
                    counts = Counter(i for ids in links.values() for i in ids)
                    for seq, ids in links.items():
                        unique = len(ids) == 1 and counts[ids[0]] == 1
                        if mode == 2 and ids and not unique:
                            disputed_rows.add(seq)
                            disputed_receipts.update(ids)
                        if (
                            unique
                            and seq not in disputed_rows
                            and ids[0] not in disputed_receipts
                        ):
                            paired[seq] = ids[0]
                            used.add(ids[0])
                actual = reconcile(con, "b")
                matches = {r["seq"]: r["match"]["id"] for r in actual if r["match"]}
                self.assertEqual(matches, paired, n)
                for r in actual:
                    if not r["match"]:
                        self.assertEqual(
                            r["available"], len(same_store(ledger[r["seq"]]))
                        )
                self.assertEqual(len(matches), len(set(matches.values())))


class DesktopBundle(unittest.TestCase):
    def test_packaged_templates_cover_every_workspace_screen(self):
        from scripts.desktop import ASSETS

        listed = ASSETS["templates"].split()
        self.assertCountEqual(listed, app.jinja_env.list_templates())
        for folder, names in ASSETS.items():
            for name in names.split():
                path = ROOT / folder / name
                self.assertTrue(path.is_file(), str(path))
