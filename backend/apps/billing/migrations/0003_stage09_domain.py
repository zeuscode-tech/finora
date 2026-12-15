import uuid
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('billing', '0002_initial'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AddField('plan', 'currency', models.CharField(default='USD', max_length=3)),
        migrations.AddField('plan', 'monthly_price_cents', models.PositiveIntegerField(default=0)),
        migrations.AddField('plan', 'interval', models.CharField(default='month', max_length=16)),
        migrations.AddField('plan', 'policy_version', models.PositiveIntegerField(default=1)),
        migrations.AddField('plan', 'catalog_digest', models.CharField(blank=True, max_length=64)),
        migrations.AddField('plan', 'published_at', models.DateTimeField(null=True)),
        migrations.AddField('subscription', 'trial_started_at', models.DateTimeField(null=True)),
        migrations.AddField('subscription', 'source_mode', models.CharField(default='legacy', max_length=24)),
        migrations.AddField('subscription', 'period_start', models.DateTimeField(null=True)),
        migrations.AddField('subscription', 'period_end', models.DateTimeField(null=True)),
        migrations.AddField('subscription', 'paid_through_at', models.DateTimeField(null=True)),
        migrations.AddField('subscription', 'grace_ends_at', models.DateTimeField(null=True)),
        migrations.AddField('subscription', 'revision', models.PositiveBigIntegerField(default=0)),
        migrations.AddField('subscription', 'provider_state', models.CharField(default='unresolved', max_length=24)),
        migrations.AddField('subscription', 'scheduled_cancel', models.BooleanField(default=False)),
        migrations.AddField('subscription', 'scheduled_plan', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='billing.plan')),
        migrations.CreateModel('SubscriptionEvent', fields=[
            ('id', models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ('request_identity', models.CharField(max_length=128)), ('revision', models.PositiveBigIntegerField()),
            ('before_digest', models.CharField(max_length=64)), ('after_digest', models.CharField(max_length=64)),
            ('source_evidence', models.CharField(max_length=128)), ('reason', models.CharField(max_length=96)),
            ('effective_at', models.DateTimeField()), ('recorded_at', models.DateTimeField(auto_now_add=True)),
            ('actor', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
            ('subscription', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='billing.subscription')),
        ], options={'constraints': [models.UniqueConstraint(fields=('subscription','request_identity'), name='unique_subscription_request'), models.UniqueConstraint(fields=('subscription','revision'), name='unique_subscription_revision')]}),
        migrations.CreateModel('CheckoutIntent', fields=[
            ('id', models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ('nonce', models.CharField(max_length=64, unique=True)), ('idempotency_key', models.CharField(max_length=128)),
            ('quoted_cents', models.PositiveIntegerField()), ('currency', models.CharField(max_length=3)),
            ('expires_at', models.DateTimeField()), ('status', models.CharField(default='pending', max_length=24)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
            ('plan', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='billing.plan')),
        ], options={'constraints':[models.UniqueConstraint(fields=('organization','idempotency_key'), name='unique_checkout_identity')]}),
        migrations.CreateModel('BillingProviderEvent', fields=[
            ('id', models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ('provider', models.CharField(max_length=24)), ('environment', models.CharField(max_length=24)),
            ('merchant_namespace', models.CharField(max_length=64)), ('event_id', models.CharField(max_length=128)),
            ('payload_digest', models.CharField(max_length=64)), ('event_type', models.CharField(max_length=64)),
            ('external_customer_id', models.CharField(blank=True, max_length=128)),
            ('external_subscription_id', models.CharField(blank=True, max_length=128)),
            ('occurred_at', models.DateTimeField(null=True)), ('received_at', models.DateTimeField(auto_now_add=True)),
            ('status', models.CharField(default='pending', max_length=24)), ('safe_reason', models.CharField(blank=True, max_length=128)),
            ('organization', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
        ], options={'constraints':[models.UniqueConstraint(fields=('provider','environment','merchant_namespace','event_id'), name='unique_billing_provider_event')], 'indexes':[models.Index(fields=['organization','received_at'], name='billing_bil_organiz_f13634_idx')]}),
        migrations.CreateModel('BillingInvoice', fields=[
            ('id', models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ('provider', models.CharField(max_length=24)), ('external_invoice_id', models.CharField(max_length=128)),
            ('currency', models.CharField(max_length=3)), ('subtotal_cents', models.PositiveBigIntegerField(null=True)),
            ('tax_cents', models.PositiveBigIntegerField(null=True)), ('total_cents', models.PositiveBigIntegerField(null=True)),
            ('paid_cents', models.PositiveBigIntegerField(null=True)), ('status', models.CharField(max_length=24)),
            ('period_start', models.DateTimeField(null=True)), ('period_end', models.DateTimeField(null=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
            ('subscription', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='billing.subscription')),
        ], options={'constraints':[models.UniqueConstraint(fields=('provider','external_invoice_id'), name='unique_billing_invoice_identity')]}),
    ]
