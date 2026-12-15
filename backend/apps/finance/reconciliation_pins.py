"""Set-based retained evidence for the native check and report diagnostics.

The native hash covers immutable signed facts. The separate report hash also
covers current class, FX and links. No latest-state join is needed to verify
either saved digest. SQL uses explicit epoch microseconds, exact decimal text
and PostgreSQL jsonb canonical key order (policy version native-half-open-v1).
"""

from dataclasses import dataclass
import hashlib
import json

from django.db import connection

from .services import digest

# Scope the join on BOTH tenant and target, even for UUID anchors. The retained
# classification revision addresses immutable allocations. The FX id is pinned
# independently, including a frozen missing snapshot or an absent legacy one.
# The complete ordered relationship digest binds arbitrary fan-out. Each retained
# event is pinned in ordered relationship chunks, at most 25 per object. Only
# the two single-valued active relationships are rendered inline. LATERAL
# anchors indexed reads to each transaction so even a cold planner after import
# doesn't re-scan a classification or transfer population for every posting.
# Align the unique per-posting lifecycle summary via a single ordered partition:
# on a fresh import a guessed one-row CTE can otherwise turn LEFT JOIN into
# O(postings × summaries) repeated scans. No dependence on planner statistics.
_LIVE = """
WITH facts AS MATERIALIZED (
 SELECT id,organization_id,amount,effective_at,source_id,current_revision,status,reverses_id
 FROM ingestion_transaction
 WHERE organization_id=%(org)s AND account_id=%(account)s
  AND status IN ('posted','voided') AND effective_at<%(end)s
), events AS (
 SELECT * FROM fin57_events(%(org)s,%(account)s,%(end)s)
), lifecycle AS (
 SELECT tid, count(*) AS n, encode(sha256(convert_to(
   string_agg(concat_ws(':',kind,e.id,revision,state),';' ORDER BY kind COLLATE "C",e.id,revision),
   'UTF8')),'hex') AS hash
 FROM events e GROUP BY tid
), aligned AS (
 SELECT *, max(n) OVER same_posting AS event_count, max(hash) OVER same_posting AS event_hash
 FROM (
  SELECT t.*, NULL::bigint AS n, NULL::text AS hash FROM facts t
  UNION ALL
  SELECT tid,NULL,NULL,NULL,NULL,NULL,NULL,NULL,n,hash FROM lifecycle
 ) combined WINDOW same_posting AS (PARTITION BY id)
), pins AS (
 SELECT t.id AS transaction_id,t.source_id,t.effective_at,t.amount,t.current_revision AS classification_revision,
        fx.id AS fx_snapshot_id,
        jsonb_build_object(
          'phase', CASE WHEN t.effective_at<%(start)s THEN 'opening' ELSE 'period' END,
          'source_type',s.source_type,'status',t.status,'reverses_id',t.reverses_id,
          'import_record_id',s.import_record_id,'import_batch_id',r.batch_id,
          'precision',CASE WHEN s.source_type='statement' THEN r.evidence->>'precision' WHEN s.source_type='provider' AND pe.effective_timestamp IS NULL THEN 'date_only' ELSE 'timestamp' END,
          'fx_revision',fx.revision,'fx_kind',fx.kind,'classification_kinds',p.kinds,
          'relationship_event_count',coalesce(t.event_count,0),'relationship_digest',t.event_hash,
          'relationships',CASE
            WHEN tr.id IS NOT NULL THEN jsonb_build_array(jsonb_build_object(
              'kind','transfer','id',tr.id,'revision',tr.revision,'state','matched',
              'side',tr.side))
            WHEN rf.id IS NOT NULL THEN jsonb_build_array(jsonb_build_object(
              'kind','refund','id',rf.id,'revision',rf.revision,'state','matched','side','refund'))
            ELSE '[]'::jsonb END
        ) || CASE WHEN pe.id IS NULL THEN '{}'::jsonb ELSE jsonb_build_object('provider_lineage',
           jsonb_build_object('connection_id',pe.connection_id,'event_id',pe.id,'version',pe.version,
                            'source_utc_offset',nullif(pe.source_utc_offset,''),'native_minor_units',pe.native_minor_units,
                            'date',pe.effective_date,'precision', CASE WHEN pe.effective_timestamp IS NOT NULL THEN 'timestamp'
                                           WHEN pe.effective_date IS NOT NULL THEN 'date_only' ELSE 'unknown' END)) END AS details,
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
 FROM aligned t JOIN ingestion_transactionsource s ON s.id=t.source_id AND s.organization_id=t.organization_id
 LEFT JOIN integration_providerevent pe ON pe.id=s.provider_event_id AND pe.organization_id=s.organization_id
 LEFT JOIN ingestion_importrecord r ON r.id=s.import_record_id AND r.organization_id=t.organization_id
 JOIN LATERAL (
   SELECT array_agg(DISTINCT c.kind ORDER BY c.kind) AS kinds,
          bool_or(c.kind='loan_principal' AND c.loan_id IS NULL) AS unknown_loan
   FROM finance_transactionclassification c WHERE c.organization_id=t.organization_id
      AND c.transaction_id=t.id AND c.revision=t.current_revision
   HAVING count(*)>0
 ) p ON true
 LEFT JOIN LATERAL (
   SELECT id,revision,kind,unavailable_reason FROM fx_exchangeratesnapshot
   WHERE transaction_id=t.id AND organization_id=t.organization_id ORDER BY revision DESC LIMIT 1
 ) fx ON true
 LEFT JOIN LATERAL (
   -- fin53_shape requires the full active transfer principal to have that
   -- classification and sign. These guards only skip impossible probes;
   -- a relationship still requires its actual matching scoped FK row.
   SELECT id,revision,'from' AS side,organization_id FROM finance_transfer
   WHERE 'transfer'=ANY(p.kinds) AND t.amount<0 AND from_transaction_id=t.id AND state='matched'
   UNION ALL
   SELECT id,revision,'to',organization_id FROM finance_transfer
   WHERE 'transfer'=ANY(p.kinds) AND t.amount>0 AND to_transaction_id=t.id AND state='matched'
   LIMIT 1
 ) tr ON tr.organization_id=t.organization_id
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
SELECT count(*) + (SELECT coalesce(sum((n+24)/25),0)::bigint FROM lifecycle),
 encode(sha256(coalesce(string_agg(cash,''::bytea ORDER BY effective_at,transaction_id),''::bytea)),'hex'),
 encode(sha256(coalesce(string_agg(report,''::bytea ORDER BY effective_at,transaction_id),''::bytea)),'hex')
"""
_STORED = """
WITH stored AS MATERIALIZED (
 SELECT position,kind,transaction_id,source_id,effective_at,amount,classification_revision,fx_snapshot_id,details
 FROM finance_reconciliationevidence WHERE reconciliation_id=%s AND organization_id=%s
  AND kind IN ('posting','relationship')
), lifecycle AS (
 SELECT transaction_id AS tid,count(*) AS n,
   encode(sha256(convert_to(string_agg(
     concat_ws(':',event->>'kind',event->>'id',event->>'revision',event->>'state'),
     ';' ORDER BY position,slot),'UTF8')),'hex') AS hash,
   bool_and((details->>'chunk')::bigint=seq) AS ordered
 FROM (
  SELECT *,row_number() OVER (PARTITION BY transaction_id ORDER BY position) AS seq
  FROM stored WHERE kind='relationship'
 ) pages CROSS JOIN LATERAL jsonb_array_elements(details->'events') WITH ORDINALITY AS a(event,slot)
 GROUP BY transaction_id
), claims AS (
 SELECT transaction_id, (details->>'relationship_event_count')::bigint, details->>'relationship_digest', true
 FROM stored WHERE kind='posting' AND
   ((details->>'relationship_event_count')::bigint IS DISTINCT FROM 0 OR details->>'relationship_digest' IS NOT NULL)
), pins AS (
 SELECT * FROM stored WHERE kind='posting' AND NOT EXISTS (
   (SELECT * FROM claims EXCEPT ALL SELECT * FROM lifecycle)
   UNION ALL
   (SELECT * FROM lifecycle EXCEPT ALL SELECT * FROM claims)
 )
)
"""
_REASONS = """
, ARRAY(SELECT DISTINCT unnest(reasons) AS code FROM pins WHERE effective_at>=%(start)s ORDER BY code)
FROM hashes
"""
_SUMMARY = _LIVE + _HASHES + _REASONS

