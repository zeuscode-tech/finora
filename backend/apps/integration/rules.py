"""A literal match is advice. Only reviewed finance.classify can change book meaning."""
from datetime import datetime
import hashlib
import unicodedata
import uuid

from django.core import signing
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Prefetch, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts import services as base
from apps.accounts.models import FinancialAccount
from apps.accounts.money import amount_string, parse_amount
from apps.finance import services as finance
from apps.finance.models import TransactionCategory as Category, TransactionClassification
from apps.ingestion.models import Transaction as Movement
from apps.finance.obligation_reads import authorized_org
from apps.finance.relationships import legacy_flags, require_unallocated
from .common import current_role
from .rule_models import (
    ClassificationRule as Rule, ClassificationRuleVersion as Version,
    ClassificationSuggestion as Suggestion, SuggestionOutcome as Outcome, OPERATING, ORIGINS,
)

# The version includes the Unicode tables actually used. A different normalization
# runtime must migrate or explicitly re-author old rules; do not silently reinterpret.
NORMALIZATION = "nfkc-fold-ws-v1/u" + unicodedata.unidata_version
MAX_RULES = 64
RULE_INPUT = {"name", "priority", "field", "operator", "literal", "sign", "currency", "category_id", "account_id", "source_kind", "min_amount", "max_amount"}
REQUIRED = {"name", "priority", "field", "operator", "literal", "sign", "currency", "category_id"}
SALT = "finora.bank-rule-pages.v1"


def _writer(user, org_id):
    org = base.writer(user, org_id)
    current_role(user, org)
    return org


def _reader(user, org_id):
    org = authorized_org(user, org_id)
    current_role(user, org)
    return org


def _text(value, key, limit):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValidationError({key: f"Use 1–{limit} visible characters."})
    return value.strip()


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", value).casefold()).split())


def canon_key(key):
    if not isinstance(key, str):
        raise ValidationError({"Idempotency-Key": "A UUID is required."})
    try:
        return str(uuid.UUID(key))
    except ValueError:
        raise ValidationError({"Idempotency-Key": "A UUID is required."})


def key_hash(key):
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def _rev(etag, expected):
    if etag != f'"{expected}"':
        raise base.Stale("Refresh the reviewed revision before editing.")


def _rule_input(row):
    return {k: getattr(row, k) for k in ("name", "priority", "field", "operator", "literal", "sign", "source_kind")} | {
        "currency": row.currency_id, "category_id": str(row.category_id),
        "account_id": str(row.account_id) if row.account_id else None,
        "min_amount": amount_string(row.min_amount, row.currency.minor_units) if row.min_amount is not None else None,
        "max_amount": amount_string(row.max_amount, row.currency.minor_units) if row.max_amount is not None else None,
    }


def _serialize_rule(row):
    return _rule_input(row) | {
        "id": str(row.rule_id), "version_id": str(row.pk), "revision": row.revision,
        "archived": row.archived, "category_name": row.category_name, "category_kind": row.category_kind,
        "author_id": str(row.author_id), "created_at": row.created_at.isoformat(),
        "normalization": row.normalization, "reason": row.reason,
    }


def _validate(org, data):
    base.fields(data, RULE_INPUT, REQUIRED)
    priority = data["priority"]
    if type(priority) is not int or not 1 <= priority <= 1000:
        raise ValidationError({"priority": "Use an integer from 1 to 1000."})
    name, literal = _text(data["name"], "name", 80), _text(data["literal"], "literal", 100)
    needle = normalize(literal)
    if not needle or len(needle) > 256:
        raise ValidationError({"literal": "The normalized literal must fit 256 characters."})
    sign = base.choice(data, "sign", ("positive", "negative"))
    category = Category.objects.filter(organization=org, pk=finance.uid(data["category_id"]), archived_at__isnull=True).first()
    if not category:
        raise ValidationError({"category_id": "Select an active operating category in this workspace."})
    if (sign, category.kind) not in (("positive", "operating_revenue"), ("negative", "operating_expense")):
        raise ValidationError({"category_id": "The operating category must fit the explicit direction."})
    currency = base.currency_for(data["currency"])
    result = dict(name=name, priority=priority, field=base.choice(data, "field", ("description", "counterparty")), operator=base.choice(data, "operator", ("exact", "contains")), literal=literal, normalized=needle, normalization=NORMALIZATION, sign=sign, currency=currency, category=category, category_name=category.name, category_kind=category.kind)
    if data.get("source_kind") is not None:
        result["source_kind"] = base.choice(data, "source_kind", ORIGINS)
    if data.get("account_id") is not None:
        account = FinancialAccount.objects.filter(organization=org, pk=finance.uid(data["account_id"]), state="active", currency=currency).first()
        if not account:
            raise ValidationError({"account_id": "Select an active account with the same native currency."})
        result["account"] = account
    for field in ("min_amount", "max_amount"):
        if data.get(field) is not None:
            try:
                result[field] = parse_amount(data[field], currency.minor_units, allow_negative=False)
            except ValueError as exc:
                raise ValidationError({field: str(exc)})
    if result.get("min_amount") is not None and result.get("max_amount") is not None and result["min_amount"] > result["max_amount"]:
        raise ValidationError("Maximum magnitude must not be below minimum.")
    return result


