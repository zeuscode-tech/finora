"""Configured server-side provider factory. Disabled unless explicitly isolated."""

import os

from .contract import (
    Account,
    Adapter,
    Capabilities,
    Consent,
    Event,
    Grant,
    Hint,
    Page,
    ProviderError,
)

__all__ = [
    "Account",
    "Adapter",
    "Capabilities",
    "Consent",
    "Event",
    "Grant",
    "Hint",
    "Page",
    "ProviderError",
    "get_provider",
    "check_mode",
]


def check_mode(mode):
    active = os.environ.get("FINORA_BANK_MODE", "disabled")
    if (
        type(mode) is not str
        or active not in ("synthetic_test", "plaid_sandbox")
        or mode != active
        or os.environ.get("FINORA_BANK_ISOLATED_TEST") != "1"
        or os.environ.get("DJANGO_SETTINGS_MODULE")
        not in ("config.settings.ci", "config.settings.development")
    ):
        raise ProviderError("unavailable", "bank_integration_disabled")


def get_provider(mode: str) -> Adapter:
    check_mode(mode)
    # An installation that cannot protect a consent cannot start one.
    from .vault import _ring

    _ring()
    if mode == "synthetic_test":
        from .synthetic import Synthetic

        return Synthetic()
    from .plaid import PlaidSandbox

    return PlaidSandbox()
