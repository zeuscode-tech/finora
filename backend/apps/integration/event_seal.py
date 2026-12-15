"""Seal one bounded normalized page inside the caller's *whole-round* transaction.

No financial write occurs here. Lookup keys are keyed and actor-independent.
Observation versions are local sequence numbers; exact old facts never displace
the latest observation on duplicate delivery. An unidentifiable removal is kept.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo
from django.utils import timezone
from decimal import InvalidOperation
import re
from django.db import connection as db, models
from django.utils.timezone import is_aware
from apps.accounts import services as base
from apps.accounts.money import parse_amount
from apps.finance.services import digest
from apps.fx.models import Currency
from .event_models import ProviderEvent as Event, ProviderIdentity as Identity


def lineage(e):
    return {
        "connection_id": str(e.connection_id),
        "event_id": str(e.pk),
        "version": e.version,
        "precision": precision(e),
        "native_minor_units": e.native_minor_units,
        "source_utc_offset": e.source_utc_offset or None,
        "date": e.effective_date.isoformat() if e.effective_date else None,
    }


def precision(event):
    return (
        "timestamp"
        if event.effective_timestamp
        else "date_only" if event.effective_date else "unknown"
    )


def _identity(value, org, mode, purpose):
    from .providers.vault import lookup

    if not isinstance(value, str) or not 0 < len(value) <= 512:
        raise base.Conflict("Provider identity is unavailable.")
    return lookup(
        value, {"organization": str(org.pk), "provider": mode, "purpose": purpose}
    )


def _date(v):
    return (
        date.fromisoformat(v)
        if isinstance(v, str) and date.fromisoformat(v).isoformat() == v
        else None
    )


def _fields(change, units):
    kind = change["change"]
    if kind not in ("added", "modified", "removed"):
        raise base.Conflict("Unrecognized provider lifecycle event.")
    fact = {
        "change": kind,
        "pending": change.get("pending"),
        "source_amount": "",
        "currency": "",
        "native_minor_units": None,
        "source_utc_offset": "",
        "amount": None,
        "effective_date": None,
        "effective_timestamp": None,
        "description": "",
        "issue": "",
    }
    if kind == "removed":
        fact["pending"] = None
        return fact
    source = change.get("source_amount")
    code = change.get("currency")
    normalized = change.get("signed_amount")
    if (
        not isinstance(source, str)
        or re.fullmatch(r"-?[0-9]{1,16}(?:[.][0-9]{1,8})?", source) is None
    ):
        raise base.Conflict("Invalid original provider decimal.")
    fact["source_amount"] = source
    fact["currency"] = (
        code if isinstance(code, str) and re.fullmatch("[A-Z]{3}", code) else ""
    )
    fact["native_minor_units"] = units.get(fact["currency"])
    try:
        # Adapter owns sign convention; don't invert it again here.
        amount = parse_amount(
            normalized, units[code], allow_negative=True, allow_zero=True
        )
        original = parse_amount(source, units[code], allow_negative=True, allow_zero=True)
        if original != amount.copy_negate():
            raise ValueError()
        fact["amount"] = amount
        if not amount:
            fact["issue"] = "nonmovement"
    except (TypeError, ValueError, KeyError, InvalidOperation):
        fact["issue"] = "invalid_currency_or_precision"
    try:
        fact["effective_date"] = _date(change.get("effective_date"))
        if not fact["effective_date"]:
            raise ValueError()
        if change.get("effective_timestamp") is not None:
            raw = change["effective_timestamp"]
            suffix = re.search(r"(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])\Z", raw)
            stamp = datetime.fromisoformat(raw)
            if not is_aware(stamp) or not suffix:
                raise ValueError()
            fact["effective_timestamp"] = stamp
            fact["source_utc_offset"] = suffix.group(1)
    except (ValueError, TypeError):
        fact["issue"] = "invalid_date"
    description = change.get("description")
    if (
        not isinstance(description, str)
        or not 0 < len(description.strip()) <= 500
        or any(ord(c) < 32 for c in description)
    ):
        fact["issue"] = "invalid_description"
    else:
        fact["description"] = description.strip()
    if type(fact["pending"]) is not bool:
        fact["pending"] = None
        fact["issue"] = "unknown_pending_state"
    return fact


def seal_page_facts(org, connection, round_id, external_accounts, changes):
    """Returns new identity-version count, not count of signed postings."""
    if not db.in_atomic_block or connection.organization_id != org.pk:
        raise base.Conflict("A coherent tenant-scoped sync round is required.")
    changes = list(changes)
    if len(changes) > 500:
        raise base.Conflict("Provider page exceeds the event bound.")
    if not changes:
        return 0
    units = dict(Currency.objects.filter(enabled=True).values_list("pk", "minor_units"))
    from .providers.vault import lookup_many

    tokens = list(
        dict.fromkeys(
            t
            for c in changes
            for t in (c.get("external_transaction_id"), c.get("pending_transaction_id"))
            if t is not None
        )
    )
    if any(type(v) is not str or not 0 < len(v) <= 512 for v in tokens) or any(
        not c.get("external_transaction_id") for c in changes
    ):
        raise base.Conflict("Provider identity is unavailable.")
    keys = {}
    for pos in range(0, len(tokens), 500):
        batch = tokens[pos : pos + 500]
        keys.update(
            zip(
                batch,
                lookup_many(
                    batch,
                    {
                        "organization": str(org.pk),
                        "provider": connection.provider_mode,
                        "purpose": "transaction-identity",
                    },
                ),
                strict=True,
            )
        )

    def txkey(raw):
        return keys[raw]

    batch = [(c, txkey(c["external_transaction_id"])) for c in changes]
    existing = list(
        Identity.objects.filter(
            organization=org, transaction_key__in=set(keys.values())
        )
    )
    grouped = {}
    for i in existing:
        grouped.setdefault(i.transaction_key, []).append(i)
    indexed = {
        (i.namespace, i.transaction_key): i
        for i in existing
        if i.connection_id == connection.pk
    }
    new_ids = []
    rows = []

    # Resolve account-less removed events against the whole page's confirmed
    # account assignments plus earlier staged pages in the same transaction.
    def resolve(raw, key):
        scope = [i for i in grouped.get(key, []) if i.connection_id == connection.pk]
        if not raw and len(scope) == 1:
            return scope[0]
        external = external_accounts.get(raw) if raw else None
        if external and (
            external.connection_id != connection.pk
            or external.organization_id != org.pk
        ):
            raise base.Conflict("Provider account does not belong to this connection.")
        ns = (
            str(external.pk)
            if external
            else (
                _identity(raw, org, connection.provider_mode, "unmapped-account")
                if raw
                else "unlocated-removal"
            )
        )
        if (ns, key) not in indexed:
            i = Identity(
                organization=org,
                connection=connection,
                external_account=external,
                namespace=ns,
                transaction_key=key,
            )
            indexed[ns, key] = i
            grouped.setdefault(key, []).append(i)
            new_ids.append(i)
        return indexed[ns, key]

    for c, key in batch:
        if c.get("external_account_id"):
            resolve(c["external_account_id"], key)
    for c, key in batch:
        i = resolve(c.get("external_account_id"), key)
        rows.append((i, c))
    if new_ids:
        Identity.objects.bulk_create(new_ids, batch_size=250)
    ids = [i.pk for i in indexed.values()]
    previous = dict(
        Event.objects.filter(identity_id__in=ids)
        .values("identity_id")
        .annotate(last=models.Max("version"))
        .values_list("identity_id", "last")
    )
    existing_digests = set(
        Event.objects.filter(
            identity_id__in=ids, fact_digest__in={c["digest"] for _, c in rows}
        ).values_list("identity_id", "fact_digest")
    )
    fresh = []
    observed_at = timezone.now()
    local_today = observed_at.astimezone(ZoneInfo(org.timezone)).date()
    for i, c in rows:
        proof = c["digest"]
        if not isinstance(proof, str) or not re.fullmatch("[0-9a-f]{64}", proof):
            raise base.Conflict("Provider fact digest is invalid.")
        if (i.pk, proof) in existing_digests:
            continue
        existing_digests.add((i.pk, proof))
        fields = _fields(c, units)
        if i.external_account_id is None:
            fields["issue"] = "unmapped_provider_identity"
        elif fields["change"] == "added" and previous.get(i.pk):
            fields["issue"] = "conflicting_added_identity"
        elif fields["change"] == "modified" and not previous.get(i.pk):
            fields["issue"] = "unseen_modification"
        if (
            fields["effective_timestamp"]
            and fields["effective_timestamp"] > observed_at
        ) or (
            not fields["effective_timestamp"]
            and fields["effective_date"]
            and fields["effective_date"] > local_today
        ):
            # Quarantine an alleged future posted fact until the provider supplies
            # a verifiable version; midnight passing alone does not make it true.
            fields["issue"] = "future_effective_date"
        if len(grouped[i.transaction_key]) > 1:
            fields["issue"] = "unproven_identity_reuse"
        version = previous.get(i.pk, 0) + 1
        previous[i.pk] = version
        fresh.append(
            Event(
                organization=org,
                connection=connection,
                round_id=round_id,
                identity=i,
                version=version,
                generation=connection.generation,
                related_pending_key=(
                    txkey(c["pending_transaction_id"])
                    if c.get("pending_transaction_id")
                    else ""
                ),
                provider_revision_digest=(
                    digest(c["provider_revision"])
                    if c.get("provider_revision") is not None
                    else ""
                ),
                fact_digest=proof,
                **fields,
            )
        )
    if fresh:
        Event.objects.bulk_create(fresh, batch_size=200)
    return len(fresh)
