"""Optional, explicit, unattended Sandbox-only smoke. Not a Link UI or live-bank certificate.

Run in backend/ with the documented two secret-file mounts and a disposable keyring.
No provider token, Item, cursor, raw response, or request id is printed.
"""

import os

from . import ProviderError, get_provider
from .plaid import _token


def main():
    if os.environ.get("FINORA_PLAID_SMOKE") != "1":
        print("NOT RUN: optional Plaid Sandbox smoke not enabled")
        return 2
    grant = None
    result = "FAIL"
    try:
        adapter = get_provider("plaid_sandbox")
        # Official Sandbox-only shortcut; not exposed in the browser API, not equivalent to Link.
        response = adapter._http.post(
            "/sandbox/public_token/create",
            {"institution_id": "ins_109508", "initial_products": ["transactions"]},
        )
        grant = adapter.exchange_verified(
            _token(response.get("public_token"), "public")
        )
        accounts = adapter.list_accounts(grant.access_token)
        if not accounts:
            raise ProviderError("invalid", "no_sandbox_accounts")
        page = adapter.fetch_changes(grant.access_token, None)
        pages = 1
        while page.has_more and pages < 10:
            page = adapter.fetch_changes(grant.access_token, page.next_cursor)
            pages += 1
        if page.has_more:
            raise ProviderError("unsupported", "sandbox_smoke_page_limit")
        result = f"PASS: synthetic Sandbox item; /accounts/get and /transactions/sync ({pages} pages); Link callback NOT RUN"
    except ProviderError as exc:
        if exc.code == "sandbox_credentials_unavailable":
            print("NOT RUN: Plaid Sandbox credentials unavailable")
            return 2
        result = "FAIL: " + exc.code
    finally:
        if grant is not None:
            try:
                adapter.revoke(grant.access_token)
                result += "; /item/remove confirmed"
            except ProviderError as exc:
                result = "FAIL: Sandbox cleanup not confirmed: " + exc.code
    print(result)
    return 0 if result.startswith("PASS:") else 1


if __name__ == "__main__":
    raise SystemExit(main())
