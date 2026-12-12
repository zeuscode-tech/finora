"""Finite native-currency stocks: parse user input without rounding; round reports separately."""

import re
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

INPUT = re.compile(r"-?[0-9]{1,16}(?:\.[0-9]{1,8})?\Z", re.ASCII)
MAX_AMOUNT = Decimal("9999999999999999.99999999")


def parse_amount(raw, units, *, allow_negative=True, allow_zero=True):
    """Accept JSON strings only. Reject exponent, whitespace and excess *input* digits."""
    if not isinstance(raw, str) or not INPUT.fullmatch(raw):
        raise ValueError("Use a plain decimal string with at most 16 integer digits.")
    if not 0 <= units <= 8 or len(raw.partition(".")[2]) > units:
        raise ValueError(f"Currency accepts at most {units} decimal places.")
    amount = Decimal(raw)
    if (
        abs(amount) > MAX_AMOUNT
        or (amount < 0 and not allow_negative)
        or (not amount and not allow_zero)
    ):
        raise ValueError("Amount outside the permitted range.")
    return amount if amount else Decimal(0)


def amount_string(amount, units):
    """Serialize exact native or aggregate amounts; never hide fractional loss."""
    if not isinstance(amount, Decimal) or not amount.is_finite():
        raise ValueError("Expected a finite Decimal.")
    value = format(amount if amount else Decimal(0), f".{units}f")
    if Decimal(value) != amount:
        raise ValueError("Amount incompatible with currency precision.")
    return value


def add_native(left, right):
    """Pairs are (currency code, Decimal). Require exact addition and matching currencies."""
    lc, la = left
    rc, ra = right
    if lc != rc or not all(isinstance(a, Decimal) and a.is_finite() for a in (la, ra)):
        raise ValueError("Expected finite Decimals in one currency.")
    with localcontext() as ctx:
        ctx.prec = max(
            32,
            max(la.adjusted(), ra.adjusted())
            - min(la.as_tuple().exponent, ra.as_tuple().exponent)
            + 3,
        )
        return lc, la + ra


def round_for_reporting(amount, units):
    """Reporting only. Not called on input or to invent a ledger/FX value."""
    if not isinstance(amount, Decimal) or not amount.is_finite() or not 0 <= units <= 8:
        raise ValueError("Expected a finite Decimal and supported precision.")
    with localcontext() as ctx:
        ctx.prec = max(32, amount.adjusted() + units + 3)
        return amount.quantize(Decimal(1).scaleb(-units), rounding=ROUND_HALF_EVEN)
