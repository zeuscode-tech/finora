"""Set-based retained evidence for the native check and report diagnostics.

The native hash covers immutable signed facts. The separate report hash also
covers current class, FX and links. No latest-state join is needed to verify
either saved digest. SQL uses explicit epoch microseconds, exact decimal text
and PostgreSQL jsonb canonical key order (policy version native-half-open-v1).
"""

from dataclasses import dataclass
import hashlib
from itertools import batched

from django.db import connection

from .reconciliation_models import ReconciliationEvidence as Pin
from .services import digest

# Scope the join on BOTH tenant and target, even for UUID anchors. The retained
# classification revision addresses immutable allocations. The FX id is pinned
# independently, including a frozen missing snapshot or an absent legacy one.
# The complete ordered relationship digest binds arbitrary fan-out. Each retained
# event can be traced via the transaction and known_at without an unbounded API
# object. Only the two single-valued active relationships are rendered inline.
_LIVE = """
WITH facts AS MATERIALIZED (
 SELECT id,organization_id,amount,effective_at,source_id,current_revision,status,reverses_id
 FROM ingestion_transaction
 WHERE organization_id=%(org)s AND account_id=%(account)s
  AND status IN ('posted','voided') AND effective_at<%(end)s
), pieces AS (
 SELECT c.transaction_id, array_agg(DISTINCT c.kind ORDER BY c.kind) AS kinds,
   bool_or(c.kind='loan_principal' AND c.loan_id IS NULL) AS unknown_loan
 FROM facts t JOIN finance_transactionclassification c
   ON c.organization_id=t.organization_id AND c.transaction_id=t.id AND c.revision=t.current_revision
 GROUP BY c.transaction_id
), events AS (
 SELECT 'transfer' AS kind, id, from_transaction_id AS tid, revision, state
 FROM finance_transfer WHERE organization_id=%(org)s
 UNION ALL SELECT 'transfer',id,to_transaction_id,revision,state
 FROM finance_transfer WHERE organization_id=%(org)s
 UNION ALL SELECT 'refund',id,original_transaction_id,revision,state
 FROM finance_refund WHERE organization_id=%(org)s
 UNION ALL SELECT 'refund',id,refund_transaction_id,revision,state
 FROM finance_refund WHERE organization_id=%(org)s
 UNION ALL SELECT 'settlement',e.id,s.transaction_id,e.revision,e.kind
 FROM finance_obligationsettlement s JOIN finance_obligationevent e
   ON e.organization_id=s.organization_id AND e.settlement_id=s.id
 WHERE s.organization_id=%(org)s
 UNION ALL SELECT 'loan', l.id, c.transaction_id,l.revision,l.status
 FROM finance_loan l JOIN finance_transactionclassification c
   ON l.organization_id=c.organization_id AND c.loan_id=l.id
 JOIN facts x ON x.id=c.transaction_id AND x.current_revision=c.revision
 WHERE l.organization_id=%(org)s
), lifecycle AS (
 SELECT tid, count(*) AS n, encode(sha256(convert_to(
   string_agg(concat_ws(':',kind,e.id,revision,state),';' ORDER BY kind COLLATE "C",e.id,revision),
   'UTF8')),'hex') AS hash
 FROM events e JOIN facts x ON x.id=e.tid GROUP BY tid
), transfers AS (
 SELECT id,from_transaction_id AS tid, revision, state, 'from' AS side
 FROM finance_transfer WHERE organization_id=%(org)s AND state='matched'
 UNION ALL
 SELECT id,to_transaction_id,revision,state,'to' FROM finance_transfer
 WHERE organization_id=%(org)s AND state='matched'
), pins AS (
 SELECT t.id AS transaction_id,t.source_id,t.effective_at,t.amount,t.current_revision AS classification_revision,
        fx.id AS fx_snapshot_id,
        jsonb_build_object(
          'phase', CASE WHEN t.effective_at<%(start)s THEN 'opening' ELSE 'period' END,
          'source_type',s.source_type,'status',t.status,'reverses_id',t.reverses_id,
          'import_record_id',s.import_record_id,'import_batch_id',r.batch_id,
          'precision',CASE WHEN s.source_type='statement' THEN r.evidence->>'precision' ELSE 'timestamp' END,
          'fx_revision',fx.revision,'fx_kind',fx.kind,'classification_kinds',p.kinds,
          'relationship_event_count',coalesce(l.n,0),'relationship_digest',l.hash,
          'relationships',CASE
            WHEN tr.id IS NOT NULL THEN jsonb_build_array(jsonb_build_object(
              'kind','transfer','id',tr.id,'revision',tr.revision,'state','matched',
              'side',tr.side))
            WHEN rf.id IS NOT NULL THEN jsonb_build_array(jsonb_build_object(
              'kind','refund','id',rf.id,'revision',rf.revision,'state','matched','side','refund'))
            ELSE '[]'::jsonb END
        ) AS details,
        array_remove(ARRAY[
          CASE WHEN 'unclassified'=ANY(p.kinds) THEN 'UNCLASSIFIED' END,
          CASE WHEN t.reverses_id IS NOT NULL THEN 'COMPENSATION_UNRESOLVED' END,
          CASE WHEN fx.id IS NULL OR fx.kind='missing' THEN 'FX_MISSING' END,
          CASE WHEN fx.unavailable_reason IN ('unsupported_pair','unapproved_derivation','amount_overflow')
               THEN 'UNSUPPORTED_VALUATION' END,
          CASE WHEN 'transfer'=ANY(p.kinds) AND tr.id IS NULL THEN 'TRANSFER_UNMATCHED' END,
          CASE WHEN %(processor)s AND (('transfer'=ANY(p.kinds) AND tr.id IS NULL)
                    OR 'unclassified'=ANY(p.kinds)) THEN 'PAYOUT_UNRESOLVED' END,
          CASE WHEN ('refund_expense'=ANY(p.kinds) OR 'refund_revenue'=ANY(p.kinds)) AND rf.id IS NULL
               THEN 'REFUND_UNRESOLVED' END,
          CASE WHEN p.unknown_loan THEN 'LOAN_UNRESOLVED' END
        ],NULL) AS reasons
 FROM facts t JOIN ingestion_transactionsource s ON s.id=t.source_id AND s.organization_id=t.organization_id
 LEFT JOIN ingestion_importrecord r ON r.id=s.import_record_id AND r.organization_id=t.organization_id
 JOIN pieces p ON p.transaction_id=t.id
 LEFT JOIN lifecycle l ON l.tid=t.id
 LEFT JOIN LATERAL (
   SELECT id,revision,kind,unavailable_reason FROM fx_exchangeratesnapshot
   WHERE transaction_id=t.id AND organization_id=t.organization_id ORDER BY revision DESC LIMIT 1
 ) fx ON true
 LEFT JOIN transfers tr ON tr.tid=t.id
 LEFT JOIN finance_refund rf ON rf.organization_id=t.organization_id AND rf.state='matched'
  AND rf.refund_transaction_id=t.id
)
"""

