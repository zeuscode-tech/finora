"""Protect synthetic invoice/event evidence and disallow destructive populated downgrade."""
from django.db import migrations


FORWARD = """
ALTER TABLE billing_subscription ADD CONSTRAINT billing_sub_tenant_ref UNIQUE (id, organization_id);
ALTER TABLE billing_billinginvoice ADD CONSTRAINT billing_invoice_sub_tenant
    FOREIGN KEY (subscription_id, organization_id) REFERENCES billing_subscription(id, organization_id);
ALTER TABLE billing_subscriptionevent ADD CONSTRAINT billing_event_sub_tenant
    FOREIGN KEY (subscription_id, organization_id) REFERENCES billing_subscription(id, organization_id);

CREATE FUNCTION billing_guard_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Billing evidence is append-only' USING ERRCODE = '23514';
END;
$$;
CREATE TRIGGER billing_invoice_append_only BEFORE UPDATE OR DELETE ON billing_billinginvoice
    FOR EACH ROW EXECUTE FUNCTION billing_guard_append_only();
CREATE TRIGGER billing_event_append_only BEFORE UPDATE OR DELETE ON billing_subscriptionevent
    FOR EACH ROW EXECUTE FUNCTION billing_guard_append_only();
CREATE TRIGGER billing_provider_append_only BEFORE UPDATE OR DELETE ON billing_billingproviderevent
    FOR EACH ROW EXECUTE FUNCTION billing_guard_append_only();

CREATE FUNCTION billing_guard_checkout_terms() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Billing checkout evidence may not be deleted' USING ERRCODE = '23514';
    END IF;
    IF (to_jsonb(NEW) - 'status') IS DISTINCT FROM (to_jsonb(OLD) - 'status')
       OR (NEW.status IS DISTINCT FROM OLD.status AND OLD.status <> 'pending') THEN
        RAISE EXCEPTION 'Billing checkout terms and terminal status are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER billing_checkout_fixed_terms BEFORE UPDATE OR DELETE ON billing_checkoutintent
    FOR EACH ROW EXECUTE FUNCTION billing_guard_checkout_terms();
"""

REVERSE = """
DO $$
BEGIN
    IF EXISTS(SELECT 1 FROM billing_billinginvoice)
       OR EXISTS(SELECT 1 FROM billing_subscriptionevent)
       OR EXISTS(SELECT 1 FROM billing_billingproviderevent)
       OR EXISTS(SELECT 1 FROM billing_checkoutintent)
       OR EXISTS(SELECT 1 FROM billing_billingdelivery)
       OR EXISTS(SELECT 1 FROM billing_usageevent)
       OR EXISTS(SELECT 1 FROM billing_usagewindow)
       OR EXISTS(SELECT 1 FROM billing_subscription WHERE source_mode <> 'legacy')
    THEN
        RAISE EXCEPTION 'Billing downgrade refused: Stage 09 owned evidence exists' USING ERRCODE = '23514';
    END IF;
END;
$$;
DROP TRIGGER billing_checkout_fixed_terms ON billing_checkoutintent;
DROP FUNCTION billing_guard_checkout_terms();
DROP TRIGGER billing_provider_append_only ON billing_billingproviderevent;
DROP TRIGGER billing_event_append_only ON billing_subscriptionevent;
DROP TRIGGER billing_invoice_append_only ON billing_billinginvoice;
DROP FUNCTION billing_guard_append_only();
ALTER TABLE billing_subscriptionevent DROP CONSTRAINT billing_event_sub_tenant;
ALTER TABLE billing_billinginvoice DROP CONSTRAINT billing_invoice_sub_tenant;
ALTER TABLE billing_subscription DROP CONSTRAINT billing_sub_tenant_ref;
"""


class Migration(migrations.Migration):
    dependencies = [("billing", "0008_delivery_lease")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
