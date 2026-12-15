"""PostgreSQL integrity; reverse refuses before removing *any* guard if populated."""
from django.db import migrations

UP = """
ALTER TABLE assistant_assistantthread
 ADD CONSTRAINT as8_scope_member FOREIGN KEY(organization_id,actor_id) REFERENCES organizations_organizationmembership(organization_id,user_id);
ALTER TABLE assistant_assistantturn
 ADD CONSTRAINT as8_thread_owner FOREIGN KEY(thread_id,organization_id,actor_id) REFERENCES assistant_assistantthread(id,organization_id,actor_id),
 ADD CONSTRAINT as8_parent_owner FOREIGN KEY(parent_id,thread_id,organization_id,actor_id) REFERENCES assistant_assistantturn(id,thread_id,organization_id,actor_id),
 ADD CONSTRAINT as8_payload_shape CHECK (
   (request_box IS NULL)=(purged_at IS NOT NULL) AND
   (answer_box IS NULL OR state='ready') AND
   (state<>'ready' OR (answer_digest ~ '^[0-9a-f]{64}$' AND (answer_box IS NOT NULL OR purged_at IS NOT NULL))) AND
   (purged_at IS NULL OR answer_box IS NULL) AND
   (finished_at IS NULL)=(state IN ('queued','processing')) AND
   (parent_id IS NULL OR parent_id<>id));
ALTER TABLE assistant_assistantjob
 ADD CONSTRAINT as8_job_owner FOREIGN KEY(turn_id,thread_id,organization_id,actor_id)
 REFERENCES assistant_assistantturn(id,thread_id,organization_id,actor_id);
CREATE FUNCTION fin08_member_epoch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.state='active' AND NEW.state<>'active' THEN
  UPDATE assistant_grantepoch SET generation=generation+1 WHERE membership_id=OLD.id;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin08_member_epoch AFTER UPDATE OF state ON organizations_organizationmembership FOR EACH ROW EXECUTE FUNCTION fin08_member_epoch();
CREATE FUNCTION fin08_identity_epoch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (OLD.is_active AND NOT NEW.is_active) OR (OLD.verified_at IS NOT NULL AND NEW.verified_at IS NULL) THEN
  UPDATE assistant_grantepoch e SET generation=generation+1 FROM organizations_organizationmembership m
   WHERE m.id=e.membership_id AND m.user_id=OLD.id;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin08_identity_epoch AFTER UPDATE OF is_active,verified_at ON identity_user FOR EACH ROW EXECUTE FUNCTION fin08_identity_epoch();
CREATE FUNCTION fin08_thread_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Private thread receipt is retained'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'active' OR NEW.title_box IS NULL OR NEW.turn_count<>0 OR NEW.hidden_at IS NOT NULL OR NOT EXISTS(
   SELECT 1 FROM organizations_organizationmembership m JOIN assistant_grantepoch e ON e.membership_id=m.id
   JOIN organizations_organization o ON o.id=m.organization_id JOIN identity_user a ON a.id=m.user_id
   WHERE m.id=NEW.membership_id AND e.generation=NEW.generation AND m.organization_id=NEW.organization_id AND
   m.user_id=NEW.actor_id AND m.state='active' AND o.status='active' AND a.is_active AND a.verified_at IS NOT NULL
  ) THEN RAISE EXCEPTION 'Invalid private thread grant'; END IF;
 ELSIF (NEW.id,NEW.organization_id,NEW.actor_id,NEW.membership_id,NEW.generation,NEW.created_at,NEW.expires_at)
 IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.actor_id,OLD.membership_id,OLD.generation,OLD.created_at,OLD.expires_at)
 OR OLD.state<>'active' OR NEW.version<>OLD.version+1
 OR (NEW.state='active' AND (NEW.title_box IS DISTINCT FROM OLD.title_box OR NEW.turn_count<>OLD.turn_count+1 OR NEW.hidden_at IS NOT NULL))
 OR (NEW.state<>'active' AND (NEW.hidden_at IS NULL OR NEW.title_box IS NOT NULL OR NEW.turn_count<>OLD.turn_count))
 THEN RAISE EXCEPTION 'Immutable private thread receipt'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin08_thread_guard BEFORE INSERT OR UPDATE OR DELETE ON assistant_assistantthread FOR EACH ROW EXECUTE FUNCTION fin08_thread_guard();
CREATE FUNCTION fin08_turn_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Private turn receipt is retained'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'queued' OR NEW.request_box IS NULL OR NEW.answer_box IS NOT NULL OR NOT EXISTS
  (SELECT 1 FROM assistant_assistantthread t WHERE t.id=NEW.thread_id AND t.state='active' AND t.expires_at>=NEW.expires_at AND NEW.expires_at>clock_timestamp()) THEN
   RAISE EXCEPTION 'Invalid private turn'; END IF;
  RETURN NEW;
 END IF;
 IF (NEW.id,NEW.thread_id,NEW.parent_id,NEW.organization_id,NEW.actor_id,NEW.created_at,NEW.mode)
 IS DISTINCT FROM (OLD.id,OLD.thread_id,OLD.parent_id,OLD.organization_id,OLD.actor_id,OLD.created_at,OLD.mode)
 OR NEW.expires_at>OLD.expires_at OR NEW.version<>OLD.version+1 OR OLD.purged_at IS NOT NULL
 THEN RAISE EXCEPTION 'Immutable private turn anchor'; END IF;
 IF NEW.purged_at IS NOT NULL THEN
  IF NEW.request_box IS NOT NULL OR NEW.answer_box IS NOT NULL OR NEW.state NOT IN ('ready','failed','canceled','expired') OR
    (NEW.answer_digest IS DISTINCT FROM OLD.answer_digest) OR
    (OLD.state IN ('ready','failed','canceled','expired') AND NEW.state<>OLD.state) OR
    (NEW.purged_at<OLD.expires_at AND EXISTS (SELECT 1 FROM assistant_assistantthread t JOIN assistant_grantepoch g ON g.membership_id=t.membership_id
     WHERE t.id=OLD.thread_id AND t.state='active' AND g.generation=t.generation)) THEN
    RAISE EXCEPTION 'Invalid privacy cleanup'; END IF;
  RETURN NEW;
 END IF;
 IF OLD.state IN ('ready','failed','canceled','expired') OR NEW.request_box IS DISTINCT FROM OLD.request_box
 OR (NEW.state<>'ready' AND (NEW.answer_box,NEW.answer_digest) IS DISTINCT FROM (OLD.answer_box,OLD.answer_digest))
 OR (NEW.state='ready' AND (OLD.state<>'processing' OR NOT EXISTS(
     SELECT 1 FROM assistant_assistantjob j JOIN assistant_assistantthread t ON t.id=j.thread_id
     JOIN assistant_grantepoch g ON g.membership_id=t.membership_id JOIN organizations_organizationmembership m ON m.id=g.membership_id
     JOIN identity_user a ON a.id=t.actor_id JOIN organizations_organization o ON o.id=t.organization_id
     WHERE j.turn_id=OLD.id AND j.state='processing' AND j.lease_until>clock_timestamp() AND NEW.expires_at>clock_timestamp()
     AND t.state='active' AND t.generation=g.generation AND m.state='active' AND a.is_active AND a.verified_at IS NOT NULL AND o.status='active')))
 THEN RAISE EXCEPTION 'Invalid private turn transition'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin08_turn_guard BEFORE INSERT OR UPDATE OR DELETE ON assistant_assistantturn FOR EACH ROW EXECUTE FUNCTION fin08_turn_guard();
CREATE FUNCTION fin08_job_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Private job receipt is retained'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.state<>'queued' OR NEW.attempts<>0 OR NEW.external_reserved THEN RAISE EXCEPTION 'Invalid job start'; END IF;
 ELSIF (NEW.id,NEW.organization_id,NEW.actor_id,NEW.thread_id,NEW.turn_id,NEW.created_at)
 IS DISTINCT FROM (OLD.id,OLD.organization_id,OLD.actor_id,OLD.thread_id,OLD.turn_id,OLD.created_at)
 OR OLD.state NOT IN ('queued','processing') OR NEW.attempts<OLD.attempts OR NEW.attempts>OLD.attempts+1
 OR (OLD.external_reserved AND (NOT NEW.external_reserved OR (NEW.reserved_tokens,NEW.reserved_microusd) IS DISTINCT FROM (OLD.reserved_tokens,OLD.reserved_microusd)))
 OR (NEW.state='processing' AND NEW.lease IS DISTINCT FROM OLD.lease AND
  (OLD.external_reserved OR NEW.attempts<>OLD.attempts+1 OR (OLD.lease_until IS NOT NULL AND OLD.lease_until>clock_timestamp())))
 THEN RAISE EXCEPTION 'Invalid job fence'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin08_job_guard BEFORE INSERT OR UPDATE OR DELETE ON assistant_assistantjob FOR EACH ROW EXECUTE FUNCTION fin08_job_guard();
CREATE FUNCTION fin08_receipt_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Permanent assistant request identity'; END IF;
 IF NEW.request_digest !~ '^[0-9a-f]{64}$' OR
 (NEW.operation IN ('create','delete') AND NOT EXISTS(SELECT 1 FROM assistant_assistantthread t
 WHERE t.id=NEW.target AND t.organization_id=NEW.organization_id AND t.actor_id=NEW.actor_id AND t.generation=NEW.generation)) OR
 (NEW.operation IN ('submit','cancel') AND NOT EXISTS(SELECT 1 FROM assistant_assistantturn v JOIN assistant_assistantthread t ON t.id=v.thread_id
 WHERE v.id=NEW.target AND v.organization_id=NEW.organization_id AND v.actor_id=NEW.actor_id AND t.generation=NEW.generation))
 THEN RAISE EXCEPTION 'Invalid request target'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER fin08_receipt_guard BEFORE INSERT OR UPDATE OR DELETE ON assistant_assistantreceipt FOR EACH ROW EXECUTE FUNCTION fin08_receipt_guard();
"""
DOWN = """
DROP TRIGGER fin08_receipt_guard ON assistant_assistantreceipt;
DROP TRIGGER fin08_job_guard ON assistant_assistantjob;
DROP TRIGGER fin08_turn_guard ON assistant_assistantturn;
DROP TRIGGER fin08_thread_guard ON assistant_assistantthread;
DROP TRIGGER fin08_identity_epoch ON identity_user;
DROP TRIGGER fin08_member_epoch ON organizations_organizationmembership;
DROP FUNCTION fin08_receipt_guard(),fin08_job_guard(),fin08_turn_guard(),fin08_thread_guard(),fin08_identity_epoch(),fin08_member_epoch();
ALTER TABLE assistant_assistantjob DROP CONSTRAINT as8_job_owner;
ALTER TABLE assistant_assistantturn DROP CONSTRAINT as8_payload_shape,DROP CONSTRAINT as8_parent_owner,DROP CONSTRAINT as8_thread_owner;
ALTER TABLE assistant_assistantthread DROP CONSTRAINT as8_scope_member;
"""

def refuse_populated(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        for table in ("assistant_assistantthread","assistant_assistantturn","assistant_assistantreceipt","assistant_assistantjob","assistant_externalday","assistant_grantepoch"):
            cur.execute("SELECT EXISTS (SELECT 1 FROM "+table+")")
            if cur.fetchone()[0]: raise RuntimeError("Refusing downgrade: retained assistant provenance exists.")

class Migration(migrations.Migration):
    dependencies = [("assistant","0001_initial")]
    operations=[migrations.RunSQL(UP,DOWN),migrations.RunPython(migrations.RunPython.noop,refuse_populated)]
