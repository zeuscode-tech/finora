from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

from django.http import QueryDict
from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from apps.accounts.services import Stale
from apps.reporting.report_token import issue, review
from apps.reporting.report_views import report_parameters


class ReportQueryBoundaryTests(SimpleTestCase):
    first = "3230c82a-05b5-4f62-8fdb-f17a118d2148"
    last = "ec520a36-4f87-4afe-af1e-1927f242e031"

    def test_explicit_scope_is_order_independent(self):
        raw = QueryDict(
            f"account_id={self.last}&account_id={self.first}&"
            "from=2026-03-01&to_exclusive=2026-04-01&comparison=previous"
        )
        self.assertEqual(report_parameters(raw, "cash-flow"), {
            "account_id": [self.first, self.last],
            "from": "2026-03-01", "to_exclusive": "2026-04-01",
            "comparison": "previous",
        })

    def test_ambiguous_or_inapplicable_filters_rejected(self):
        for report_type, value in (
            ("dashboard", "from=2026-03-01"),
            ("cash-flow", "bucket=week&bucket=month"),
            ("cash-flow", "display=consolidated"),
            ("cash-flow", f"account_id={self.first}&account_id={self.first}"),
            ("cash-flow", "as_of=2026-03-01"),
            ("obligations", f"account_id={self.first}"),
        ):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                report_parameters(QueryDict(value), report_type)

    def test_review_preserves_exact_elapsed_anchor_and_revision(self):
        user = SimpleNamespace(pk=7)
        org = UUID(self.first)
        query = {"display": "base_flow", "bucket": "month"}
        anchor = datetime(2026, 3, 1, 12, 14, 22, 7701, tzinfo=UTC)
        projection = {"scope": {"data_revision": 10, "known_at": anchor.isoformat()}, "fingerprint": "a" * 64}
        token = issue(user, org, "cash-flow", query, projection)
        self.assertEqual(review(user, org, "cash-flow", dict(reversed(list(query.items()))), token, 10, "a" * 64), anchor)
        with self.assertRaises(Stale):
            review(user, org, "cash-flow", query, token, 11, "a" * 64)
        with self.assertRaises(ValidationError):
            review(user, org, "cash-flow", {"display": "native", "bucket": "month"}, token, 10, "a" * 64)
