"""Durable outbox. IDs only in broker. Jobs claim a fenced lease; business effects commit once."""

import hashlib, uuid
from datetime import timedelta
from decimal import Decimal
from celery import shared_task
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, APIException
from apps.accounts import services as core
from apps.finance import services as posting, relationships, obligation_dependencies as deps
from apps.organizations.services import membership, locked_org
from .parser import Reject, check
from .models import (
    ImportJob as Job,
    ImportPreview as Preview,
    ImportRecord as Row,
    ImportRaw as Raw,
    ImportMapping as Mapping,
    ImportOutcome as Outcome,
    Transaction as Tx,
    TransactionSource,
)
from .review import build
from .isolated import parse_private
from . import services as cmd, storage


def dispatch(org, job):
    try:
        execute.apply_async(args=[org, job], retry=False, ignore_result=True)
    except Exception:
        pass  # Transactional outbox row remains. Beat redelivers.


@shared_task(ignore_result=True)
def recover(limit=50):
    now = timezone.now()
    jobs = Job.objects.filter(
        Q(phase="queued") | Q(phase="running", lease_until__lt=now)
    ).order_by("created_at")[: min(int(limit), 200)]
    for j in jobs:
        dispatch(str(j.organization_id), str(j.pk))


def rights(j):
    org = core.writer(j.actor, j.organization_id)
    b = cmd.find(org.pk, j.batch_id)
    posting.active(b.account)
    if not j.actor.is_active:
        raise PermissionDenied("Inactive user.")
    if j.verb == "rollback":
        membership(j.actor, org.pk, owner=True)
    return b


def owned_postings(b):
    # An outcome with result='skipped' may reference a movement belonging to another
    # batch. Only the immutable ORIGINAL source establishes rollback ownership.
    return Tx.objects.filter(
        organization_id=b.organization_id, source__source_type="statement",
        source__import_record__batch=b, reverses__isnull=True,
    )


def rollback_dependencies(b):
    return deps.active_links(b.organization_id, owned_postings(b).values("pk"))


def eligible(b):
    # Two calls, two real checks: before enqueue AND inside the worker's one
    # organization-locked compensation transaction, before creating ANY reversal.
    deps.require_clear(rollback_dependencies(b), deps.scope(b, "imports"))
    rows = list(owned_postings(b).select_related("account", "source", "currency").order_by("pk"))
    for t in rows:
        if (
            t.status != "posted"
            or t.reverses_id
            or relationships.legacy_flags(t)
            or t.allocations.filter(
                revision=t.current_revision, loan__isnull=False
            ).exists()
        ):
            raise core.Conflict(
                "A posting is reversed or has an active relationship. Review its links before rollback."
            )
    return rows


def save_preview(b, j, tab):
    mapping = Mapping.objects.get(
        organization=b.organization, pk=j.params["mapping_id"]
    )
    candidates, summary = build(b, mapping.config, tab, j.params["decisions"])
    v = b.preview_revision + 1
    binding = [
        str(b.account_id),
        str(mapping.pk),
        v,
        b.account.revision,
        b.organization.data_revision,
        summary,
        [
            [
                r["coordinate"],
                r["row_hash"],
                str(r["event_id"]),
                r["fact_hash"],
                r["decision"],
                r["decision_digest"],
                r["evidence"],
            ]
            for r, c in candidates
        ],
    ]
    p = Preview.objects.create(
        organization=b.organization,
        account=b.account,
        batch=b,
        mapping=mapping,
        version=v,
        digest=posting.digest(binding),
        account_revision=b.account.revision,
        org_revision=b.organization.data_revision,
        summary=summary,
    )
    rr = []
    blobs = []
    for r, cells in candidates:
        row = Row(
            organization=b.organization, batch=b, account=b.account, preview=p, **r
        )
        rr.append(row)
        blobs.append(
            Raw(
                organization=b.organization,
                record=row,
                ciphertext=storage.raw(cells, str(row.pk)),
            )
        )
    Row.objects.bulk_create(rr, batch_size=100)
    Raw.objects.bulk_create(blobs, batch_size=100)
    cmd.revise(b, status="previewed", preview_revision=v, summary=summary, error="")
    core.log(
        b.organization,
        j.actor,
        j.pk,
        "import.previewed",
        b,
        after={"digest": p.digest, "counts": summary, "version": v},
    )


