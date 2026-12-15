"""Read-only synthetic billing evidence check; never contacts a provider."""
import json
import uuid

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q

from apps.billing.models import BillingInvoice, BillingProviderEvent, Subscription
from apps.organizations.models import Organization, OrganizationMembership


class Command(BaseCommand):
    help = "Compare one owner's local simulated invoice history to recorded provider evidence (read only)."

    def add_arguments(self, parser):
        parser.add_argument("--organization", required=True, type=uuid.UUID)
        parser.add_argument("--owner", required=True, help="Verified current owner email")

    def handle(self, *args, **options):
        if settings.BILLING_MODE != "local_test" or not settings.BILLING_ENFORCEMENT_ENABLED:
            raise CommandError("Requires explicitly isolated local_test billing mode")
        with transaction.atomic():
            org = Organization.objects.select_for_update().filter(
                pk=options["organization"], status="active").first()
            if org is None or not OrganizationMembership.objects.filter(
                organization=org, user__email=options["owner"], role="owner",
                state="active", user__verified_at__isnull=False,
            ).exists():
                raise CommandError("Organization unavailable in verified owner scope")
            sub = Subscription.objects.filter(organization=org, source_mode="local_test").first()
            if sub is None:
                raise CommandError("No isolated local_test subscription")
            events = BillingProviderEvent.objects.filter(
                organization=org, provider="local_test", environment="local_test", merchant_namespace="local")
            invoices = BillingInvoice.objects.filter(organization=org, provider="local_test")
            paid = events.filter(status="processed", event_type="paid")
            paid_invoices = invoices.filter(subscription=sub, status="simulated_paid")
            missing = paid.annotate(linked=Exists(paid_invoices.filter(
                external_invoice_id=OuterRef("event_id")))).filter(linked=False).count()
            orphaned = invoices.annotate(linked=Exists(paid.filter(
                event_id=OuterRef("external_invoice_id")))).filter(linked=False).count()
            invalid = paid_invoices.filter(
                Q(period_start__isnull=True) | Q(period_end__isnull=True) |
                Q(period_end__lte=F("period_start")) | Q(total_cents__isnull=True) |
                Q(paid_cents__isnull=True) | ~Q(paid_cents=F("total_cents")) |
                Q(subtotal_cents__isnull=True) | ~Q(subtotal_cents=F("total_cents")) |
                Q(tax_cents__isnull=False)
            ).count()
            latest = paid_invoices.order_by("-period_end", "-pk").first()
            coverage_gap = (
                sub.paid_through_at is not None if latest is None
                else latest.period_end != sub.paid_through_at
            )
            unresolved = list(events.filter(status__in=("unresolved", "stale")).order_by(
                "status", "safe_reason").values("status", "safe_reason").annotate(count=Count("pk")))
            result = {"mode": "local_test", "assessment": "recorded_local_evidence_only",
                      "missing_invoices": missing, "invoices_without_evidence": orphaned,
                      "invalid_invoice_terms": invalid, "coverage_mismatch": coverage_gap,
                      "review_queue": unresolved}
        self.stdout.write(json.dumps(result, sort_keys=True))
