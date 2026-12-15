"""Read only Stage 07 public-domain evidence, not credentials, labels or provider payloads."""
from django.db.models import Count, Exists, Max, OuterRef, Q, Sum
from rest_framework.exceptions import NotFound

from apps.accounts.models import FinancialAccount
from apps.finance.report_period import Window
from apps.integration.common import mode
from apps.integration.event_models import ProviderEvent, ReviewDecision
from apps.integration.models import ExternalAccount, IntegrationConnection
from apps.integration.rule_models import ClassificationRuleVersion, ClassificationSuggestion, SuggestionOutcome

from .evidence_catalog import digest


def _its(dt):
    return dt.isoformat() if dt else None


def watermark(org, which):
    """For non-financial source changes not required to advance financial revision."""
    if which == "banking_status":
        c = IntegrationConnection.objects.filter(organization=org).aggregate(n=Count("pk"), r=Sum("revision"))
        a = ExternalAccount.objects.filter(organization=org).aggregate(n=Count("pk"), r=Sum("revision"))
        e = ProviderEvent.objects.filter(organization=org).aggregate(n=Count("pk"), t=Max("created_at"))
        d = ReviewDecision.objects.filter(organization=org).aggregate(n=Count("pk"), t=Max("created_at"))
        return digest([list(c.values()), list(a.values()), e["n"], _its(e["t"]), d["n"], _its(d["t"]), mode()])
    s = ClassificationSuggestion.objects.filter(organization=org).aggregate(n=Count("pk"), t=Max("created_at"))
    o = SuggestionOutcome.objects.filter(organization=org).aggregate(n=Count("pk"), t=Max("created_at"))
    r = ClassificationRuleVersion.objects.filter(organization=org).aggregate(n=Count("pk"), t=Max("created_at"))
    return digest([s["n"], _its(s["t"]), o["n"], _its(o["t"]), r["n"], _its(r["t"])])


def operational_scope(org, requested, intent, now):
    ids = requested.get("account_id", [])
    if ids and FinancialAccount.objects.filter(organization=org, pk__in=ids).count() != len(ids):
        raise NotFound("Private scope not found.")
    # Source health is current, never reconstructed as of a historic day. A supplied
    # date range selects source economic dates / transaction instants, not old health.
    w = (Window.current({k: requested[k] for k in ("from", "to_exclusive")}, now, org.timezone)
         if "from" in requested else None)
    interval = (w.wire() if w else dict.fromkeys(("from", "to_exclusive", "start", "end_exclusive")))
    return {"organization_id": str(org.pk), "account_ids": ids, "account_scope": "selected" if ids else "organization",
            "timezone": org.timezone, **interval, "partial_day": w.partial if w else False,
            "period_filter_applied": w is not None, "period_basis": "selected_economic_dates" if w else "all_recorded_as_known_at", "known_at": now.isoformat(),
            "source_mode": "current", "policy": "stage07-" + intent.replace("_", "-") + "-v1",
            "data_revision": org.data_revision, "display": "native"}


def banking(cat, org, req):
    from apps.integration.review import _rows

    cat.limitations.update(("BANK_SOURCE_IS_NOT_CASH", "PRODUCTION_BANKING_DISABLED",
                            "CURRENT_SOURCE_HEALTH_NOT_HISTORICAL", "APPROVED_ONLY_POSTINGS"))
    conns = IntegrationConnection.objects.filter(organization=org)
    events = ProviderEvent.objects.filter(organization=org)
    reviews = ReviewDecision.objects.filter(organization=org)
    if req.get("display") == "base_flow":
        cat.limitations.add("SOURCE_STATUS_HAS_NO_FLOW_FX")
    if ids := req.get("account_id"):
        conns = conns.filter(pk__in=ExternalAccount.objects.filter(
            organization=org, financial_account_id__in=ids).values("connection_id"))
        events = events.filter(identity__external_account__financial_account_id__in=ids)
        # Frozen approval account survives revoked consent or a later change to mapping.
        reviews = reviews.filter(account_id__in=ids)
    e2 = ProviderEvent.objects.filter(organization=org, identity_id=OuterRef("identity_id"), version__gt=OuterRef("version"))
    latest = events.filter(~Exists(e2))
    if "from" in req:
        latest = latest.filter(effective_date__gte=req["from"], effective_date__lt=req["to_exclusive"])
        reviews = reviews.filter(event__effective_date__gte=req["from"], event__effective_date__lt=req["to_exclusive"])
    # No use of source_amount. No candidate, pending, excluded, duplicate, metadata
    # accept or refund becomes a newly approved posting by appearing in the inbox.
    counts = latest.aggregate(identities=Count("pk"), pending=Count("pk", filter=Q(pending=True)),
                              removed=Count("pk", filter=Q(change="removed")),
                              normalization_issues=Count("pk", filter=~Q(issue="")))
    # Stage 07's actual display state (including competing versions, human
    # duplicate decisions and disputes), grouped inside PostgreSQL rather than
    # fetching/paging the inbox or reading free text. Preserve both distinct
    # concepts: pending provider flag need not mean "pending" review disposition.
    states = _rows(org, None).filter(newer=False)
    if ids := req.get("account_id"):
        states = states.filter(identity__external_account__financial_account_id__in=ids)
    if "from" in req:
        states = states.filter(effective_date__gte=req["from"], effective_date__lt=req["to_exclusive"])
    for r in states.order_by().values("review_state").annotate(n=Count("pk")).order_by("review_state"):
        cat.add("bank.inbox." + r["review_state"], r["n"], "count", selector={"review_state": r["review_state"]},
                context={"basis": "latest_reviewed_source_disposition"}, kind="observed")
    decisions = reviews.values("action").annotate(n=Count("pk")).order_by()
    apr = reviews.filter(action__in=("approve", "distinct"), movement__isnull=False).values("movement_id").distinct().count()
    cat.add("bank.approved_original_postings", apr, "count", selector={"basis": "approved_original"},
            context={"basis": "immutable_reviewed_movements"}, kind="observed")
    for c in conns.values("state").annotate(n=Count("pk")).order_by("state"):
        cat.add("bank.connections." + c["state"], c["n"], "count",
                selector={"connection_state": c["state"]}, context={"period": "current_health"}, kind="observed")
    cat.add("bank.connections", conns.count(), "count", selector={"basis": "connections"},
            context={"period": "current_health"}, kind="observed")
    for k, v in counts.items():
        cat.add("bank.sources." + k, v, "count", selector={"basis": k},
                context={"basis": "latest_normalized_identity_versions"}, kind="observed")
    for d in decisions:
        cat.add("bank.review." + d["action"], d["n"], "count", selector={"review_action": d["action"]},
                context={"basis": "recorded_human_decisions"}, kind="observed")
    bank_mode = mode()
    cat.add("bank.runtime", bank_mode if bank_mode in ("synthetic_test", "plaid_sandbox") else "disabled",
            "state", selector={"basis": "runtime"}, kind="observed")


