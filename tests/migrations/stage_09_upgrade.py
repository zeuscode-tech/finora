"""Disposable PostgreSQL Stage 08 -> 09 legacy data and schema preservation."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = 'a7f216cc084eba377bd15d1c41f7d93d0b0bfc0b'
ROOT = Path(__file__).resolve().parents[2]
if (os.environ.get('FINORA_DISPOSABLE_MIGRATION_TEST') != '1' or
    os.environ.get('DJANGO_SETTINGS_MODULE') != 'config.settings.ci' or
    os.environ.get('POSTGRES_DB') != 'finora_test' or
    os.environ.get('POSTGRES_HOST') not in ('localhost', '127.0.0.1')):
    raise SystemExit('Refusing non-disposable database')

def run(*args, cwd=ROOT):
    subprocess.run(args, cwd=cwd, check=True)

with tempfile.TemporaryDirectory(prefix='finora09-') as temp:
    old = Path(temp) / 'stage08'
    run('git', 'worktree', 'add', '--detach', str(old), BASE)
    try:
        run(sys.executable, 'backend/manage.py', 'migrate', '--noinput', cwd=old)
        seed = '''
from apps.organizations.models import Organization
from apps.billing.models import Plan, Subscription
from apps.fx.models import Currency
from apps.identity.models import User
from apps.organizations.models import OrganizationMembership
from django.utils import timezone
c, _ = Currency.objects.get_or_create(code='USD', defaults={'name':'US Dollar', 'minor_units':2})
u = User.objects.create_user('legacy-stage09@example.test', password='synthetic-only-password', verified_at=timezone.now())
o = Organization.objects.create(name='Synthetic pre-09', base_currency=c, timezone='UTC', reporting_start='2024-01-01')
OrganizationMembership.objects.create(organization=o, user=u, role='owner')
p = Plan.objects.create(code='starter', version=1, limits={'seats':2}, active=True)
Subscription.objects.create(organization=o, plan=p, status='trial', trial_ends_at=None)
print(str(o.pk))
'''
        result = subprocess.run([sys.executable, 'backend/manage.py', 'shell', '-c', seed], cwd=old, check=True, text=True, capture_output=True)
        org_id = result.stdout.strip().splitlines()[-1]
        run(sys.executable, 'backend/manage.py', 'migrate', '--noinput')
        run(sys.executable, 'backend/manage.py', 'makemigrations', '--check', '--dry-run')
        verify = f'''
from apps.organizations.models import Organization, OrganizationMembership
from apps.billing.models import Subscription, Plan
from apps.identity.models import User
from django.db import connection
from django.utils import timezone
u = User.objects.get(email='legacy-stage09@example.test')
o = Organization.objects.get(pk='{org_id}')
s = Subscription.objects.get(organization=o)
assert OrganizationMembership.objects.get(organization=o, user=u).role == 'owner'
assert s.status == 'trial' and s.trial_ends_at is None and s.plan.code == 'starter'
assert s.source_mode == 'legacy' and s.paid_through_at is None
assert not s.scheduled_cancel and s.revision == 0
assert Plan.objects.filter(pk=s.plan_id).count() == 1
with connection.cursor() as cur:
    cur.execute("SELECT count(*) FROM django_migrations WHERE app = 'billing'")
    assert cur.fetchone()[0] >= 6
assert Plan.objects.filter(code='starter', version=1, pk=s.plan_id).exists()
assert Plan.objects.filter(code='starter', version=2, monthly_price_cents=2900).exists()
assert Plan.objects.filter(code='team', monthly_price_cents=5900).exists()
assert Plan.objects.filter(code='scale', monthly_price_cents=11900).exists()
print('Stage 09 populated legacy migration preserved organization, membership, plan and subscription')
'''
        run(sys.executable, 'backend/manage.py', 'shell', '-c', verify)
        # No Stage 09 usage/evidence exists in this legacy-only fixture. The
        # seed must reverse safely without losing the pinned legacy plan.
        run(sys.executable, 'backend/manage.py', 'migrate', 'billing', '0002', '--noinput')
        legacy_plan = subprocess.run([
            sys.executable, '-c',
            "import os,psycopg; "
            "c=psycopg.connect(host=os.environ['POSTGRES_HOST'],port=os.environ.get('POSTGRES_PORT') or 5432, "
            "dbname=os.environ['POSTGRES_DB'],user=os.environ['POSTGRES_USER'],password=os.environ['POSTGRES_PASSWORD']); "
            "assert c.execute('SELECT code,version,limits FROM billing_plan').fetchall()==[('starter',1,{'seats':2})]",
        ], cwd=ROOT, check=True)
        run(sys.executable, 'backend/manage.py', 'migrate', '--noinput')
        run(sys.executable, 'backend/manage.py', 'shell', '-c', verify)
        owned = f"""
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from apps.billing.models import Subscription
row=Subscription.objects.get(organization_id='{org_id}')
row.source_mode='local_test'
row.save(update_fields=['source_mode'])
def state():
    with connection.cursor() as c:
        c.execute("SELECT name FROM django_migrations WHERE app='billing' ORDER BY name")
        applied=c.fetchall()
        c.execute("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname='billing_checkout_fixed_terms'")
        return applied,c.fetchone(),Subscription.objects.get(pk=row.pk).source_mode
before=state()
try:
    MigrationExecutor(connection).migrate([('billing','0002_initial')])
except DatabaseError as exc:
    assert 'Billing downgrade refused' in str(exc), str(exc)
else:
    raise AssertionError("Populated Stage 09 reversal must refuse before changing any guard or billing row")
assert state()==before
print("Stage 09 empty reversal/reapply and populated refusal preserve pinned legacy plan, guards and data")
"""
        run(sys.executable, 'backend/manage.py', 'shell', '-c', owned)

    finally:
        run('git', 'worktree', 'remove', '--force', str(old))
