"""Immediate tenant edges and commit-time ownership. Refuse a destructive downgrade."""
from django.db import migrations

def scope(table, name, cols, target, refs):
    return f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({cols}) REFERENCES {target} ({refs});"

edges=[
("ingestion_importbatch","i55_account","organization_id,account_id","accounts_financialaccount","organization_id,id"),
("ingestion_importpreview","i55_preview_batch","organization_id,account_id,batch_id","ingestion_importbatch","organization_id,account_id,id"),
("ingestion_importpreview","i55_preview_map","organization_id,mapping_id","ingestion_importmapping","organization_id,id"),
("ingestion_importrecord","i55_record_preview","organization_id,account_id,batch_id,preview_id","ingestion_importpreview","organization_id,account_id,batch_id,id"),
("ingestion_importraw","i55_raw_row","organization_id,record_id","ingestion_importrecord","organization_id,id"),
("ingestion_importjob","i55_job_batch","organization_id,batch_id","ingestion_importbatch","organization_id,id"),
("ingestion_importoutcome","i55_out_row","organization_id,account_id,record_id","ingestion_importrecord","organization_id,account_id,id"),
("ingestion_importoutcome","i55_out_tx","organization_id,account_id,movement_id","ingestion_transaction","organization_id,account_id,id"),
("ingestion_transactionsource","i55_source_row","organization_id,account_id,import_record_id","ingestion_importrecord","organization_id,account_id,id"),
]
immutable=["importpreview","importrecord","importoutcome"]
sql="""
ALTER TABLE ingestion_importbatch ADD CONSTRAINT i55_batch_org UNIQUE(organization_id,id);
ALTER TABLE ingestion_importrecord ADD CONSTRAINT i55_record_org UNIQUE(organization_id,id);
ALTER TABLE ingestion_transaction ADD CONSTRAINT i55_tx_account UNIQUE(organization_id,account_id,id);
"""
sql+="".join(scope(*e) for e in edges)
sql+="".join(f"CREATE TRIGGER i55_nochange BEFORE UPDATE OR DELETE ON ingestion_{t} FOR EACH ROW EXECUTE FUNCTION fin52_fail();" for t in immutable)
sql+=r"""
CREATE FUNCTION i55_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'import lineage cannot be removed' USING ERRCODE='23514'; END IF;
 IF TG_TABLE_NAME='ingestion_importraw' THEN
   IF OLD.ciphertext IS NOT NULL AND NEW.ciphertext IS NULL AND NEW.purged_at >=
      (SELECT b.raw_expires FROM ingestion_importrecord r JOIN ingestion_importbatch b ON b.id=r.batch_id WHERE r.id=OLD.record_id)
      AND (to_jsonb(OLD)-ARRAY['ciphertext','purged_at'])=(to_jsonb(NEW)-ARRAY['ciphertext','purged_at']) THEN RETURN NEW; END IF;
 ELSIF TG_TABLE_NAME='ingestion_importmapping' THEN
   IF OLD.archived_at IS NULL AND NEW.archived_at IS NOT NULL AND (to_jsonb(OLD)-'archived_at')=(to_jsonb(NEW)-'archived_at') THEN RETURN NEW; END IF;
 ELSE
   IF (OLD.id,OLD.organization_id,OLD.account_id,OLD.actor_id,OLD.filename,OLD.object_key,OLD.sha256,OLD.byte_length,OLD.format,OLD.created_at)
      IS DISTINCT FROM (NEW.id,NEW.organization_id,NEW.account_id,NEW.actor_id,NEW.filename,NEW.object_key,NEW.sha256,NEW.byte_length,NEW.format,NEW.created_at)
      OR NEW.revision<>OLD.revision+1 OR NEW.preview_revision<OLD.preview_revision
      OR (OLD.purged_at IS NOT NULL AND OLD.purged_at IS DISTINCT FROM NEW.purged_at)
      OR (OLD.status<>NEW.status AND NOT (
      (OLD.status='uploaded' AND NEW.status IN ('previewed','failed')) OR
      (OLD.status='previewed' AND NEW.status IN ('uploaded','confirmed','failed')) OR
      (OLD.status='confirmed' AND NEW.status IN ('processing','failed')) OR
      (OLD.status='processing' AND NEW.status IN ('completed','completed_with_errors','failed')) OR
      (OLD.status IN ('completed','completed_with_errors') AND NEW.status='rolled_back') OR
      (OLD.status='failed' AND NEW.status IN ('uploaded','processing')))) THEN
      RAISE EXCEPTION 'invalid import batch transition' USING ERRCODE='23514'; END IF;
   RETURN NEW;
 END IF;
 RAISE EXCEPTION 'invalid evidence mutation' USING ERRCODE='23514';
END $$;
CREATE FUNCTION i55_complete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE s ingestion_transactionsource%ROWTYPE; r ingestion_importrecord%ROWTYPE; t ingestion_transaction%ROWTYPE; o ingestion_importoutcome%ROWTYPE;
BEGIN
 IF TG_TABLE_NAME='ingestion_importoutcome' THEN
    SELECT * INTO STRICT r FROM ingestion_importrecord WHERE id=NEW.record_id;
    IF NEW.result IN ('invalid','ignored') THEN
      IF (NEW.result='invalid' AND r.decision IN ('invalid','conflict')) OR (NEW.result='ignored' AND r.decision='ignored') THEN RETURN NULL; END IF;
      RAISE EXCEPTION 'wrong row outcome' USING ERRCODE='23514';
    END IF;
    SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.movement_id;
    SELECT * INTO STRICT s FROM ingestion_transactionsource WHERE id=t.source_id;
    IF NEW.result='skipped' AND r.decision='duplicate' AND s.import_record_id IS DISTINCT FROM r.id THEN RETURN NULL; END IF;
    IF NEW.result='posted' AND s.import_record_id=r.id AND s.source_type='statement' AND r.decision='ready' THEN RETURN NULL; END IF;
 ELSE
    s=NEW;
    IF s.source_type='manual' THEN RETURN NULL; END IF;
    SELECT * INTO STRICT r FROM ingestion_importrecord WHERE id=s.import_record_id;
    SELECT * INTO t FROM ingestion_transaction WHERE source_id=s.id;
    SELECT * INTO o FROM ingestion_importoutcome WHERE record_id=r.id;
    IF r.decision='ready' AND t.id IS NOT NULL AND o.result='posted' AND (
       (s.source_type='statement' AND o.movement_id=t.id AND t.reverses_id IS NULL AND s.event_id=r.event_id AND s.payload_digest=r.fact_hash AND t.amount=(r.evidence->>'amount')::numeric AND t.currency_id=r.evidence->>'currency')
       OR (s.source_type='import_reversal' AND t.reverses_id=o.movement_id)) AND EXISTS (
       SELECT 1 FROM fx_exchangeratesnapshot WHERE transaction_id=t.id AND revision=1) THEN RETURN NULL; END IF;
 END IF;
 RAISE EXCEPTION 'invalid financial import provenance' USING ERRCODE='23514';
END $$;
CREATE CONSTRAINT TRIGGER i55_check_source AFTER INSERT ON ingestion_transactionsource DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION i55_complete();
CREATE CONSTRAINT TRIGGER i55_check_outcome AFTER INSERT ON ingestion_importoutcome DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION i55_complete();
"""
sql+="".join(f"CREATE TRIGGER i55_update BEFORE UPDATE OR DELETE ON ingestion_{t} FOR EACH ROW EXECUTE FUNCTION i55_update();" for t in ("importraw","importmapping","importbatch"))
undo=r"""DO $$ BEGIN IF EXISTS(SELECT 1 FROM ingestion_importbatch) OR EXISTS(SELECT 1 FROM ingestion_importmapping) THEN RAISE EXCEPTION 'populated statement history: downgrade refused'; END IF; END $$;
DROP TRIGGER i55_check_source ON ingestion_transactionsource; DROP TRIGGER i55_check_outcome ON ingestion_importoutcome; DROP FUNCTION i55_complete();
"""
undo+="".join(f"DROP TRIGGER i55_update ON ingestion_{t};" for t in ("importraw","importmapping","importbatch"))+"DROP FUNCTION i55_update();"
undo+="".join(f"DROP TRIGGER i55_nochange ON ingestion_{t};" for t in immutable)
undo+="".join(f"ALTER TABLE {t} DROP CONSTRAINT {n};" for t,n,*_ in reversed(edges))
undo+="ALTER TABLE ingestion_transaction DROP CONSTRAINT i55_tx_account; ALTER TABLE ingestion_importrecord DROP CONSTRAINT i55_record_org; ALTER TABLE ingestion_importbatch DROP CONSTRAINT i55_batch_org;"
class Migration(migrations.Migration):
    dependencies=[("ingestion","0003_statement_import")]
    operations=[migrations.RunSQL(sql,undo)]

