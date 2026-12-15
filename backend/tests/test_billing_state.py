"""Pure time-boundary checks; database and concurrency are covered separately."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase

from apps.billing.service import effective_state


NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def subscription(**changes):
    fields = dict(source_mode='local_test', trial_started_at=None,
                  trial_ends_at=None, status='active', period_start=None, paid_through_at=None,
                  grace_ends_at=None, provider_state='unresolved', scheduled_cancel=False)
    fields.update(changes)
    return SimpleNamespace(**fields)


class BillingStateTests(TestCase):
    def test_pre_migration_access_remains_legacy(self):
        self.assertEqual(effective_state(None, NOW), 'legacy_unmetered')
        self.assertEqual(effective_state(subscription(source_mode='legacy'), NOW), 'legacy_unmetered')

    def test_trial_expires_at_exact_utc_deadline(self):
        sub = subscription(status='trial', trial_started_at=NOW,
                           trial_ends_at=NOW + timedelta(days=14))
        self.assertEqual(effective_state(sub, sub.trial_ends_at - timedelta(microseconds=1)), 'trial')
        self.assertEqual(effective_state(sub, sub.trial_ends_at), 'restricted')

    def test_null_legacy_deadline_does_not_create_trial(self):
        self.assertEqual(effective_state(subscription(status='trial'), NOW), 'restricted')

    def test_paid_requires_verified_evidence_and_period(self):
        paid = NOW + timedelta(days=30)
        self.assertEqual(effective_state(subscription(paid_through_at=paid), NOW), 'restricted')
        self.assertEqual(effective_state(subscription(paid_through_at=paid, provider_state='verified'), NOW), 'active')
        self.assertEqual(effective_state(subscription(paid_through_at=paid, provider_state='verified'), paid), 'restricted')

    def test_cancel_is_scheduled_without_early_expiry(self):
        sub = subscription(paid_through_at=NOW + timedelta(days=1),
                           provider_state='verified', scheduled_cancel=True)
        self.assertEqual(effective_state(sub, NOW), 'scheduled_cancel')
        self.assertEqual(effective_state(sub, NOW + timedelta(days=1)), 'restricted')

    def test_failed_renewal_grace_is_bounded(self):
        paid = NOW + timedelta(days=1)
        sub = subscription(paid_through_at=paid, grace_ends_at=paid + timedelta(days=7),
                           provider_state='renewal_failed')
        self.assertEqual(effective_state(sub, NOW), 'active')
        self.assertEqual(effective_state(sub, paid), 'grace')
        self.assertEqual(effective_state(sub, sub.grace_ends_at), 'restricted')

    def test_unknown_provider_mode_is_restricted(self):
        self.assertEqual(effective_state(subscription(source_mode='mystery',
                                                     paid_through_at=NOW + timedelta(days=1),
                                                     provider_state='verified'), NOW), 'restricted')

    def test_future_verified_period_is_not_paid_now(self):
        start = NOW + timedelta(days=1)
        sub = subscription(period_start=start, paid_through_at=start + timedelta(days=30),
                           provider_state='verified')
        self.assertEqual(effective_state(sub, NOW), 'restricted')
        self.assertEqual(effective_state(sub, start), 'active')

    def test_scheduled_cancellation_does_not_add_renewal_grace(self):
        paid = NOW + timedelta(days=1)
        sub = subscription(paid_through_at=paid, grace_ends_at=paid + timedelta(days=7),
                           provider_state='renewal_failed', scheduled_cancel=True)
        self.assertEqual(effective_state(sub, NOW), 'scheduled_cancel')
        self.assertEqual(effective_state(sub, paid), 'restricted')
