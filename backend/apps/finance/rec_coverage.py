"""Independent evidence of source coverage; no inferred statement period or posting.

Call assess under the tenant lock used for reconciliation. The command and paged
read acquire it themselves. A declaration can cover just its explicit interval,
never the span between a file's first/last transactions. Date-only sources remain
date-only. All money and classification/FX pins belong to the separate ledger read.
"""

from datetime import datetime, time, timedelta, timezone as utc
from zoneinfo import ZoneInfo
import hashlib
import re
import uuid

from django.core import signing
from django.db import connection, transaction
from django.db.models import Count, Max, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts import services as base
from apps.accounts.models import FinancialAccount
from apps.ingestion.models import ImportBatch, Transaction

from . import services as tx
from .obligation_reads import authorized_org
from .rec_coverage_models import CoverageDeclaration as Declaration
from .reconciliation_time import period

COMMITTED = ("completed", "completed_with_errors")
SCOPE = {"account_id", "period_start", "period_end"}
PAGE = 50
POLICY = "coverage.v1"


class StaleCursor(base.Stale):
    default_code = "stale_cursor"


def _iso(instant):
    return instant.astimezone(utc.utc).isoformat()


def _id(value):
    return str(value) if value is not None else None


def _span(start, end):
    return {"period_start": _iso(start), "period_end": _iso(end)}


def _merge(intervals):
    merged = []
    for left, right in sorted(intervals):
        if left >= right:
            continue
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(right, merged[-1][1]))
        else:
            merged.append((left, right))
    return merged


def _gaps(start, end, attested, disputed):
    """Union before complement. Known objections outrank overlapping claims."""
    missing = list(disputed)
    cursor = start
    for left, right in _merge(attested):
        if cursor < left:
            missing.append((cursor, left))
        cursor = right
    if cursor < end:
        missing.append((cursor, end))
    return [_span(a, b) for a, b in _merge(missing)]


# Pin each immutable preview (which already binds normalization, mapping, row
# decisions and digests) plus exact outcome and movement identities in coordinate
# order. Each preview is bounded to 20,000 rows. Only the digest + aggregates
# cross the DB boundary, never the raw file or the customer's description.
_SOURCES = """
SELECT b.id AS batch_id, b.status, p.id AS preview_id, p.version AS preview_version,
       p.digest AS preview_digest, p.mapping_id, m.version AS mapping_version,
       b.purged_at IS NULL AND b.original_expires>%s AS original_available,
       b.raw_expires>%s AND bool_and(x.id IS NOT NULL AND x.purged_at IS NULL) AS raw_available,
       count(*) FILTER(WHERE o.result='posted') AS posted,
       count(*) FILTER(WHERE o.result='skipped') AS skipped,
       count(*) FILTER(WHERE o.result='invalid') AS invalid,
       count(*) FILTER(WHERE o.result='ignored') AS ignored,
       count(r.id) FILTER(WHERE o.id IS NULL OR
          (o.result IN ('posted','skipped') AND t.status<>'posted')) AS unresolved,
       count(*) FILTER(WHERE r.evidence->>'precision'='date_only') AS date_only,
       count(*) FILTER(WHERE o.result='posted' AND t.effective_at>=%s AND t.effective_at<%s)
          AS in_scope_posted,
       encode(sha256(convert_to(coalesce(string_agg(
         concat_ws('|',r.id,r.coordinate,r.decision,o.id,o.result,o.movement_id)
         ,';' ORDER BY r.coordinate) FILTER(WHERE r.id IS NOT NULL),''),'UTF8')),'hex')
          AS outcome_digest
FROM ingestion_importbatch b
LEFT JOIN ingestion_importpreview p ON p.batch_id=b.id AND p.version=b.preview_revision
LEFT JOIN ingestion_importmapping m ON m.id=p.mapping_id
LEFT JOIN ingestion_importrecord r ON r.preview_id=p.id
LEFT JOIN ingestion_importoutcome o ON o.record_id=r.id
LEFT JOIN ingestion_transaction t ON t.id=o.movement_id
LEFT JOIN ingestion_importraw x ON x.record_id=r.id
WHERE b.organization_id=%s AND b.account_id=%s
GROUP BY b.id,p.id,m.id ORDER BY b.id
"""


def _sources(account, start, end):
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(_SOURCES, [now, now, start, end, account.organization_id, account.pk])
        keys = [col.name for col in cursor.description]
        for values in cursor:
            item = dict(zip(keys, values))
            for key in ("batch_id", "preview_id", "mapping_id"):
                item[key] = _id(item[key])
            item["eligible"] = bool(
                item["status"] in COMMITTED
                and item["preview_id"]
                and not item["unresolved"]
                and item["posted"] == item["in_scope_posted"]
                and (item["posted"] or item["invalid"])
            )
            yield item


