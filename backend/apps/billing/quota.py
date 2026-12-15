"""Synchronous quota decisions inside the caller's posting transaction and org lock."""
from datetime import datetime, timezone as utc
from django.conf import settings
from django.db import transaction
from django.db.models import F
from rest_framework.exceptions import APIException
from apps.organizations.models import Organization
from .models import Subscription
from .quota_models import UsageWindow, UsageEvent

class QuotaExceeded(APIException):
    status_code = 409
    default_code = 'quota_exceeded'
    default_detail = 'The billing window has no remaining capacity.'

class AccessExpired(APIException):
    status_code = 403
    default_code = 'subscription_expired'
    default_detail = 'New activity is unavailable for this subscription.'

METRICS = {'original_postings': 'postings', 'active_accounts': 'accounts', 'seats': 'seats'}

def effective(org, now=None):
    now = now or datetime.now(utc.utc)
    if not getattr(settings, 'BILLING_ENFORCEMENT_ENABLED', False):
        return None
    sub = Subscription.objects.select_related('plan').filter(organization=org).first()
    if sub is None or getattr(sub, 'source_mode', 'legacy') == 'legacy':
        return None
    from .service import effective_state
    state = effective_state(sub, now)
    if state in ('trial', 'active', 'scheduled_cancel'):
        return sub.plan
    raise AccessExpired()


class FeatureNotIncluded(APIException):
    status_code = 403
    default_code = 'plan_denied'
    default_detail = 'This action is unavailable on the current plan.'


# Existing service roles/resource checks must run before invoking this registry.
GROWTH_ACTIONS = {
    'obligation.create': None,
    'assistant.thread.create': None,
    'assistant.question.submit': None,
    'bank.rule.author': frozenset({'team', 'scale'}),
    'bank.connection.create': frozenset({'team', 'scale'}),
    'bank.sync': frozenset({'team', 'scale'}),
    'bank.schedule.enable': frozenset({'team', 'scale'}),
}


def require_growth(org, action, *, now=None):
    """Commercial gate only; never grants RBAC or bypasses provider/runtime guards."""
    allowed = GROWTH_ACTIONS[action]
    plan = effective(org, now)
    if plan is not None and allowed is not None and plan.code not in allowed:
        raise FeatureNotIncluded({'reason': 'plan_denied', 'action': action})
    return plan


def check_connection_growth(org):
    plan = require_growth(org, 'bank.connection.create')
    if plan is None:
        return
    from apps.integration.models import IntegrationConnection
    used = IntegrationConnection.objects.filter(organization=org).exclude(state='revoked').count()
    if used >= 1:
        raise QuotaExceeded({'reason': 'quota_exceeded', 'metric': 'bank_connections',
                             'used': used, 'limit': 1})


def limit(org, metric, now=None):
    plan = effective(org, now)
    if plan is None:
        return None
    raw = plan.limits.get(METRICS[metric], plan.limits.get(metric))
    if type(raw) is not int or raw < 0:
        raise AccessExpired('Unknown plan limit.')
    return raw

def check_growth(org, metric, current, count=1):
    cap = limit(org, metric)
    if cap is not None and current + count > cap:
        raise QuotaExceeded({'reason': 'quota_exceeded', 'metric': metric, 'used': current, 'limit': cap})

def admit_original(org, actor, identity, *, now=None):
    """Invoke inside atomic posting transaction; one organization row serializes admissions."""
    now = now or datetime.now(utc.utc)
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError('Posting admission needs an atomic transaction.')
    Organization.objects.select_for_update().get(pk=org.pk)
    if UsageEvent.objects.filter(organization=org,metric='original_postings',identity=identity).exists():
        return False
    cap = limit(org, 'original_postings', now)
    if cap is None:
        return False
    now = now.astimezone(utc.utc)
    start = datetime(now.year, now.month, 1, tzinfo=utc.utc)
    end = datetime(now.year + (now.month == 12), now.month % 12 + 1, 1, tzinfo=utc.utc)
    window, _ = UsageWindow.objects.select_for_update().get_or_create(organization=org,metric='original_postings',starts_at=start,defaults={'ends_at':end})
    if window.consumed >= cap:
        raise QuotaExceeded({'reason':'quota_exceeded','metric':'original_postings','used':window.consumed,'limit':cap})
    UsageEvent.objects.create(organization=org, window=window, actor=actor,identity=identity,metric='original_postings')
    UsageWindow.objects.filter(pk=window.pk).update(consumed=F('consumed') + 1)
    return True


def check_original_batch(org, count, *, now=None):
    """Preflight under the existing organization lock; individual admissions remain authoritative."""
    if count == 0:
        return
    cap = limit(org, 'original_postings', now)
    if cap is None:
        return
    now = (now or datetime.now(utc.utc)).astimezone(utc.utc)
    start = datetime(now.year, now.month, 1, tzinfo=utc.utc)
    used = UsageWindow.objects.filter(organization=org,metric='original_postings',starts_at=start).values_list('consumed',flat=True).first() or 0
    if used + count > cap:
        raise QuotaExceeded({'reason':'quota_exceeded','metric':'original_postings','used':used,'limit':cap,'requested':count})