def _permanent_command(org, rule_id, actor, key, digest):
    old = Version.objects.filter(organization=org, rule_id=rule_id, author=actor, command_key_hash=key_hash(key)).select_related("currency").first()
    if old and old.command_digest != digest:
        raise base.Conflict("The rule command key already identifies a different request.")
    return old


@transaction.atomic
def create_rule(user, org_id, data, key, rid):
    org = _writer(user, org_id)
    key = canon_key(key)
    base.fields(data, RULE_INPUT | {"reason"}, REQUIRED | {"reason"})
    reason = _text(data["reason"], "reason", 300)
    digest = finance.digest(["create", data])
    rule_id = uuid.uuid5(org.pk, f"bank-rule:{user.pk}:{key}")

    def apply():
        old = _permanent_command(org, rule_id, user, key, digest)
        if old:
            return _serialize_rule(old)
        from apps.billing.quota import require_growth
        require_growth(org, "bank.rule.author")
        if Rule.objects.filter(organization=org, archived=False).count() >= MAX_RULES:
            raise base.Conflict(f"At most {MAX_RULES} active rules per workspace.")
        values = _validate(org, {k: v for k, v in data.items() if k in RULE_INPUT})
        rule = Rule.objects.create(pk=rule_id, organization=org)
        row = Version.objects.create(organization=org, rule=rule, revision=1, author=user, reason=reason, command_key_hash=key_hash(key), command_digest=digest, **values)
        base.log(org, user, rid, "bank.rule.created", rule, after={"revision": 1, "digest": digest})
        return _serialize_rule(row)

    return base.receipt(org, user, "bank-rule-create", key, data, apply)


@transaction.atomic
def update_rule(user, org_id, pk, data, etag, key, rid):
    org = _writer(user, org_id)
    key = canon_key(key)
    rule = Rule.objects.filter(organization=org, pk=pk).first()
    if not rule:
        raise NotFound("Rule not found.")
    base.fields(data, RULE_INPUT | {"reason", "archived"}, {"reason"})
    reason = _text(data["reason"], "reason", 300)
    if not (set(data) - {"reason"}):
        raise ValidationError("Specify a rule change.")
    if "archived" in data and (data["archived"] is not True or set(data) != {"archived", "reason"}):
        raise ValidationError("Archive alone with a reason, without editing predicates.")
    digest = finance.digest(["update", data, etag])

    def apply():
        old = _permanent_command(org, pk, user, key, digest)
        if old:
            return _serialize_rule(old)
        _rev(etag, rule.revision)
        if rule.archived:
            raise base.Conflict("Archived rule history is read-only.")
        prior = Version.objects.select_related("currency").get(organization=org, rule=rule, revision=rule.revision)
        if data.get("archived"):
            # Archival must remain possible after the target category/account/currency was disabled.
            values = {f: getattr(prior, f) for f in ("name", "priority", "field", "operator", "literal", "sign", "normalized", "normalization", "currency_id", "category_id", "category_name", "category_kind", "account_id", "source_kind", "min_amount", "max_amount")}
        else:
            from apps.billing.quota import require_growth
            require_growth(org, "bank.rule.author")
            values = _validate(org, _rule_input(prior) | {k: v for k, v in data.items() if k in RULE_INPUT})
        rule.revision += 1
        rule.archived = data.get("archived", False)
        rule.save(update_fields=["revision", "archived"])
        row = Version.objects.create(organization=org, rule=rule, revision=rule.revision, archived=rule.archived, author=user, reason=reason, command_digest=digest, command_key_hash=key_hash(key), **values)
        base.log(org, user, rid, "bank.rule.archived" if rule.archived else "bank.rule.versioned", rule, after={"revision": rule.revision, "digest": digest})
        return _serialize_rule(row)

    return base.receipt(org, user, "bank-rule:" + str(pk), key, {"body": data, "etag": etag}, apply)


