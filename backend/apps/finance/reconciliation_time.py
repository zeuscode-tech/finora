"""Reconciliation periods are half-open instants, never a synthetic 23:59:59."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
import re

from django.utils.timezone import now
from rest_framework.exceptions import ValidationError

from apps.accounts.services import localdate, timestamp


def boundary(raw, timezone_name, key):
    """Accept instants with explicit offset, or unambiguous local calendar dates."""
    try:
        if isinstance(raw, str) and len(raw) == 10:
            day = localdate(raw, key)
            midnight = datetime.combine(day, time.min)
            zone = ZoneInfo(timezone_name)
            choices = set()
            for fold in (0, 1):
                instant = midnight.replace(tzinfo=zone, fold=fold).astimezone(
                    timezone.utc
                )
                if instant.astimezone(zone).replace(tzinfo=None) == midnight:
                    choices.add(instant)
            if len(choices) == 1:
                return choices.pop()
            raise ValidationError(
                {key: "Ambiguous or missing midnight. Specify an exact UTC instant."}
            )
        if (
            not isinstance(raw, str)
            or not re.search(r"(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$", raw)
            or raw.endswith("-00:00")
        ):
            raise ValueError
        return timestamp(raw)
    except (OverflowError, ValueError, ValidationError) as exc:
        raise ValidationError(
            {
                key: "Expected unambiguous local YYYY-MM-DD or RFC3339 instant with offset."
            }
        ) from exc


def period(account, raw_start, raw_end):
    tz = account.organization.timezone
    start = boundary(raw_start, tz, "period_start")
    end = boundary(raw_end, tz, "period_end")
    if start >= end or end > now():
        raise ValidationError(
            {"period_end": "Use an increasing interval ending no later than now."}
        )
    opening = boundary(
        account.opened_at.isoformat(), account.opening_timezone, "opening_on"
    )
    if start < opening:
        raise ValidationError(
            {
                "period_start": f"Begin at or after account opening {opening.isoformat()}."
            }
        )
    return start, end


def cutoff(end):
    """PostgreSQL timestamptz and Python datetime have an exact microsecond tick.

    The inclusive legacy snapshot at the preceding representable instant is
    suitable only with an explicit assertion for this exclusive boundary.
    """
    return end - timedelta(microseconds=1)
