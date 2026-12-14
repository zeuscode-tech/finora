"""Reverse-direction settlement protections; no UPDATE to authoritative cash/FX facts."""
from django.db import migrations


SQL = r"""
CREATE FUNCTION fin56_link_changes(t uuid) RETURNS bigint LANGUAGE sql STABLE AS $$
 SELECT count(*) FROM finance_obligationsettlement s JOIN finance_obligationevent e ON e.settlement_id=s.id
 WHERE s.transaction_id=t AND e.organization_id=s.organization_id AND e.kind IN ('attached','released') $$;
CREATE FUNCTION fin56_batch_changes(b uuid) RETURNS bigint LANGUAGE sql STABLE AS $$
 SELECT count(*) FROM ingestion_importrecord r
 JOIN ingestion_transactionsource src ON src.import_record_id=r.id AND src.source_type='statement'
 JOIN ingestion_transaction t ON t.source_id=src.id AND t.reverses_id IS NULL
 JOIN finance_obligationsettlement s ON s.transaction_id=t.id AND s.organization_id=r.organization_id
 JOIN finance_obligationevent e ON e.settlement_id=s.id AND e.organization_id=s.organization_id AND e.kind IN ('attached','released')
 WHERE r.batch_id=b $$;
CREATE FUNCTION fin56_depends(o uuid, t uuid, p uuid DEFAULT NULL) RETURNS boolean LANGUAGE sql STABLE AS $$
 SELECT EXISTS(SELECT FROM finance_obligationsettlement s WHERE s.organization_id=o AND s.transaction_id=t
 AND (p IS NULL OR s.classification_id=p) AND NOT EXISTS(SELECT FROM finance_obligationevent e
 WHERE e.organization_id=o AND e.settlement_id=s.id AND e.kind='released')) $$;
CREATE FUNCTION fin56_dependency_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE conflict boolean;
BEGIN
 PERFORM fin56_lock(NEW.organization_id);
 IF TG_TABLE_NAME='ingestion_transaction' THEN
  IF TG_OP='UPDATE' THEN conflict=fin56_depends(NEW.organization_id, NEW.id);
  ELSE conflict=fin56_depends(NEW.organization_id, NEW.reverses_id); END IF;
 ELSIF TG_TABLE_NAME='finance_transactionclassification' THEN
  conflict=fin56_depends(NEW.organization_id, NEW.transaction_id);
 ELSIF TG_TABLE_NAME='finance_refund' THEN
  conflict=fin56_depends(NEW.organization_id, NEW.original_transaction_id, NEW.original_allocation_id)
           OR fin56_depends(NEW.organization_id, NEW.refund_transaction_id);
 ELSIF TG_TABLE_NAME='finance_transfer' THEN
  conflict=fin56_depends(NEW.organization_id, NEW.from_transaction_id) OR fin56_depends(NEW.organization_id, NEW.to_transaction_id);
 END IF;
 IF conflict THEN RAISE EXCEPTION 'release active settlement before changing dependent evidence' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin56_protect_class_void BEFORE UPDATE OF current_revision,status ON ingestion_transaction FOR EACH ROW EXECUTE FUNCTION fin56_dependency_guard();
CREATE TRIGGER fin56_protect_compensation BEFORE INSERT ON ingestion_transaction FOR EACH ROW WHEN (NEW.reverses_id IS NOT NULL) EXECUTE FUNCTION fin56_dependency_guard();
CREATE TRIGGER fin56_protect_loan_class BEFORE INSERT ON finance_transactionclassification FOR EACH ROW WHEN (NEW.loan_id IS NOT NULL) EXECUTE FUNCTION fin56_dependency_guard();
CREATE TRIGGER fin56_protect_refund BEFORE INSERT ON finance_refund FOR EACH ROW EXECUTE FUNCTION fin56_dependency_guard();
CREATE TRIGGER fin56_protect_transfer BEFORE INSERT ON finance_transfer FOR EACH ROW EXECUTE FUNCTION fin56_dependency_guard();
"""

UNDO = r"""
DO $$ BEGIN IF EXISTS(SELECT FROM finance_obligation) OR EXISTS(SELECT FROM finance_obligationsettlement)
 OR EXISTS(SELECT FROM finance_obligationevent) THEN RAISE EXCEPTION '05.6 has financial history; downgrade refused before removing protections'; END IF; END $$;
DROP TRIGGER fin56_protect_class_void ON ingestion_transaction;
DROP TRIGGER fin56_protect_compensation ON ingestion_transaction;
DROP TRIGGER fin56_protect_loan_class ON finance_transactionclassification;
DROP TRIGGER fin56_protect_refund ON finance_refund;
DROP TRIGGER fin56_protect_transfer ON finance_transfer;
DROP FUNCTION fin56_dependency_guard(), fin56_depends(uuid,uuid,uuid), fin56_batch_changes(uuid), fin56_link_changes(uuid);
"""


class Migration(migrations.Migration):
    dependencies = [("finance", "0007_obligation_guards")]
    operations = [migrations.RunSQL(SQL, UNDO)]