def _params(params, allowed):
    if set(params) - ({"limit", "cursor"} | set(allowed)) or (hasattr(params, "getlist") and any(len(params.getlist(k)) != 1 for k in params)):
        raise ValidationError("Unknown or repeated query parameter.")
    return dict(params.items())


def _page(org, user, family, args, query, render):
    try:
        limit = int(args.get("limit", 50))
        if not 1 <= limit <= 100:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValidationError({"limit": "Use 1–100."})
    scope = [str(org.pk), str(user.pk), org.authorization_revision, family, {k: v for k, v in args.items() if k not in ("limit", "cursor")}]
    known = timezone.now()
    after = None
    if "cursor" in args:
        try:
            cursor = args["cursor"]
            if not isinstance(cursor, str) or not cursor or len(cursor) > 1800:
                raise ValueError()
            bound, known_s, at_s, pk = signing.loads(cursor, salt=SALT, max_age=86400)
            if bound != scope:
                raise ValueError()
            known = datetime.fromisoformat(known_s)
            after = (datetime.fromisoformat(at_s), uuid.UUID(pk))
        except (signing.BadSignature, ValueError, TypeError):
            raise ValidationError({"cursor": "Invalid or expired review cursor."})
    rows = query(known).filter(created_at__lte=known)
    total = rows.count()
    if after:
        rows = rows.filter(Q(created_at__lt=after[0]) | Q(created_at=after[0], pk__lt=after[1]))
    batch = list(rows.order_by("-created_at", "-pk")[:limit + 1])
    cursor = None
    if len(batch) > limit:
        last = batch[limit - 1]
        cursor = signing.dumps([scope, known.isoformat(), last.created_at.isoformat(), str(last.pk)], salt=SALT, compress=True)
    return {"items": [render(row, known) for row in batch[:limit]], "total": total, "next_cursor": cursor}


@transaction.atomic
def list_rules(user, org_id, params):
    org = _reader(user, org_id)
    args = _params(params, {"archived"})
    archived = args.get("archived")
    if archived is not None and archived not in ("true", "false"):
        raise ValidationError({"archived": "Use true or false."})

    def query(known):
        later = Version.objects.filter(rule_id=OuterRef("rule_id"), revision__gt=OuterRef("revision"), created_at__lte=known)
        q = Version.objects.filter(organization=org).exclude(Exists(later)).select_related("currency")
        return q.filter(archived=archived == "true") if archived is not None else q

    return _page(org, user, "rules", args, query, lambda row, _: _serialize_rule(row))


@transaction.atomic
def get_rule(user, org_id, pk):
    org = _reader(user, org_id)
    row = Version.objects.filter(organization=org, rule_id=pk, revision=F("rule__revision")).select_related("currency").first()
    if not row:
        raise NotFound("Rule not found.")
    return _serialize_rule(row)


@transaction.atomic
def list_versions(user, org_id, pk, params):
    org = _reader(user, org_id)
    if not Rule.objects.filter(organization=org, pk=pk).exists():
        raise NotFound("Rule not found.")
    return _page(org, user, "versions:" + str(pk), _params(params, {}), lambda _: Version.objects.filter(organization=org, rule_id=pk).select_related("currency"), lambda row, _: _serialize_rule(row))


def _current_tx(org_id, pk):
    # Preview needs current components only, not every accounting revision ever recorded.
    # Keep finance's own valuation/link aware public revision, rather than inventing an ETag.
    current = TransactionClassification.objects.filter(revision=F("transaction__current_revision")).only(
        "id", "transaction_id", "revision", "kind", "loan_id"
    )
    tx = finance.txquery(org_id, detail=False).prefetch_related(
        Prefetch("allocations", queryset=current, to_attr="parts")
    ).filter(pk=pk).first()
    if tx is None:
        raise NotFound("Transaction not found.")
    return tx


