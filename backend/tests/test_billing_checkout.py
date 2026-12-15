import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import BillingInvoice, CheckoutIntent, Plan, Subscription
from apps.fx.models import Currency
from apps.organizations.models import Organization, OrganizationMembership


@override_settings(BILLING_MODE="local_test", BILLING_ENFORCEMENT_ENABLED=True,
                   CACHES={"default":{"BACKEND":"django.core.cache.backends.locmem.LocMemCache"}})
class CheckoutTests(TestCase):
    def setUp(self):
        self.password = "synthetic checkout test phrase !27"
        self.user = get_user_model().objects.create_user(
            "checkout@example.test", self.password, verified_at=timezone.now())
        self.viewer = get_user_model().objects.create_user(
            "checkout-viewer@example.test", self.password, verified_at=timezone.now())
        currency, _ = Currency.objects.get_or_create(
            code="USD", defaults={"name": "US Dollar", "minor_units": 2})
        self.org = Organization.objects.create(name="Synthetic checkout", base_currency=currency,
                                              reporting_start=timezone.now().date(), timezone="UTC")
        self.owner = OrganizationMembership.objects.create(
            organization=self.org, user=self.user, role="owner")
        OrganizationMembership.objects.create(organization=self.org, user=self.viewer, role="viewer")
        self.plan = Plan.objects.create(code="starter", version=271, monthly_price_cents=2900,
                                        catalog_digest="f" * 64, limits={"accounts": 3})
        self.sub = Subscription.objects.create(organization=self.org, plan=self.plan, source_mode="local_test")
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        self.url = f"/api/v1/organizations/{self.org.pk}/billing/checkout"

    def preview(self):
        response = self.api.post(self.url + "/preview", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["ETag"], '"0"')
        self.assertEqual(response.data["monthly_price_cents"], 2900)
        return response.data["review"]

    def confirm(self, review, idem, **data):
        return self.api.post(self.url, {"review": review, "password": self.password, **data},
                             format="json", HTTP_IDEMPOTENCY_KEY=str(idem), HTTP_IF_MATCH='"0"')

    def test_exact_replay_remains_pending_without_ledger_or_invoice_grant(self):
        review, idem = self.preview(), uuid.uuid4()
        response = self.confirm(review, idem)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual((response.data["status"], response.data["quoted_cents"]), ("pending", 2900))
        self.assertEqual(self.confirm(review, idem).data["id"], response.data["id"])
        self.assertEqual(self.confirm(self.preview(), idem).status_code, 409)
        self.assertEqual(self.confirm(self.preview(), uuid.uuid4()).status_code, 409)
        self.assertEqual(self.api.get(self.url + "/" + response.data["id"]).data["status"], "pending")
        self.assertEqual(CheckoutIntent.objects.count(), 1)
        self.assertFalse(BillingInvoice.objects.exists())
        self.sub.refresh_from_db()
        self.assertIsNone(self.sub.paid_through_at)

    def test_rejects_forgery_changed_review_and_revoked_owner(self):
        review = self.preview()
        self.assertEqual(self.confirm(review, uuid.uuid4(), quoted_cents=1).status_code, 400)
        self.assertEqual(self.confirm(review, uuid.uuid4(), password="wrong").status_code, 403)
        Subscription.objects.filter(pk=self.sub.pk).update(revision=1)
        self.assertEqual(self.confirm(review, uuid.uuid4()).status_code, 412)
        self.owner.state = "revoked"
        self.owner.save(update_fields=["state"])
        self.assertEqual(self.confirm(review, uuid.uuid4()).status_code, 404)
        self.assertFalse(CheckoutIntent.objects.exists())

    def test_owner_only_and_default_disabled(self):
        self.api.force_authenticate(self.viewer)
        self.assertEqual(self.api.post(self.url + "/preview", {}, format="json").status_code, 403)
        self.api.force_authenticate(self.user)
        with override_settings(BILLING_MODE="disabled", BILLING_ENFORCEMENT_ENABLED=False):
            self.assertEqual(self.api.post(self.url + "/preview", {}, format="json").status_code, 404)

    def test_scheduled_plan_pins_old_terms_until_paid_renewal_evidence(self):
        from datetime import timedelta
        from apps.billing.provider import LocalTestProvider, canonical_payload
        from apps.billing.webhook import accept_local_event

        now = timezone.now()
        new = Plan.objects.create(code="team", version=271, monthly_price_cents=5900,
                                  catalog_digest="a" * 64, limits={"accounts": 10})
        self.sub.period_start = now - timedelta(days=30)
        self.sub.period_end = self.sub.paid_through_at = now - timedelta(days=1)
        self.sub.scheduled_plan = new
        self.sub.provider_state = "verified"
        self.sub.save()
        review = self.api.post(self.url + "/preview", {}, format="json")
        self.assertEqual(review.status_code, 200, review.content)
        self.assertEqual(review.data["monthly_price_cents"], 5900)
        pending = self.confirm(review.data["review"], uuid.uuid4())
        self.assertEqual(pending.status_code, 201, pending.content)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.plan_id, self.plan.pk)

        secret = "local synthetic fixture only"
        provider = LocalTestProvider(secret)
        stamp = int(timezone.now().timestamp())
        evidence = provider.event(intent_id=pending.data["id"], outcome="paid", occurred_at=stamp)
        payload = {k: v for k, v in vars(evidence).items() if k != "environment"}
        accept_local_event(canonical_payload(payload), timestamp=stamp, signature=provider.sign(payload, stamp),
                           secret=secret, now=stamp)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.plan_id, new.pk)
        self.assertIsNone(self.sub.scheduled_plan_id)
        self.assertEqual(BillingInvoice.objects.get(organization=self.org).total_cents, 5900)

    def test_resume_cancel_requires_verified_current_coverage(self):
        from datetime import timedelta

        self.sub.scheduled_cancel = True
        self.sub.save(update_fields=["scheduled_cancel"])
        changes = f"/api/v1/organizations/{self.org.pk}/billing/changes"
        self.assertEqual(self.api.post(changes, {"resume":True,"expected_revision":0,"password":self.password},
                                      format="json").status_code, 400)
        self.sub.provider_state = "verified"
        self.sub.paid_through_at = timezone.now()+timedelta(days=1)
        self.sub.save(update_fields=["provider_state", "paid_through_at"])
        ok=self.api.post(changes, {"resume":True,"expected_revision":0,"password":self.password}, format="json")
        self.assertEqual(ok.status_code, 200, ok.content)
        self.sub.refresh_from_db()
        self.assertFalse(self.sub.scheduled_cancel)
        self.assertEqual(self.sub.subscriptionevent_set.get().reason, "resume_paid_period")
        self.assertFalse(BillingInvoice.objects.exists())