def commit_rows(b, j):
    p = cmd.get_preview(b)
    a = b.account
    org = b.organization
    if (
        not p
        or b.confirmed_digest != p.digest
        or p.digest != j.params["digest"]
        or p.account_revision != a.revision
        or p.org_revision != org.data_revision
    ):
        raise Reject("stale_preview")
    rows = p.records.order_by("coordinate")
    from apps.billing.quota import check_original_batch
    check_original_batch(org, p.records.filter(decision="ready").count())
    posted = skipped = invalid = 0
    by_coordinate = {}
    for r in rows.iterator(chunk_size=100):
        evidence = r.evidence
        t = None
        if r.decision == "ready":
            if TransactionSource.objects.filter(
                organization=org, event_id=r.event_id
            ).exists():
                raise Reject("stale_preview")
            t = posting.post_records(
                org,
                j.actor,
                a,
                r.event_id,
                {},
                Decimal(evidence["amount"]),
                timezone.datetime.fromisoformat(evidence["effective_at"]),
                evidence["description"],
                "Statement import",
                j.pk,
                counterparty=evidence["counterparty"] or None,
                import_record=r,
            )
            by_coordinate[r.coordinate] = t
            posted += 1
            state = "posted"
        elif r.decision == "duplicate":
            if evidence.get("target_id"):
                t = Tx.objects.filter(
                    organization=org, account=a, pk=evidence["target_id"]
                ).first()
            else:
                t = by_coordinate.get(evidence.get("target_row"))
            if not t or t.status != "posted":
                raise Reject("stale_preview")
            skipped += 1
            state = "skipped"
        elif r.decision in ("invalid", "conflict"):
            invalid += 1
            state = "invalid"
        elif r.decision == "ignored":
            state = "ignored"
        else:
            raise Reject("unresolved_review")
        Outcome.objects.create(
            organization=org, account=a, record=r, result=state, movement=t
        )
    if posted:
        posting.revision_bump(org, a)
    summary = {**p.summary, "posted": posted, "skipped": skipped, "errors": invalid}
    cmd.revise(
        b,
        status="completed_with_errors" if invalid else "completed",
        summary=summary,
        error="",
    )
    core.log(
        org,
        j.actor,
        j.pk,
        "import.posted",
        b,
        after={"preview": p.digest, "counts": summary},
    )


def compensate(b, j):
    owned = eligible(b)
    if b.public_revision - b.revision != j.params.get("settlement_epoch", 0):
        raise Reject("stale_rollback_review")
    a = b.account
    org = b.organization
    before = posting.ledger(a)["amount"]
    when = timezone.now()
    reason = j.params["reason"]
    for t in owned:
        rev = posting.post_records(
            org,
            j.actor,
            a,
            uuid.uuid5(t.pk, "statement-compensation"),
            {"reverses": str(t.pk), "reason_digest": posting.digest(reason)},
            -t.amount,
            when,
            "Statement reversal: " + t.description[:476],
            reason,
            j.pk,
            t,
            import_record=t.source.import_record,
        )
        t.status = "voided"
        t.voided_at = when
        t.revision += 1
        t.save(update_fields=["status", "voided_at", "revision"])
        core.log(
            org,
            j.actor,
            j.pk,
            "transaction.compensated",
            t,
            after={"reversal": str(rev.pk), "batch": str(b.pk)},
        )
    if owned:
        posting.revision_bump(org, a)
    summary = {
        **b.summary,
        "compensated": len(owned),
        "ledger_before": before,
        "ledger_after": posting.ledger(a)["amount"],
    }
    cmd.revise(b, status="rolled_back", summary=summary, error="")
    core.log(
        org,
        j.actor,
        j.pk,
        "import.rolled_back",
        b,
        after={"compensated": len(owned), "reason_digest": posting.digest(reason)},
    )


