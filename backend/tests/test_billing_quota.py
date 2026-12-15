"""PostgreSQL admissions against durable identities and UTC usage windows."""
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.contrib.auth import get_user_model
from django.utils import timezone as django_timezone
from rest_framework.exceptions import APIException
from apps.fx.models import Currency
from apps.organizations.services import create_org
from apps.billing.models import Plan, Subscription, UsageEvent, UsageWindow
from apps.billing.quota import admit_original, check_original_batch, check_growth, AccessExpired, QuotaExceeded

@override_settings(BILLING_ENFORCEMENT_ENABLED=True)
class QuotaAdmissions(TransactionTestCase):
    def setUp(self):
        Currency.objects.create(code='USD',name='US Dollar',minor_units=2)
        self.user = get_user_model().objects.create_user('quota-owner@example.test','A strong synthetic password!97',verified_at=django_timezone.now())
        self.org = create_org(self.user,{'name':'Quota fixture','base_currency':'USD','timezone':'UTC','reporting_start':'2026-01-01'},uuid.uuid4())
        self.plan = Plan.objects.create(code='quota_fixture',version=1,limits={'postings':2,'accounts':3,'seats':2})
        Subscription.objects.create(organization=self.org,plan=self.plan,source_mode='local_test',trial_started_at=django_timezone.now(),trial_ends_at=datetime(2030,1,1,tzinfo=timezone.utc))
        self.now = datetime(2026,12,15,tzinfo=timezone.utc)

    def test_duplicate_identity_consumes_exactly_once(self):
        identity=uuid.uuid4()
        with transaction.atomic():
            self.assertTrue(admit_original(self.org,self.user,identity,now=self.now))
            self.assertFalse(admit_original(self.org,self.user,identity,now=self.now))
        self.assertEqual(UsageWindow.objects.get(organization=self.org).consumed,1)
        self.assertEqual(UsageEvent.objects.filter(organization=self.org).count(),1)

    def test_batch_denied_whole_and_no_usage_changed(self):
        with self.assertRaises(QuotaExceeded):
            check_original_batch(self.org,3,now=self.now)
        self.assertFalse(UsageEvent.objects.exists())
        self.assertFalse(UsageWindow.objects.exists())

    def test_month_rollover_uses_recording_utc_time(self):
        with transaction.atomic():
            admit_original(self.org,self.user,uuid.uuid4(),now=datetime(2026,12,31,23,59,59,tzinfo=timezone.utc))
            admit_original(self.org,self.user,uuid.uuid4(),now=datetime(2027,1,1,0,0,0,tzinfo=timezone.utc))
        self.assertEqual(UsageWindow.objects.filter(organization=self.org).count(),2)

    def test_account_and_seat_caps(self):
        check_growth(self.org,'active_accounts',2)
        with self.assertRaises(QuotaExceeded):
            check_growth(self.org,'active_accounts',3)
        with self.assertRaises(QuotaExceeded):
            check_growth(self.org,'seats',2)

    def test_trial_deadline_restricts_new_admissions(self):
        Subscription.objects.filter(organization=self.org).update(trial_ends_at=self.now)
        with self.assertRaises(AccessExpired):
            with transaction.atomic():
                admit_original(self.org,self.user,uuid.uuid4(),now=self.now)
        self.assertFalse(UsageEvent.objects.exists())

    def test_parallel_last_slot_has_one_winner(self):
        first=uuid.uuid4()
        with transaction.atomic():
            admit_original(self.org,self.user,first,now=self.now)
        barrier=threading.Barrier(2)
        def worker():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                with transaction.atomic():
                    admit_original(self.org,self.user,uuid.uuid4(),now=self.now)
                return 'admitted'
            except QuotaExceeded:
                return 'denied'
            finally:
                connection.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:worker(),range(2)))
        self.assertCountEqual(results,['admitted','denied'])
        self.assertEqual(UsageWindow.objects.get(organization=self.org).consumed,2)
        self.assertEqual(UsageEvent.objects.filter(organization=self.org).count(),2)

    def _race_growth(self, mutate):
        self.assertEqual(connection.vendor, "postgresql")
        barrier = threading.Barrier(2)

        def worker(index):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                mutate(index)
                return "admitted"
            except QuotaExceeded:
                return "denied"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(worker, range(2))), ["admitted", "denied"])

    def test_concurrent_last_seat_is_reserved_once_by_invite_service(self):
        from apps.organizations.models import Invitation
        from apps.organizations.services import invite

        self._race_growth(lambda i: invite(self.user, self.org.pk, f"candidate-{i}@example.test", "viewer", uuid.uuid4()))
        self.assertEqual(Invitation.objects.filter(organization=self.org, revoked_at__isnull=True).count(), 1)

    def _create_account(self, name, actor=None):
        from apps.accounts.services import create

        return create(actor or self.user, self.org.pk, {
            "name": name, "type": "bank", "currency": "USD",
            "opening_on": "2026-01-01", "opening_balance": "0.00",
        }, str(uuid.uuid4()), uuid.uuid4())

    def test_concurrent_last_account_slot_is_consumed_once_by_create_service(self):
        from apps.accounts.models import FinancialAccount

        self._create_account("Existing account A")
        self._create_account("Existing account B")
        self._race_growth(lambda i: self._create_account(f"Racing account {i}"))
        self.assertEqual(FinancialAccount.objects.filter(organization=self.org, state="active").count(), 3)

    def test_above_downgrade_limit_retains_rows_and_rejects_growth(self):
        from apps.accounts.models import FinancialAccount

        self._create_account("Retained account A")
        self._create_account("Retained account B")
        lower = Plan.objects.create(code="lower_fixture", version=1, limits={"accounts": 1, "postings": 1, "seats": 1})
        # Lifecycle projection verification is covered separately; exercise growth after the new plan is effective.
        Subscription.objects.filter(organization=self.org).update(plan=lower)
        with self.assertRaises(QuotaExceeded):
            self._create_account("Rejected new account")
        self.assertQuerySetEqual(FinancialAccount.objects.filter(organization=self.org).order_by("name"),
                                 ["Retained account A", "Retained account B"], transform=lambda a: a.name)

    def test_revoked_tenant_editor_cannot_consume_capacity(self):
        from apps.accounts.models import FinancialAccount
        from apps.organizations.models import OrganizationMembership

        editor = get_user_model().objects.create_user("revoked-quota@example.test", verified_at=django_timezone.now())
        OrganizationMembership.objects.create(organization=self.org, user=editor, role="editor", state="revoked",
                                              revoked_at=django_timezone.now())
        with self.assertRaises(APIException) as ctx:
            self._create_account("Unauthorized new account", actor=editor)
        self.assertIn(ctx.exception.status_code, (403, 404))
        self.assertFalse(FinancialAccount.objects.filter(organization=self.org).exists())
