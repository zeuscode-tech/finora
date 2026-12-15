"""Independent bounded renderer cases. Financial values come from the projection, not a second calculator."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from apps.reporting import evidence, render


class RenderSafety(TestCase):
    def setUp(self):
        now = datetime(2026, 1, 10, tzinfo=UTC)
        self.s = SimpleNamespace(
            report_type="cash-flow",
            status="incomplete",
            pk=uuid4(),
            data_revision=4,
            fingerprint="a" * 64,
            evidence_count=1,
            evidence_digest="b" * 64,
            captured_at=now,
            expires_at=now + timedelta(hours=24),
        )
        self.d = {
            "scope": {
                "organization_id": str(uuid4()),
                "organization_name": "Бишкек",
                "from": "2025-04-01",
                "to_exclusive": "2025-05-01",
                "start": "2025-04-01T00:00:00+00:00",
                "end_exclusive": "2025-05-01T00:00:00+00:00",
                "known_at": now.isoformat(),
                "timezone": "UTC",
                "partial_day": False,
                "account_scope": "all",
                "account_ids": [],
                "policy": "test",
                "currency_mode": "flow_only",
                "base_currency": "USD",
                "comparison": "none",
                "display": "native",
                "bucket": "day",
            },
            "issues": ["MISSING_FX"],
            "accounts": [],
            "native": {"USD": {"net": "-0.37", "closing": "0.00"}},
            "base_flow": None,
            "comparison": None,
            "categories": [],
            "activity": [],
            "buckets": [],
            "obligations": None,
        }

    def test_csv_text_neutralized_exact_signed_decimals_preserved(self):
        labels = [
            "=SUM(2,3)",
            "  @prefix",
            "\t+4",
            "\ufeff  -2+3",
            "＋SUM(1,2)",
            'ordinary "label",\nБишкек',
        ]
        self.d["scope"]["organization_name"] = "@corp"
        self.d["categories"] = [{"name": " +untrusted label", "kind": "operating_expense"}]
        self.d["accounts"] = [{"name": v, "currency": "USD", "closing": "-0.37"} for v in labels]
        self.d["obligations"] = {"items": [{"counterparty": "=vendor"}]}
        row = {
            "type": "posting",
            "source_id": str(uuid4()),
            "currency": "USD",
            "native_amount": "-0.37",
            "label": labels[-1],
            "description": "=source",
            "synthetic_filename": "@statement.csv",
        }
        with patch.object(evidence, "all_rows", return_value=iter([row])):
            data = list(
                csv.DictReader(
                    io.StringIO(render.csv_bytes(self.s, self.d, self.s.captured_at).decode())
                )
            )
        self.assertEqual(
            [r["value"] for r in data if r["field"] == "name" and r["path"].startswith("accounts[")],
            ["'" + v for v in labels[:-1]] + [labels[-1]],
        )
        self.assertTrue(
            all(
                r["value"] == "-0.37"
                for r in data
                if r["field"] == "closing" and r["path"].startswith("accounts[")
            )
        )
        self.assertTrue(any(r["value"] == "0.00" for r in data if r["path"] == "native.USD.closing"))
        for path, expected in (
            ("scope.organization_name", "'@corp"),
            ("categories[0].name", "' +untrusted label"),
            ("obligations.items[0].counterparty", "'=vendor"),
        ):
            self.assertEqual(next(r["value"] for r in data if r["path"] == path), expected)
        self.assertTrue(
            data[-1]["details_json"].startswith("{")
        )  # A data object, not a formula at the cell boundary.
        self.assertEqual(json.loads(data[-1]["details_json"]), row)
        self.assertTrue(any(r["value"] == "" for r in data if r["path"] == "base_flow"))

    def test_render_limits_fail_instead_of_publishing_truncated_report(self):
        self.d["accounts"] = [
            {
                "name": "Synthetic long account " + str(i),
                "currency": "USD",
                "closing": "1.00",
                "account_id": str(uuid4()),
            }
            for i in range(100)
        ]
        with patch.object(render, "PDF_PAGES", 1), self.assertRaises(render.RenderLimit):
            render.pdf_bytes(self.s, self.d, self.s.captured_at)
        with patch.object(render, "CSV_ROWS", 15), self.assertRaises(render.RenderLimit):
            render.csv_bytes(self.s, self.d, self.s.captured_at)

    def test_pdf_uses_local_font_and_explicit_unsupported_character_failure(self):
        pdf = render.pdf_bytes(self.s, self.d, self.s.captured_at)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"/FontFile2", pdf)
        self.assertNotIn(b"/URI", pdf)
        self.assertEqual(pdf, render.pdf_bytes(self.s, self.d, self.s.captured_at))
        self.d["scope"]["organization_name"] = "Not in bundled font: \U0001faa9"
        with self.assertRaises(render.UnsupportedText):
            render.pdf_bytes(self.s, self.d, self.s.captured_at)

    def test_selector_currency_follows_source_kind_not_cross_currency_aliases(self):
        r = {"type": "obligation_settlement", "native_currency": "USD", "obligation_currency": "EUR"}
        self.assertIn("currency=EUR", evidence._indices(r)[0])
        self.assertNotIn("currency=USD", evidence._indices(r)[0])
        cash = r | {"type": "settlement"}
        self.assertIn("currency=USD", evidence._indices(cash)[0])
        self.assertNotIn("currency=EUR", evidence._indices(cash)[0])
