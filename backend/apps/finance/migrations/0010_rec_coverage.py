import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models

UP = r"""
ALTER TABLE finance_coveragedeclaration
 ADD CONSTRAINT cov57_account_scope FOREIGN KEY(organization_id,account_id,currency_id)
   REFERENCES accounts_financialaccount(organization_id,id,currency_id),
 ADD CONSTRAINT cov57_batch_scope FOREIGN KEY(organization_id,account_id,batch_id)
   REFERENCES ingestion_importbatch(organization_id,account_id,id),
 ADD CONSTRAINT cov57_preview_scope FOREIGN KEY(organization_id,account_id,batch_id,preview_id)
   REFERENCES ingestion_importpreview(organization_id,account_id,batch_id,id),
 ADD CONSTRAINT cov57_prior_scope FOREIGN KEY(organization_id,account_id,supersedes_id)
   REFERENCES finance_coveragedeclaration(organization_id,account_id,id),
 ADD CONSTRAINT cov57_digests CHECK(
   request_key_hash ~ '^[0-9a-f]{64}$' AND payload_digest ~ '^[0-9a-f]{64}$'
   AND reviewed_fingerprint ~ '^[0-9a-f]{64}$' AND source_digest ~ '^[0-9a-f]{64}$'),
 ADD CONSTRAINT cov57_documented CHECK(
   length(trim(source_reference)) >= 5 AND length(trim(reason)) >= 5
   AND (nonmovement_reason='' OR length(trim(nonmovement_reason))>=5)
   AND (source_reference||reason||nonmovement_reason) !~ '[[:cntrl:]]');

CREATE FUNCTION cov57_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prior finance_coveragedeclaration%ROWTYPE; owned bigint; excluded bigint;
        missing bigint; outside_span bigint;
BEGIN
 -- Same outer lock as posting, rollback, membership changes and review.
 PERFORM 1 FROM organizations_organization WHERE id=NEW.organization_id FOR UPDATE;
 IF NOT fin56_writer(NEW.organization_id,NEW.actor_id)
    OR NEW.created_at>clock_timestamp() OR NEW.period_end>NEW.created_at
    OR NOT EXISTS(
       SELECT FROM accounts_financialaccount a
       JOIN organizations_organization o ON o.id=a.organization_id
       JOIN fx_currency c ON c.code=a.currency_id
       WHERE a.id=NEW.account_id AND o.id=NEW.organization_id AND a.state='active'
       AND c.enabled AND NEW.reporting_timezone=o.timezone
       AND NEW.period_start >= (a.opened_at::timestamp AT TIME ZONE a.opening_timezone)
    ) THEN
   PERFORM fin56_fail('invalid coverage actor, account or period');
 END IF;
 IF NEW.supersedes_id IS NOT NULL THEN
   SELECT * INTO prior FROM finance_coveragedeclaration WHERE id=NEW.supersedes_id;
   IF NOT FOUND OR prior.withdrawal OR prior.created_at>NEW.created_at
     OR (prior.organization_id,prior.account_id,prior.period_start,prior.period_end)
       IS DISTINCT FROM (NEW.organization_id,NEW.account_id,NEW.period_start,NEW.period_end) THEN
     PERFORM fin56_fail('correction must name the same coverage scope');
   END IF;
   IF NEW.withdrawal THEN
     IF (prior.source_type,prior.source_reference,prior.batch_id,prior.preview_id,
         prior.source_digest,prior.nonmovement_reason)
       IS DISTINCT FROM (NEW.source_type,NEW.source_reference,NEW.batch_id,NEW.preview_id,
         NEW.source_digest,NEW.nonmovement_reason) THEN
       PERFORM fin56_fail('withdrawal cannot restate source evidence');
     END IF;
     RETURN NEW;
   END IF;
 END IF;
 IF NEW.source_type='manual' THEN
   IF NEW.source_digest<>encode(sha256(convert_to(NEW.source_reference,'UTF8')),'hex') THEN
     PERFORM fin56_fail('manual source is not bound to its reference');
   END IF;
 ELSE
   IF NOT EXISTS (
     SELECT FROM ingestion_importbatch b JOIN ingestion_importpreview p
       ON p.batch_id=b.id AND p.version=b.preview_revision AND p.digest=b.confirmed_digest
     WHERE b.id=NEW.batch_id AND p.id=NEW.preview_id AND p.digest=NEW.source_digest
       AND b.status IN ('completed','completed_with_errors') AND b.confirmed_at<=NEW.created_at
   ) OR EXISTS (
     SELECT FROM finance_coveragedeclaration c WHERE c.batch_id=NEW.batch_id
       AND c.id IS DISTINCT FROM NEW.supersedes_id AND NOT c.withdrawal
       AND NOT EXISTS(SELECT FROM finance_coveragedeclaration r WHERE r.supersedes_id=c.id)
   ) THEN
     PERFORM fin56_fail('coverage requires a unique active confirmed statement');
   END IF;
   SELECT count(*) FILTER(WHERE o.result='posted'),count(*) FILTER(WHERE o.result='invalid'),
     count(*) FILTER(WHERE o.id IS NULL OR (o.result IN ('posted','skipped') AND t.status<>'posted')),
     count(*) FILTER(WHERE o.result='posted' AND
       (t.effective_at<NEW.period_start OR t.effective_at>=NEW.period_end))
   INTO owned, excluded, missing, outside_span
   FROM ingestion_importrecord r LEFT JOIN ingestion_importoutcome o ON o.record_id=r.id
   LEFT JOIN ingestion_transaction t ON t.id=o.movement_id WHERE r.preview_id=NEW.preview_id;
   IF missing>0 OR outside_span>0 OR (owned=0 AND NEW.nonmovement_reason='')
         OR (excluded=0 AND NEW.nonmovement_reason<>'') THEN
     PERFORM fin56_fail('insufficient or inconsistent statement source');
   END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER cov57_shape BEFORE INSERT ON finance_coveragedeclaration
 FOR EACH ROW EXECUTE FUNCTION cov57_insert();
CREATE TRIGGER cov57_frozen BEFORE UPDATE OR DELETE ON finance_coveragedeclaration
 FOR EACH ROW EXECUTE FUNCTION fin52_fail();

-- These server-generated anchors keep JSON coverage pins as strict as the
-- relational posting anchors. A live candidate may have no preview yet.
ALTER TABLE finance_reconciliationevidence
 ADD COLUMN rec_declaration_id uuid GENERATED ALWAYS AS
    (CASE WHEN kind='coverage' AND details->>'kind'='coverage_declaration'
           THEN (details->>'id')::uuid END) STORED,
 ADD COLUMN rec_batch_id uuid GENERATED ALWAYS AS
    (CASE WHEN kind='coverage' AND details->>'kind' IN ('statement','coverage_declaration')
           THEN (details->>'batch_id')::uuid END) STORED,
 ADD COLUMN rec_preview_id uuid GENERATED ALWAYS AS
    (CASE WHEN kind='coverage' AND details->>'kind' IN ('statement','coverage_declaration')
           THEN (details->>'preview_id')::uuid END) STORED;
ALTER TABLE finance_reconciliationevidence
 ADD CONSTRAINT cov57_pin_declaration FOREIGN KEY(organization_id,account_id,rec_declaration_id)
    REFERENCES finance_coveragedeclaration(organization_id,account_id,id),
 ADD CONSTRAINT cov57_pin_batch FOREIGN KEY(organization_id,account_id,rec_batch_id)
    REFERENCES ingestion_importbatch(organization_id,account_id,id),
 ADD CONSTRAINT cov57_pin_preview FOREIGN KEY(organization_id,account_id,rec_batch_id,rec_preview_id)
    REFERENCES ingestion_importpreview(organization_id,account_id,batch_id,id),
 ADD CONSTRAINT cov57_pin_kind CHECK(kind<>'coverage' OR coalesce(
    CASE details->>'kind'
      WHEN 'statement' THEN rec_batch_id IS NOT NULL AND (
        rec_preview_id IS NOT NULL OR details->>'status' IN ('uploaded','failed'))
      WHEN 'coverage_declaration' THEN rec_declaration_id IS NOT NULL AND (
        (details->>'source_type'='manual' AND rec_batch_id IS NULL AND rec_preview_id IS NULL)
        OR (details->>'source_type'='statement' AND rec_batch_id IS NOT NULL AND rec_preview_id IS NOT NULL))
      WHEN 'coverage_scope' THEN details->>'account_id'=account_id::text
          AND details->>'organization_id'=organization_id::text AND details->>'currency'=currency_id
      WHEN 'coverage_gap' THEN (details->>'period_start')::timestamptz < (details->>'period_end')::timestamptz
      ELSE false END, false));

-- The service evaluates source exceptions, staleness and the canonical digest.
-- The database also requires one scope pin, matching declaration lineage and
-- independently unions the *actual declared* half-open intervals before attestation.
CREATE FUNCTION cov57_seal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE scopes bigint; gaps bigint; mismatches bigint; covered tstzmultirange;
BEGIN
 SELECT count(*) FILTER (WHERE e.details->>'kind'='coverage_scope'
   AND (e.details->>'period_start')::timestamptz=NEW.period_start
   AND (e.details->>'period_end')::timestamptz=NEW.period_end
   AND e.details->>'timezone'=NEW.timezone_name),
   count(*) FILTER (WHERE e.details->>'kind'='coverage_gap'),
   count(*) FILTER (WHERE d.id IS NOT NULL AND (
     (d.batch_id,d.preview_id,d.source_type,d.payload_digest,d.event_id::text)
       IS DISTINCT FROM (e.rec_batch_id,e.rec_preview_id,e.details->>'source_type',
                         e.details->>'payload_digest',e.details->>'event_id')
     OR d.created_at>NEW.known_at)),
   range_agg(tstzrange(d.period_start,d.period_end,'[)')) FILTER (
     WHERE d.id IS NOT NULL AND NOT d.withdrawal AND replacement.id IS NULL
       AND e.details->>'eligible'='true'
       AND (d.source_type='manual' OR
         (b.status IN ('completed','completed_with_errors') AND b.confirmed_digest=d.source_digest
          AND (b.status='completed' OR d.nonmovement_reason<>'')
          AND EXISTS (SELECT FROM ingestion_importrecord r JOIN ingestion_importoutcome o
             ON o.record_id=r.id WHERE r.preview_id=d.preview_id AND o.result='posted'))))
 INTO scopes,gaps,mismatches,covered
 FROM finance_reconciliationevidence e
 LEFT JOIN finance_coveragedeclaration d ON d.id=e.rec_declaration_id
 LEFT JOIN finance_coveragedeclaration replacement ON replacement.supersedes_id=d.id
 LEFT JOIN ingestion_importbatch b ON b.id=d.batch_id
 WHERE e.reconciliation_id=NEW.id AND e.kind='coverage';
 IF scopes<>1 OR mismatches<>0 OR (NEW.coverage_summary->>'gap_count')::bigint IS DISTINCT FROM gaps
    OR (NEW.coverage='attested') IS DISTINCT FROM (gaps=0)
    OR (NEW.coverage='attested' AND NOT coalesce(
       tstzrange(NEW.period_start,NEW.period_end,'[)') <@ covered,false)) THEN
   PERFORM fin56_fail('inconsistent coverage pins or unsupported complete interval');
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER cov57_evidence_seal AFTER INSERT ON finance_reconciliation
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION cov57_seal();
"""

