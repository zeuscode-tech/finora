from django.db.models import OuterRef
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from apps.accounts.views import PrivateView
from apps.organizations.views import page
from . import services as s


def positive(raw):
    try:
        v = int(raw)
        if not 1 <= v <= 2147483647:
            raise ValueError()
        return v
    except (TypeError, ValueError):
        raise ValidationError("Invalid revision.")


class Rates(PrivateView):
    def get(self, r, org_id):
        org = s.require_org(org_id, r.user)
        args = r.query_params
        if set(args) - {
            "from_currency",
            "to_currency",
            "effective_on",
            "limit",
            "cursor",
            "view",
        }:
            raise ValidationError("Unknown FX filter.")
        mode = args.get("view", "reference")
        if mode not in ("reference", "missing", "valuations"):
            raise ValidationError("Unknown evidence view.")
        date = (
            s.core.localdate(args["effective_on"], "effective_on")
            if "effective_on" in args
            else None
        )
        filters = {}
        for key, orm in (
            ("from_currency", "source_currency_id"),
            ("to_currency", "target_currency_id"),
        ):
            if key in args:
                if not s.Currency.objects.filter(code=args[key]).exists():
                    raise ValidationError("Unknown currency.")
                filters[orm] = args[key]
        if mode == "reference":
            q = s.Ref.objects.filter(provider__in=s.provider_ids(), **filters)
            result = page(r, q.filter(effective_on=date) if date else q, s.ref_data)
        else:
            current = s.Snap.objects.filter(transaction_id=OuterRef("pk")).order_by(
                "-revision"
            )
            from django.db.models.functions import Coalesce, TruncDate
            from django.db.models import F, Value, Func, DateField

            q = (
                s.Movement.objects.filter(
                    organization=org, status__in=["posted", "voided"]
                )
                .annotate(
                    fx_kind=current.values("kind")[:1],
                    fx_day=Coalesce(
                        current.values("business_date")[:1],
                        Func(
                            F("account__opening_timezone"),
                            F("effective_at"),
                            function="timezone",
                            template="(%(function)s(%(expressions)s))::date",
                            output_field=DateField(),
                        ),
                    ),
                )
                .select_related("currency", "source", "account")
            )
            if mode == "missing":
                from django.db.models import Q

                q = q.filter(Q(fx_kind="missing") | Q(fx_kind__isnull=True))
            if "source_currency_id" in filters:
                q = q.filter(currency_id=filters["source_currency_id"])
            if (
                filters.get("target_currency_id", org.base_currency_id)
                != org.base_currency_id
            ):
                q = q.none()
            if date:
                q = q.filter(fx_day=date)

            def item(t):
                row = s.latest(t)
                return dict(
                    transaction_id=str(t.id),
                    account_id=str(t.account_id),
                    description=t.description,
                    source_id=str(t.source_id),
                    business_date=t.fx_day.isoformat(),
                    from_currency=t.currency_id,
                    to_currency=org.base_currency_id,
                    original_amount=s.amount_string(t.amount, t.currency.minor_units),
                    reason_code=(
                        (row.unavailable_reason or None) if row else "backfill_required"
                    ),
                    valuation=s.snap_data(row) if row else None,
                )

            result = page(r, q, item)
        if (
            mode == "reference"
            and date
            and "from_currency" in args
            and "to_currency" in args
        ):
            from .availability import recent

            checked = recent(args["from_currency"], args["to_currency"], date)
            if checked:
                result["provider_status"] = checked
        if mode != "reference":
            result["summary"] = s.subtotal(
                org
            )  # explicitly whole workspace, not filtered stock
        return Response(result)


class Modify(PrivateView):
    manual = True

    def post(self, r, org_id):
        data = s.correct(
            r.user,
            org_id,
            r.data,
            r.headers.get("Idempotency-Key"),
            r.headers.get("If-Match"),
            r.request_id,
            manual=self.manual,
        )
        return Response(data, status=201)


class Pinned(PrivateView):
    def get(self, r, org_id, pk, rev):
        c = r.query_params.get("classification_revision")
        return Response(
            s.pinned(
                r.user,
                org_id,
                pk,
                positive(rev),
                positive(c) if c is not None else None,
            )
        )
