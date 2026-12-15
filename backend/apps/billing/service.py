"""Server-side subscription projection; payment evidence is processed separately."""
import hashlib
import json
from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from apps.organizations.models import OrganizationMembership, Invitation
from apps.organizations.services import locked_org, membership
from apps.accounts.models import FinancialAccount
from .models import Plan, Subscription, SubscriptionEvent, BillingInvoice, UsageWindow

CATALOG = {
    'starter': (2900, 2, 3, 1000),
    'team': (5900, 7, 10, 5000),
    'scale': (11900, 20, 30, 20000),
}


def seed_catalog():
    """Idempotent synthetic prices; never mutate published version values."""
    for code, (price, seats, accounts, postings) in CATALOG.items():
        limits = {'seats': seats, 'accounts': accounts, 'original_postings': postings}
        digest = hashlib.sha256(json.dumps([code, 1, price, limits], sort_keys=True).encode()).hexdigest()
        if Plan.objects.filter(code=code, catalog_digest=digest).exists():
            continue
        # A pre-09 row may already own version 1. Never overwrite its limits.
        occupied = Plan.objects.filter(code=code, version=1).exists()
        version = 2 if occupied else 1
        if Plan.objects.filter(code=code, version=version).exists():
            raise ValueError('Catalog version collision requires operator review')
        Plan.objects.create(code=code, version=version,
            monthly_price_cents=price, limits=limits, currency='USD',
            catalog_digest=digest, published_at=timezone.now(), active=True,
        )


def effective_state(subscription, now=None):
    now = now or timezone.now()
    if subscription is None or subscription.source_mode == 'legacy':
        return 'legacy_unmetered'
    if subscription.source_mode not in {'local_test', 'stripe_sandbox'}:
        return 'restricted'
    if subscription.trial_ends_at and subscription.trial_started_at and subscription.status == 'trial':
        return 'trial' if now < subscription.trial_ends_at else 'restricted'
    # A failed renewal does not revoke a previously verified paid period.
    if (subscription.paid_through_at and now < subscription.paid_through_at
            and (subscription.period_start is None or subscription.period_start <= now)
            and subscription.provider_state in {'verified', 'renewal_failed'}):
        return 'scheduled_cancel' if subscription.scheduled_cancel else 'active'
    if (subscription.paid_through_at and subscription.grace_ends_at and
            subscription.paid_through_at <= now < subscription.grace_ends_at and
            subscription.provider_state == 'renewal_failed' and not subscription.scheduled_cancel):
        return 'grace'
    return 'restricted'


def renewal_plan(subscription, effective_at):
    """The scheduled catalog version is eligible only after the current boundary."""
    boundary = subscription.period_end or subscription.trial_ends_at
    if subscription.scheduled_plan_id and boundary and effective_at >= boundary:
        return subscription.scheduled_plan
    return subscription.plan


def start_test_trial(organization, plan, *, now=None):
    """Operator-only test setup must call this in isolated synthetic environments."""
    if settings.BILLING_MODE != 'local_test' or not settings.BILLING_ENFORCEMENT_ENABLED:
        raise ValueError('Isolated synthetic billing is disabled')
    now = now or timezone.now()
    with transaction.atomic():
        organization = locked_org(organization.pk)
        existing = Subscription.objects.select_for_update().filter(organization=organization).first()
        if existing:
            raise ValueError('trial already assigned to organization')
        return Subscription.objects.create(organization=organization, plan=plan,
            status='trial', source_mode='local_test', trial_started_at=now,
            trial_ends_at=now + timedelta(days=14))


