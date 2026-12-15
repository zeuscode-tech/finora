"""Actor-authorized financial evidence. No commands, exports or implicit report captures.

Current facts are short-lived survey readings, not historical re-execution.
A user-selected Stage 06 capture alone supports an immutable historical drill.
No external inference, cache, tenant-wide search or unbounded fact table.
"""
from datetime import datetime, timedelta
from urllib.parse import urlencode

from django.core import signing
from django.utils.crypto import constant_time_compare
from django.db import connection
from django.db.models import Case, IntegerField, Q, Subquery, Value, When
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts.services import Conflict, Stale
from apps.audit.models import AuditLog
from apps.finance import reporting
from apps.finance.reconciliation import read_scope
from apps.fx.valuation_models import ExchangeRateSnapshot
from apps.reporting import evidence as frozen
from apps.reporting import services as reports

from . import evidence_banking as bank, evidence_finance as finance
from .evidence_catalog import Catalog, digest, projected_scope
from .evidence_scope import FINANCIAL, OPERATIONAL, normalize_scope, report_query, uuid_text

TTL = timedelta(hours=24)
SALT = "finora.assistant.source.v1"
# Reports project the SAME cash facts; not every projection includes commitments or comparisons.
CASH_REPORTS = {"dashboard", "cash-flow", "operating-result"}


class SourceExpired(reports.Expired):
    default_detail = "The assistant evidence or its private source has expired."
    default_code = "assistant_source_expired"


class SourceStale(Stale):
    default_detail = "The cited source changed. Review a new turn, not a replacement for this reading."
    default_code = "assistant_source_stale"


def _sign(ref):
    return signing.Signer(salt=SALT).signature(digest(ref))


class FxTrace:
    """Use only exact, authorized Stage 06 evidence. Keep at most three display rows."""
    def __init__(self, target=None):
        self.target, self.rows, self.position = target, [], 0

    def __call__(self, row):
        self.position += 1
        if row.get("period") != "current" or row.get("type") != "posting":
            return
        if self.target:
            if self.target == row.get("transaction_id"):
                self.rows.append((self.position, row))
            return
        # The first three chronological base-currency identity rates are often
        # not the rows explaining a missing FX figure. Prefer a missing, then a
        # foreign valued posting. Sorting a list of four is constant-space.
        self.rows.append((self.position, row))
        self.rows.sort(key=lambda pair: (
            0 if pair[1]["base_amount"] is None else
            2 if (pair[1].get("valuation") or {}).get("kind") == "identity" else 1,
            pair[0],
        ))
        del self.rows[3:]


def _captured_examples(snap, target=None):
    query = frozen.ordered(snap).filter(selectors__contains=["period=current", "type=posting"])
    if target:
        query = query.filter(transaction_id=target)
    else:
        # The private capture pins valuation IDs. Match the priority of the live
        # collector without decrypting an entire historical ledger for examples.
        exact = ExchangeRateSnapshot.objects.filter(organization_id=snap.organization_id)
        query = query.annotate(priority=Case(
            When(Q(valuation_id__isnull=True) | Q(valuation_id__in=Subquery(
                exact.filter(kind="missing").values("pk"))), then=Value(0)),
            When(valuation_id__in=Subquery(exact.filter(kind="identity").values("pk")), then=Value(2)),
            default=Value(1), output_field=IntegerField(),
        )).order_by("priority", "position")
    rows = list(query.values_list("position", "ciphertext")[:1 if target else 3])
    return [(row[0], frozen.unseal(row, snap)) for row in rows]


def _enrich_fx(org, examples):
    ids = {r["valuation"]["id"] for _, r in examples if r.get("valuation")}
    if not ids:
        return examples
    # Re-read exact immutable version IDs bound into the authorized source
    # (NOT today's rate, NOT today's classification); no descriptions or free text.
    values = {str(x["id"]): x for x in ExchangeRateSnapshot.objects.filter(
        pk__in=ids, organization=org
    ).values("id", "transaction_id", "revision", "rate_on", "method", "kind", "reference__provider")}
    for _, row in examples:
        v = row.get("valuation")
        if not v:
            continue
        exact = values.get(v["id"])
        if (not exact or exact["revision"] != v["revision"] or str(exact["transaction_id"]) != row["transaction_id"]
                or exact["kind"] != v["kind"]):
            raise Conflict("Referenced valuation version unavailable.")
        provider = exact["reference__provider"]
        v.update(rate_on=exact["rate_on"].isoformat() if exact["rate_on"] else None, method=exact["method"],
                 # Fixed public FX providers only, never bank provider IDs or source text.
                 public_reference_provider=provider.lower() if provider in {"ECB", "DEMO"} else None)
    return examples


