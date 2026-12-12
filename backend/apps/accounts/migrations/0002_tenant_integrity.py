"""PostgreSQL is the supported financial store. The FKs are immediate and reversible."""
from django.db import migrations

DDL = """
ALTER TABLE accounts_openingbalance ADD CONSTRAINT opening_account_identity
 FOREIGN KEY (organization_id,account_id,currency_id,effective_on)
 REFERENCES accounts_financialaccount (organization_id,id,currency_id,opened_at);
ALTER TABLE accounts_accountbalancesnapshot ADD CONSTRAINT observation_account_identity
 FOREIGN KEY (organization_id,account_id,currency_id)
 REFERENCES accounts_financialaccount (organization_id,id,currency_id);
ALTER TABLE accounts_financialaccount ADD CONSTRAINT external_sha256_length
 CHECK (external_ref_hash IS NULL OR octet_length(external_ref_hash)=32);
CREATE FUNCTION finora_check_stock() RETURNS trigger LANGUAGE plpgsql AS $body$
DECLARE units integer; acc_type text;
BEGIN
 SELECT c.minor_units, a.type INTO units, acc_type FROM accounts_financialaccount a
 JOIN fx_currency c ON c.code=a.currency_id WHERE a.id=NEW.account_id;
 IF NEW.amount::text IN ('NaN','Infinity','-Infinity') OR trunc(NEW.amount,units)<>NEW.amount
    OR (acc_type='cash' AND NEW.amount<0) THEN
   RAISE EXCEPTION 'invalid native stock' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER opening_check BEFORE INSERT ON accounts_openingbalance
 FOR EACH ROW EXECUTE FUNCTION finora_check_stock();
CREATE TRIGGER observation_check BEFORE INSERT ON accounts_accountbalancesnapshot
 FOR EACH ROW EXECUTE FUNCTION finora_check_stock();
CREATE FUNCTION finora_immutable_evidence() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN RAISE EXCEPTION 'stock evidence is immutable' USING ERRCODE='23514'; END $body$;
CREATE TRIGGER opening_immutable BEFORE UPDATE OR DELETE ON accounts_openingbalance
 FOR EACH ROW EXECUTE FUNCTION finora_immutable_evidence();
CREATE TRIGGER observation_immutable BEFORE UPDATE OR DELETE ON accounts_accountbalancesnapshot
 FOR EACH ROW EXECUTE FUNCTION finora_immutable_evidence();
CREATE FUNCTION finora_guard_exponent() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN
 IF NEW.minor_units<>OLD.minor_units AND EXISTS
 (SELECT 1 FROM accounts_financialaccount WHERE currency_id=OLD.code) THEN
   RAISE EXCEPTION 'in-use currency exponent is immutable' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $body$;
CREATE TRIGGER currency_guard BEFORE UPDATE OF minor_units ON fx_currency
 FOR EACH ROW EXECUTE FUNCTION finora_guard_exponent();
"""
UNDO = """
DROP TRIGGER currency_guard ON fx_currency; DROP FUNCTION finora_guard_exponent();
DROP TRIGGER observation_immutable ON accounts_accountbalancesnapshot;
DROP TRIGGER opening_immutable ON accounts_openingbalance; DROP FUNCTION finora_immutable_evidence();
DROP TRIGGER observation_check ON accounts_accountbalancesnapshot;
DROP TRIGGER opening_check ON accounts_openingbalance; DROP FUNCTION finora_check_stock();
ALTER TABLE accounts_financialaccount DROP CONSTRAINT external_sha256_length;
ALTER TABLE accounts_accountbalancesnapshot DROP CONSTRAINT observation_account_identity;
ALTER TABLE accounts_openingbalance DROP CONSTRAINT opening_account_identity;
"""


def apply(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(DDL)


def reverse(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(UNDO)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]
    operations = [migrations.RunPython(apply, reverse)]
