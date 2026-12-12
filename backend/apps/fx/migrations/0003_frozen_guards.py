"""Protect global and tenant evidence even from direct SQL. Reversal never discards financial history."""

from django.db import migrations

UP = """
CREATE TRIGGER fx_reference_immutable BEFORE UPDATE OR DELETE ON fx_exchangerate FOR EACH ROW EXECUTE FUNCTION fin52_fail();
CREATE TRIGGER fx_snapshot_immutable BEFORE UPDATE OR DELETE ON fx_exchangeratesnapshot FOR EACH ROW EXECUTE FUNCTION fin52_fail();
ALTER TABLE fx_exchangeratesnapshot ADD CONSTRAINT fx_tenant_movement FOREIGN KEY(organization_id,transaction_id)
 REFERENCES ingestion_transaction(organization_id,id);
ALTER TABLE fx_exchangeratesnapshot ADD CONSTRAINT fx_tenant_trade FOREIGN KEY(organization_id,transfer_id)
 REFERENCES finance_transfer(organization_id,id);
ALTER TABLE fx_exchangerate ADD CONSTRAINT fx_public_finite CHECK(rate < 'Infinity'::numeric AND payload_digest ~ '^[0-9a-f]{64}$'
 AND source_revision ~ '^[A-Za-z0-9_.:-]{1,96}$' AND provider IN ('ECB','DEMO'));
CREATE FUNCTION fin54_currency_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.minor_units IS DISTINCT FROM OLD.minor_units AND (
 EXISTS(SELECT 1 FROM fx_exchangerate WHERE source_currency_id=OLD.code OR target_currency_id=OLD.code)
 OR EXISTS(SELECT 1 FROM fx_exchangeratesnapshot WHERE source_currency_id=OLD.code OR target_currency_id=OLD.code))
 THEN RAISE EXCEPTION 'immutable financial exponent' USING ERRCODE='23514'; END IF; RETURN NEW;
END $$;
CREATE TRIGGER fx_currency_guard BEFORE UPDATE OF minor_units ON fx_currency FOR EACH ROW EXECUTE FUNCTION fin54_currency_guard();
CREATE FUNCTION fin54_quote_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM code FROM fx_currency WHERE code IN (NEW.source_currency_id,NEW.target_currency_id) ORDER BY code FOR SHARE;
 IF NOT EXISTS(SELECT 1 FROM fx_currency WHERE code=NEW.source_currency_id AND enabled) OR
 NOT EXISTS(SELECT 1 FROM fx_currency WHERE code=NEW.target_currency_id AND enabled) OR
 NEW.published_at > NEW.recorded_at OR NEW.recorded_at > clock_timestamp()
 THEN RAISE EXCEPTION 'invalid reference provenance' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fx_quote_guard BEFORE INSERT ON fx_exchangerate FOR EACH ROW EXECUTE FUNCTION fin54_quote_guard();
CREATE FUNCTION fin54_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE t ingestion_transaction%ROWTYPE; org organizations_organization%ROWTYPE; p fx_exchangeratesnapshot%ROWTYPE;
 ref fx_exchangerate%ROWTYPE; tr finance_transfer%ROWTYPE; peer ingestion_transaction%ROWTYPE;
BEGIN
 SELECT * INTO STRICT org FROM organizations_organization WHERE id=NEW.organization_id FOR UPDATE;
 SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.transaction_id;
 SELECT * INTO p FROM fx_exchangeratesnapshot WHERE transaction_id=t.id ORDER BY revision DESC LIMIT 1;
 IF NEW.organization_id<>t.organization_id OR NEW.source_id<>t.source_id OR t.status='pending' OR NEW.source_currency_id<>t.currency_id
 OR NEW.original_amount IS DISTINCT FROM t.amount OR NEW.target_currency_id<>org.base_currency_id
 OR NEW.source_units<>(SELECT minor_units FROM fx_currency WHERE code=t.currency_id)
 OR NEW.target_units<>(SELECT minor_units FROM fx_currency WHERE code=org.base_currency_id)
 OR NEW.effective_at<>t.effective_at OR NEW.business_date<>(t.effective_at AT TIME ZONE NEW.reporting_timezone)::date
 OR NEW.revision<>coalesce(p.revision,0)+1 OR NEW.supersedes_id IS DISTINCT FROM p.id
 OR (p.id IS NULL AND NEW.reporting_timezone NOT IN (org.timezone,(SELECT opening_timezone FROM accounts_financialaccount WHERE id=t.account_id)))
 OR (p.id IS NOT NULL AND (NEW.reporting_timezone<>p.reporting_timezone OR NEW.created_at<p.created_at OR NEW.org_revision<p.org_revision))
 OR NEW.org_revision<>org.data_revision+1 OR NEW.created_at>clock_timestamp()
 OR NEW.classification_revision<>t.current_revision
 OR NOT EXISTS(SELECT 1 FROM finance_transactionclassification WHERE organization_id=org.id AND transaction_id=t.id AND revision=NEW.classification_revision)
 OR NEW.request_digest !~ '^[0-9a-f]{64}$' OR NEW.policy<>'dated-flow-half-even-largest-remainder-v1'
 THEN RAISE EXCEPTION 'invalid valuation chain or financial anchor' USING ERRCODE='23514'; END IF;
 IF NEW.kind<>'missing' AND (NEW.rate>='Infinity'::numeric OR NEW.rate_on IS DISTINCT FROM NEW.business_date
 OR NEW.base_amount IS DISTINCT FROM sign(t.amount)*fin53_even(abs(t.amount)*NEW.rate,NEW.target_units) OR NEW.unavailable_reason<>'') THEN
 RAISE EXCEPTION 'inexact historical flow' USING ERRCODE='23514'; END IF;
 IF (NEW.kind='reference') IS DISTINCT FROM (NEW.reference_id IS NOT NULL)
 OR (NEW.kind='actual') IS DISTINCT FROM (NEW.transfer_id IS NOT NULL AND NEW.transfer_revision IS NOT NULL)
 OR (NEW.kind<>'actual' AND (NEW.transfer_id IS NOT NULL OR NEW.transfer_revision IS NOT NULL))
 OR (NEW.kind='identity') IS DISTINCT FROM (NEW.source_currency_id=NEW.target_currency_id)
 OR (NEW.kind='identity' AND (NEW.rate<>1 OR NEW.method<>'identity'))
 OR (NEW.kind='manual' AND (NEW.actor_id IS NULL OR length(btrim(NEW.reason))<10 OR NEW.method<>'authorized_manual'))
 OR (NEW.kind='missing' AND NEW.unavailable_reason NOT IN ('historical_rate_missing','unsupported_pair','amount_overflow','unapproved_derivation','invalid_source','provider_unavailable'))
 THEN RAISE EXCEPTION 'incompatible valuation method' USING ERRCODE='23514'; END IF;
 IF NEW.kind='reference' THEN
    SELECT * INTO STRICT ref FROM fx_exchangerate WHERE id=NEW.reference_id;
    IF (ref.source_currency_id,ref.target_currency_id,ref.effective_on,ref.rate) IS DISTINCT FROM
       (NEW.source_currency_id,NEW.target_currency_id,NEW.business_date,NEW.rate) OR NEW.method<>'direct_reference'
       OR ref.recorded_at>NEW.created_at OR ref.published_at>NEW.created_at THEN
       RAISE EXCEPTION 'reference does not describe posting' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.kind IN ('manual','actual') THEN
   SELECT r.* INTO tr FROM finance_transfer r WHERE r.organization_id=org.id AND r.state='matched' AND r.actual_rate IS NOT NULL AND
    ((r.from_transaction_id=t.id AND EXISTS(SELECT 1 FROM ingestion_transaction x WHERE x.id=r.to_transaction_id AND x.currency_id=org.base_currency_id))
     OR (r.to_transaction_id=t.id AND EXISTS(SELECT 1 FROM ingestion_transaction x WHERE x.id=r.from_transaction_id AND x.currency_id=org.base_currency_id)));
   IF NEW.kind='manual' AND tr.id IS NOT NULL THEN RAISE EXCEPTION 'execution evidence supersedes manual' USING ERRCODE='23514'; END IF;
   IF NEW.kind='actual' AND (tr.id IS DISTINCT FROM NEW.transfer_id OR tr.revision IS DISTINCT FROM NEW.transfer_revision
      OR (tr.from_transaction_id=t.id AND (NEW.method<>'inverse_execution' OR tr.actual_rate*NEW.rate<>1))
      OR (tr.to_transaction_id=t.id AND (NEW.method<>'direct_execution' OR tr.actual_rate<>NEW.rate))) THEN
       RAISE EXCEPTION 'invalid execution evidence or direction' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fx_snapshot_guard BEFORE INSERT ON fx_exchangeratesnapshot FOR EACH ROW EXECUTE FUNCTION fin54_snapshot_guard();
"""
DOWN = """
DO $$ BEGIN IF EXISTS(SELECT 1 FROM fx_exchangeratesnapshot) OR EXISTS(SELECT 1 FROM fx_exchangerate)
THEN RAISE EXCEPTION 'refusing destructive rollback of populated FX evidence'; END IF; END $$;
DROP TRIGGER fx_snapshot_guard ON fx_exchangeratesnapshot; DROP FUNCTION fin54_snapshot_guard();
DROP TRIGGER fx_quote_guard ON fx_exchangerate; DROP FUNCTION fin54_quote_guard();
DROP TRIGGER fx_currency_guard ON fx_currency; DROP FUNCTION fin54_currency_guard();
ALTER TABLE fx_exchangerate DROP CONSTRAINT fx_public_finite;
ALTER TABLE fx_exchangeratesnapshot DROP CONSTRAINT fx_tenant_trade, DROP CONSTRAINT fx_tenant_movement;
DROP TRIGGER fx_reference_immutable ON fx_exchangerate; DROP TRIGGER fx_snapshot_immutable ON fx_exchangeratesnapshot;
"""


class Migration(migrations.Migration):
    dependencies = [("fx", "0002_immutable_historical_valuations")]
    operations = [migrations.RunSQL(UP, DOWN)]