def _header(user, org, member, scope, *, kind, fingerprint, query, now, snap=None, origin="report"):
    return {
        "org_id": str(org.pk), "actor_id": str(user.pk), "membership_id": str(member.pk),
        "authorization_revision": org.authorization_revision, "org_updated_at": org.updated_at.isoformat(),
        "revision": scope["data_revision"], "scope_fingerprint": digest(scope), "report_fingerprint": fingerprint,
        "report_type": kind, "snapshot_id": str(snap.pk) if snap else None, "query": query,
        "source_mode": "captured" if snap else "current", "known_at": scope["known_at"],
        "issued_at": now.isoformat(),
        "expires_at": min(now + TTL, snap.expires_at if snap else now + TTL).isoformat(), "origin": origin,
    }


def _report(user, org, intent, requested):
    snap = None
    fx = FxTrace(requested.get("transaction_id")) if intent == "fx" else None
    if pk := requested.get("snapshot_id"):
        snap = reports.owned_snapshot(user, org.pk, pk)
        wire = reports.snap_dto(user, snap)
        p = wire["projection"]
        typ = p["report_type"]
        if ((intent == "obligations" and typ not in {"obligations", "dashboard"})
                or (intent == "attention" and typ != "dashboard")
                or (intent not in {"attention", "obligations"} and typ not in CASH_REPORTS)):
            raise ValidationError("This captured report does not support the selected question.")
        q = snap.query
        if fx:
            fx.rows = _captured_examples(snap, fx.target)
    else:
        q = report_query(intent, requested)
        p = reporting.project(user, org.pk, FINANCIAL[intent], q, emit=fx)
    if fx:
        if fx.target and not fx.rows:
            raise NotFound("Private transaction not found in this scope.")
        _enrich_fx(org, fx.rows)
    return p, q, snap, fx


def _normalize_capture_org_stock(p, cat):
    # A dashboard may be focused on particular cash accounts; the embedded
    # commitments register is expressly org-wide, with its own as-of/knowledge.
    if p["report_type"] != "dashboard":
        return
    cat.scope.update(account_ids=[], account_scope="organization", display="native")
    if p["obligations"]["count"] == 0:
        cat.status, cat.reasons = "incomplete", ["NO_OBLIGATIONS"]
    else:
        cat.status, cat.reasons = "complete", []


