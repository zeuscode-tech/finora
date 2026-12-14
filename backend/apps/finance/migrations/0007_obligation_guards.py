"""Server-side ownership, immutable evidence, two independent aggregate caps and history continuity."""

from django.db import migrations

UP = r"""
-- Composite anchors and explicit lineage are independent of application serialization.
ALTER TABLE finance_obligationsettlement
 ADD CONSTRAINT obls_tenant_obligation FOREIGN KEY (organization_id,obligation_id)
 REFERENCES finance_obligation(organization_id,id),
 ADD CONSTRAINT obls_tenant_posting FOREIGN KEY(organization_id,account_id,native_currency_id,transaction_id)
 REFERENCES ingestion_transaction(organization_id,account_id,currency_id,id),
 ADD CONSTRAINT obls_tenant_piece FOREIGN KEY(organization_id,classification_id)
 REFERENCES finance_transactionclassification(organization_id,id);
ALTER TABLE finance_obligationevent
 ADD CONSTRAINT oblev_tenant_obligation FOREIGN KEY(organization_id,obligation_id)
 REFERENCES finance_obligation(organization_id,id),
 ADD CONSTRAINT oblev_tenant_settlement FOREIGN KEY(organization_id,obligation_id,settlement_id)
 REFERENCES finance_obligationsettlement(organization_id,obligation_id,id);

-- A single hot row per tenant, not a global mutex. The physical token update also
-- produces a serialization failure for a competing stale repeatable-read snapshot.
CREATE FUNCTION fin56_lock(org uuid) RETURNS void LANGUAGE plpgsql VOLATILE AS $$
BEGIN
 PERFORM 1 FROM organizations_organization WHERE id=org FOR UPDATE;
 INSERT INTO finance_obligation_guard_lock(organization_id,marker) VALUES(org,false)
 ON CONFLICT(organization_id) DO UPDATE SET marker=NOT finance_obligation_guard_lock.marker;
END $$;
CREATE FUNCTION fin56_fail(why text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '%', why USING ERRCODE='23514'; END $$;

CREATE FUNCTION fin56_writer(org uuid, actor uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT FROM organizations_organizationmembership m
 JOIN identity_user u ON u.id=m.user_id JOIN organizations_organization o ON o.id=m.organization_id
 WHERE m.organization_id=org AND m.user_id=actor AND m.role IN ('owner','editor') AND m.state='active'
 AND o.status='active' AND u.verified_at IS NOT NULL AND u.is_active);
$$;
CREATE FUNCTION fin56_obl_shape() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE units smallint; enabled_now boolean;
BEGIN
 PERFORM fin56_lock(NEW.organization_id);
 IF TG_OP='INSERT' THEN
   SELECT minor_units,enabled INTO STRICT units,enabled_now FROM fx_currency WHERE code=NEW.currency_id FOR SHARE;
   IF NOT fin56_writer(NEW.organization_id,NEW.author_id) OR NOT enabled_now OR NEW.minor_units<>units OR NEW.total_amount>='Infinity'::numeric OR
      NEW.total_amount<>trunc(NEW.total_amount,units) OR NEW.revision<>1 OR NEW.cancelled_at IS NOT NULL OR
      NEW.updated_at<>NEW.created_at OR NEW.created_at>clock_timestamp() OR
      NEW.creation_timezone<>(SELECT timezone FROM organizations_organization WHERE id=NEW.organization_id) OR
      NEW.creation_date<>(NEW.created_at AT TIME ZONE NEW.creation_timezone)::date OR
      NEW.payload_digest !~ '^[0-9a-f]{64}$' OR length(trim(NEW.counterparty))=0 THEN
     PERFORM fin56_fail('invalid commitment at creation');
   END IF;
 ELSE
   IF OLD.cancelled_at IS NOT NULL OR NEW.revision<>OLD.revision+1 OR NEW.updated_at<OLD.updated_at
    OR NEW.updated_at>clock_timestamp() OR
     (to_jsonb(OLD)-ARRAY['due_on','cancelled_at','updated_at','revision'])
      IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['due_on','cancelled_at','updated_at','revision']) OR
     (NEW.cancelled_at IS NOT NULL AND NEW.cancelled_at<>NEW.updated_at) THEN
     PERFORM fin56_fail('obligation evidence/amount/parties are immutable; one reviewed event per revision');
   END IF;
 END IF; RETURN NEW;
END $$;
CREATE TRIGGER oblh_shape BEFORE INSERT OR UPDATE ON finance_obligation FOR EACH ROW EXECUTE FUNCTION fin56_obl_shape();
CREATE TRIGGER oblh_nodelete BEFORE DELETE ON finance_obligation FOR EACH ROW EXECUTE FUNCTION fin52_fail();

CREATE FUNCTION fin56_currency_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.minor_units IS DISTINCT FROM OLD.minor_units AND EXISTS(SELECT FROM finance_obligation WHERE currency_id=OLD.code) THEN
   PERFORM fin56_fail('currency exponent is pinned to a commitment');
 END IF; RETURN NEW;
END $$;
CREATE TRIGGER obl_currency_units BEFORE UPDATE OF minor_units ON fx_currency FOR EACH ROW EXECUTE FUNCTION fin56_currency_guard();
CREATE FUNCTION fin56_active(s uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT NOT EXISTS(SELECT FROM finance_obligationevent WHERE settlement_id=s AND kind='released');
$$;
CREATE FUNCTION fin56_settlement_shape() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o finance_obligation%ROWTYPE; t ingestion_transaction%ROWTYPE; p finance_transactionclassification%ROWTYPE;
 v fx_exchangeratesnapshot%ROWTYPE;
BEGIN
 PERFORM fin56_lock(NEW.organization_id);
 SELECT * INTO STRICT o FROM finance_obligation WHERE id=NEW.obligation_id FOR UPDATE;
 SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.transaction_id FOR UPDATE;
 SELECT * INTO STRICT p FROM finance_transactionclassification WHERE id=NEW.classification_id FOR UPDATE;
 SELECT * INTO v FROM fx_exchangeratesnapshot WHERE transaction_id=t.id ORDER BY revision DESC LIMIT 1 FOR UPDATE;
 IF NOT fin56_writer(NEW.organization_id,NEW.author_id) OR o.organization_id<>NEW.organization_id OR t.organization_id<>o.organization_id OR o.cancelled_at IS NOT NULL
  OR NEW.payload_digest !~ '^[0-9a-f]{64}$' OR NEW.created_at<o.created_at OR NEW.created_at>clock_timestamp()
  OR t.status<>'posted' OR t.reverses_id IS NOT NULL
  OR NOT EXISTS(SELECT FROM ingestion_transactionsource WHERE id=t.source_id AND id=NEW.source_id AND organization_id=o.organization_id
       AND currency_id=t.currency_id AND account_id=t.account_id AND source_type IN ('manual','statement'))
  OR NOT EXISTS(SELECT FROM accounts_financialaccount WHERE id=t.account_id AND state='active')
  OR (NEW.account_id,NEW.native_currency_id,NEW.obligation_currency_id) IS DISTINCT FROM (t.account_id,t.currency_id,o.currency_id)
  OR p.organization_id<>o.organization_id OR p.transaction_id<>t.id OR p.revision<>t.current_revision
  OR p.revision<>NEW.classification_revision OR p.component_no<>NEW.component_no OR p.loan_id IS NOT NULL
  OR NOT ((p.kind='operating_revenue' AND p.amount>0 AND o.direction='receivable')
       OR (p.kind IN('operating_expense','asset_purchase') AND p.amount<0 AND o.direction='payable'))
  OR v.id IS NULL OR NEW.valuation_id<>v.id OR v.organization_id<>o.organization_id OR v.source_id<>t.source_id
  OR v.revision<>NEW.valuation_revision OR v.source_currency_id<>t.currency_id OR NEW.created_at<v.created_at
  OR (NEW.native_units,NEW.obligation_units,NEW.effective_at,NEW.business_date,NEW.business_timezone)
    IS DISTINCT FROM (v.source_units,o.minor_units,t.effective_at,v.business_date,v.reporting_timezone)
  OR NEW.business_date<o.issued_on OR NEW.effective_at>NEW.created_at
  OR NEW.native_amount>='Infinity'::numeric OR NEW.obligation_amount>='Infinity'::numeric
  OR NEW.native_amount<>trunc(NEW.native_amount,NEW.native_units) OR NEW.obligation_amount<>trunc(NEW.obligation_amount,NEW.obligation_units)
  OR (NEW.execution_kind='user_actual' AND (NEW.actual_rate>='Infinity'::numeric OR
      NEW.obligation_amount<>fin53_even(NEW.native_amount*NEW.actual_rate,NEW.obligation_units)
      OR length(trim(NEW.execution_reference))=0 OR length(trim(NEW.execution_reason))=0))
  OR EXISTS(SELECT FROM finance_transfer WHERE state='matched' AND t.id IN(from_transaction_id,to_transaction_id))
  OR EXISTS(SELECT FROM finance_refund WHERE state='matched' AND (refund_transaction_id=t.id OR original_allocation_id=p.id))
 THEN PERFORM fin56_fail('invalid settlement source, currency, classification, valuation or historical evidence'); END IF;
 -- In addition to deferred verification, immediate guards protect the service during a single transaction.
 IF EXISTS(SELECT FROM finance_obligationsettlement a WHERE a.obligation_id=o.id AND a.classification_id=p.id AND fin56_active(a.id))
  OR NEW.native_amount+COALESCE((SELECT sum(a.native_amount) FROM finance_obligationsettlement a WHERE a.classification_id=p.id AND fin56_active(a.id)),0)>abs(p.amount)
  OR NEW.obligation_amount+COALESCE((SELECT sum(a.obligation_amount) FROM finance_obligationsettlement a WHERE a.obligation_id=o.id AND fin56_active(a.id)),0)>o.total_amount
 THEN PERFORM fin56_fail('duplicate active allocation or aggregate capacity exceeded'); END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER obls_shape BEFORE INSERT ON finance_obligationsettlement FOR EACH ROW EXECUTE FUNCTION fin56_settlement_shape();
CREATE TRIGGER obls_immutable BEFORE UPDATE OR DELETE ON finance_obligationsettlement FOR EACH ROW EXECUTE FUNCTION fin52_fail();

CREATE FUNCTION fin56_event_shape() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o finance_obligation%ROWTYPE; s finance_obligationsettlement%ROWTYPE; prev finance_obligationevent%ROWTYPE;
 t ingestion_transaction%ROWTYPE; vr int;
BEGIN
 PERFORM fin56_lock(NEW.organization_id);
 SELECT * INTO STRICT o FROM finance_obligation WHERE id=NEW.obligation_id FOR UPDATE;
 IF NOT fin56_writer(NEW.organization_id,NEW.author_id) OR NEW.organization_id<>o.organization_id OR NEW.revision<>o.revision OR NEW.payload_digest !~ '^[0-9a-f]{64}$'
   OR NEW.request_key_hash !~ '^[0-9a-f]{64}$' OR NEW.request_scope IS DISTINCT FROM
     (CASE NEW.kind WHEN 'created' THEN 'obl:create:' WHEN 'attached' THEN 'obl:attach:'||o.id::text
      WHEN 'released' THEN 'obl:release:'||NEW.settlement_id::text ELSE 'obl:change:'||o.id::text END)
   OR NEW.recorded_at<>o.updated_at OR NEW.due_on IS DISTINCT FROM o.due_on THEN
   PERFORM fin56_fail('event must match current obligation revision and recording time');
 END IF;
 IF NEW.kind='created' THEN
   IF NEW.revision<>1 OR NEW.author_id<>o.author_id OR NEW.event_id<>o.event_id OR NEW.payload_digest<>o.payload_digest
    OR NEW.recorded_at<>o.created_at OR NEW.effective_on<>COALESCE(o.issued_on,o.creation_date) THEN
     PERFORM fin56_fail('invalid commitment creation event'); END IF;
 ELSE
   SELECT * INTO prev FROM finance_obligationevent WHERE obligation_id=o.id AND revision=NEW.revision-1;
   IF prev.id IS NULL OR prev.recorded_at>NEW.recorded_at OR prev.kind='cancelled'
     OR ((NEW.kind='due_changed') IS DISTINCT FROM (prev.due_on IS DISTINCT FROM NEW.due_on))
     OR ((NEW.kind='cancelled') IS DISTINCT FROM (o.cancelled_at IS NOT NULL))
     OR (NEW.kind IN ('due_changed','cancelled','released') AND length(trim(NEW.reason))=0) THEN
     PERFORM fin56_fail('invalid commitment transition or missing correction reason'); END IF;
 END IF;
 IF NEW.kind IN('attached','released') THEN
   SELECT * INTO STRICT s FROM finance_obligationsettlement WHERE id=NEW.settlement_id;
   SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=s.transaction_id;
   SELECT revision INTO vr FROM fx_exchangeratesnapshot WHERE transaction_id=t.id ORDER BY revision DESC LIMIT 1;
   IF s.obligation_id<>o.id OR s.organization_id<>o.organization_id OR NEW.effective_on<>s.business_date
     OR NEW.reviewed_classification_revision IS DISTINCT FROM t.current_revision OR NEW.reviewed_valuation_revision IS DISTINCT FROM vr
     OR (NEW.kind='attached' AND ((NEW.author_id,NEW.event_id,NEW.payload_digest,NEW.recorded_at)
       IS DISTINCT FROM (s.author_id,s.event_id,s.payload_digest,s.created_at)))
     OR (NEW.kind='released' AND NOT EXISTS(SELECT FROM finance_obligationevent WHERE settlement_id=s.id AND kind='attached' AND recorded_at<=NEW.recorded_at))
   THEN PERFORM fin56_fail('invalid link history or stale reviewed snapshot'); END IF;
 ELSE
   IF NEW.reviewed_classification_revision IS NOT NULL OR NEW.reviewed_valuation_revision IS NOT NULL
      OR (NEW.kind IN('due_changed','cancelled') AND NEW.effective_on<>(NEW.recorded_at AT TIME ZONE o.creation_timezone)::date) THEN
     PERFORM fin56_fail('invalid business date or unexpected payment revision'); END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER oblev_shape BEFORE INSERT ON finance_obligationevent FOR EACH ROW EXECUTE FUNCTION fin56_event_shape();
CREATE TRIGGER oblev_immutable BEFORE UPDATE OR DELETE ON finance_obligationevent FOR EACH ROW EXECUTE FUNCTION fin52_fail();

CREATE FUNCTION fin56_fullcheck() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE oid uuid; o finance_obligation%ROWTYPE; cnt bigint; latest bigint;
BEGIN
 oid=CASE WHEN TG_TABLE_NAME='finance_obligation' THEN NEW.id ELSE (to_jsonb(NEW)->>'obligation_id')::uuid END;
 SELECT * INTO STRICT o FROM finance_obligation WHERE id=oid;
 SELECT count(*),max(revision) INTO cnt,latest FROM finance_obligationevent WHERE obligation_id=oid;
 IF cnt<>o.revision OR latest IS DISTINCT FROM o.revision OR NOT EXISTS(SELECT FROM finance_obligationevent WHERE obligation_id=oid AND revision=1 AND kind='created')
  OR NOT EXISTS(SELECT FROM finance_obligationevent e WHERE e.obligation_id=oid AND e.revision=o.revision AND e.due_on IS NOT DISTINCT FROM o.due_on AND e.recorded_at=o.updated_at)
  OR EXISTS(SELECT FROM finance_obligationsettlement s WHERE s.obligation_id=oid AND NOT EXISTS
       (SELECT FROM finance_obligationevent e WHERE e.settlement_id=s.id AND e.kind='attached'))
  OR (o.cancelled_at IS NOT NULL AND EXISTS(SELECT FROM finance_obligationsettlement s WHERE s.obligation_id=oid AND fin56_active(s.id)))
  OR COALESCE((SELECT sum(s.obligation_amount) FROM finance_obligationsettlement s WHERE s.obligation_id=oid AND fin56_active(s.id)),0)>o.total_amount
  OR EXISTS(SELECT FROM finance_obligationsettlement s WHERE s.obligation_id=oid AND fin56_active(s.id) GROUP BY s.classification_id HAVING count(*)>1) THEN
  PERFORM fin56_fail('commitment has incomplete history, invalid lifecycle or exceeded capacity');
 END IF;
 IF EXISTS(SELECT FROM finance_obligationsettlement s JOIN finance_transactionclassification p ON p.id=s.classification_id
  WHERE s.classification_id IN (SELECT x.classification_id FROM finance_obligationsettlement x WHERE x.obligation_id=oid)
    AND fin56_active(s.id) GROUP BY s.classification_id,p.amount HAVING sum(s.native_amount)>abs(p.amount)) THEN
  PERFORM fin56_fail('classification component capacity exceeded'); END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER oblh_consistent AFTER INSERT OR UPDATE ON finance_obligation DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin56_fullcheck();
CREATE CONSTRAINT TRIGGER obls_consistent AFTER INSERT ON finance_obligationsettlement DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin56_fullcheck();
CREATE CONSTRAINT TRIGGER oblev_consistent AFTER INSERT ON finance_obligationevent DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin56_fullcheck();
"""