# Materialize once per authorized writer transaction. This is scoped to the
# backend connection, not a pool-global cache. A stale form rolls back CREATE;
# success drops the temporary relation before returning, including when a
# second account is checked in the same outer atomic block. Never IF NOT EXISTS:
# a name collision must fail rather than reuse any previous actor's evidence.
_STAGE = "CREATE TEMP TABLE fin57_stage ON COMMIT DROP AS " + _LIVE + """
 , numbered AS (
 SELECT tid,kind,id,revision,state,
   row_number() OVER (PARTITION BY tid ORDER BY kind COLLATE "C",id,revision) AS seq
 FROM events
), chunks AS (
 SELECT tid, (seq-1)/25+1 AS chunk, jsonb_agg(
  jsonb_build_object('kind',kind,'id',id,'revision',revision,'state',state) ORDER BY seq) AS events
 FROM numbered GROUP BY tid,(seq-1)/25+1
)
SELECT %(org)s::uuid AS organization_id,%(account)s::uuid AS account_id,
 %(start)s::timestamptz AS period_start,%(end)s::timestamptz AS period_end,
 row_number() OVER (ORDER BY effective_at,transaction_id) AS position,
 'posting'::text AS kind,transaction_id,source_id,effective_at,amount,classification_revision,
 fx_snapshot_id,details,reasons
FROM pins
UNION ALL
SELECT %(org)s,%(account)s,%(start)s,%(end)s,
 (SELECT count(*) FROM pins)+row_number() OVER (ORDER BY tid,chunk),'relationship',
 tid,NULL,NULL,NULL,NULL,NULL,jsonb_build_object('chunk',chunk,'events',events),NULL
FROM chunks
"""
_STAGED = """
WITH pins AS (
 SELECT * FROM pg_temp.fin57_stage WHERE kind='posting'
), lifecycle AS (
 SELECT 1 AS n FROM pg_temp.fin57_stage WHERE kind='relationship'
)
""" + _HASHES + _REASONS
_CAPTURE = """
INSERT INTO finance_reconciliationevidence(
 id,organization_id,account_id,currency_id,reconciliation_id,evidence_count,created_at,position,kind,
 transaction_id,source_id,effective_at,amount,classification_revision,fx_snapshot_id,details)
SELECT gen_random_uuid(),organization_id,account_id,%(currency)s,%(check)s,%(count)s,%(known)s,
 position,kind,transaction_id,source_id,effective_at,amount,classification_revision,fx_snapshot_id,details
FROM pg_temp.fin57_stage
WHERE organization_id=%(org)s AND account_id=%(account)s
 AND period_start=%(start)s AND period_end=%(end)s
"""