def snapshot(organization, actor, now=None):
    now = now or timezone.now()
    if not OrganizationMembership.objects.filter(organization=organization, user=actor, state='active').exists():
        raise PermissionError('membership required')
    subscription = Subscription.objects.select_related('plan', 'scheduled_plan').filter(organization=organization).first()
    state = effective_state(subscription, now)
    usage = {}
    if subscription and subscription.source_mode != 'legacy':
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        seats = OrganizationMembership.objects.filter(organization=organization, state='active').count()
        pending = Invitation.objects.filter(organization=organization, accepted_at__isnull=True,
                                            revoked_at__isnull=True, expires_at__gt=now).count()
        measured = {
            'seats': seats + pending,
            'accounts': FinancialAccount.objects.filter(organization=organization, state='active').count(),
            'original_postings': UsageWindow.objects.filter(organization=organization,
                metric='original_postings', starts_at=start).values_list('consumed', flat=True).first() or 0,
        }
        for metric, used in measured.items():
            configured = subscription.plan.limits.get(metric)
            if type(configured) is int and configured >= 0:
                usage[metric] = {'used': used, 'limit': configured}
    return {
        'mode': 'synthetic_test' if subscription and subscription.source_mode == 'local_test' else 'legacy_unmetered',
        'subscription': None if subscription is None else {
            'state': state, 'plan': subscription.plan.code, 'version': subscription.plan.version,
            'revision': subscription.revision, 'trial_ends_at': subscription.trial_ends_at,
            'paid_through_at': subscription.paid_through_at, 'grace_ends_at': subscription.grace_ends_at,
            'period_end': subscription.period_end,
            'scheduled_cancel': subscription.scheduled_cancel,
            'scheduled_plan': subscription.scheduled_plan.code if subscription.scheduled_plan else None,
        },
        'plans': [{'code': p.code, 'version': p.version, 'monthly_price_cents': p.monthly_price_cents,
                   'currency': p.currency, 'limits': p.limits, 'illustrative_test_price': True}
                  for p in Plan.objects.filter(active=True, catalog_digest__gt='').order_by('monthly_price_cents', 'version')],
        'usage': usage,
        'invoices': [{'id': str(i.id), 'status': i.status, 'currency': i.currency,
                      'total_cents': i.total_cents, 'paid_cents': i.paid_cents,
                      'period_start': i.period_start, 'period_end': i.period_end,
                      'simulated': i.provider == 'local_test'}
                     for i in BillingInvoice.objects.filter(organization=organization).order_by('-created_at')[:50]],
    }


def request_change(organization, actor, *, plan_code=None, cancel=False, resume=False, expected_revision=None):
    if settings.BILLING_MODE != 'local_test' or not settings.BILLING_ENFORCEMENT_ENABLED:
        raise ValueError('Synthetic billing changes are disabled')
    with transaction.atomic():
        organization = locked_org(organization.pk)
        membership(actor, organization.pk, owner=True)
        sub = Subscription.objects.select_for_update().select_related('plan').filter(organization=organization).first()
        if sub is None:
            raise ValueError('No managed subscription exists')
        if type(expected_revision) is not int or sub.revision != expected_revision:
            raise ValueError('stale subscription review')
        if sub.source_mode == 'legacy':
            raise ValueError('legacy subscription is not commercially managed')
        if plan_code is not None and (not isinstance(plan_code, str) or plan_code not in CATALOG):
            raise ValueError('Unknown plan')
        target = Plan.objects.filter(code=plan_code, active=True,
                                     catalog_digest__gt='').order_by('-version').first() if plan_code else None
        if plan_code and target is None:
            raise ValueError('Published plan unavailable')
        if int(bool(target)) + int(cancel) + int(resume) != 1:
            raise ValueError('choose one change')
        now = timezone.now()
        if resume and (not sub.scheduled_cancel or not sub.paid_through_at
                       or now >= sub.paid_through_at
                       or sub.provider_state not in {'verified', 'renewal_failed'}):
            raise ValueError('Only a scheduled cancellation in a verified covered period can be resumed')
        if target and sub.scheduled_cancel:
            raise ValueError('Resume the scheduled cancellation before changing plans')
        if target and not (sub.period_end or sub.trial_ends_at):
            raise ValueError('A reviewed future subscription boundary is required')
        if target and target.pk == sub.plan_id:
            raise ValueError('This is the current plan version')
        before = hashlib.sha256(f'{sub.revision}:{sub.scheduled_cancel}:{sub.scheduled_plan_id}'.encode()).hexdigest()
        sub.scheduled_cancel = cancel
        sub.scheduled_plan = target
        sub.revision += 1
        sub.save(update_fields=['scheduled_cancel', 'scheduled_plan', 'revision'])
        after = hashlib.sha256(f'{sub.revision}:{sub.scheduled_cancel}:{sub.scheduled_plan_id}'.encode()).hexdigest()
        SubscriptionEvent.objects.create(organization=organization, subscription=sub,
            actor=actor, request_identity=f'change:{sub.revision}', revision=sub.revision,
            before_digest=before, after_digest=after, source_evidence='owner_action',
            reason='resume_paid_period' if resume else 'cancel_at_period_end' if cancel else 'plan_at_period_end',
            effective_at=now if resume else sub.period_end or sub.trial_ends_at or now)
    return snapshot(organization, actor)