def _build(user, org, member, intent, req, when):
    if intent in OPERATIONAL:
        scope = bank.operational_scope(org, req, intent, when)
        src = _header(user, org, member, scope, kind=intent, fingerprint=bank.watermark(org, intent),
                      query=req, now=when, origin="banking" if intent == "banking_status" else "rules")
        cat = Catalog(scope, src, status="complete", reasons=[])
        (bank.banking if intent == "banking_status" else bank.rule)(cat, org, req)
    else:
        p, q, snap, fx = _report(user, org, intent, req)
        s = projected_scope(p, "captured" if snap else "current")
        # Freeze default period to explicit dates in navigation; for a partial
        # current day the UI still labels navigation as a NEW current reading.
        nav = dict(q)
        if not snap:
            nav.setdefault("from", s["from"])
            nav.setdefault("to_exclusive", s["to_exclusive"])
            if p["report_type"] == "obligations":
                nav.setdefault("as_of", s["as_of"])
        src = _header(user, org, member, s, kind=p["report_type"], fingerprint=p["fingerprint"],
                      query=nav, now=when, snap=snap)
        cat = Catalog(s, src, status=p["status"], reasons=p["issues"])
        if intent == "cash_position":
            finance.cash_position(cat, p)
        elif intent == "cash_flow":
            finance.cash_flow(cat, p)
        elif intent == "operating_performance":
            finance.operating(cat, p)
        elif intent == "compare_periods":
            finance.comparison(cat, p, req)
            prev = p.get("comparison")
            if not prev:
                cat.status, cat.reasons = "incomplete", ["COMPARISON_NOT_IN_CAPTURE"]
            elif prev["status"] != "complete" or p["status"] != "complete":
                cat.reasons = sorted(set(cat.reasons) | set(prev["issues"]) | {"INCOMPLETE_COMPARISON"})
                cat.status = "unreconciled" if "VARIANCE" in cat.reasons else "incomplete"
        elif intent == "category_analysis":
            finance.category(cat, p, req)
        elif intent == "obligations":
            _normalize_capture_org_stock(p, cat)
            finance.commitments(cat, p)
        elif intent in {"data_quality", "reconciliation"}:
            finance.quality(cat, p, reconcile=intent == "reconciliation")
        elif intent == "fx":
            finance.fx_details(cat, p, fx.rows, fx.target)
        else:
            finance.attention_cards(cat, p)
    result = cat.wire()
    # Scope may have gained side-specific intervals; stamp the final scope into
    # every turn-local reference. Signature never leaves via model payload.
    fingerprint = digest(cat.scope)
    result["source"]["scope_fingerprint"] = fingerprint
    for f in result["facts"]:
        f["scope"]["scope_fingerprint"] = fingerprint
        ref = f["reference"]
        ref["scope_fingerprint"] = fingerprint
        ref["signature"] = _sign(ref)
    by_key = {f["key"]: f for f in result["facts"]}
    for card in result["attention"]:
        fact = by_key[card["fact_key"]]
        card["reference"] = fact["reference"]
        card["scope"]["scope_fingerprint"] = fingerprint
    return result


def build_catalog(user, org_id, intent, scope):
    """One coherent authorized read; independent fresh permission check after a long scan."""
    req = normalize_scope(scope, intent)
    nested = connection.in_atomic_block
    with read_scope(user, org_id) as org:
        m = reports.member(user, org.pk)
        result = _build(user, org, m, intent, req, timezone.now())
    if not nested:
        final = reports.member(user, org_id)
        if final.pk != m.pk or final.organization.authorization_revision != org.authorization_revision:
            raise NotFound("Private scope no longer available.")
    if result["source"]["snapshot_id"]:
        reports.owned_snapshot(user, org_id, result["source"]["snapshot_id"], payload=False)
    if datetime.fromisoformat(result["expires_at"]) <= timezone.now():
        raise SourceExpired()
    return result


def _url(source):
    org = uuid_text(source["org_id"])
    prefix = f"/o/{org}/"
    typ, pk = source["report_type"], source["snapshot_id"]
    if source["origin"] == "banking":
        return prefix + "integrations"
    if source["origin"] == "rules":
        tx = source.get("transaction_id")
        return prefix + ("transactions/" + uuid_text(tx) if tx else "automation/rules")
    if typ not in CASH_REPORTS | {"obligations"}:
        raise NotFound("Private source not available.")
    if pk and typ == "dashboard":
        return f"/api/v1/organizations/{org}/reports/snapshots/{uuid_text(pk)}"
    if typ == "dashboard":
        # The overview does not support custom date selectors. A cash-flow
        # report will reproduce the identical cash/reconciliation projection.
        if source["selector"].get("direction"):
            typ = "obligations"
            # Dashboard commitment cutoffs derive from right endpoint, not cash filters.
            from datetime import date
            q = {"as_of": (date.fromisoformat(source["query"]["to_exclusive"]) - timedelta(days=1)).isoformat()}
        else:
            typ, q = "cash-flow", source["query"]
    else:
        q = source["query"]
    route = prefix + "reports/" + typ
    return route + "?" + urlencode({"snapshot": uuid_text(pk)} if pk else q, doseq=True)


