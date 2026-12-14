"""Cash-basis policy v1. Inputs are complete signed allocations, not labels by sign."""

from collections import defaultdict
from decimal import Decimal

from apps.accounts.money import amount_string, round_for_reporting

ZERO = Decimal(0)
NATURES = ("operating", "financing", "investing", "nonoperating", "transfer", "unresolved")


def classify(part, *, transfer, refund, processor, reversal):
    """Return (nature, issues). Never infer revenue, payout or a refund from its sign."""
    kind = part.kind
    if reversal:
        return "unresolved", {"COMPENSATION_UNRESOLVED", "UNCLASSIFIED"}
    if kind == "unclassified":
        # Processor cash requires an explicit disposition. An unknown bank
        # receipt is NOT itself evidence of a processor or payout.
        return "unresolved", {"UNCLASSIFIED"} | ({"PAYOUT_UNRESOLVED"} if processor else set())
    if kind == "transfer":
        if transfer:
            return "transfer", set()
        return "unresolved", {"TRANSFER_UNMATCHED"} | ({"PAYOUT_UNRESOLVED"} if processor else set())
    if kind in ("refund_revenue", "refund_expense"):
        expected = "customer" if kind == "refund_revenue" else "supplier"
        if not refund or refund.kind != expected:
            return "unresolved", {"REFUND_UNRESOLVED"}
        return "operating", set()
    if kind == "loan_principal" and not part.loan_id:
        return "unresolved", {"LOAN_UNRESOLVED"}
    if kind in ("loan_principal", "owner_equity"):
        return "financing", set()
    if kind == "nonoperating_cash":
        return "nonoperating", set()
    if kind == "asset_purchase" and part.amount < 0:
        return "investing", set()
    if (kind == "operating_revenue" and part.amount > 0) or (
        kind == "operating_expense" and part.amount < 0
    ):
        return "operating", set()
    return "unresolved", {"UNSUPPORTED_CLASSIFICATION"}


class Flows:
    """Accumulate in one currency only. Never fold a stock into period flows."""

    def __init__(self, units):
        self.units = units
        self.received = self.paid = self.external_in = self.external_out = ZERO
        self.revenue = self.expense = self.internal = ZERO
        self.natures = defaultdict(Decimal)
        self.known_count = self.missing_count = self.resolved_count = 0

    def posting(self, amount):
        if amount is None:
            self.missing_count += 1
            return
        self.known_count += 1
        if amount > 0:
            self.received += amount
        else:
            self.paid -= amount

    def component(self, kind, nature, amount, *, internal):
        if amount is None:
            return
        self.natures[nature] += amount
        if nature == "unresolved":
            return
        self.resolved_count += 1
        if nature == "transfer" and internal:
            self.internal += amount
        else:
            if amount > 0:
                self.external_in += amount
            else:
                self.external_out -= amount
        if nature == "operating":
            if kind in ("operating_revenue", "refund_revenue"):
                self.revenue += amount
            else:
                self.expense -= amount

    def summary(self, complete):
        net = self.received - self.paid
        external = self.external_in - self.external_out
        surplus = self.revenue - self.expense
        if (
            net != sum(self.natures.values(), ZERO)
            or net != external + self.internal + self.natures["unresolved"]
            or surplus != self.natures["operating"]
        ):
            raise ValueError("Flow components do not conserve signed postings.")
        valued = self.known_count > 0 or self.missing_count == 0
        resolved = self.resolved_count > 0 or not (self.known_count or self.missing_count)

        def money(value, available=valued):
            return amount_string(value, self.units) if available else None

        margin = None
        if complete and resolved and self.revenue > 0:
            margin = amount_string(round_for_reporting(surplus * 100 / self.revenue, 2), 2)
        return {
            "known_count": self.known_count,
            "missing_count": self.missing_count,
            "inflows": money(self.received),
            "outflows": money(self.paid),
            "net": money(net),
            "internal_net": money(self.internal),
            "external_known": {
                "inflows": money(self.external_in, resolved),
                "outflows": money(self.external_out, resolved),
                "net": money(external, resolved),
            },
            "nature": {key: money(self.natures[key]) for key in NATURES},
            "operating_known": {
                "revenue": money(self.revenue, resolved),
                "expense": money(self.expense, resolved),
                "surplus": money(surplus, resolved),
                "margin_percent": margin,
                "complete": complete,
            },
        }
