# Preserve the Stage 05.5 function byte-for-byte. Narrow its trigger dispatch to
# the same original source types; provider sources have an equally mandatory
# reciprocal guard that cannot accidentally treat a null import FK as a skip.
UP = """
DROP TRIGGER i55_check_source ON ingestion_transactionsource;
CREATE CONSTRAINT TRIGGER i55_check_source AFTER INSERT ON ingestion_transactionsource DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW WHEN (NEW.source_type IN ('manual','statement','import_reversal')) EXECUTE FUNCTION i55_complete();
CREATE FUNCTION b07_decision_source() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d integration_reviewdecision%ROWTYPE; e integration_providerevent%ROWTYPE; i integration_provideridentity%ROWTYPE;
 x integration_externalaccount%ROWTYPE; a accounts_financialaccount%ROWTYPE; c integration_integrationconnection%ROWTYPE;
 t ingestion_transaction%ROWTYPE; src ingestion_transactionsource%ROWTYPE; prev ingestion_transaction%ROWTYPE; orig integration_providerevent%ROWTYPE;
BEGIN
 IF TG_TABLE_NAME='ingestion_transactionsource' THEN
   SELECT * INTO t FROM ingestion_transaction WHERE source_id=NEW.id;
   IF NOT FOUND OR NOT EXISTS (SELECT FROM fx_exchangeratesnapshot WHERE transaction_id=t.id AND revision=1)
       OR NOT EXISTS(SELECT FROM integration_reviewdecision ds WHERE ds.organization_id=NEW.organization_id AND ds.movement_id=t.id
            AND ds.event_id=NEW.provider_event_id AND ds.actor_id=NEW.author_id
            AND ((NEW.source_type='provider' AND ds.action IN ('approve','distinct')) OR (NEW.source_type='provider_reversal' AND ds.action='compensate'))) THEN
     PERFORM fin56_fail('provider source requires matching reviewed outcome and frozen valuation'); END IF;
   RETURN NULL;
 END IF;
 d=NEW;
 SELECT * INTO STRICT e FROM integration_providerevent WHERE id=d.event_id;
 SELECT * INTO STRICT i FROM integration_provideridentity WHERE id=e.identity_id;
 SELECT * INTO STRICT c FROM integration_integrationconnection WHERE id=d.connection_id;
 SELECT * INTO x FROM integration_externalaccount WHERE id=i.external_account_id;
 IF NOT fin56_writer(d.organization_id,d.actor_id) OR c.state<>'active' OR c.generation<>d.generation
 OR NOT fin56_writer(d.organization_id,c.authorized_by_id)
 OR NOT EXISTS(SELECT FROM organizations_organizationmembership WHERE organization_id=c.organization_id AND user_id=c.authorized_by_id AND state='active' AND role='owner')
 OR c.consent_expires_at<=clock_timestamp() OR NOT EXISTS(SELECT FROM integration_syncround WHERE id=e.round_id AND state='sealed')
 OR EXISTS(SELECT FROM integration_providerevent WHERE identity_id=e.identity_id AND version>e.version)
 OR (d.account_id,d.mapping_revision) IS DISTINCT FROM (x.financial_account_id,coalesce(x.revision,0))
 THEN PERFORM fin56_fail('stale or unauthorized provider decision'); END IF;
 IF d.action='exclude' THEN
    IF EXISTS(SELECT FROM integration_reviewdecision prior JOIN integration_providerevent ep ON ep.id=prior.event_id
        JOIN ingestion_transaction own ON own.id=prior.movement_id WHERE ep.identity_id=e.identity_id AND prior.action IN ('approve','distinct')
        AND own.status='posted') THEN PERFORM fin56_fail('live owned cash must be corrected before exclusion'); END IF;
    RETURN NULL;
 END IF;
 IF EXISTS(SELECT FROM integration_provideridentity ci WHERE ci.organization_id=i.organization_id AND ci.transaction_key=i.transaction_key AND ci.id<>i.id)
    THEN PERFORM fin56_fail('ambiguous identity has no financial authority'); END IF;
 SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=d.movement_id;
 SELECT * INTO STRICT src FROM ingestion_transactionsource WHERE id=t.source_id;
 SELECT * INTO STRICT a FROM accounts_financialaccount WHERE id=d.account_id;
 IF NOT x.active OR NOT x.supported OR a.state<>'active' OR a.id IS DISTINCT FROM t.account_id OR a.currency_id<>t.currency_id THEN
    PERFORM fin56_fail('provider outcome requires active native mapping'); END IF;
 IF d.action IN ('approve','distinct') THEN
   IF e.change NOT IN ('added','modified') OR e.pending IS DISTINCT FROM FALSE OR e.issue<>'' OR t.reverses_id IS NOT NULL
    OR src.source_type<>'provider' OR src.provider_event_id IS DISTINCT FROM e.id OR src.payload_digest<>e.fact_digest
    OR NOT EXISTS(SELECT FROM fx_currency cu WHERE cu.code=e.currency AND cu.enabled AND cu.minor_units=e.native_minor_units)
    OR (t.amount,t.currency_id,t.description) IS DISTINCT FROM (e.amount,e.currency,e.description)
    OR t.effective_at IS DISTINCT FROM coalesce(e.effective_timestamp,e.effective_date::timestamp AT TIME ZONE a.opening_timezone)
    OR (EXISTS(SELECT FROM integration_reviewdecision p JOIN integration_providerevent pe ON pe.id=p.event_id WHERE pe.identity_id=e.identity_id
                  AND pe.version<e.version AND p.action IN('approve','distinct')) AND NOT EXISTS(SELECT FROM organizations_organizationmembership m
                  WHERE m.organization_id=d.organization_id AND m.user_id=d.actor_id AND m.role='owner' AND m.state='active'))
    OR (d.action='approve' AND EXISTS(SELECT FROM ingestion_transaction candidate WHERE candidate.organization_id=d.organization_id
        AND candidate.account_id=d.account_id AND candidate.reverses_id IS NULL AND candidate.id<>t.id AND candidate.amount=e.amount
        AND (candidate.effective_at AT TIME ZONE a.opening_timezone)::date=e.effective_date))
    OR EXISTS(SELECT FROM integration_reviewdecision prior JOIN integration_providerevent ep ON ep.id=prior.event_id
           JOIN ingestion_transaction own ON own.id=prior.movement_id WHERE ep.identity_id=e.identity_id AND prior.event_id<>e.id
           AND (prior.action='duplicate' OR (prior.action IN('approve','distinct') AND own.status='posted')))
    THEN PERFORM fin56_fail('provider posting does not match a unique reviewed original'); END IF;
 ELSIF d.action='duplicate' THEN
   IF e.pending IS DISTINCT FROM FALSE OR e.issue<>'' OR t.reverses_id IS NOT NULL OR t.status<>'posted'
    OR t.amount IS DISTINCT FROM e.amount OR t.currency_id IS DISTINCT FROM e.currency
    OR (t.effective_at AT TIME ZONE a.opening_timezone)::date IS DISTINCT FROM e.effective_date OR src.provider_event_id IS NOT DISTINCT FROM e.id
    THEN PERFORM fin56_fail('duplicate is a scoped non-owning reference only'); END IF;
 ELSE
   IF NOT EXISTS(SELECT FROM organizations_organizationmembership WHERE organization_id=d.organization_id AND user_id=d.actor_id AND role='owner' AND state='active') THEN PERFORM fin56_fail('provider correction requires owner'); END IF;
   IF d.action='compensate' THEN
    SELECT * INTO prev FROM ingestion_transaction WHERE id=t.reverses_id;
    IF e.change NOT IN ('modified','removed') OR src.source_type<>'provider_reversal' OR src.provider_event_id IS DISTINCT FROM e.id OR src.payload_digest<>e.fact_digest THEN PERFORM fin56_fail('invalid provider reversal origin'); END IF;
   ELSE prev=t; END IF;
   SELECT ev.* INTO orig FROM ingestion_transactionsource s JOIN integration_providerevent ev ON ev.id=s.provider_event_id
       WHERE s.id=prev.source_id AND s.source_type='provider' AND ev.identity_id=e.identity_id AND ev.version<e.version;
   IF NOT FOUND OR NOT EXISTS(SELECT FROM integration_reviewdecision d0 WHERE d0.movement_id=prev.id AND d0.action IN ('approve','distinct')) THEN
       PERFORM fin56_fail('correction does not own original'); END IF;
   IF d.action='accept_metadata' AND ((orig.amount,orig.currency,orig.native_minor_units,orig.effective_date,orig.effective_timestamp) IS DISTINCT FROM
        (e.amount,e.currency,e.native_minor_units,e.effective_date,e.effective_timestamp) OR e.change<>'modified' OR e.pending IS DISTINCT FROM FALSE) THEN PERFORM fin56_fail('metadata cannot change cash'); END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER b07_source_complete AFTER INSERT ON ingestion_transactionsource DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW WHEN (NEW.provider_event_id IS NOT NULL) EXECUTE FUNCTION b07_decision_source();
CREATE CONSTRAINT TRIGGER b07_review_complete AFTER INSERT ON integration_reviewdecision DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION b07_decision_source();
CREATE FUNCTION b07_no_foreign_compensation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE typ text; oldtyp text;
BEGIN
 SELECT source_type INTO STRICT typ FROM ingestion_transactionsource WHERE id=NEW.source_id;
 SELECT s.source_type INTO STRICT oldtyp FROM ingestion_transaction t JOIN ingestion_transactionsource s ON t.source_id=s.id WHERE t.id=NEW.reverses_id;
 IF (typ='provider_reversal') IS DISTINCT FROM (oldtyp='provider') OR typ='provider' THEN PERFORM fin56_fail('provider compensation requires matching original ownership'); END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER b07_compensation_scope AFTER INSERT ON ingestion_transaction DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW WHEN (NEW.reverses_id IS NOT NULL) EXECUTE FUNCTION b07_no_foreign_compensation();
"""
DOWN = """
DROP TRIGGER b07_compensation_scope ON ingestion_transaction; DROP FUNCTION b07_no_foreign_compensation();
DROP TRIGGER b07_review_complete ON integration_reviewdecision; DROP TRIGGER b07_source_complete ON ingestion_transactionsource; DROP FUNCTION b07_decision_source();
DROP TRIGGER i55_check_source ON ingestion_transactionsource;
CREATE CONSTRAINT TRIGGER i55_check_source AFTER INSERT ON ingestion_transactionsource DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION i55_complete();
"""