def _split_days(account, start, end):
    """A normalized midnight is not a known movement instant.

    Only owned posted date-only origins are relevant here, not skipped references.
    Retrieve source days near either boundary with one indexed range query. A day
    can last longer than 24 hours, but UTC offsets are each strictly under 24h:
    the window between two local midnights is bounded by 24 + 24 + 24 hours.
    """
    near = Q()
    for cut in (start, end):
        try:
            lower = cut - timedelta(days=3)
        except OverflowError:
            lower = datetime.min.replace(tzinfo=utc.utc)
        near |= Q(effective_at__gte=lower, effective_at__lt=cut)
    days = (
        Transaction.objects.filter(
            near,
            organization_id=account.organization_id,
            account=account,
            status__in=("posted", "voided"),
            source__source_type="statement",
            source__import_record__evidence__precision="date_only",
        )
        .values_list("effective_at", "source__import_record__evidence__source_zone")
        .distinct()
    )
    for first, zone_name in days:
        zone = ZoneInfo(zone_name)
        tomorrow = first.astimezone(zone).date() + timedelta(days=1)
        local = datetime.combine(tomorrow, time.min)
        # If midnight folds, conservatively retain the later boundary; on a gap
        # do not shorten the uncertain window by rounding to the preceding hour.
        after = max(local.replace(tzinfo=zone, fold=i).astimezone(utc.utc) for i in (0, 1))
        if first < start < after or first < end < after:
            yield max(start, first), min(end, after)


def _posting_epoch(account, start, end, active):
    """New facts before a claim's end can change either its opening or its flow.

    Posted originals cannot disappear or be edited; their compensation is a new
    dated fact. Count/max therefore changes on any new eligible fact in scope
    without tying cash to reporting revisions. Sweep only later knowledge against
    all overlapping claims, not one posting query per assertion.
    """
    rows = Transaction.objects.filter(
        organization_id=account.organization_id,
        account=account,
        status__in=("posted", "voided"),
    )
    epoch = rows.filter(effective_at__lt=end).aggregate(
        count=Count("id"),
        latest=Max("created_at"),
        period_count=Count("id", filter=Q(effective_at__gte=start)),
    )
    if epoch["latest"]:
        epoch["latest"] = _iso(epoch["latest"])
    stale = set()
    if active:
        changes = (
            rows.filter(
                created_at__gt=min(c.created_at for c in active),
                effective_at__lt=max(c.period_end for c in active),
            )
            .order_by("effective_at", "id")
            .values_list("effective_at", "created_at")
            .iterator()
        )
        latest = None
        change = next(changes, None)
        for claim in sorted(active, key=lambda c: c.period_end):
            while change and change[0] < claim.period_end:
                latest = max(latest, change[1]) if latest else change[1]
                change = next(changes, None)
            if latest and latest > claim.created_at:
                stale.add(claim.pk)
    return epoch, stale


def _claim(c, eligible):
    return {
        "id": str(c.pk),
        **_span(c.period_start, c.period_end),
        "timezone": c.reporting_timezone,
        "actor_id": str(c.actor_id),
        "created_at": _iso(c.created_at),
        "source_type": c.source_type,
        "source_reference": c.source_reference,
        "reason": c.reason,
        "batch_id": _id(c.batch_id),
        "supersedes_id": _id(c.supersedes_id),
        "nonmovement_reason": c.nonmovement_reason or None,
        "eligible": eligible,
    }


