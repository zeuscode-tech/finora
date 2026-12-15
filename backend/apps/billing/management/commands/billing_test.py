"""Explicit synthetic-only operator fixture. Never use for commercial accounts."""
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone as django_timezone

from apps.organizations.models import Organization, OrganizationMembership
from apps.organizations.services import locked_org
from apps.billing.models import Plan, CheckoutIntent, Subscription
from apps.billing.service import renewal_plan, start_test_trial
from apps.billing.provider import LocalTestProvider, canonical_payload, ProviderError
from apps.billing.delivery import enqueue, local_secret


class Command(BaseCommand):
    help = 'Create an isolated no-card trial or simulate verified local payment evidence.'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['trial', 'pay', 'fail'])
        parser.add_argument('--organization', required=True, type=uuid.UUID)
        parser.add_argument('--owner', required=True, help='Verified owner email')
        parser.add_argument('--plan', choices=['starter', 'team', 'scale'], default='scale')
        parser.add_argument('--intent', type=uuid.UUID, help='Resolve an existing pending synthetic checkout')

    def handle(self, *args, **options):
        if settings.BILLING_MODE != 'local_test' or not settings.BILLING_ENFORCEMENT_ENABLED:
            raise CommandError('Requires explicitly isolated local_test billing mode')
        secret = local_secret()
        if not secret or len(secret) < 32:
            raise CommandError('A separate long local test secret is required')
        org = Organization.objects.filter(pk=options['organization'], status='active').first()
        if not org:
            raise CommandError('Synthetic organization unavailable')
        member = OrganizationMembership.objects.select_related('user').filter(
            organization=org, user__email=options['owner'], state='active', role='owner',
            user__verified_at__isnull=False).first()
        if not member:
            raise CommandError('Verified current owner required')
        plan = Plan.objects.filter(code=options['plan'], active=True,
                                   catalog_digest__gt='').order_by('-version').first()
        if not plan:
            raise CommandError('Illustrative catalog plan unavailable')
        if options['action'] == 'trial':
            if options['intent']:
                raise CommandError('Trial does not accept a checkout intent')
            try:
                sub = start_test_trial(org, plan)
            except ValueError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(f'Synthetic trial created for {org.pk}; deadline {sub.trial_ends_at.isoformat()}')
            return
        now = django_timezone.now()
        with transaction.atomic():
            org = locked_org(org.pk)
            if not OrganizationMembership.objects.filter(
                pk=member.pk, state='active', role='owner', organization=org, user__verified_at__isnull=False
            ).exists():
                raise CommandError('Verified current owner required')
            sub = Subscription.objects.select_for_update().filter(organization=org,
                                                                source_mode='local_test').first()
            if not sub:
                raise CommandError('Existing isolated local_test subscription required')
            if options['action'] == 'pay' and sub.scheduled_cancel:
                raise CommandError('Scheduled cancellation requires explicit review')
            if options['action'] == 'pay' and sub.paid_through_at and sub.paid_through_at > now:
                raise CommandError('Schedule this simulation at or after the verified renewal boundary')
            start = max(now, sub.paid_through_at or now)
            if renewal_plan(sub, start).pk != plan.pk:
                raise CommandError("Plan does not match the applicable catalog version at the coverage boundary")
            end = start + timedelta(days=30)
            if options['intent']:
                intent = CheckoutIntent.objects.filter(pk=options['intent'], organization=org,
                    actor=member.user, plan=plan, status='pending', expires_at__gt=now).first()
                if intent is None:
                    raise CommandError('Pending synthetic checkout not found in authorized scope')
            else:
                if CheckoutIntent.objects.filter(organization=org, status='pending', expires_at__gt=now).exists():
                    raise CommandError('A pending checkout exists; specify its ID with --intent')
                intent = CheckoutIntent.objects.create(organization=org, actor=member.user,
                    plan=plan, nonce=secrets.token_hex(32), idempotency_key=secrets.token_hex(32),
                    quoted_cents=plan.monthly_price_cents, currency=plan.currency,
                    expires_at=now + timedelta(minutes=15))
            # The intent's creation timestamp may be later than the initial database lookup.
            occurrence = int(django_timezone.now().timestamp())
            provider = LocalTestProvider(secret)
            evidence = provider.event(intent_id=str(intent.id),
                outcome='paid' if options['action'] == 'pay' else 'failed',
                occurred_at=occurrence, period_start=int(start.timestamp()),
                period_end=int(end.timestamp()))
            payload = dict(event_id=evidence.event_id, intent_id=evidence.intent_id,
                outcome=evidence.outcome, occurred_at=evidence.occurred_at,
                period_start=evidence.period_start, period_end=evidence.period_end)
            raw = canonical_payload(payload)
            stamp = str(evidence.occurred_at)
            try:
                delivery = enqueue(raw, timestamp=stamp,
                    signature=provider.sign(payload, stamp), secret=secret)
            except ProviderError as exc:
                raise CommandError('Synthetic evidence could not be queued') from exc
        self.stdout.write(f'Queued simulated {options["action"]}; delivery={delivery.pk}; organization={org.pk}')
