"""Composite scopes, durable creations, immutable history and aggregate relationship limits."""

from django.db import migrations

SQL = r"""
ALTER TABLE finance_transactionclassification ADD CONSTRAINT alloc_org_id UNIQUE (organization_id,id);
ALTER TABLE finance_transactionclassification ADD CONSTRAINT alloc_verified_loan FOREIGN KEY (organization_id,loan_id) REFERENCES finance_loan(organization_id,id);
ALTER TABLE finance_transfer ADD CONSTRAINT transfer_out_scope FOREIGN KEY (organization_id,from_transaction_id) REFERENCES ingestion_transaction(organization_id,id),
 ADD CONSTRAINT transfer_in_scope FOREIGN KEY (organization_id,to_transaction_id) REFERENCES ingestion_transaction(organization_id,id);
ALTER TABLE finance_refund ADD CONSTRAINT refund_payment_scope FOREIGN KEY (organization_id,original_transaction_id) REFERENCES ingestion_transaction(organization_id,id),
 ADD CONSTRAINT refund_event_scope FOREIGN KEY (organization_id,refund_transaction_id) REFERENCES ingestion_transaction(organization_id,id),
 ADD CONSTRAINT refund_piece_scope FOREIGN KEY (organization_id,original_allocation_id) REFERENCES finance_transactionclassification(organization_id,id);
CREATE FUNCTION fin53_live_link(t uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT FROM finance_transfer WHERE state='matched' AND t IN(from_transaction_id,to_transaction_id))
 OR EXISTS(SELECT FROM finance_refund WHERE state='matched' AND t IN(original_transaction_id,refund_transaction_id)) $$;
-- Strong transaction ETags include append-only relationship lifecycle changes.
CREATE FUNCTION fin53_rel_changes(t uuid) RETURNS bigint LANGUAGE sql STABLE AS $$
 SELECT (COALESCE((SELECT sum(revision) FROM finance_transfer WHERE t IN (from_transaction_id,to_transaction_id)),0)
 + COALESCE((SELECT sum(revision) FROM finance_refund WHERE t IN (original_transaction_id,refund_transaction_id)),0))::bigint $$;
CREATE FUNCTION fin53_principal(l uuid) RETURNS TABLE(at_time timestamptz, balance numeric) LANGUAGE sql STABLE AS $$
 SELECT t.effective_at, l0.opening_principal + sum(sum(c.amount) * CASE l0.direction WHEN 'borrowed' THEN 1 ELSE -1 END)
 OVER (ORDER BY t.effective_at ROWS UNBOUNDED PRECEDING)
 FROM finance_loan l0 JOIN finance_transactionclassification c ON c.loan_id=l0.id JOIN ingestion_transaction t
 ON t.id=c.transaction_id AND t.current_revision=c.revision AND t.status='posted' AND t.reverses_id IS NULL
 WHERE l0.id=l GROUP BY t.effective_at,l0.opening_principal,l0.direction $$;
CREATE FUNCTION fin53_even(value numeric, places int) RETURNS numeric LANGUAGE sql IMMUTABLE AS $$
 SELECT CASE WHEN (v-trunc(v))=0.5 AND mod(trunc(v),2)=0 THEN trunc(v)/power(10::numeric,places) ELSE round(value,places) END
 FROM (SELECT value*power(10::numeric,places) v) x $$;
CREATE FUNCTION fin53_shape() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a ingestion_transaction%ROWTYPE; b ingestion_transaction%ROWTYPE; p finance_transactionclassification%ROWTYPE; u int; total numeric;
BEGIN
 PERFORM 1 FROM organizations_organization WHERE id=NEW.organization_id FOR UPDATE;
 IF NEW.payload_digest !~ '^[0-9a-f]{64}$' THEN RAISE EXCEPTION 'invalid digest' USING ERRCODE='23514'; END IF;
 IF TG_OP='UPDATE' THEN
  IF OLD.state<>'matched' OR NEW.state<>'unmatched' OR NEW.revision<>OLD.revision+1 OR length(trim(NEW.reason))=0 OR NEW.ended_at IS NULL OR NEW.ended_by_id IS NULL
  OR (to_jsonb(OLD)-ARRAY['state','ended_at','ended_by_id','reason','revision','updated_at']) IS DISTINCT FROM
     (to_jsonb(NEW)-ARRAY['state','ended_at','ended_by_id','reason','revision','updated_at']) THEN
   RAISE EXCEPTION 'relationship history is immutable' USING ERRCODE='23514'; END IF;
  RETURN NEW;
 END IF;
 IF NEW.revision<>1 OR NEW.state<>'matched' OR NEW.ended_by_id IS NOT NULL OR NEW.ended_at IS NOT NULL OR NEW.reason<>'' THEN
  RAISE EXCEPTION 'invalid new relationship' USING ERRCODE='23514'; END IF;
 IF TG_TABLE_NAME='finance_transfer' THEN
  SELECT * INTO STRICT a FROM ingestion_transaction WHERE id=NEW.from_transaction_id;
  SELECT * INTO STRICT b FROM ingestion_transaction WHERE id=NEW.to_transaction_id;
  SELECT minor_units INTO STRICT u FROM fx_currency WHERE code=a.currency_id;
  IF a.amount>=0 OR b.amount<=0 OR a.account_id=b.account_id OR
   (a.currency_id=b.currency_id AND (NEW.actual_rate IS NOT NULL OR -a.amount<>b.amount)) OR
   (a.currency_id<>b.currency_id AND (NEW.actual_rate IS NULL OR NEW.actual_rate<=0 OR NEW.actual_rate::text IN ('NaN','Infinity','-Infinity') OR fin53_even(b.amount*NEW.actual_rate,u)<>-a.amount)) OR
   NOT EXISTS(SELECT FROM finance_transactionclassification WHERE transaction_id=a.id AND revision=a.current_revision AND kind='transfer' AND amount=a.amount) OR
   NOT EXISTS(SELECT FROM finance_transactionclassification WHERE transaction_id=b.id AND revision=b.current_revision AND kind='transfer' AND amount=b.amount) THEN
   RAISE EXCEPTION 'incompatible transfer principals or execution evidence' USING ERRCODE='23514'; END IF;
 ELSE
  SELECT * INTO STRICT a FROM ingestion_transaction WHERE id=NEW.original_transaction_id;
  SELECT * INTO STRICT b FROM ingestion_transaction WHERE id=NEW.refund_transaction_id;
  SELECT * INTO STRICT p FROM finance_transactionclassification WHERE id=NEW.original_allocation_id;
  SELECT COALESCE(sum(amount_original_currency),0) INTO total FROM finance_refund WHERE original_allocation_id=p.id AND state='matched';
  IF a.currency_id<>b.currency_id OR a.effective_at>b.effective_at OR p.transaction_id<>a.id OR p.revision<>a.current_revision
   OR NEW.amount_original_currency<>abs(b.amount) OR total+abs(b.amount)>abs(p.amount) OR
   NOT ((NEW.kind='customer' AND a.amount>0 AND b.amount<0 AND p.kind='operating_revenue') OR
        (NEW.kind='supplier' AND a.amount<0 AND b.amount>0 AND p.kind='operating_expense')) OR
   NOT EXISTS(SELECT FROM finance_transactionclassification WHERE transaction_id=b.id AND revision=b.current_revision AND amount=b.amount AND kind=CASE NEW.kind WHEN 'customer' THEN 'refund_revenue' ELSE 'refund_expense' END) THEN
   RAISE EXCEPTION 'ineligible or excessive refund' USING ERRCODE='23514'; END IF;
 END IF;
 IF a.organization_id<>NEW.organization_id OR b.organization_id<>NEW.organization_id OR a.status<>'posted' OR b.status<>'posted' OR a.reverses_id IS NOT NULL OR b.reverses_id IS NOT NULL
 THEN RAISE EXCEPTION 'ineligible transaction' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION fin53_loan_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE u int; enabled_currency bool;
BEGIN
 PERFORM 1 FROM organizations_organization WHERE id=NEW.organization_id FOR UPDATE;
 IF TG_OP='INSERT' THEN
 SELECT c.minor_units,c.enabled INTO STRICT u,enabled_currency FROM fx_currency c WHERE c.code=NEW.currency_id FOR SHARE;
 IF NOT enabled_currency OR NEW.status<>'open' OR NEW.revision<>1 OR NEW.payload_digest !~ '^[0-9a-f]{64}$' OR NEW.opening_principal::text IN ('NaN','Infinity','-Infinity')
  OR NEW.opening_principal<>trunc(NEW.opening_principal,u) OR NEW.opening_date>(clock_timestamp() AT TIME ZONE NEW.opening_timezone)::date THEN
  RAISE EXCEPTION 'invalid opening principal' USING ERRCODE='23514'; END IF;
 ELSE
 IF OLD.status='closed' OR NEW.revision<>OLD.revision+1 OR (to_jsonb(OLD)-ARRAY['status','revision','name','updated_at']) IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['status','revision','name','updated_at'])
 OR (NEW.status='closed' AND COALESCE((SELECT balance FROM fin53_principal(NEW.id) ORDER BY at_time DESC LIMIT 1),NEW.opening_principal)<>0) THEN
 RAISE EXCEPTION 'invalid loan change or nonzero closing principal' USING ERRCODE='23514'; END IF;
 END IF; RETURN NEW;
END $$;
CREATE FUNCTION fin53_tx_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM 1 FROM organizations_organization WHERE id=NEW.organization_id FOR UPDATE;
 IF fin53_live_link(NEW.id) OR EXISTS(SELECT FROM finance_transactionclassification c JOIN finance_loan l ON l.id=c.loan_id WHERE c.transaction_id=NEW.id AND c.revision=OLD.current_revision AND (NEW.status='voided' OR l.status='closed')) THEN
 RAISE EXCEPTION 'unlink first; active relationship protects historical facts' USING ERRCODE='23514'; END IF; RETURN NEW;
END $$;
CREATE FUNCTION fin53_piece() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE l finance_loan%ROWTYPE; t ingestion_transaction%ROWTYPE;
BEGIN
 IF NEW.loan_id IS NULL THEN RETURN NEW; END IF;
 PERFORM 1 FROM organizations_organization WHERE id=NEW.organization_id FOR UPDATE;
 SELECT * INTO STRICT l FROM finance_loan WHERE id=NEW.loan_id FOR UPDATE;
 SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.transaction_id;
 IF NEW.kind<>'loan_principal' OR l.organization_id<>NEW.organization_id OR l.currency_id<>t.currency_id OR l.status<>'open' OR t.status<>'posted' OR t.reverses_id IS NOT NULL
  OR (t.effective_at AT TIME ZONE l.opening_timezone)::date<l.opening_date
  OR ((SELECT count(DISTINCT p.loan_id) FROM finance_transactionclassification p WHERE p.transaction_id=t.id AND p.revision=NEW.revision-1)>1
    AND NOT EXISTS(SELECT FROM finance_transactionclassification p WHERE p.transaction_id=t.id AND p.revision=NEW.revision-1 AND p.loan_id=NEW.loan_id AND p.component_no=NEW.component_no AND p.amount=NEW.amount))
  OR EXISTS(SELECT FROM finance_transactionclassification p WHERE p.transaction_id=t.id AND p.revision=NEW.revision-1 AND p.loan_id IS NOT NULL)
    AND NOT EXISTS(SELECT FROM finance_transactionclassification p WHERE p.transaction_id=t.id AND p.revision=NEW.revision-1 AND p.loan_id=NEW.loan_id) THEN
  RAISE EXCEPTION 'invalid linked loan component; unlink before reassignment' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION fin53_balances() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE x uuid;
BEGIN
 FOR x IN SELECT DISTINCT loan_id FROM finance_transactionclassification WHERE transaction_id=(CASE WHEN TG_TABLE_NAME='ingestion_transaction' THEN NEW.id ELSE (to_jsonb(NEW)->>'transaction_id')::uuid END) AND loan_id IS NOT NULL LOOP
 IF EXISTS(SELECT FROM fin53_principal(x) WHERE balance<0) THEN RAISE EXCEPTION 'principal can never become negative' USING ERRCODE='23514'; END IF;
 END LOOP; RETURN NULL;
END $$;
CREATE FUNCTION fin53_loan_exponent() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN IF NEW.minor_units<>OLD.minor_units AND EXISTS(SELECT FROM finance_loan WHERE currency_id=OLD.code) THEN
 RAISE EXCEPTION 'currency precision in use by loan stock' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
CREATE TRIGGER loan_currency_units BEFORE UPDATE OF minor_units ON fx_currency FOR EACH ROW EXECUTE FUNCTION fin53_loan_exponent();
CREATE TRIGGER transfer_shape BEFORE INSERT OR UPDATE ON finance_transfer FOR EACH ROW EXECUTE FUNCTION fin53_shape();
CREATE TRIGGER refund_shape BEFORE INSERT OR UPDATE ON finance_refund FOR EACH ROW EXECUTE FUNCTION fin53_shape();
CREATE TRIGGER loan_shape_guard BEFORE INSERT OR UPDATE ON finance_loan FOR EACH ROW EXECUTE FUNCTION fin53_loan_guard();
CREATE TRIGGER transfer_nodelete BEFORE DELETE ON finance_transfer FOR EACH ROW EXECUTE FUNCTION fin52_fail();
CREATE TRIGGER refund_nodelete BEFORE DELETE ON finance_refund FOR EACH ROW EXECUTE FUNCTION fin52_fail();
CREATE TRIGGER loan_nodelete BEFORE DELETE ON finance_loan FOR EACH ROW EXECUTE FUNCTION fin52_fail();
CREATE TRIGGER protect_links BEFORE UPDATE ON ingestion_transaction FOR EACH ROW EXECUTE FUNCTION fin53_tx_guard();
CREATE TRIGGER verified_component BEFORE INSERT ON finance_transactionclassification FOR EACH ROW EXECUTE FUNCTION fin53_piece();
CREATE CONSTRAINT TRIGGER principal_after_tx AFTER UPDATE ON ingestion_transaction DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin53_balances();
CREATE CONSTRAINT TRIGGER principal_after_piece AFTER INSERT ON finance_transactionclassification DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin53_balances();
"""
UNDO = """
-- A reversible schema is not permission to erase evidence created after cutover.
DO $$ BEGIN IF EXISTS(SELECT FROM finance_transfer) OR EXISTS(SELECT FROM finance_refund)
 OR EXISTS(SELECT FROM finance_loan) THEN RAISE EXCEPTION 'Stage 05.3 contains financial evidence: use a reviewed forward migration or a verified backup; downgrade refused'; END IF; END $$;
DROP TRIGGER loan_currency_units ON fx_currency; DROP FUNCTION fin53_loan_exponent();
DROP TRIGGER principal_after_tx ON ingestion_transaction; DROP TRIGGER principal_after_piece ON finance_transactionclassification;
DROP TRIGGER protect_links ON ingestion_transaction; DROP TRIGGER verified_component ON finance_transactionclassification;
DROP TRIGGER transfer_shape ON finance_transfer; DROP TRIGGER refund_shape ON finance_refund; DROP TRIGGER loan_shape_guard ON finance_loan;
DROP TRIGGER transfer_nodelete ON finance_transfer; DROP TRIGGER refund_nodelete ON finance_refund; DROP TRIGGER loan_nodelete ON finance_loan;
DROP FUNCTION fin53_rel_changes(uuid), fin53_balances(), fin53_piece(), fin53_tx_guard(), fin53_loan_guard(), fin53_shape(), fin53_even(numeric,int), fin53_principal(uuid), fin53_live_link(uuid);
ALTER TABLE finance_transfer DROP CONSTRAINT transfer_out_scope, DROP CONSTRAINT transfer_in_scope;
ALTER TABLE finance_refund DROP CONSTRAINT refund_payment_scope, DROP CONSTRAINT refund_event_scope, DROP CONSTRAINT refund_piece_scope;
ALTER TABLE finance_transactionclassification DROP CONSTRAINT alloc_verified_loan, DROP CONSTRAINT alloc_org_id;
"""


class Migration(migrations.Migration):
    dependencies = [("finance", "0004_relationships")]
    operations = [migrations.RunSQL(SQL, UNDO)]