def validate_sources(user, org_id, references):
    """Resolve only server-issued encrypted turn refs, in bounded bulk.

    References aren't auth grants. Never repeat financial aggregation once per
    citation. Current links open a fresh read, not a simulated historical report.
    """
    if not isinstance(references, list) or len(references) > 50:
        raise ValidationError("Select at most 50 source references.")
    member = reports.member(user, org_id)
    org = member.organization
    checked, snaps, marks, rows = set(), {}, {}, []
    for ref in references:
        if not isinstance(ref, dict):
            raise NotFound("Private source not found.")
        src = dict(ref)
        signature = src.pop("signature", None)
        if (not isinstance(signature, str) or not constant_time_compare(_sign(src), signature)
                or src["actor_id"] != str(user.pk) or src["org_id"] != str(org.pk)
                or src["membership_id"] != str(member.pk)):
            raise NotFound("Private source not found.")
        if src["authorization_revision"] != org.authorization_revision:
            raise NotFound("Private source not found.")
        if datetime.fromisoformat(src["expires_at"]) <= timezone.now():
            raise SourceExpired()
        epoch = src["issued_at"]
        if epoch not in checked:
            if AuditLog.objects.filter(organization=org, subject_id=member.pk, subject_type="membership",
                    action="membership.revoked", occurred_at__gte=epoch).exists():
                raise NotFound("Private source not found.")
            checked.add(epoch)
        snap_id = src["snapshot_id"]
        if snap_id:
            if snap_id not in snaps:
                snaps[snap_id] = reports.owned_snapshot(user, org.pk, uuid_text(snap_id), payload=False)
            snap = snaps[snap_id]
            if (snap.fingerprint != src["report_fingerprint"] or snap.data_revision != src["revision"]
                    or snap.report_type != src["report_type"]):
                raise SourceStale()
        else:
            if src["revision"] != org.data_revision or src["org_updated_at"] != org.updated_at.isoformat():
                raise SourceStale()
            if src["report_type"] in OPERATIONAL:
                typ = src["report_type"]
                if typ not in marks:
                    marks[typ] = bank.watermark(org, typ)
                if src["report_fingerprint"] != marks[typ]:
                    raise SourceStale()
        row = {k: src[k] for k in ("source_mode", "revision", "known_at", "metric", "selector",
                                    "scope_fingerprint", "report_type", "snapshot_id", "expires_at")}
        row.update(href=_url(src), navigation="immutable_capture" if snap_id else "open_current_view")
        if src.get("position"):
            row["position"] = src["position"]
        if src["origin"] == "rules" and src.get("suggestion_id"):
            row["evidence_href"] = f"/api/v1/organizations/{org.pk}/automation/suggestions/{uuid_text(src['suggestion_id'])}"
        if snap_id:
            filters = {k: v for k, v in src["selector"].items() if k in frozen.FILTERS}
            pre = f"/api/v1/organizations/{org.pk}/reports/snapshots/{snap_id}/evidence"
            row["evidence_href"] = pre + ("?" + urlencode(filters) if filters else "")
        rows.append(row)
    final = reports.member(user, org_id)
    if final.pk != member.pk or final.organization.authorization_revision != org.authorization_revision:
        raise NotFound("Private source not found.")
    if (any(not r["snapshot_id"] for r in references)
            and (final.organization.data_revision != org.data_revision or final.organization.updated_at != org.updated_at)):
        raise SourceStale()
    now = timezone.now()
    if any(datetime.fromisoformat(r["expires_at"]) <= now for r in references):
        raise SourceExpired()
    return rows


def operational_source_matches(org, origin, expected):
    """Single cheap seal per organization/origin vs the reviewed source.

    Caller already holds/has verified the relevant org and actor. This is not
    a replacement for membership checks. Used for optional worker/read fences.
    """
    typ = {"banking": "banking_status", "rules": "rule_suggestion"}.get(origin)
    return bool(typ and isinstance(expected, str) and bank.watermark(org, typ) == expected)


def validate_source(user, org_id, source):
    return validate_sources(user, org_id, [source])[0]


def attention(user, org_id, scope):
    cat = build_catalog(user, org_id, "attention", scope)
    cards = cat["attention"]
    if cards:
        result = validate_sources(user, org_id, [c["reference"] for c in cards])
        cards = [{**{k: v for k, v in card.items() if k != "reference"}, "source": ref, "href": ref["href"]}
                 for card, ref in zip(cards, result, strict=True)]
    return {"items": cards, **{k: cat[k] for k in ("scope", "status", "reason_codes", "limitations", "expires_at")}}
