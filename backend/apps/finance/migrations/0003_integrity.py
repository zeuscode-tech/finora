"""Cross-row financial integrity. Reversal of this migration drops guards, never user data."""

from django.db import migrations

SQL = r"""
ALTER TABLE ingestion_transactionsource ADD CONSTRAINT source_account_scope FOREIGN KEY
(organization_id,account_id,currency_id) REFERENCES accounts_financialaccount(organization_id,id,currency_id);
ALTER TABLE ingestion_transaction ADD CONSTRAINT posting_source_scope FOREIGN KEY
(organization_id,account_id,currency_id,source_id,amount) REFERENCES ingestion_transactionsource(organization_id,account_id,currency_id,id,original_amount);
ALTER TABLE ingestion_transaction ADD CONSTRAINT compensation_scope FOREIGN KEY
(organization_id,account_id,currency_id,reverses_id) REFERENCES ingestion_transaction(organization_id,account_id,currency_id,id);
ALTER TABLE finance_transactionclassification ADD CONSTRAINT revision_scope FOREIGN KEY
(organization_id,transaction_id) REFERENCES ingestion_transaction(organization_id,id);
ALTER TABLE finance_transactionclassification ADD CONSTRAINT category_scope FOREIGN KEY
(organization_id,category_id,kind) REFERENCES finance_transactioncategory(organization_id,id,kind);
ALTER TABLE ingestion_transactionsource ADD CONSTRAINT digest_shape CHECK
(fingerprint ~ '^[0-9a-f]{64}$' AND payload_digest ~ '^[0-9a-f]{64}$');

CREATE FUNCTION fin52_fail() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable financial evidence' USING ERRCODE='23514'; END $$;
CREATE TRIGGER source_append BEFORE UPDATE OR DELETE ON ingestion_transactionsource FOR EACH ROW EXECUTE FUNCTION fin52_fail();
CREATE TRIGGER component_append BEFORE UPDATE OR DELETE ON finance_transactionclassification FOR EACH ROW EXECUTE FUNCTION fin52_fail();
CREATE TRIGGER posting_append BEFORE DELETE ON ingestion_transaction FOR EACH ROW EXECUTE FUNCTION fin52_fail();

CREATE FUNCTION fin52_posting_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE a record;
BEGIN
 IF TG_OP='INSERT' THEN
  SELECT c.minor_units, c.enabled, ac.state, ac.opened_at, ac.opening_timezone AS timezone INTO STRICT a
   FROM accounts_financialaccount ac JOIN fx_currency c ON c.code=ac.currency_id
   JOIN organizations_organization o ON o.id=ac.organization_id WHERE ac.id=NEW.account_id;
  IF NOT a.enabled OR a.state<>'active' OR NEW.current_revision<>1 OR NEW.revision<>1 OR NEW.status='voided'
    OR NEW.effective_at < (a.opened_at::timestamp AT TIME ZONE a.timezone)
    OR NEW.effective_at>clock_timestamp() OR NEW.amount::text IN ('NaN','Infinity','-Infinity')
    OR NEW.amount<>trunc(NEW.amount,a.minor_units) THEN
   RAISE EXCEPTION 'invalid posting' USING ERRCODE='23514';
  END IF;
 ELSE
  IF (to_jsonb(OLD)-ARRAY['current_revision','revision','status','voided_at']) IS DISTINCT FROM
     (to_jsonb(NEW)-ARRAY['current_revision','revision','status','voided_at'])
     OR NEW.revision<>OLD.revision+1 OR OLD.status<>'posted' OR OLD.reverses_id IS NOT NULL OR NOT
    ((NEW.status='posted' AND NEW.current_revision=OLD.current_revision+1 AND NEW.voided_at IS NULL) OR
     (NEW.status='voided' AND NEW.current_revision=OLD.current_revision AND NEW.voided_at IS NOT NULL)) THEN
   RAISE EXCEPTION 'invalid posting transition' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER posting_check BEFORE UPDATE OR INSERT ON ingestion_transaction FOR EACH ROW EXECUTE FUNCTION fin52_posting_guard();

CREATE FUNCTION fin52_component_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE t record;
BEGIN
 SELECT x.current_revision,x.status,x.amount,c.minor_units INTO STRICT t FROM ingestion_transaction x
   JOIN fx_currency c ON c.code=x.currency_id WHERE x.id=NEW.transaction_id FOR UPDATE OF x;
 IF NEW.revision<>t.current_revision OR t.status='voided' OR sign(NEW.amount)<>sign(t.amount)
    OR NEW.amount::text IN ('NaN','Infinity','-Infinity') OR NEW.amount<>trunc(NEW.amount,t.minor_units)
    OR (NEW.revision>1 AND trim(NEW.reason)='')
    OR EXISTS(SELECT FROM finance_transactioncategory WHERE id=NEW.category_id AND archived_at IS NOT NULL) THEN
   RAISE EXCEPTION 'invalid classification component' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER component_check BEFORE INSERT ON finance_transactionclassification FOR EACH ROW EXECUTE FUNCTION fin52_component_guard();

CREATE FUNCTION fin52_complete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE t ingestion_transaction%ROWTYPE; n integer; signatures integer; total numeric; other ingestion_transaction%ROWTYPE; rev integer;
BEGIN
 IF TG_TABLE_NAME='ingestion_transaction' THEN SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.id; rev:=NEW.current_revision;
 ELSE SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.transaction_id; rev:=NEW.revision; END IF;
 SELECT count(*),sum(amount),count(DISTINCT (author_id,reason)) INTO n,total,signatures FROM finance_transactionclassification WHERE transaction_id=t.id AND revision=rev;
 IF n=0 OR signatures<>1 OR total<>t.amount THEN RAISE EXCEPTION 'revision must allocate entire signed amount' USING ERRCODE='23514'; END IF;
 IF t.status='voided' THEN
  SELECT * INTO other FROM ingestion_transaction WHERE reverses_id=t.id;
  IF NOT FOUND OR other.status<>'posted' OR other.amount<> -t.amount OR other.effective_at<>t.voided_at OR other.effective_at<t.effective_at THEN
   RAISE EXCEPTION 'missing exact reversal' USING ERRCODE='23514'; END IF;
 END IF;
 IF t.reverses_id IS NOT NULL THEN
  SELECT * INTO other FROM ingestion_transaction WHERE id=t.reverses_id;
  IF t.status<>'posted' OR t.current_revision<>1 OR other.status<>'voided' OR other.reverses_id IS NOT NULL
     OR other.amount<> -t.amount OR other.voided_at<>t.effective_at OR t.effective_at<other.effective_at
     OR EXISTS(SELECT FROM finance_transactionclassification WHERE transaction_id=t.id AND kind<>'unclassified') THEN
    RAISE EXCEPTION 'invalid compensating event' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER posting_complete AFTER INSERT OR UPDATE ON ingestion_transaction
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin52_complete();
CREATE CONSTRAINT TRIGGER component_complete AFTER INSERT ON finance_transactionclassification
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fin52_complete();

CREATE FUNCTION fin52_category_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.kind<>OLD.kind OR NEW.organization_id<>OLD.organization_id OR NEW.id<>OLD.id OR OLD.archived_at IS NOT NULL THEN
 RAISE EXCEPTION 'category kind, owner and archives are immutable' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
CREATE TRIGGER category_edit BEFORE UPDATE ON finance_transactioncategory FOR EACH ROW EXECUTE FUNCTION fin52_category_guard();
CREATE TRIGGER category_no_delete BEFORE DELETE ON finance_transactioncategory FOR EACH ROW EXECUTE FUNCTION fin52_fail();
"""
UNDO = r"""
DROP TRIGGER category_no_delete ON finance_transactioncategory;
DROP TRIGGER category_edit ON finance_transactioncategory;
DROP FUNCTION fin52_category_guard();
DROP TRIGGER component_complete ON finance_transactionclassification;
DROP TRIGGER posting_complete ON ingestion_transaction;
DROP FUNCTION fin52_complete();
DROP TRIGGER component_check ON finance_transactionclassification;
DROP FUNCTION fin52_component_guard();
DROP TRIGGER posting_check ON ingestion_transaction;
DROP FUNCTION fin52_posting_guard();
DROP TRIGGER posting_append ON ingestion_transaction;
DROP TRIGGER component_append ON finance_transactionclassification;
DROP TRIGGER source_append ON ingestion_transactionsource;
DROP FUNCTION fin52_fail();
ALTER TABLE ingestion_transactionsource DROP CONSTRAINT digest_shape;
ALTER TABLE finance_transactionclassification DROP CONSTRAINT category_scope, DROP CONSTRAINT revision_scope;
ALTER TABLE ingestion_transaction DROP CONSTRAINT compensation_scope, DROP CONSTRAINT posting_source_scope;
ALTER TABLE ingestion_transactionsource DROP CONSTRAINT source_account_scope;
"""


class Migration(migrations.Migration):
    dependencies = [("finance", "0002_initial"), ("accounts", "0003_opening_timezone")]
    operations = [migrations.RunSQL(SQL, UNDO)]