def _projection(account, start, end):
    # Keep the full history for the selected interval. Also include each active
    # statement declaration outside the interval: only an explicit source period,
    # never a transaction date, can locate an otherwise undated invalid row.
    claims = list(
        Declaration.objects.filter(organization_id=account.organization_id, account=account)
        .filter(
            Q(period_end__gt=start, period_start__lt=end)
            | Q(batch__isnull=False, withdrawal=False, replacement__isnull=True)
        )
        .annotate(successor=Q(replacement__isnull=False))
        .order_by("period_start", "period_end", "pk")
    )
    active = [c for c in claims if not c.successor and not c.withdrawal]
    assigned = {str(c.batch_id): c for c in active if c.batch_id}
    epoch, stale = _posting_epoch(
        account, start, end, [c for c in active if c.period_start < end and c.period_end > start]
    )
    sources = {}
    spans, disputed, notes = [], [], set()
    pins = [
        {
            "kind": "coverage_scope",
            "policy": POLICY,
            **_span(start, end),
            "organization_id": str(account.organization_id),
            "account_id": str(account.pk),
            "currency": account.currency_id,
            "timezone": account.organization.timezone,
            "postings": epoch,
        }
    ]
    for source in _sources(account, start, end):
        claim = assigned.get(source["batch_id"])
        source["invalid_resolved"] = bool(
            source["status"] in COMMITTED
            and source["invalid"]
            and claim
            and claim.nonmovement_reason
            and claim.source_digest == source["preview_digest"]
        )
        pending = source["status"] in ("confirmed", "processing")
        unresolved = source["status"] in COMMITTED and source["unresolved"]
        invalid = (
            source["status"] in COMMITTED and source["invalid"] and not source["invalid_resolved"]
        )
        if pending or unresolved or invalid:
            # An undated exception without an explicit period remains an account-
            # wide possible gap. A second, overlapping manual claim cannot hide it.
            a, b = (
                (max(start, claim.period_start), min(end, claim.period_end))
                if claim
                else (start, end)
            )
            if a < b:
                disputed.append((a, b))
                if invalid:
                    notes.add("INVALID_ROWS")
                if pending or unresolved:
                    notes.add("SOURCE_UNRESOLVED")
        pins.append({"kind": "statement", **source})
        sources[source["batch_id"]] = source

    # A successful provider fetch proves that the inbox is coherent, not a
    # continuous statement period. Restrict only mapped or materially affected
    # account scopes. Old sealed checks keep their unchanged stored data.
    from apps.integration.provider_coverage import evidence
    provider = evidence(account, start, end)
    if provider:
        pins.append(provider)
        if provider["blocking"]:
            disputed.append((start, end))
            notes.update(provider["reason_codes"])

    if any(s["date_only"] for s in sources.values()):
        split = _merge(_split_days(account, start, end))
        if split:
            disputed.extend(split)
            notes.add("DATE_ONLY_BOUNDARY")
            pins[0]["split_source_days"] = [_span(a, b) for a, b in split]

    declarations = []
    for claim in claims:
        visible = claim.period_start < end and claim.period_end > start
        current = not claim.successor and not claim.withdrawal
        eligible = current and claim.pk not in stale
        if claim.batch_id:
            source = sources[str(claim.batch_id)]
            eligible = bool(
                eligible
                and source["status"] in COMMITTED
                and source["preview_digest"] == claim.source_digest
                and source["posted"]
                and not source["unresolved"]
                and (not source["invalid"] or source["invalid_resolved"])
            )
        item = _claim(claim, eligible)
        pins.append(
            {
                "kind": "coverage_declaration",
                **item,
                "event_id": str(claim.event_id),
                "payload_digest": claim.payload_digest,
                "source_digest": claim.source_digest,
                "preview_id": _id(claim.preview_id),
                "withdrawal": claim.withdrawal,
                "superseded": claim.successor,
                "reviewed_fingerprint": claim.reviewed_fingerprint,
            }
        )
        if current and visible:
            declarations.append(item)
            if eligible:
                spans.append((max(start, claim.period_start), min(end, claim.period_end)))
            elif claim.pk in stale or (claim.batch_id and source["status"] not in COMMITTED):
                notes.add("SOURCE_STALE")

    gaps = _gaps(start, end, spans, disputed)
    if gaps:
        if provider:
            notes.add("PROVIDER_GAP")
        notes.add("SOURCE_GAP")
        state = "partial" if declarations or disputed else "not_assessed"
    else:
        state = "attested"
        notes.clear()
    # Full population, never a digest of only the visible page.
    identity = hashlib.sha256()
    for pin in pins:
        identity.update(bytes.fromhex(tx.digest(pin)))
    for gap in gaps:
        pins.append({"kind": "coverage_gap", **gap})
        identity.update(bytes.fromhex(tx.digest(pins[-1])))
    return {
        "state": state,
        "reason_codes": sorted(notes),
        "fingerprint": identity.hexdigest(),
        "gaps": gaps,
        "gap_count": len(gaps),
        "declarations": declarations,
        "declaration_count": len(declarations),
        "sources": [
            {k: v for k, v in s.items() if k not in ("preview_digest", "outcome_digest")}
            for s in sources.values()
        ],
        "source_count": len(sources),
        "evidence": pins,
    }


def _page(result, offset, limit):
    return {
        k: v[offset : offset + limit] if k in ("gaps", "sources", "declarations") else v
        for k, v in result.items()
    }


def assess(*, account, period_start, period_end):
    """Under a locked authorized tenant. Evidence is for sealed storage, not inline HTTP."""
    return _page(_projection(account, period_start, period_end), 0, PAGE)


