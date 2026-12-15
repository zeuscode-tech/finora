"""Versioned PostgreSQL scopes and private resource invariants."""
FORWARD = """
ALTER TABLE integration_integrationconnection ADD CONSTRAINT bank_current_gen_anchor UNIQUE(organization_id,id,generation);
ALTER TABLE integration_connectioncredential ADD CONSTRAINT bank_credential_gen_fk FOREIGN KEY(organization_id,connection_id,generation) REFERENCES integration_integrationconnection(organization_id,id,generation) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_externalaccount ADD CONSTRAINT bank_ext_conn_fk FOREIGN KEY(organization_id,connection_id) REFERENCES integration_integrationconnection(organization_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_externalaccount ADD CONSTRAINT bank_ext_currency_fk FOREIGN KEY(organization_id,financial_account_id,currency) REFERENCES accounts_financialaccount(organization_id,id,currency_id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_syncjob ADD CONSTRAINT bank_job_conn_fk FOREIGN KEY(organization_id,connection_id) REFERENCES integration_integrationconnection(organization_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_syncround ADD CONSTRAINT bank_round_job_fk FOREIGN KEY(organization_id,connection_id,job_id) REFERENCES integration_syncjob(organization_id,connection_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_syncpage ADD CONSTRAINT bank_page_round_fk FOREIGN KEY(organization_id,connection_id,round_id) REFERENCES integration_syncround(organization_id,connection_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_webhookreceipt ADD CONSTRAINT bank_hook_conn_fk FOREIGN KEY(organization_id,connection_id) REFERENCES integration_integrationconnection(organization_id,id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE integration_integrationconnection ADD CONSTRAINT bank_item_identifier CHECK(item_digest ~ '^[a-f0-9]{64}$' AND (routing_digest IS NULL OR routing_digest ~ '^[a-f0-9]{64}$') AND (cursor_envelope IS NULL AND cursor_digest='' OR cursor_envelope IS NOT NULL AND cursor_digest ~ '^[a-f0-9]{64}$'));
ALTER TABLE integration_externalaccount ADD CONSTRAINT bank_ext_identifier CHECK(identity_digest ~ '^[a-f0-9]{64}$' AND (mask='' OR mask ~ '^[A-Za-z0-9]{1,4}$'));
ALTER TABLE integration_syncpage ADD CONSTRAINT bank_page_shape CHECK(count<=500 AND number<=50 AND byte_count<=1048576 AND digest ~ '^[a-f0-9]{64}$' AND cursor_digest ~ '^[a-f0-9]{64}$');
CREATE FUNCTION finora_bank_keep_identity() RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE field_name text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'bank history is protected'; END IF;
 FOREACH field_name IN ARRAY TG_ARGV LOOP
   IF (to_jsonb(OLD)->field_name) IS DISTINCT FROM (to_jsonb(NEW)->field_name) THEN RAISE EXCEPTION 'immutable bank scope'; END IF;
 END LOOP;
 RETURN NEW;
END;$fn$;
CREATE TRIGGER bank_connection_identity BEFORE UPDATE OR DELETE ON integration_integrationconnection FOR EACH ROW EXECUTE FUNCTION finora_bank_keep_identity('id','organization_id','provider_mode','item_digest','routing_digest','created_at');
CREATE TRIGGER bank_external_identity BEFORE UPDATE OR DELETE ON integration_externalaccount FOR EACH ROW EXECUTE FUNCTION finora_bank_keep_identity('id','organization_id','connection_id','identity_digest','created_at');
CREATE TRIGGER bank_round_identity BEFORE UPDATE OR DELETE ON integration_syncround FOR EACH ROW EXECUTE FUNCTION finora_bank_keep_identity('id','organization_id','connection_id','job_id','attempt','generation','start_cursor_digest','created_at');
CREATE TRIGGER bank_page_identity BEFORE UPDATE OR DELETE ON integration_syncpage FOR EACH ROW EXECUTE FUNCTION finora_bank_keep_identity('id','organization_id','connection_id','round_id','number','digest','cursor_digest','count','byte_count','has_more','created_at');
CREATE TRIGGER bank_receipt_immutable BEFORE UPDATE OR DELETE ON integration_bankmutation FOR EACH ROW EXECUTE FUNCTION finora_bank_keep_identity('id','organization_id','actor_id','request_key','operation','target_id','intent_digest','result','private_evidence','created_at');
"""
REVERSE = """
DROP FUNCTION finora_bank_keep_identity() CASCADE;
ALTER TABLE integration_webhookreceipt DROP CONSTRAINT bank_hook_conn_fk;
ALTER TABLE integration_syncpage DROP CONSTRAINT bank_page_round_fk, DROP CONSTRAINT bank_page_shape;
ALTER TABLE integration_syncround DROP CONSTRAINT bank_round_job_fk;
ALTER TABLE integration_syncjob DROP CONSTRAINT bank_job_conn_fk;
ALTER TABLE integration_externalaccount DROP CONSTRAINT bank_ext_conn_fk, DROP CONSTRAINT bank_ext_currency_fk, DROP CONSTRAINT bank_ext_identifier;
ALTER TABLE integration_connectioncredential DROP CONSTRAINT bank_credential_gen_fk;
ALTER TABLE integration_integrationconnection DROP CONSTRAINT bank_current_gen_anchor, DROP CONSTRAINT bank_item_identifier;
"""


# Only versioned wrapped DEKs and bounded ciphertext; plaintext JSON is not accepted.
for table, field in (("integrationconnection","item_envelope"),("integrationconnection","cursor_envelope"),("externalaccount","identity_envelope"),("connectioncredential","envelope"),("cleanupcredential","envelope"),("syncpage","envelope"),("consentattempt","link_envelope")):
    name = "bank_" + table[:14] + "_" + field[:10] + "_box"
    FORWARD += f"""ALTER TABLE integration_{table} ADD CONSTRAINT {name} CHECK
    ({field} IS NULL OR (jsonb_typeof({field})='object' AND {field} ?& ARRAY['v','kid','wrapped','data']
     AND ({field}-'v'-'kid'-'wrapped'-'data')='{{}}'::jsonb AND {field}->'v'='1'::jsonb
     AND jsonb_typeof({field}->'kid')='string' AND jsonb_typeof({field}->'wrapped')='string'
     AND jsonb_typeof({field}->'data')='string' AND ({field}->>'kid') ~ '^[A-Za-z0-9_-]{{1,32}}$' AND length({field}->>'wrapped')=80
     AND length({field}->>'data') BETWEEN 40 AND 2796244));"""
    REVERSE = f"ALTER TABLE integration_{table} DROP CONSTRAINT {name};" + REVERSE
