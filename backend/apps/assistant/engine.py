"""Presentation only. Financial computation and reference authorization live upstream."""
from .claim_plan import ProviderFault, choices_for, verify_plan
from .intents import BY_ID
from .provider import SyntheticAdapter, empty_usage

EXPLAIN = {
    "cash_position": "Closing cash is shown by account and native currency. Opening and introduced stock are separate from period flows.",
    "cash_flow": "Gross inflows, outflows and net movement use the selected scope. A transfer is not operating income.",
    "operating_performance": "This is the cash-basis operating result for classified, paid activity, not accrual profit. Review coverage before relying on a margin.",
    "compare_periods": "Compare the actual intervals, units and coverage shown. An unavailable change or percentage is not zero.",
    "category_analysis": "Category amounts reflect recorded classifications only. Different currencies are not ranked together.",
    "obligations": "Commitments are organization-wide, in their original currencies, at the shown economic and knowledge cutoffs. They are not cash balances.",
    "data_quality": "The report’s evidence status and recorded reasons are shown. Missing evidence is not proof of a zero amount.",
    "reconciliation": "Variance is observed closing less expected closing. A matching balance alone does not establish complete coverage.",
    "fx": "Historical posting valuations can value eligible flows, not closing stocks. Missing rates are not replaced with current quotes.",
    "banking_status": "Bank source evidence and approved ledger movements are distinct. Pending or disputed records do not by themselves establish cash.",
    "rule_suggestion": "A rule suggestion is a proposal, not a booked classification. A conflict requires separate human review.",
}
NEXT = {
    "cash_position": ("cash_flow", "reconciliation", "data_quality"),
    "cash_flow": ("operating_performance", "category_analysis", "data_quality"),
    "operating_performance": ("category_analysis", "compare_periods", "data_quality"),
    "compare_periods": ("cash_flow", "operating_performance", "data_quality"),
    "category_analysis": ("operating_performance", "rule_suggestion", "data_quality"),
    "obligations": ("cash_position", "cash_flow", "data_quality"),
    "data_quality": ("reconciliation", "fx", "rule_suggestion"),
    "reconciliation": ("data_quality", "cash_position", "banking_status"),
    "fx": ("cash_flow", "data_quality", "cash_position"),
    "banking_status": ("reconciliation", "cash_flow", "rule_suggestion"),
    "rule_suggestion": ("category_analysis", "banking_status", "data_quality"),
}
STATUS_NOTE = {
    "complete": "",
    "incomplete": " The selected evidence is incomplete; known subtotals do not certify the whole scope.",
    "unreconciled": " The selected evidence is unreconciled; inspect the reported variance and coverage.",
}
FALLBACK = " Using the local evidence answer instead of a provider result."


def render(parsed, catalog, *, mode="deterministic", provider=None):
    """Return only local language and references to the supplied turn catalog.

    Never reaches the provider for clarification, refusal or empty evidence. A
    single failed claim drops the entire proposed ordering. The complete local
    catalog remains mandatory, including unavailable facts and source limits.
    """
    if mode not in ("deterministic", "synthetic", "external"):
        mode = "deterministic"
    result = {
        "outcome": parsed.outcome, "intent": parsed.intent, "requested_mode": mode,
        "provider_mode": "deterministic", "fallback_code": None, "code": parsed.code,
        "summary": parsed.message, "blocks": [], "next_questions": list(BY_ID)[:3],
        "usage": empty_usage(),
    }
    if parsed.outcome != "answer":
        return result
    if parsed.intent not in BY_ID:
        raise ProviderFault("INVALID_EVIDENCE")
    # Invalid local evidence is a quarantined internal failure. Do not return
    # invalid fact rows, or misrepresent this as a recoverable provider error.
    choices = choices_for(catalog)
    status = catalog["status"]
    next_ids = list(NEXT[parsed.intent])
    actual = "deterministic"
    fallback = None
    order = choices
    if mode in ("external", "synthetic") and choices:
        if provider is None and mode == "synthetic":
            provider = SyntheticAdapter()
        try:
            if provider is None or getattr(provider, "mode", None) != mode:
                raise ProviderFault("EXTERNAL_DISABLED")
            plan = provider.propose(parsed, status, choices, next_ids)
            order, next_ids = verify_plan(plan, parsed.intent, status, choices, next_ids)
            actual = mode
        except ProviderFault as err:
            if err.code == "INVALID_EVIDENCE":
                raise
            fallback = err.code
        finally:
            if provider is not None and getattr(provider, "mode", None) == mode:
                # Only adapters built by the trusted runtime own these counters.
                result["usage"] = dict(provider.usage)
    summary = (EXPLAIN[parsed.intent] + STATUS_NOTE[status] if choices
               else "No applicable evidence is available in the selected scope. Review the source and scope; no zero amount is implied.")
    if fallback:
        summary += FALLBACK
    result.update(summary=summary, blocks=[{"fact_key": c.key, "template": c.template} for c in order],
                  provider_mode=actual, fallback_code=fallback, next_questions=next_ids)
    return result