def _identity(user):
    if not user._meta.model.objects.filter(
        pk=user.pk, is_active=True, verified_at__isnull=False
    ).exists():
        raise PermissionDenied("An active verified identity is required.")


def _account(org, account_id, *, lock=False):
    accounts = FinancialAccount.objects.select_related("currency", "organization")
    if lock:
        accounts = accounts.select_for_update(of=("self",))
    account = accounts.filter(organization=org, pk=tx.uid(account_id)).first()
    if not account:
        raise NotFound("Account not found.")
    return account


@transaction.atomic
def coverage(user, org_id, query):
    """Return independently bounded projections at one shared revision."""
    org = authorized_org(user, org_id)
    _identity(user)
    if hasattr(query, "getlist") and any(len(query.getlist(k)) != 1 for k in query):
        raise ValidationError("Repeated coverage parameter.")
    base.fields(query, SCOPE | {"cursor", "limit"}, SCOPE)
    account = _account(org, query["account_id"])
    start, end = period(account, query["period_start"], query["period_end"])
    limit = str(query.get("limit", "20"))
    if not re.fullmatch("[1-9][0-9]?", limit) or int(limit) > PAGE:
        raise ValidationError({"limit": "Expected 1 to 50."})
    limit = int(limit)
    scope = tx.digest([str(org.pk), str(user.pk), str(account.pk), _iso(start), _iso(end), limit])
    offset = 0
    if "cursor" in query:
        token = query["cursor"]
        try:
            if not isinstance(token, str) or not 1 <= len(token) <= 1200:
                raise ValueError
            saved = signing.loads(token, salt=POLICY)
            if saved["scope"] != scope:
                raise ValueError
            offset = saved["offset"]
        except (KeyError, ValueError, TypeError, signing.BadSignature):
            raise ValidationError({"cursor": "Invalid coverage cursor or scope."}) from None
    result = _projection(account, start, end)
    if offset and saved["fingerprint"] != result["fingerprint"]:
        raise StaleCursor("Coverage changed. Restart from the first page.")
    result.pop("evidence")
    meta = {}
    after = offset + limit
    if after < max(result[k] for k in ("source_count", "declaration_count", "gap_count")):
        meta["next_cursor"] = signing.dumps(
            {"scope": scope, "fingerprint": result["fingerprint"], "offset": after},
            salt=POLICY,
        )
    return {**_page(result, offset, limit), "meta": meta}


def _note(data, key, limit=300):
    raw = data[key]
    if (
        not isinstance(raw, str)
        or len(raw) > limit
        or len(raw.strip()) < 5
        or not raw.isprintable()
    ):
        raise ValidationError({key: f"Use 5–{limit} printable characters."})
    return raw.strip()


def _reference(data, name):
    return tx.uid(data[name]) if name in data else None


def _locked(model, account, pk):
    if not pk:
        return None
    obj = (
        model.objects.select_for_update(of=("self",))
        .filter(organization_id=account.organization_id, account=account, pk=pk)
        .first()
    )
    if not obj:
        raise NotFound("Source not found for this account.")
    return obj


def _lineage(account, start, end, prior, batch, withdrawal, reference, nonmovement, projection):
    active = Declaration.objects.filter(
        organization_id=account.organization_id,
        account=account,
        replacement__isnull=True,
        withdrawal=False,
    )
    if prior:
        if (prior.period_start, prior.period_end) != (start, end):
            raise ValidationError("Correct the original interval or withdraw it first.")
        if not active.filter(pk=prior.pk).exists():
            raise base.Stale("This assertion was replaced. Refresh the source history.")
        active = active.exclude(pk=prior.pk)
    if withdrawal:
        if (
            prior.batch_id != (batch.pk if batch else None)
            or prior.source_reference != reference
            or prior.nonmovement_reason != nonmovement
        ):
            raise ValidationError("Withdraw the named original reference without changing it.")
        return prior.preview_id, prior.source_digest
    if batch:
        if active.filter(batch=batch).exists():
            raise base.Conflict("Correct or withdraw the existing declaration for this file.")
        source = next(
            s
            for s in projection["evidence"]
            if s["kind"] == "statement" and s["batch_id"] == str(batch.pk)
        )
        if (
            not source["eligible"]
            or source["preview_digest"] != batch.confirmed_digest
            or not batch.confirmed_at
        ):
            raise base.Conflict(
                "Use a completed statement covering all its own postings, with no unresolved outcomes."
            )
        if nonmovement and not source["invalid"]:
            raise ValidationError("There are no excluded invalid outcomes to resolve.")
        if not source["posted"] and not nonmovement:
            raise ValidationError("A source with no owned movements can only resolve exclusions.")
        return source["preview_id"], source["preview_digest"]
    if active.filter(
        batch=None, source_reference=reference, period_start=start, period_end=end
    ).exists():
        raise base.Conflict(
            "Correct or withdraw the existing declaration for this period and source."
        )
    return None, hashlib.sha256(reference.encode()).hexdigest()


