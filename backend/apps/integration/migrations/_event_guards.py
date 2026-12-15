# Stage 07 immutable identities and normalized evidence; no triggers alter a money fact.
UP = """
ALTER TABLE integration_provideridentity
 ADD CONSTRAINT b07_identity_conn FOREIGN KEY(organization_id,connection_id) REFERENCES integration_integrationconnection(organization_id,id),
 ADD CONSTRAINT b07_identity_account FOREIGN KEY(organization_id,connection_id,external_account_id) REFERENCES integration_externalaccount(organization_id,connection_id,id),
 ADD CONSTRAINT b07_identity_keys CHECK(transaction_key ~ '^[0-9a-f]{64}$' AND
 (external_account_id IS NULL OR namespace=external_account_id::text));
ALTER TABLE integration_providerevent
 ADD CONSTRAINT b07_event_identity FOREIGN KEY(organization_id,connection_id,identity_id) REFERENCES integration_provideridentity(organization_id,connection_id,id),
 ADD CONSTRAINT b07_event_round FOREIGN KEY(organization_id,connection_id,round_id) REFERENCES integration_syncround(organization_id,connection_id,id),
 ADD CONSTRAINT b07_fact_digest CHECK(fact_digest ~ '^[0-9a-f]{64}$' AND
     (related_pending_key='' OR related_pending_key ~ '^[0-9a-f]{64}$') AND
     (provider_revision_digest='' OR provider_revision_digest ~ '^[0-9a-f]{64}$')),
 ADD CONSTRAINT b07_precision_shape CHECK(
    (native_minor_units IS NULL OR native_minor_units BETWEEN 0 AND 4) AND
    ((effective_timestamp IS NULL AND source_utc_offset='') OR
     (effective_timestamp IS NOT NULL AND source_utc_offset ~ '^(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$'))),
 ADD CONSTRAINT b07_normalized_shape CHECK(
 (change='removed' AND pending IS NULL AND amount IS NULL AND source_amount='' AND currency='' AND native_minor_units IS NULL AND effective_date IS NULL AND effective_timestamp IS NULL) OR
 (change IN ('added','modified') AND (issue<>'' OR (pending IS NOT NULL AND effective_date IS NOT NULL AND currency ~ '^[A-Z]{3}$' AND native_minor_units IS NOT NULL AND amount IS NOT NULL AND amount<>0 AND amount::text NOT IN('NaN','Infinity','-Infinity') AND description<>'' AND length(source_amount)>0))));
ALTER TABLE integration_reviewdecision
 ADD CONSTRAINT b07_decision_ev FOREIGN KEY(organization_id,connection_id,event_id) REFERENCES integration_providerevent(organization_id,connection_id,id),
 ADD CONSTRAINT b07_decision_tx FOREIGN KEY(organization_id,account_id,movement_id) REFERENCES ingestion_transaction(organization_id,account_id,id),
 ADD CONSTRAINT b07_decision_acct FOREIGN KEY(organization_id,account_id) REFERENCES accounts_financialaccount(organization_id,id),
 ADD CONSTRAINT b07_review_keys CHECK(request_key ~ '^[0-9a-f]{64}$' AND payload_digest ~ '^[0-9a-f]{64}$' AND reviewed_digest ~ '^[0-9a-f]{64}$' AND length(trim(reason))>=5);
CREATE FUNCTION b07_sealed_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM integration_syncround r WHERE r.id=NEW.round_id AND r.generation=NEW.generation AND r.state='sealed') OR
 (NEW.version>1 AND NOT EXISTS(SELECT 1 FROM integration_providerevent e WHERE e.identity_id=NEW.identity_id AND e.version=NEW.version-1)) THEN
   RAISE EXCEPTION 'unsealed or discontinuous provider evidence' USING ERRCODE='23514'; END IF;
 IF NEW.change<>'removed' AND NEW.issue='' THEN
  IF NOT EXISTS(SELECT FROM fx_currency cu WHERE cu.code=NEW.currency AND cu.enabled AND cu.minor_units=NEW.native_minor_units
                    AND NEW.amount=trunc(NEW.amount,cu.minor_units) AND length(split_part(NEW.source_amount,'.',2))<=cu.minor_units)
    OR NOT (NEW.source_amount ~ '^[-]?[0-9]{1,16}([.][0-9]{1,8})?$')
    OR NEW.source_amount::numeric IS DISTINCT FROM -NEW.amount THEN
      RAISE EXCEPTION 'invalid signed provider native evidence' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER b07_sealed_event AFTER INSERT ON integration_providerevent DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION b07_sealed_event();
"""
DOWN = """
DROP TRIGGER b07_sealed_event ON integration_providerevent; DROP FUNCTION b07_sealed_event();
ALTER TABLE integration_reviewdecision DROP CONSTRAINT b07_decision_ev, DROP CONSTRAINT b07_decision_tx, DROP CONSTRAINT b07_decision_acct, DROP CONSTRAINT b07_review_keys;
ALTER TABLE integration_providerevent DROP CONSTRAINT b07_event_identity, DROP CONSTRAINT b07_event_round, DROP CONSTRAINT b07_fact_digest, DROP CONSTRAINT b07_normalized_shape, DROP CONSTRAINT b07_precision_shape;
ALTER TABLE integration_provideridentity DROP CONSTRAINT b07_identity_conn, DROP CONSTRAINT b07_identity_account, DROP CONSTRAINT b07_identity_keys;
"""
for table in ("integration_provideridentity","integration_providerevent","integration_reviewdecision"):
    UP += f"CREATE TRIGGER b07_immutable BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION fin52_fail();"
    DOWN += f"DROP TRIGGER b07_immutable ON {table};"