DOWN = """
DO $$ BEGIN
 IF EXISTS(SELECT FROM finance_coveragedeclaration)
    OR EXISTS(SELECT FROM finance_reconciliation) THEN
   RAISE EXCEPTION 'Preserve existing 05.7 reconciliation/coverage evidence; downgrade refused.';
 END IF;
END $$;
DROP TRIGGER cov57_evidence_seal ON finance_reconciliation;
DROP FUNCTION cov57_seal();
ALTER TABLE finance_reconciliationevidence DROP CONSTRAINT cov57_pin_kind,
 DROP CONSTRAINT cov57_pin_declaration, DROP CONSTRAINT cov57_pin_batch,
 DROP CONSTRAINT cov57_pin_preview, DROP COLUMN rec_declaration_id,
 DROP COLUMN rec_batch_id, DROP COLUMN rec_preview_id;
DROP TRIGGER cov57_shape ON finance_coveragedeclaration;
DROP TRIGGER cov57_frozen ON finance_coveragedeclaration;
DROP FUNCTION cov57_insert();
-- Composite constraints belong to the new empty table, removed next by Django.
"""


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_opening_timezone"),
        ("finance", "0009_reconciliation"),
        ("fx", "0003_frozen_guards"),
        ("ingestion", "0004_statement_guards"),
        ("organizations", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CoverageDeclaration",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("reporting_timezone", models.CharField(max_length=64)),
                ("period_start", models.DateTimeField()),
                ("period_end", models.DateTimeField()),
                ("source_type", models.CharField(max_length=16)),
                ("source_reference", models.CharField(max_length=160)),
                ("reason", models.CharField(max_length=300)),
                ("nonmovement_reason", models.CharField(blank=True, max_length=300)),
                ("withdrawal", models.BooleanField(default=False)),
                ("event_id", models.UUIDField()),
                ("request_key_hash", models.CharField(max_length=64)),
                ("payload_digest", models.CharField(max_length=64)),
                ("reviewed_fingerprint", models.CharField(max_length=64)),
                ("source_digest", models.CharField(max_length=64)),
                (
                    "account",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="accounts.financialaccount"
                    ),
                ),
                (
                    "actor",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL
                    ),
                ),
                (
                    "batch",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="ingestion.importbatch",
                    ),
                ),
                (
                    "currency",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="fx.currency"
                    ),
                ),
                (
                    "organization",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="organizations.organization"
                    ),
                ),
                (
                    "preview",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="ingestion.importpreview",
                    ),
                ),
                (
                    "supersedes",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="replacement",
                        to="finance.coveragedeclaration",
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(
                        fields=["organization", "account", "period_end", "period_start"],
                        name="finance_cov_organiz_67a0c0_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("organization", "account", "id"), name="cov57_scope"
                    ),
                    models.UniqueConstraint(
                        fields=("organization", "actor", "account", "event_id"), name="cov57_event"
                    ),
                    models.UniqueConstraint(
                        fields=("organization", "actor", "account", "request_key_hash"),
                        name="cov57_key",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("period_end__gt", models.F("period_start"))),
                        name="cov57_positive_span",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("batch__isnull", True),
                                ("nonmovement_reason", ""),
                                ("preview__isnull", True),
                                ("source_type", "manual"),
                            ),
                            models.Q(
                                ("batch__isnull", False),
                                ("preview__isnull", False),
                                ("source_type", "statement"),
                            ),
                            _connector="OR",
                        ),
                        name="cov57_source_shape",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("withdrawal", False), ("supersedes__isnull", False), _connector="OR"
                        ),
                        name="cov57_withdrawal_shape",
                    ),
                ],
            },
        ),
        migrations.RunSQL(UP, DOWN),
    ]
