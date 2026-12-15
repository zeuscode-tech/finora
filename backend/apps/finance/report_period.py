"""Civil-time input for cash-basis management reporting. All bounds are explicit."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from rest_framework.exceptions import ValidationError

from apps.accounts.services import localdate
from .reconciliation_time import boundary

KINDS = {"dashboard", "cash-flow", "operating-result", "obligations"}
OPTIONS = {
    "display": ("native", "base_flow"),
    "bucket": ("day", "week", "month"),
    "comparison": ("none", "previous"),
}
DAY = timedelta(days=1)
MAX_DAYS = 366


def normalize(kind, params):
    if kind not in KINDS or not isinstance(params, dict):
        raise ValidationError("Unknown report or invalid query.")
    allowed = {"from", "to_exclusive", *OPTIONS}
    allowed.add("as_of" if kind == "obligations" else "account_id")
    if set(params) - allowed:
        raise ValidationError("Unsupported report filter or historical cutoff.")
    if hasattr(params, "getlist"):
        if any(k != "account_id" and len(params.getlist(k)) != 1 for k in params):
            raise ValidationError("Repeated scalar filter.")
        params = {k: params.getlist(k) if k == "account_id" else params[k] for k in params}
    q = dict(params)
    for key, values in OPTIONS.items():
        if key in q and q[key] not in values:
            raise ValidationError({key: "Unsupported option."})
    if ("from" in q) != ("to_exclusive" in q):
        raise ValidationError("Supply both local period boundaries or neither.")
    for key in ("from", "to_exclusive", "as_of"):
        if key in q:
            day = localdate(q[key], key)
            if not 2 <= day.year <= 9998:
                raise ValidationError({key: "Date outside supported calendar range."})
    if "account_id" in q:
        values = q["account_id"]
        if not isinstance(values, list) or not 1 <= len(values) <= 50:
            raise ValidationError({"account_id": "Select 1–50 distinct accounts."})
        try:
            ids = [str(UUID(v)) for v in values if isinstance(v, str) and len(v) == 36]
        except ValueError:
            raise ValidationError({"account_id": "Invalid account ID."}) from None
        if len(ids) != len(values) or len(set(ids)) != len(ids):
            raise ValidationError({"account_id": "Use distinct UUIDs."})
        q["account_id"] = sorted(ids)
    if kind == "obligations" and (
        q.get("display", "native") != "native" or q.get("comparison", "none") != "none"
    ):
        raise ValidationError(
            "The obligation stock report supports native as-of values, not flow FX or comparisons."
        )
    return q


def midnight(day, zone):
    return boundary(day.isoformat(), zone, "local_date")


@dataclass(frozen=True)
class Window:
    left: date
    right: date
    start: datetime
    end: datetime
    partial: bool = False

    def wire(self):
        return {
            "from": self.left.isoformat(),
            "to_exclusive": self.right.isoformat(),
            "start": self.start.isoformat(),
            "end_exclusive": self.end.isoformat(),
        }

    @classmethod
    def current(cls, q, now, zone):
        today = now.astimezone(ZoneInfo(zone)).date()
        if "from" in q:
            left, right = date.fromisoformat(q["from"]), date.fromisoformat(q["to_exclusive"])
        else:
            left, right = today.replace(day=1), today + DAY
            # All requests require nonempty elapsed windows, including month turnover.
            if now == midnight(left, zone):
                right, left = left, (left - DAY).replace(day=1)
        if not 1 <= (right - left).days <= MAX_DAYS or right > today + DAY:
            raise ValidationError(
                {"to_exclusive": "Select 1–366 local days, ending no later than tomorrow."}
            )
        begin, declared_end = midnight(left, zone), midnight(right, zone)
        end = min(declared_end, now)
        if end <= begin:
            raise ValidationError(
                "The reporting interval has not begun or has no elapsed instants."
            )
        return cls(left, right, begin, end, end < declared_end)

    def previous(self, zone):
        shift = self.right - self.left
        left, right = self.left - shift, self.right - shift
        start, end = midnight(left, zone), midnight(right, zone)
        if self.partial:
            # Equally many local calendar days, preserving elapsed time-of-day.
            # An ambiguous/nonexistent matching wall time is not guessed.
            tz = ZoneInfo(zone)
            wall = self.end.astimezone(tz).replace(tzinfo=None) - shift
            choices = {wall.replace(tzinfo=tz, fold=f).astimezone(UTC) for f in (0, 1)}
            choices = {x for x in choices if x.astimezone(tz).replace(tzinfo=None) == wall}
            if len(choices) != 1:
                raise ValidationError("The previous local interval has no unique elapsed cutoff.")
            end = choices.pop()
        if start >= end:
            raise ValidationError("No elapsed previous interval.")
        return Window(left, right, start, end, self.partial)

    def partition(self, bucket, zone):
        """Canonical clipped (including empty movement) chart buckets."""
        day, start = self.left, self.start
        while day < self.right and start < self.end:
            if bucket == "day":
                next_day = day + DAY
            elif bucket == "week":
                next_day = day + timedelta(days=7 - day.weekday())
            else:
                next_day = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
            right = min(next_day, self.right)
            end = min(self.end, midnight(right, zone))
            yield Window(day, right, start, end, self.partial and end == self.end)
            day, start = right, end
