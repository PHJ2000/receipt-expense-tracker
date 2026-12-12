import os
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import app


class AzureCheck(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app.config.update(TESTING=True, DATA_PATH=Path(temp.name))
        self.client = app.test_client()

    def test_invalid_and_empty_report(self):
        self.assertEqual(self.client.post("/upload").status_code, 400)
        self.assertEqual(
            self.client.post(
                "/upload", data={"file": (BytesIO(b"x"), "bad.png")}
            ).status_code,
            415,
        )
        self.assertEqual(self.client.get("/report?month=99&year=2020").status_code, 400)
        self.assertEqual(
            self.client.get("/report?month=01&year=2020").json["total_expense"], 0
        )

    @patch.dict(
        os.environ,
        AZURE_FORM_RECOGNIZER_ENDPOINT="https://example.invalid",
        AZURE_FORM_RECOGNIZER_KEY="test",
    )
    @patch("app.analyze_receipt")
    def test_upload_and_report(self, analyze):
        analyze.return_value = {
            "Merchant Name": "Shop",
            "Transaction Date": "2026-10-15",
            "Total": 14,
            "Items": [],
        }
        response = self.client.post(
            "/upload", data={"file": (BytesIO(b"%PDF-123"), "receipt.pdf")}
        )
        self.assertEqual(response.status_code, 200)
        result = self.client.get("/report?month=10&year=2026").json
        self.assertEqual(result["total_expense"], 14)
        self.assertTrue(Path(result["report_image"]).is_file())