def rule(cat, org, req):
    from apps.accounts.services import Conflict
    from apps.integration.rules import _current_tx, _evaluation, _suggestion, _suggestions
    cat.limitations.update(("RULE_IS_NOT_BOOKED_CLASSIFICATION", "SEPARATE_HUMAN_REVIEW"))
    qs = _suggestions(org)
    if req.get("display") == "base_flow":
        cat.limitations.add("RULE_AMOUNT_IS_NATIVE_ONLY")
    if ids := req.get("account_id"):
        qs = qs.filter(account_id__in=ids)
    if "from" in req:
        qs = qs.filter(transaction__effective_at__gte=cat.scope["start"], transaction__effective_at__lt=cat.scope["end_exclusive"])
    if tid := req.get("transaction_id"):
        from apps.ingestion.models import Transaction
        if not Transaction.objects.filter(organization=org, pk=tid).exists():
            raise NotFound("Private source not found.")
        qs = qs.filter(transaction_id=tid)
    if sid := req.get("suggestion_id"):
        qs = qs.filter(pk=sid)
    # Do not run a rule preview or recompute a decision; both belong elsewhere.
    rows = list(qs.order_by("-created_at", "pk")[:2])
    if not rows and req.get("suggestion_id"):
        raise NotFound("Private source not found.")
    if len(rows) != 1:
        code = "SELECT_EXISTING_SUGGESTION" if rows else "NO_EXISTING_SUGGESTION"
        cat.status, cat.reasons = "incomplete", [code]
        cat.add("rule.suggestion_count", qs.count(), "count", selector={"basis": "suggestions"},
                kind="observed")
        return
    proof = _suggestion(rows[0])
    cat.source["suggestion_id"] = proof["id"]
    cat.source["transaction_id"] = proof["transaction_id"]
    top = [x for x in proof["matches"] if x["matched_at_priority"]]
    ctx = {"account_id": proof["account_id"], "suggestion_id": proof["id"], "transaction_id": proof["transaction_id"],
           "suggestion_revision": proof["revision"], "classification_revision": proof["classification_revision"],
           "transaction_revision": proof["transaction_revision"]}
    if proof["state"] == "ambiguous":
        cat.status, cat.reasons = "incomplete", ["RULE_CONFLICT_REQUIRES_REVIEW"]
    if proof["state"] in ("accepted", "rejected"):
        cat.limitations.add("EXISTING_HUMAN_OUTCOME")
        applicability = "human_decision_recorded"
    else:
        # Verify the stored proposal against the same *pure* Stage 07 matcher
        # without invoking preview, decide, or writing a suggestion. Raw
        # description/literal is processed only by the existing local matcher.
        tx = _current_tx(org.pk, proof["transaction_id"])
        try:
            still_current = (tx.public_revision == proof["transaction_revision"]
                             and tx.current_revision == proof["classification_revision"]
                             and _evaluation(org, tx)["fingerprint"] == rows[0].fingerprint)
        except Conflict:
            still_current = False
        applicability = "current_proof" if still_current else "stale_saved_proof"
        if not still_current:
            cat.status = "incomplete"
            cat.reasons = sorted(set(cat.reasons) | {"RULE_EVIDENCE_CHANGED"})
    cat.add("rule.applicability", applicability, "state", selector={"suggestion_id": proof["id"]},
            context=ctx, kind="observed")
    for k, value, unit in (("rule.state", proof["state"], "state"), ("rule.matches", len(proof["matches"]), "count"),
                           ("rule.top_priority_matches", len(top), "count"),
                           ("rule.top_categories", len({x["category_id"] for x in top}), "count"),
                           ("rule.classification_revision", proof["classification_revision"], "count"),
                           ("rule.source_amount", proof["amount"], proof["currency"])):
        cat.add(k, value, unit, selector={"suggestion_id": proof["id"]}, context=ctx, kind="observed")
    for m in top[:5]:
        mctx = {**ctx, **{k: m[k] for k in ("rule_id", "version_id", "category_id", "rule_revision",
                                               "category_revision", "priority")}}
        for k in ("field", "operator", "category_kind"):
            cat.add("rule.match." + k, m[k], "state", selector={"suggestion_id": proof["id"], "version_id": m["version_id"]},
                    context=mctx, kind="observed")
    if len(top) > 5:
        cat.limitations.add("MATCH_EXAMPLES_BOUNDED")