def _eligible(t):
    current = [part for part in t.parts if part.revision == t.current_revision]
    if t.status != "posted" or t.reverses_id or t.account.state != "active" or not t.currency.enabled or t.source.source_type not in ORIGINS or not current or any(p.kind != "unclassified" or p.loan_id for p in current):
        raise base.Conflict("Select a wholly unclassified posted original in an active account.")
    require_unallocated(t)
    if legacy_flags(t):
        raise base.Conflict("Resolve protected relationships before reviewing category.")
    if t.source.source_type == "provider":
        from .review import has_open_correction
        if has_open_correction(t):
            raise base.Conflict("Resolve the pending provider correction before classifying.")


def _evaluation(org, t):
    _eligible(t)
    sign = "negative" if t.amount < 0 else "positive"
    candidates = Version.objects.filter(organization=org, rule__archived=False, archived=False, revision=F("rule__revision"), sign=sign, currency_id=t.currency_id, category__archived_at__isnull=True, category__kind__in=OPERATING).filter(
        Q(account__isnull=True) | Q(account_id=t.account_id), Q(source_kind__isnull=True) | Q(source_kind=t.source.source_type),
        Q(min_amount__isnull=True) | Q(min_amount__lte=abs(t.amount)), Q(max_amount__isnull=True) | Q(max_amount__gte=abs(t.amount)),
    ).select_related("category").order_by("priority", "rule_id")[:MAX_RULES + 1]
    candidates = list(candidates)
    if len(candidates) > MAX_RULES:
        raise base.Conflict("Rule scope exceeds its safe bound.")
    texts = {"description": normalize(t.description), "counterparty": normalize(t.counterparty or "")}
    matches = []
    for rule in candidates:
        if rule.normalization != NORMALIZATION:
            raise base.Conflict("A rule uses a different Unicode profile: re-author it explicitly.")
        hay = texts[rule.field]
        if not (rule.normalized == hay if rule.operator == "exact" else rule.normalized in hay):
            continue
        matches.append({
            "rule_id": str(rule.rule_id), "version_id": str(rule.pk), "rule_revision": rule.revision, "name": rule.name,
            "priority": rule.priority, "field": rule.field, "operator": rule.operator,
            "category_id": str(rule.category_id), "category_name": rule.category.name, "category_kind": rule.category_kind,
            "category_revision": rule.category.revision, "matched_at_priority": not matches or rule.priority == matches[0]["priority"],
        })
    first = [m for m in matches if m["matched_at_priority"]]
    unique = {m["category_id"] for m in first}
    state = "suggested" if len(unique) == 1 else "ambiguous" if unique else "no_match"
    winner = first[0] if state == "suggested" else {}
    fingerprint = finance.digest([str(t.pk), str(t.source_id), t.source.payload_digest, t.public_revision, t.current_revision, state, matches])
    return {"fingerprint": fingerprint, "state": state, "category_id": winner.get("category_id"), "category_kind": winner.get("category_kind"), "category_name": winner.get("category_name"), "matches": matches}


def _suggestion(row, known=None):
    outcome = getattr(row, "outcome", None)
    if outcome and known and outcome.created_at > known:
        outcome = None
    return {
        "id": str(row.pk), "transaction_id": str(row.transaction_id), "account_id": str(row.account_id),
        "state": ({"accept": "accepted", "reject": "rejected"}[outcome.decision] if outcome else row.state),
        "revision": 2 if outcome else 1, "created_at": row.created_at.isoformat(),
        "amount": amount_string(row.amount, row.currency.minor_units), "currency": row.currency_id,
        "transaction_revision": row.transaction_revision, "classification_revision": row.classification_revision,
        "category_id": str(row.category_id) if row.category_id else None, "category_name": row.category_name,
        "matches": row.matches, "outcome": {"id": str(outcome.pk), "decision": outcome.decision, "reason": outcome.reason,
            "actor_id": str(outcome.actor_id), "created_at": outcome.created_at.isoformat(), "result_classification_revision": outcome.result_classification_revision} if outcome else None,
    }