_COVERAGE = """
INSERT INTO finance_reconciliationevidence(
 id,organization_id,account_id,currency_id,reconciliation_id,evidence_count,created_at,position,kind,details)
SELECT gen_random_uuid(),%(org)s,%(account)s,%(currency)s,%(check)s,%(count)s,%(known)s,
 %(offset)s + slot,'coverage',item
FROM jsonb_array_elements(%(items)s::jsonb) WITH ORDINALITY AS page(item,slot)
"""


def _coverage_pages(evidence):
    # Keep each parameter bounded independently of the retained population.
    # JSON is bound as data, never interpolated into SQL. Ordinality preserves
    # the exact ordering used by the coverage fingerprint and paged drilldown.
    parts, size = [], 2
    for pin in evidence:
        item = json.dumps(
            pin, allow_nan=False, ensure_ascii=False, separators=(",", ":")
        )
        length = len(item.encode()) + 1
        if parts and (len(parts) >= 4096 or size + length > 4 * 1024 * 1024):
            yield len(parts), "[" + ",".join(parts) + "]"
            parts, size = [], 2
        parts.append(item)
        size += length
    if parts:
        yield len(parts), "[" + ",".join(parts) + "]"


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


def population(account, start, end, *, stage=False):
    params = _params(account, start, end)
    with connection.cursor() as cursor:
        if stage:
            if not connection.in_atomic_block:
                raise RuntimeError("Reconciliation capture requires an atomic writer.")
            cursor.execute(_STAGE, params)
        cursor.execute(_STAGED if stage else _SUMMARY, params)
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
        cursor.execute("DROP TABLE pg_temp.fin57_stage")
        offset = population_count
        for length, items in _coverage_pages(evidence):
            cursor.execute(_COVERAGE, params | {"offset": offset, "items": items})
            if cursor.rowcount != length:
                raise RuntimeError("Coverage membership changed during capture.")
            offset += length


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
