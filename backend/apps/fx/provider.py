"""Restricted ECB SDMX EXR daily series. Public quotes only; tenant inputs never enter URLs."""

import csv, hashlib, io, re, threading, time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request
from .arithmetic import read_rate

SUPPORTED = frozenset(
    "USD GBP JPY CHF CAD AUD CNY".split()
)  # intentional covered subset
MAX_BODY = 65536
SLOTS = threading.BoundedSemaphore(2)


class SourceError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@dataclass(frozen=True)
class Quote:
    source: str
    target: str
    requested: date
    effective: date
    rate: str
    provider: str
    revision: str
    digest: str
    published: datetime | None = None

    @property
    def direction(self):
        return "target_per_source"


def parse_ecb(raw, target, day):
    if len(raw) > MAX_BODY:
        raise SourceError("invalid_source")
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        if not rows:
            raise SourceError("historical_rate_missing")
        if len(rows) != 1:
            raise ValueError()
        row = rows[0]
        if any(
            row[k] != v
            for k, v in {
                "CURRENCY": target,
                "CURRENCY_DENOM": "EUR",
                "FREQ": "D",
                "EXR_TYPE": "SP00",
                "EXR_SUFFIX": "A",
            }.items()
        ):
            raise ValueError()
        if date.fromisoformat(row["TIME_PERIOD"]) != day:
            raise SourceError("historical_rate_missing")
        read_rate(row["OBS_VALUE"])
        # Revision identity uses only stable public observation facts, not HTTP headers or retrieval time.
        canonical = "|".join(
            [
                "ECB:EXR",
                "D",
                target,
                "EUR",
                "SP00",
                "A",
                day.isoformat(),
                row["OBS_VALUE"],
            ]
        ).encode()
        h = hashlib.sha256(canonical).hexdigest()
        return Quote("EUR", target, day, day, row["OBS_VALUE"], "ECB", h, h)
    except (KeyError, UnicodeError, csv.Error, ValueError):
        raise SourceError("invalid_source") from None


def fetch_ecb(source, target, day):
    if source != "EUR" or target not in SUPPORTED:
        raise SourceError("unsupported_pair")
    if (
        type(day) is not date
        or not date(1999, 1, 4) <= day <= datetime.now(timezone.utc).date()
    ):
        raise SourceError("invalid_source")
    query = urlencode(
        {
            "startPeriod": day.isoformat(),
            "endPeriod": day.isoformat(),
            "format": "csvdata",
            "detail": "dataonly",
        }
    )
    url = (
        f"https://data-api.ecb.europa.eu/service/data/EXR/D.{target}.EUR.SP00.A?{query}"
    )
    if not SLOTS.acquire(timeout=3):
        raise SourceError("provider_unavailable")
    try:
        for i in range(2):
            try:
                with build_opener(NoRedirect()).open(
                    Request(
                        url,
                        headers={
                            "Accept": "text/csv",
                            "User-Agent": "Finora-historical-FX/1",
                        },
                    ),
                    timeout=6,
                ) as res:
                    return parse_ecb(res.read(MAX_BODY + 1), target, day)
            except HTTPError as e:
                if e.code in (404, 204):
                    raise SourceError("historical_rate_missing") from None
                if e.code != 429 and e.code < 500:
                    raise SourceError("provider_unavailable") from None
            except (TimeoutError, URLError, OSError):
                pass
            if not i:
                time.sleep(0.25)
        raise SourceError("provider_unavailable")
    finally:
        SLOTS.release()