REFUSE = """
DO $$ BEGIN IF EXISTS(SELECT FROM finance_obligation) OR EXISTS(SELECT FROM finance_obligationsettlement)
 OR EXISTS(SELECT FROM finance_obligationevent) THEN RAISE EXCEPTION 'Obligation financial evidence exists; destructive downgrade refused. Use a reviewed forward migration or verified backup.'; END IF; END $$;
"""

DOWN = (
    REFUSE
    + """
DROP TRIGGER oblh_consistent ON finance_obligation;
DROP TRIGGER obls_consistent ON finance_obligationsettlement;
DROP TRIGGER oblev_consistent ON finance_obligationevent;
DROP TRIGGER oblev_shape ON finance_obligationevent;
DROP TRIGGER oblev_immutable ON finance_obligationevent;
DROP TRIGGER obls_shape ON finance_obligationsettlement;
DROP TRIGGER obls_immutable ON finance_obligationsettlement;
DROP TRIGGER oblh_shape ON finance_obligation;
DROP TRIGGER oblh_nodelete ON finance_obligation;
DROP TRIGGER obl_currency_units ON fx_currency;
DROP FUNCTION fin56_fullcheck(),fin56_event_shape(),fin56_settlement_shape(),fin56_currency_guard(),fin56_obl_shape(),fin56_active(uuid),fin56_lock(uuid),fin56_fail(text),fin56_writer(uuid,uuid);

ALTER TABLE finance_obligationevent DROP CONSTRAINT oblev_tenant_obligation,DROP CONSTRAINT oblev_tenant_settlement;
ALTER TABLE finance_obligationsettlement DROP CONSTRAINT obls_tenant_obligation,DROP CONSTRAINT obls_tenant_posting,DROP CONSTRAINT obls_tenant_piece;
"""
)


class Migration(migrations.Migration):
    dependencies = [("finance", "0006_obligations")]
    operations = [migrations.RunSQL(UP, DOWN)]
