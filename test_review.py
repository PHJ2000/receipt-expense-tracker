import csv
import io
import tempfile
import unittest

from review_app import app, db, ROOT


class ReviewFlowTest(unittest.TestCase):
    def test_local_ocr_to_confirmed_export(self):
        with tempfile.TemporaryDirectory() as folder:
            app.config.update(TESTING=True, DATABASE=folder + "/test.db")
            client = app.test_client()
            image = (ROOT / "samples/demo.png").read_bytes()
            first = client.post("/upload", data={"receipt": (io.BytesIO(image), "원본.png")})
            self.assertEqual(first.location, "/receipt/1")
            with db() as con:
                row = con.execute("SELECT merchant,day,amount FROM receipts").fetchone()
                self.assertEqual(tuple(row), ("샘플문구점", "2026-11-28", "8000"))
            self.assertEqual(client.get(first.location).status_code, 200)
            self.assertEqual(client.get(first.location + "/image").mimetype, "image/jpeg")
            duplicate = client.post("/upload", data={"receipt": (io.BytesIO(image), "다른이름.png")})
            self.assertEqual(duplicate.location, first.location)
            def exported():
                return list(csv.reader(io.StringIO(client.get("/export.csv").data.decode("utf-8-sig"))))
            self.assertEqual(len(exported()), 1)
            form = dict(merchant="문구점", day="2026-11-28", amount="0", approval="000497")
            self.assertEqual(client.post(first.location + "/confirm", data=form).status_code, 422)
            self.assertEqual(len(exported()), 1)
            form["amount"] = "7500"
            client.post(first.location + "/confirm", data=form)
            client.post(first.location + "/confirm", data=dict(form, amount="9000"))
            self.assertEqual(exported()[1:], [["문구점", "2026-11-28", "7500", "000497"]])
            self.assertEqual(client.get("/").status_code, 200)