@shared_task(acks_late=True, reject_on_worker_lost=True, ignore_result=True)
def execute(org_id, job_id):
    token = uuid.uuid4()
    leased = False
    try:
        with transaction.atomic():
            locked_org(org_id)
            j = (
                Job.objects.select_for_update()
                .filter(organization_id=org_id, pk=job_id)
                .first()
            )
            if (
                not j
                or j.phase in ("done", "failed")
                or (j.phase == "running" and j.lease_until > timezone.now())
            ):
                return
            j.phase = "running"
            j.attempt += 1
            j.lease_token = token
            j.lease_until = timezone.now() + timedelta(minutes=10)
            j.save(update_fields=["phase", "attempt", "lease_token", "lease_until"])
            leased = True
        if j.attempt > 3:
            raise RuntimeError("worker lease exhausted")
        with transaction.atomic():
            b = rights(j)
            if j.verb in ("inspect", "preview") and (
                b.original_expires <= timezone.now() or b.purged_at
            ):
                raise Reject("expired")
            if j.verb == "post" and b.status == "confirmed":
                cmd.revise(b, status="processing")
        tab = None
        if j.verb in ("inspect", "preview"):
            data = storage.get(b.object_key)
            check(
                len(data) == b.byte_length
                and hashlib.sha256(data).hexdigest() == b.sha256,
                "file_digest_mismatch",
            )
            opts = (
                Mapping.objects.get(
                    organization_id=org_id, pk=j.params["mapping_id"]
                ).config
                if j.verb == "preview"
                else {}
            )
            tab = parse_private(
                data,
                b.format,
                {
                    "delimiter": opts.get("delimiter", ","),
                    "sheet": opts.get("sheet", ""),
                    "inspect": j.verb == "inspect",
                },
            )
        if j.attempt > 3:
            raise RuntimeError("worker lease exhausted")
        with transaction.atomic():
            b = rights(j)
            j = Job.objects.select_for_update().get(organization_id=org_id, pk=job_id)
            if j.phase != "running" or j.lease_token != token:
                return
            if j.verb in ("inspect", "preview") and (
                b.original_expires <= timezone.now() or b.purged_at
            ):
                raise Reject("expired")
            if j.verb == "inspect":
                header = next((cs for _, cs in tab["rows"] if cs), [])
                # No arbitrary headers from a presumed non-header row in DB or broker.
                cmd.revise(
                    b,
                    structure={
                        "worksheets": tab["sheets"],
                        "column_count": len(header),
                        "suggested_delimiter": tab.get("suggested_delimiter") or "",
                        "review_required": True,
                    },
                    error="",
                )
            elif j.verb == "preview":
                save_preview(b, j, tab)
            elif j.verb == "post":
                commit_rows(b, j)
            elif j.verb == "rollback":
                compensate(b, j)
            else:
                raise Reject("unknown_job")
            j.phase = "done"
            j.error = ""
            j.save(update_fields=["phase", "error"])
    except Exception as exc:
        if not leased:
            raise
        public = (
            str(exc)
            if isinstance(exc, Reject)
            else (
                "authorization_lost"
                if isinstance(exc, (NotFound, PermissionDenied))
                else (
                    "guard_conflict"
                    if isinstance(exc, APIException)
                    else "infrastructure_failure"
                )
            )
        )
        # A managed plan's expected denial is neither infrastructure nor a stale preview.
        from apps.billing.quota import AccessExpired, QuotaExceeded
        if isinstance(exc, (QuotaExceeded, AccessExpired)):
            public = exc.default_code
        blocked = isinstance(exc, deps.SettlementDependency)
        if blocked:
            public = exc.default_code
        with transaction.atomic():
            org = locked_org(org_id)
            j = Job.objects.select_for_update().get(organization=org, pk=job_id)
            if j.phase != "running" or j.lease_token != token:
                return
            b = cmd.find(org_id, j.batch_id)
            retry = public == "infrastructure_failure" and j.attempt < 3
            j.phase = "queued" if retry else "failed"
            j.error = public
            j.save(update_fields=["phase", "error"])
            if not retry:
                changes = {"error": public}
                if j.verb != "rollback":
                    changes["status"] = "failed"
                    changes["original_expires"] = min(
                        b.original_expires, timezone.now() + timedelta(hours=24)
                    )
                    # No posting escaped this transaction. Retain old approval in immutable audit/job.
                    if j.verb == "post" and public == "stale_preview":
                        changes.update(
                            confirmed_digest="",
                            confirmed_at=None,
                            confirmed_by=None,
                            original_expires=min(
                                b.original_expires, b.created_at + timedelta(hours=24)
                            ),
                        )
                cmd.revise(b, **changes)
            core.log(
                org,
                None,
                j.id,
                "import.job_failed",
                b,
                after={"code": public, "retry": retry, "attempt": j.attempt,
                       **({"blocking_links": exc.blocking_links, "blocking_total": exc.blocking_links_meta["total"]} if blocked else {})},
            )


@shared_task(ignore_result=True)
def purge():
    from .retention import sweep

    return sweep(dry=False, limit=100, orphans=False)