# Materialize fixed-size per-row hashes in order, not concatenated raw rows.
_HASHES = """
, hashes AS (
 SELECT transaction_id,effective_at,
   sha256(convert_to(jsonb_build_array(transaction_id,source_id,
       (extract(epoch from effective_at)*1000000)::bigint,trim_scale(amount)::text)::text,'UTF8')) AS cash,
   sha256(convert_to(jsonb_build_array(classification_revision,fx_snapshot_id,details)::text,'UTF8')) AS report
 FROM pins
)
SELECT count(*),
 encode(sha256(coalesce(string_agg(cash,''::bytea ORDER BY effective_at,transaction_id),''::bytea)),'hex'),
 encode(sha256(coalesce(string_agg(report,''::bytea ORDER BY effective_at,transaction_id),''::bytea)),'hex')
"""
_STORED = """
WITH pins AS (
 SELECT transaction_id,source_id,effective_at,amount,classification_revision,fx_snapshot_id,details
 FROM finance_reconciliationevidence WHERE reconciliation_id=%s AND organization_id=%s AND kind='posting'
)
"""
_SUMMARY = _LIVE + _HASHES + """
, ARRAY(SELECT DISTINCT unnest(reasons) AS code FROM pins WHERE effective_at>=%(start)s ORDER BY code)
FROM hashes
"""
_CAPTURE = _LIVE + """
INSERT INTO finance_reconciliationevidence(
 id,organization_id,account_id,currency_id,reconciliation_id,evidence_count,created_at,position,kind,
 transaction_id,source_id,effective_at,amount,classification_revision,fx_snapshot_id,details)
SELECT gen_random_uuid(),%(org)s,%(account)s,%(currency)s,%(check)s,%(count)s,%(known)s,
 row_number() OVER (ORDER BY effective_at,transaction_id),'posting',transaction_id,source_id,
 effective_at,amount,classification_revision,fx_snapshot_id,details
FROM pins
"""


@dataclass(frozen=True)
class Population:
    count: int
    native_digest: str
    report_digest: str
    reasons: list[str]


def _params(account, start, end):
    return {
        "org": account.organization_id,
        "account": account.pk,
        "start": start,
        "end": end,
        "processor": account.type == "processor",
    }


def population(account, start, end):
    with connection.cursor() as cursor:
        cursor.execute(_SUMMARY, _params(account, start, end))
        return Population(*cursor.fetchone())


def capture(row, population_count, evidence):
    params = _params(row.account, row.period_start, row.period_end)
    params.update(
        currency=row.currency_id,
        check=row.pk,
        count=row.evidence_count,
        known=row.known_at,
    )
    with connection.cursor() as cursor:
        cursor.execute(_CAPTURE, params)
        if cursor.rowcount != population_count:
            raise RuntimeError("Reconciliation membership changed during capture.")
    rows = (
        Pin(
            organization_id=row.organization_id,
            account_id=row.account_id,
            currency_id=row.currency_id,
            reconciliation=row,
            evidence_count=row.evidence_count,
            position=i,
            kind="coverage",
            details=item,
        )
        for i, item in enumerate(evidence, start=population_count + 1)
    )
    for page in batched(rows, 500):
        Pin.objects.bulk_create(page)


def coverage_digest(evidence):
    identity = hashlib.sha256()
    for pin in evidence:
        identity.update(bytes.fromhex(digest(pin)))
    return identity.hexdigest()


def verify_pins(row):
    """Historical proof uses only saved evidence, not current joins or source files."""
    with connection.cursor() as cursor:
        cursor.execute(
            _STORED + _HASHES + " FROM hashes", [row.id, row.organization_id]
        )
        n, native, report = cursor.fetchone()
    extra = row.evidence.filter(kind="coverage").order_by("position")
    return (
        native == row.native_pin_digest
        and report == row.report_pin_digest
        and n + extra.count() == row.evidence_count
        and coverage_digest(extra.values_list("details", flat=True).iterator())
        == row.coverage_pin_digest
    )
