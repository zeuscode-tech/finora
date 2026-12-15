from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from apps.billing.quota import (
    AccessExpired,
    FeatureNotIncluded,
    QuotaExceeded,
    check_connection_growth,
    require_growth,
)


class GrowthPolicyTests(SimpleTestCase):
    @override_settings(BILLING_ENFORCEMENT_ENABLED=False)
    def test_disabled_mode_is_no_op_without_database(self):
        self.assertIsNone(require_growth(object(), "bank.rule.author"))
        check_connection_growth(object())

    def test_starter_cannot_author_or_sync_but_can_create_obligation(self):
        with patch("apps.billing.quota.effective", return_value=SimpleNamespace(code="starter")):
            for action in ("bank.rule.author", "bank.sync", "bank.connection.create", "bank.schedule.enable"):
                with self.subTest(action=action), self.assertRaises(FeatureNotIncluded) as exc:
                    require_growth(object(), action)
                self.assertEqual(exc.exception.get_codes()["reason"], "plan_denied")
            self.assertEqual(require_growth(object(), "obligation.create").code, "starter")

    def test_expired_state_blocks_nonessential_growth(self):
        with patch("apps.billing.quota.effective", side_effect=AccessExpired):
            for action in ("obligation.create", "assistant.thread.create", "assistant.question.submit"):
                with self.subTest(action=action), self.assertRaises(AccessExpired):
                    require_growth(object(), action)

    def test_managed_team_connection_cap_counts_only_nonrevoked_connections(self):
        org = object()
        with patch("apps.billing.quota.effective", return_value=SimpleNamespace(code="team")), patch(
            "apps.integration.models.IntegrationConnection.objects"
        ) as qs:
            active = qs.filter.return_value.exclude.return_value
            active.count.side_effect = (0, 1)
            check_connection_growth(org)
            with self.assertRaises(QuotaExceeded) as exc:
                check_connection_growth(org)
            qs.filter.assert_called_with(organization=org)
            qs.filter.return_value.exclude.assert_called_with(state="revoked")
            self.assertEqual(exc.exception.get_codes()["metric"], "quota_exceeded")
