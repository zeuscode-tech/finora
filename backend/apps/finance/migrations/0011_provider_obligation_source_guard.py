"""Extend only the settlement guard's origin allowlist; all original comparisons and capacity checks remain."""
from django.db import migrations
from apps.integration.migration_guards import refuse_populated_reverse

# Frozen Stage 05.6 function body; replay and downgrade do not depend on runtime ORM.
ORIGINAL = r"""CREATE OR REPLACE FUNCTION fin56_settlement_shape() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o finance_obligation%ROWTYPE; t ingestion_transaction%ROWTYPE; p finance_transactionclassification%ROWTYPE;
 v fx_exchangeratesnapshot%ROWTYPE;
BEGIN
 PERFORM fin56_lock(NEW.organization_id);
 SELECT * INTO STRICT o FROM finance_obligation WHERE id=NEW.obligation_id FOR UPDATE;
 SELECT * INTO STRICT t FROM ingestion_transaction WHERE id=NEW.transaction_id FOR UPDATE;
 SELECT * INTO STRICT p FROM finance_transactionclassification WHERE id=NEW.classification_id FOR UPDATE;
 SELECT * INTO v FROM fx_exchangeratesnapshot WHERE transaction_id=t.id ORDER BY revision DESC LIMIT 1 FOR UPDATE;
 IF NOT fin56_writer(NEW.organization_id,NEW.author_id) OR o.organization_id<>NEW.organization_id OR t.organization_id<>o.organization_id OR o.cancelled_at IS NOT NULL
  OR NEW.payload_digest !~ '^[0-9a-f]{64}$' OR NEW.created_at<o.created_at OR NEW.created_at>clock_timestamp()
  OR t.status<>'posted' OR t.reverses_id IS NOT NULL
  OR NOT EXISTS(SELECT FROM ingestion_transactionsource WHERE id=t.source_id AND id=NEW.source_id AND organization_id=o.organization_id
       AND currency_id=t.currency_id AND account_id=t.account_id AND source_type IN ('manual','statement'))
  OR NOT EXISTS(SELECT FROM accounts_financialaccount WHERE id=t.account_id AND state='active')
  OR (NEW.account_id,NEW.native_currency_id,NEW.obligation_currency_id) IS DISTINCT FROM (t.account_id,t.currency_id,o.currency_id)
  OR p.organization_id<>o.organization_id OR p.transaction_id<>t.id OR p.revision<>t.current_revision
  OR p.revision<>NEW.classification_revision OR p.component_no<>NEW.component_no OR p.loan_id IS NOT NULL
  OR NOT ((p.kind='operating_revenue' AND p.amount>0 AND o.direction='receivable')
       OR (p.kind IN('operating_expense','asset_purchase') AND p.amount<0 AND o.direction='payable'))
  OR v.id IS NULL OR NEW.valuation_id<>v.id OR v.organization_id<>o.organization_id OR v.source_id<>t.source_id
  OR v.revision<>NEW.valuation_revision OR v.source_currency_id<>t.currency_id OR NEW.created_at<v.created_at
  OR (NEW.native_units,NEW.obligation_units,NEW.effective_at,NEW.business_date,NEW.business_timezone)
    IS DISTINCT FROM (v.source_units,o.minor_units,t.effective_at,v.business_date,v.reporting_timezone)
  OR NEW.business_date<o.issued_on OR NEW.effective_at>NEW.created_at
  OR NEW.native_amount>='Infinity'::numeric OR NEW.obligation_amount>='Infinity'::numeric
  OR NEW.native_amount<>trunc(NEW.native_amount,NEW.native_units) OR NEW.obligation_amount<>trunc(NEW.obligation_amount,NEW.obligation_units)
  OR (NEW.execution_kind='user_actual' AND (NEW.actual_rate>='Infinity'::numeric OR
      NEW.obligation_amount<>fin53_even(NEW.native_amount*NEW.actual_rate,NEW.obligation_units)
      OR length(trim(NEW.execution_reference))=0 OR length(trim(NEW.execution_reason))=0))
  OR EXISTS(SELECT FROM finance_transfer WHERE state='matched' AND t.id IN(from_transaction_id,to_transaction_id))
  OR EXISTS(SELECT FROM finance_refund WHERE state='matched' AND (refund_transaction_id=t.id OR original_allocation_id=p.id))
 THEN PERFORM fin56_fail('invalid settlement source, currency, classification, valuation or historical evidence'); END IF;
 -- In addition to deferred verification, immediate guards protect the service during a single transaction.
 IF EXISTS(SELECT FROM finance_obligationsettlement a WHERE a.obligation_id=o.id AND a.classification_id=p.id AND fin56_active(a.id))
  OR NEW.native_amount+COALESCE((SELECT sum(a.native_amount) FROM finance_obligationsettlement a WHERE a.classification_id=p.id AND fin56_active(a.id)),0)>abs(p.amount)
  OR NEW.obligation_amount+COALESCE((SELECT sum(a.obligation_amount) FROM finance_obligationsettlement a WHERE a.obligation_id=o.id AND fin56_active(a.id)),0)>o.total_amount
 THEN PERFORM fin56_fail('duplicate active allocation or aggregate capacity exceeded'); END IF;
 RETURN NEW;
END $$;
"""
PROVIDER = ORIGINAL.replace("source_type IN ('manual','statement')","source_type IN ('manual','statement','provider')")
class Migration(migrations.Migration):
    dependencies = [("finance","0010_rec_coverage"),("ingestion","0005_provider_origin")]
    operations = [migrations.RunSQL(PROVIDER,ORIGINAL), migrations.RunPython(migrations.RunPython.noop,refuse_populated_reverse)]
