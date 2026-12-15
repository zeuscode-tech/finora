import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models
from apps.integration.migration_guards import refuse_populated_reverse


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0004_observation_revisions'),
        ('finance', '0010_rec_coverage'),
        ('fx', '0003_frozen_guards'),
        ('ingestion', '0004_statement_guards'),
        ('integration', '0002_event_evidence'),
        ('organizations', '0001_initial'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ClassificationRule',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('revision', models.PositiveIntegerField(default=1)),
                ('archived', models.BooleanField(default=False)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
            ],
        ),
        migrations.CreateModel(
            name='ClassificationRuleVersion',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('revision', models.PositiveIntegerField()),
                ('archived', models.BooleanField(default=False)),
                ('name', models.CharField(max_length=80)),
                ('priority', models.PositiveSmallIntegerField()),
                ('field', models.CharField(max_length=16)),
                ('operator', models.CharField(max_length=10)),
                ('literal', models.CharField(max_length=100)),
                ('normalized', models.CharField(max_length=256)),
                ('normalization', models.CharField(max_length=48)),
                ('sign', models.CharField(max_length=8)),
                ('source_kind', models.CharField(max_length=16, null=True)),
                ('min_amount', models.DecimalField(decimal_places=8, max_digits=24, null=True)),
                ('max_amount', models.DecimalField(decimal_places=8, max_digits=24, null=True)),
                ('category_kind', models.CharField(max_length=24)),
                ('category_name', models.CharField(max_length=120)),
                ('reason', models.CharField(max_length=300)),
                ('command_key_hash', models.CharField(max_length=64)),
                ('command_digest', models.CharField(max_length=64)),
                ('account', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='accounts.financialaccount')),
                ('author', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('category', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='finance.transactioncategory')),
                ('currency', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='fx.currency')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
                ('rule', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='versions', to='integration.classificationrule')),
            ],
        ),
        migrations.CreateModel(
            name='ClassificationSuggestion',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('amount', models.DecimalField(decimal_places=8, max_digits=24)),
                ('transaction_revision', models.PositiveBigIntegerField()),
                ('classification_revision', models.PositiveIntegerField()),
                ('fingerprint', models.CharField(max_length=64)),
                ('state', models.CharField(max_length=10)),
                ('category_kind', models.CharField(max_length=24, null=True)),
                ('category_name', models.CharField(max_length=120, null=True)),
                ('matches', models.JSONField(default=list)),
                ('account', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.financialaccount')),
                ('category', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='finance.transactioncategory')),
                ('currency', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='fx.currency')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
                ('previewed_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('transaction', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='ingestion.transaction')),
            ],
        ),
        migrations.CreateModel(
            name='SuggestionOutcome',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('decision', models.CharField(max_length=8)),
                ('reason', models.CharField(max_length=300)),
                ('result_classification_revision', models.PositiveIntegerField(null=True)),
                ('command_key_hash', models.CharField(max_length=64)),
                ('command_digest', models.CharField(max_length=64)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
                ('suggestion', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='outcome', to='integration.classificationsuggestion')),
            ],
        ),
        migrations.CreateModel(
            name='BankSyncSchedule',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('enabled', models.BooleanField(default=False)),
                ('interval_hours', models.PositiveSmallIntegerField(default=6)),
                ('revision', models.PositiveIntegerField(default=1)),
                ('generation', models.PositiveBigIntegerField()),
                ('scope_revision', models.PositiveBigIntegerField()),
                ('authorization_revision', models.PositiveBigIntegerField()),
                ('next_due_at', models.DateTimeField(null=True)),
                ('paused_reason', models.CharField(blank=True, max_length=48)),
                ('last_checked_at', models.DateTimeField(null=True)),
                ('last_result', models.CharField(blank=True, max_length=10)),
                ('reason', models.CharField(max_length=300)),
                ('last_key_hash', models.CharField(max_length=64)),
                ('last_command_digest', models.CharField(max_length=64)),
                ('authorized_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('connection', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='poll_policy', to='integration.integrationconnection')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='organizations.organization')),
            ],
            options={
                'indexes': [models.Index(condition=models.Q(('enabled', True)), fields=['next_due_at', 'id'], name='bank_poll_due')],
                'constraints': [models.CheckConstraint(condition=models.Q(('generation__gte', 1), ('interval_hours__in', (6, 12, 24)), ('revision__gte', 1), ('scope_revision__gte', 1), models.Q(models.Q(('enabled', True), ('next_due_at__isnull', False), ('paused_reason', '')), models.Q(('enabled', False), ('next_due_at__isnull', True)), _connector='OR')), name='bank_schedule_shape')],
            },
        ),
        migrations.AddIndex(
            model_name='classificationrule',
            index=models.Index(fields=['organization', 'archived', 'id'], name='integration_organiz_3a4dc2_idx'),
        ),
        migrations.AddConstraint(
            model_name='classificationrule',
            constraint=models.UniqueConstraint(fields=('organization', 'id'), name='bank_rule_scope'),
        ),
        migrations.AddConstraint(
            model_name='classificationrule',
            constraint=models.CheckConstraint(condition=models.Q(('revision__gte', 1)), name='bank_rule_positive_rev'),
        ),
        migrations.AddIndex(
            model_name='classificationruleversion',
            index=models.Index(fields=['organization', 'currency', 'sign', 'priority'], name='integration_organiz_f9b90e_idx'),
        ),
        migrations.AddConstraint(
            model_name='classificationruleversion',
            constraint=models.UniqueConstraint(fields=('rule', 'revision'), name='bank_rule_version'),
        ),
        migrations.AddConstraint(
            model_name='classificationruleversion',
            constraint=models.UniqueConstraint(fields=('rule', 'author', 'command_key_hash'), name='bank_rule_command'),
        ),
        migrations.AddConstraint(
            model_name='classificationruleversion',
            constraint=models.CheckConstraint(condition=models.Q(('field__in', ('description', 'counterparty')), ('operator__in', ('exact', 'contains')), ('priority__range', (1, 1000)), ('revision__gte', 1), models.Q(('normalized', ''), _negated=True), models.Q(('reason', ''), _negated=True), models.Q(('name', ''), _negated=True)), name='bank_rule_predicate'),
        ),
        migrations.AddConstraint(
            model_name='classificationruleversion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('category_kind', 'operating_revenue'), ('sign', 'positive')), models.Q(('category_kind', 'operating_expense'), ('sign', 'negative')), _connector='OR'), name='bank_rule_simple_direction'),
        ),
        migrations.AddConstraint(
            model_name='classificationruleversion',
            constraint=models.CheckConstraint(condition=models.Q(('source_kind__isnull', True), ('source_kind__in', ('manual', 'statement', 'provider')), _connector='OR'), name='bank_rule_origin'),
        ),
        migrations.AddConstraint(
            model_name='classificationruleversion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('min_amount__isnull', True), ('min_amount__gte', 0), _connector='OR'), models.Q(('max_amount__isnull', True), ('max_amount__gte', 0), _connector='OR'), models.Q(('min_amount__isnull', True), ('max_amount__isnull', True), ('min_amount__lte', models.F('max_amount')), _connector='OR')), name='bank_rule_amount_range'),
        ),
        migrations.AddIndex(
            model_name='classificationsuggestion',
            index=models.Index(fields=['organization', '-created_at', '-id'], name='integration_organiz_bc46ae_idx'),
        ),
        migrations.AddConstraint(
            model_name='classificationsuggestion',
            constraint=models.UniqueConstraint(fields=('transaction', 'fingerprint'), name='bank_suggestion_once'),
        ),
        migrations.AddConstraint(
            model_name='classificationsuggestion',
            constraint=models.UniqueConstraint(fields=('organization', 'id'), name='bank_suggestion_scope'),
        ),
        migrations.AddConstraint(
            model_name='classificationsuggestion',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(models.Q(('category__isnull', False), ('category_kind__in', ('operating_revenue', 'operating_expense')), ('category_name__isnull', False), ('state', 'suggested')), models.Q(('category__isnull', True), ('category_kind__isnull', True), ('category_name__isnull', True), ('state__in', ('ambiguous', 'no_match'))), _connector='OR'), ('classification_revision__gte', 1), ('transaction_revision__gte', 1), models.Q(('amount', 0), _negated=True)), name='bank_suggestion_shape'),
        ),
        migrations.AddConstraint(
            model_name='suggestionoutcome',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('reason', ''), _negated=True), models.Q(models.Q(('decision', 'accept'), ('result_classification_revision__gte', 2), ('result_classification_revision__isnull', False)), models.Q(('decision', 'reject'), ('result_classification_revision__isnull', True)), _connector='OR')), name='bank_decision_shape'),
        ),
        migrations.AddIndex(
            model_name='classificationruleversion',
            index=models.Index(fields=['organization', '-created_at', '-id'], name='bank_version_pages'),
        ),
        migrations.RunSQL(
            r"""
            ALTER TABLE integration_classificationruleversion
              ADD CONSTRAINT b07_rule_v_scope FOREIGN KEY (organization_id,rule_id)
                REFERENCES integration_classificationrule(organization_id,id) DEFERRABLE INITIALLY DEFERRED,
              ADD CONSTRAINT b07_rule_cat_scope FOREIGN KEY (organization_id,category_id,category_kind)
                REFERENCES finance_transactioncategory(organization_id,id,kind) DEFERRABLE INITIALLY DEFERRED,
              ADD CONSTRAINT b07_rule_acct_scope FOREIGN KEY (organization_id,account_id,currency_id)
                REFERENCES accounts_financialaccount(organization_id,id,currency_id) DEFERRABLE INITIALLY DEFERRED,
              ADD CONSTRAINT b07_rule_head_anchor UNIQUE(rule_id,revision,archived);
            ALTER TABLE integration_classificationrule
              ADD CONSTRAINT b07_rule_has_version FOREIGN KEY (id,revision,archived)
                REFERENCES integration_classificationruleversion(rule_id,revision,archived) DEFERRABLE INITIALLY DEFERRED;
            ALTER TABLE integration_classificationsuggestion
              ADD CONSTRAINT b07_suggest_tx_scope FOREIGN KEY (organization_id,account_id,currency_id,transaction_id)
                REFERENCES ingestion_transaction(organization_id,account_id,currency_id,id) DEFERRABLE INITIALLY DEFERRED,
              ADD CONSTRAINT b07_suggest_cat_scope FOREIGN KEY (organization_id,category_id,category_kind)
                REFERENCES finance_transactioncategory(organization_id,id,kind) DEFERRABLE INITIALLY DEFERRED;
            ALTER TABLE integration_suggestionoutcome
              ADD CONSTRAINT b07_decide_scope FOREIGN KEY (organization_id,suggestion_id)
                REFERENCES integration_classificationsuggestion(organization_id,id) DEFERRABLE INITIALLY DEFERRED;
            ALTER TABLE integration_banksyncschedule
              ADD CONSTRAINT b07_schedule_scope FOREIGN KEY (organization_id,connection_id)
                REFERENCES integration_integrationconnection(organization_id,id) DEFERRABLE INITIALLY DEFERRED;

            ALTER TABLE integration_banksyncschedule ADD CONSTRAINT b07_poll_last_result
              CHECK((last_checked_at IS NULL AND last_result='') OR (last_checked_at IS NOT NULL AND last_result IN ('paused','deferred','queued')));
            CREATE FUNCTION b07_poll_transition() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Polling policy is retained' USING ERRCODE='23514'; END IF;
              IF TG_OP='INSERT' THEN
                IF NEW.revision<>1 THEN RAISE EXCEPTION 'Invalid initial polling revision' USING ERRCODE='23514'; END IF;
              ELSE
                IF (NEW.id, NEW.organization_id, NEW.connection_id, NEW.created_at) IS DISTINCT FROM
                   (OLD.id, OLD.organization_id, OLD.connection_id, OLD.created_at) OR
                    NEW.revision NOT IN (OLD.revision, OLD.revision+1) THEN
                  RAISE EXCEPTION 'Invalid polling transition' USING ERRCODE='23514';
                END IF;
                IF OLD.revision=NEW.revision AND
                  ((to_jsonb(NEW) - ARRAY['next_due_at','last_checked_at','last_result']) IS DISTINCT FROM
                   (to_jsonb(OLD) - ARRAY['next_due_at','last_checked_at','last_result']) OR
                   (NEW.next_due_at IS NOT NULL AND NEW.next_due_at < OLD.next_due_at + make_interval(hours => NEW.interval_hours)))
                  THEN RAISE EXCEPTION 'Polling change requires an approved command' USING ERRCODE='23514'; END IF;
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER b07_checked_policy BEFORE INSERT OR UPDATE OR DELETE ON integration_banksyncschedule
              FOR EACH ROW EXECUTE FUNCTION b07_poll_transition();
            CREATE FUNCTION b07_poll_authority() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF TG_OP='UPDATE' AND (NEW.revision=OLD.revision OR (NEW.enabled=FALSE AND NEW.paused_reason<>'' AND NEW.last_key_hash=OLD.last_key_hash)) THEN
                RETURN NULL;
              END IF;
              IF NOT EXISTS(SELECT 1 FROM integration_bankmutation b WHERE b.organization_id=NEW.organization_id
                AND b.actor_id=NEW.authorized_by_id AND b.operation='poll_policy' AND b.target_id=NEW.connection_id
                AND encode(sha256(convert_to(b.request_key::text,'UTF8')),'hex')=NEW.last_key_hash
                AND b.intent_digest=NEW.last_command_digest AND (b.result->>'revision')::int=NEW.revision) THEN
                RAISE EXCEPTION 'Polling configuration lacks approval evidence' USING ERRCODE='23514';
              END IF;
              RETURN NULL;
            END $$;
            CREATE CONSTRAINT TRIGGER b07_poll_evidence AFTER INSERT OR UPDATE ON integration_banksyncschedule
              DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION b07_poll_authority();
            CREATE FUNCTION b07_no_rule_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              RAISE EXCEPTION 'Rule evidence is immutable' USING ERRCODE='23514';
            END $$;
            CREATE TRIGGER b07_frozen_rule_version BEFORE UPDATE OR DELETE ON integration_classificationruleversion
              FOR EACH ROW EXECUTE FUNCTION b07_no_rule_rewrite();
            CREATE TRIGGER b07_frozen_suggestion BEFORE UPDATE OR DELETE ON integration_classificationsuggestion
              FOR EACH ROW EXECUTE FUNCTION b07_no_rule_rewrite();
            CREATE TRIGGER b07_frozen_outcome BEFORE UPDATE OR DELETE ON integration_suggestionoutcome
              FOR EACH ROW EXECUTE FUNCTION b07_no_rule_rewrite();
            CREATE TRIGGER b07_keep_rule BEFORE DELETE ON integration_classificationrule
              FOR EACH ROW EXECUTE FUNCTION b07_no_rule_rewrite();
            CREATE FUNCTION b07_rule_header_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF TG_OP='INSERT' THEN
                IF NEW.revision <> 1 OR NEW.archived THEN RAISE EXCEPTION 'Invalid initial rule' USING ERRCODE='23514'; END IF;
              ELSIF OLD.archived OR NEW.revision <> OLD.revision+1 OR (NEW.id,NEW.organization_id,NEW.created_at)
                    IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.created_at) THEN
                RAISE EXCEPTION 'Invalid rule transition' USING ERRCODE='23514';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER b07_check_rule_head BEFORE INSERT OR UPDATE ON integration_classificationrule
              FOR EACH ROW EXECUTE FUNCTION b07_rule_header_guard();
            CREATE FUNCTION b07_rule_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE units smallint;
            BEGIN
              IF NOT EXISTS(SELECT 1 FROM integration_classificationrule r WHERE r.id=NEW.rule_id AND r.organization_id=NEW.organization_id AND
                r.revision=NEW.revision AND r.archived=NEW.archived) OR
                (NEW.revision>1 AND NOT EXISTS(SELECT 1 FROM integration_classificationruleversion v WHERE v.rule_id=NEW.rule_id AND v.revision=NEW.revision-1))
                THEN RAISE EXCEPTION 'Invalid rule version' USING ERRCODE='23514'; END IF;
              SELECT minor_units INTO units FROM fx_currency WHERE code=NEW.currency_id;
              IF NEW.min_amount<>trunc(NEW.min_amount,units) OR NEW.max_amount<>trunc(NEW.max_amount,units) THEN
                RAISE EXCEPTION 'Inexact rule native range' USING ERRCODE='23514';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER b07_check_rule_version BEFORE INSERT ON integration_classificationruleversion
              FOR EACH ROW EXECUTE FUNCTION b07_rule_version_guard();
            CREATE FUNCTION b07_suggestion_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE m jsonb;
            BEGIN
              IF NEW.fingerprint !~ '^[0-9a-f]{64}$' OR jsonb_typeof(NEW.matches)<>'array' OR jsonb_array_length(NEW.matches)>64 OR
                NOT EXISTS(SELECT 1 FROM ingestion_transaction t WHERE t.id=NEW.transaction_id AND t.organization_id=NEW.organization_id AND t.account_id=NEW.account_id AND t.currency_id=NEW.currency_id AND t.amount=NEW.amount AND t.current_revision=NEW.classification_revision AND t.status='posted' AND t.reverses_id IS NULL)
                THEN RAISE EXCEPTION 'Invalid posted suggestion scope' USING ERRCODE='23514'; END IF;
              FOR m IN SELECT value FROM jsonb_array_elements(NEW.matches) AS items(value) LOOP
                IF NOT EXISTS(SELECT 1 FROM integration_classificationruleversion v WHERE v.id::text=m->>'version_id' AND
                  v.organization_id=NEW.organization_id AND v.rule_id::text=m->>'rule_id' AND v.category_id::text=m->>'category_id' AND
                  v.revision::text=m->>'rule_revision' AND v.currency_id=NEW.currency_id AND v.archived=FALSE)
                  THEN RAISE EXCEPTION 'Invalid matching rule scope' USING ERRCODE='23514'; END IF;
              END LOOP;
              IF NEW.state='suggested' AND (NEW.category_kind IS NULL OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.matches) AS matched(entry)
                  WHERE matched.entry->>'category_id'=NEW.category_id::text AND matched.entry->>'matched_at_priority'='true')) THEN
                RAISE EXCEPTION 'Missing accepted match' USING ERRCODE='23514';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER b07_check_preview BEFORE INSERT ON integration_classificationsuggestion
              FOR EACH ROW EXECUTE FUNCTION b07_suggestion_guard();
            CREATE FUNCTION b07_outcome_guard() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NEW.decision='accept' AND NOT EXISTS(SELECT 1 FROM integration_classificationsuggestion s
                JOIN finance_transactionclassification a ON a.organization_id=s.organization_id AND a.transaction_id=s.transaction_id
                AND a.revision=s.classification_revision+1 AND a.amount=s.amount AND a.category_id=s.category_id AND a.kind=s.category_kind
                AND a.author_id=NEW.actor_id
                WHERE s.id=NEW.suggestion_id AND s.organization_id=NEW.organization_id AND s.state='suggested'
                AND NEW.result_classification_revision=a.revision) THEN
                RAISE EXCEPTION 'Acceptance requires the matching financial classification' USING ERRCODE='23514';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER b07_check_outcome BEFORE INSERT ON integration_suggestionoutcome
              FOR EACH ROW EXECUTE FUNCTION b07_outcome_guard();
            """,
            r"""
            DROP TRIGGER b07_check_outcome ON integration_suggestionoutcome;
            DROP FUNCTION b07_outcome_guard();
            DROP TRIGGER b07_check_preview ON integration_classificationsuggestion;
            DROP FUNCTION b07_suggestion_guard();
            DROP TRIGGER b07_check_rule_version ON integration_classificationruleversion;
            DROP FUNCTION b07_rule_version_guard();
            DROP TRIGGER b07_check_rule_head ON integration_classificationrule;
            DROP FUNCTION b07_rule_header_guard();
            DROP TRIGGER b07_keep_rule ON integration_classificationrule;
            DROP TRIGGER b07_frozen_outcome ON integration_suggestionoutcome;
            DROP TRIGGER b07_frozen_suggestion ON integration_classificationsuggestion;
            DROP TRIGGER b07_frozen_rule_version ON integration_classificationruleversion;
            DROP FUNCTION b07_no_rule_rewrite();
            DROP TRIGGER b07_poll_evidence ON integration_banksyncschedule;
            DROP FUNCTION b07_poll_authority();
            DROP TRIGGER b07_checked_policy ON integration_banksyncschedule;
            DROP FUNCTION b07_poll_transition();
            ALTER TABLE integration_banksyncschedule DROP CONSTRAINT b07_schedule_scope, DROP CONSTRAINT b07_poll_last_result;
            ALTER TABLE integration_suggestionoutcome DROP CONSTRAINT b07_decide_scope;
            ALTER TABLE integration_classificationsuggestion DROP CONSTRAINT b07_suggest_cat_scope, DROP CONSTRAINT b07_suggest_tx_scope;
            ALTER TABLE integration_classificationrule DROP CONSTRAINT b07_rule_has_version;
            ALTER TABLE integration_classificationruleversion DROP CONSTRAINT b07_rule_head_anchor, DROP CONSTRAINT b07_rule_acct_scope,
              DROP CONSTRAINT b07_rule_cat_scope, DROP CONSTRAINT b07_rule_v_scope;
            """,
        ),
        # Must precede every reverse operation, including any other stage-07 table.
        migrations.RunPython(migrations.RunPython.noop, refuse_populated_reverse),
    ]
