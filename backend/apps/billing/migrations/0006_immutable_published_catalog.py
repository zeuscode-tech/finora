"""Protect published synthetic terms even from direct SQL updates."""
from django.db import migrations


FORWARD = """
CREATE FUNCTION billing_reject_published_plan_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.published_at IS NOT NULL AND (
    NEW.code IS DISTINCT FROM OLD.code OR
    NEW.version IS DISTINCT FROM OLD.version OR
    NEW.limits IS DISTINCT FROM OLD.limits OR
    NEW.currency IS DISTINCT FROM OLD.currency OR
    NEW.monthly_price_cents IS DISTINCT FROM OLD.monthly_price_cents OR
    NEW."interval" IS DISTINCT FROM OLD."interval" OR
    NEW.policy_version IS DISTINCT FROM OLD.policy_version OR
    NEW.catalog_digest IS DISTINCT FROM OLD.catalog_digest OR
    NEW.published_at IS DISTINCT FROM OLD.published_at
  ) THEN
    RAISE EXCEPTION 'Published billing plan terms are immutable';
  END IF;
  RETURN NEW;
END;
$$;
CREATE TRIGGER billing_published_plan_immutable
BEFORE UPDATE ON billing_plan
FOR EACH ROW EXECUTE FUNCTION billing_reject_published_plan_change();
"""

REVERSE = """
DROP TRIGGER IF EXISTS billing_published_plan_immutable ON billing_plan;
DROP FUNCTION IF EXISTS billing_reject_published_plan_change();
"""


class Migration(migrations.Migration):
    dependencies = [('billing', '0005_seed_test_catalog')]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