@transaction.atomic
def declare(user, org_id, data, key, request_id, etag):
    """Authorize, lock tenant → account → batch → previous assertion, compare and append.

    The short-lived receipt is a cache. The original operator, target, HTTP key
    hash, event ID and reviewed payload remain bound to the historical decision.
    """
    org = base.writer(user, org_id)
    _identity(user)
    required = SCOPE | {"source_type", "source_reference", "reason"}
    extra = {"event_id", "batch_id", "supersedes_id", "nonmovement_reason", "withdrawal"}
    base.fields(data, required | extra, required)
    account = _account(org, data["account_id"], lock=True)
    source_type = base.choice(data, "source_type", ("manual", "statement"))
    batch_id = _reference(data, "batch_id")
    prior_id = _reference(data, "supersedes_id")
    withdrawal = data.get("withdrawal", False)
    if type(withdrawal) is not bool or (withdrawal and not prior_id):
        raise ValidationError("Only a correction can withdraw an assertion.")
    if bool(batch_id) != (source_type == "statement") or (
        not batch_id and "nonmovement_reason" in data
    ):
        raise ValidationError(
            "Only statement evidence requires a batch and can resolve exclusions."
        )
    reference = _note(data, "source_reference", 160)
    reason = _note(data, "reason")
    nonmovement = _note(data, "nonmovement_reason") if "nonmovement_reason" in data else ""
    if (
        not isinstance(key, str)
        or not 16 <= len(key) <= 128
        or not key.isascii()
        or not key.isprintable()
    ):
        raise ValidationError({"Idempotency-Key": "Provide a 16–128 character ASCII key."})
    if not isinstance(etag, str) or not re.fullmatch('"[0-9a-f]{64}"', etag):
        raise base.Stale("Refresh and supply the quoted coverage fingerprint.")
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    endpoint = f"rec:coverage:{account.pk}"
    event = _reference(data, "event_id") or uuid.uuid5(org.pk, f"{endpoint}:{user.pk}:{key_hash}")
    # Bind the original date strings, not dates reinterpreted in a future timezone.
    payload = {"data": data, "review": etag, "event": str(event), "key": key_hash}
    signature = tx.digest(payload)

    def perform():
        prior_events = list(
            Declaration.objects.filter(organization=org, account=account, actor=user).filter(
                Q(event_id=event) | Q(request_key_hash=key_hash)
            )[:2]
        )
        if prior_events:
            if len(prior_events) != 1 or prior_events[0].payload_digest != signature:
                raise base.Conflict(
                    "The permanent coverage request already identifies another decision."
                )
            return {"id": str(prior_events[0].pk)}

        tx.active(account)
        if not account.currency.enabled:
            raise base.Conflict("Currency not enabled.")
        start, end = period(account, data["period_start"], data["period_end"])
        batch = _locked(ImportBatch, account, batch_id)
        prior = _locked(Declaration, account, prior_id)
        projection = _projection(account, start, end)
        if etag != '"' + projection["fingerprint"] + '"':
            raise base.Stale("Coverage changed. Refresh the evidence and review again.")
        preview_id, digest = _lineage(
            account, start, end, prior, batch, withdrawal, reference, nonmovement, projection
        )
        row = Declaration.objects.create(
            organization=org,
            account=account,
            currency_id=account.currency_id,
            actor=user,
            period_start=start,
            period_end=end,
            reporting_timezone=org.timezone,
            source_type=source_type,
            source_reference=reference,
            reason=reason,
            batch=batch,
            preview_id=preview_id,
            supersedes=prior,
            withdrawal=withdrawal,
            nonmovement_reason=nonmovement,
            event_id=event,
            request_key_hash=key_hash,
            payload_digest=signature,
            reviewed_fingerprint=projection["fingerprint"],
            source_digest=digest,
        )
        base.bump(org)
        action = "withdrawn" if withdrawal else "corrected" if prior else "declared"
        base.log(
            org,
            user,
            request_id,
            "coverage." + action,
            row,
            after={"decision": str(row.pk), "payload": signature},
        )
        return {"id": str(row.pk)}

    return base.receipt(org, user, endpoint, key, payload, perform)