def _suggestions(org):
    return Suggestion.objects.filter(organization=org).select_related("currency", "outcome")


@transaction.atomic
def preview(user, org_id, data, etag, key, rid):
    org = _writer(user, org_id)
    key = canon_key(key)
    base.fields(data, {"transaction_id"}, {"transaction_id"})
    t = _current_tx(org.pk, finance.uid(data["transaction_id"]))

    def apply():
        _rev(etag, t.public_revision)
        result = _evaluation(org, t)
        old = _suggestions(org).filter(transaction=t, fingerprint=result["fingerprint"]).first()
        if old:
            return _suggestion(old)
        row = Suggestion.objects.create(organization=org, transaction=t, currency=t.currency, account=t.account, amount=t.amount, transaction_revision=t.public_revision, classification_revision=t.current_revision, previewed_by=user, **result)
        base.log(org, user, rid, "bank.rule.previewed", row, after={"digest": result["fingerprint"], "state": row.state, "match_count": len(row.matches)})
        return _suggestion(row)

    return base.receipt(org, user, "bank-suggestion-preview", key, {"body": data, "etag": etag}, apply)


@transaction.atomic
def decide(user, org_id, pk, data, etag, key, rid):
    org = _writer(user, org_id)
    key = canon_key(key)
    row = _suggestions(org).filter(pk=pk).first()
    if not row:
        raise NotFound("Suggestion not found.")
    base.fields(data, {"decision", "reason"}, {"decision", "reason"})
    decision = base.choice(data, "decision", ("accept", "reject"))
    reason = _text(data["reason"], "reason", 300)
    digest = finance.digest([data, etag])
    def apply():
        old = getattr(row, "outcome", None)
        if old:
            if old.actor_id == user.pk and old.command_key_hash == key_hash(key) and old.command_digest == digest:
                return _suggestion(row)
            raise base.Conflict("This suggestion already has a permanent outcome.")
        _rev(etag, 1)
        revision = None
        if decision == "accept":
            if row.state != "suggested" or not row.category_id:
                raise base.Conflict("There is no unique eligible category to accept.")
            t = _current_tx(org.pk, row.transaction_id)
            if t.public_revision != row.transaction_revision or t.current_revision != row.classification_revision:
                raise base.Stale("The reviewed movement has changed.")
            current = _evaluation(org, t)
            if current["fingerprint"] != row.fingerprint:
                raise base.Stale("Matching rules or category changed; preview again.")
            # Invoke the existing classification command exactly once, including its financial,
            # relationship, membership and valuation-aware optimistic-concurrency guards.
            inner_key = str(uuid.uuid5(row.pk, "explicit-classification"))
            classified = finance.classify(user, org.pk, t.pk, {
                "expected_revision": t.current_revision, "allocations": [{
                    "component_no": 1, "amount": amount_string(t.amount, t.currency.minor_units),
                    "kind": row.category_kind, "category_id": str(row.category_id),
                }], "reason": reason,
            }, f'"{t.public_revision}"', inner_key, rid)
            revision = classified["revision"]
        Outcome.objects.create(organization=org, suggestion=row, decision=decision, reason=reason, actor=user, result_classification_revision=revision, command_key_hash=key_hash(key), command_digest=digest)
        base.log(org, user, rid, "bank.rule.reviewed", row, after={"decision": decision, "digest": digest, "classification_revision": revision})
        return _suggestion(_suggestions(org).get(pk=row.pk))

    return base.receipt(org, user, "bank-suggest:" + str(pk), key, {"etag": etag, "body": data}, apply)


@transaction.atomic
def get_suggestion(user, org_id, pk):
    org = _reader(user, org_id)
    row = _suggestions(org).filter(pk=pk).first()
    if not row:
        raise NotFound("Suggestion not found.")
    return _suggestion(row)


@transaction.atomic
def list_suggestions(user, org_id, params):
    org = _reader(user, org_id)
    args = _params(params, {"transaction_id"})
    q = _suggestions(org)
    if "transaction_id" in args:
        tid = finance.uid(args["transaction_id"])
        if not Movement.objects.filter(organization=org, pk=tid).exists():
            raise NotFound("Transaction not found.")
        q = q.filter(transaction_id=tid)
    return _page(org, user, "suggestions", args, lambda _: q, _suggestion)
