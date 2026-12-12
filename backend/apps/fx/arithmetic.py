"""Historical valuations. Inputs are directed (target per source). No implicit rounding."""

import re
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from apps.accounts.money import MAX_AMOUNT

RATE = re.compile(r"[0-9]{1,16}(?:\.[0-9]{1,14})?\Z", re.ASCII)
POLICY = "dated-flow-half-even-largest-remainder-v1"


def read_rate(raw):
    if not isinstance(raw, str) or not RATE.fullmatch(raw) or Decimal(raw) <= 0:
        raise ValueError(
            "Use a positive plain decimal string (16 integer, 14 fractional digits maximum)."
        )
    return Decimal(raw)


def reciprocal(rate):
    with localcontext() as ctx:
        ctx.prec = 90
        candidate = (Decimal(1) / rate).quantize(
            Decimal("1e-14"), rounding=ROUND_HALF_EVEN
        )
        if candidate * rate != 1 or candidate > Decimal(
            "9999999999999999.99999999999999"
        ):
            raise ValueError("No exact reciprocal at the approved 14-place precision.")
        return candidate


def converted(amount, rate, units):
    with localcontext() as ctx:
        ctx.prec = 90
        value = (amount * rate).quantize(
            Decimal(1).scaleb(-units), rounding=ROUND_HALF_EVEN
        )
        if abs(value) > MAX_AMOUNT:
            raise ValueError(
                "Converted amount exceeds the single-posting storage range."
            )
        return value if value else Decimal(0)


def distribute(parts, rate, total, units):
    """parts: (unique component number, same-sign Decimal). Stable tie-break independent of row order."""
    with localcontext() as ctx:
        ctx.prec = 90
        factor = Decimal(10) ** units
        scaled = [(n, abs(amount) * rate * factor) for n, amount in parts]
        floors = {
            n: int(num.to_integral_value(rounding=ROUND_DOWN)) for n, num in scaled
        }
        left = int(abs(total) * factor) - sum(floors.values())
        if not 0 <= left <= len(parts):
            raise ValueError("Allocation does not match frozen total.")
        for n, _ in sorted(
            scaled, key=lambda item: (-(item[1] - floors[item[0]]), item[0])
        )[:left]:
            floors[n] += 1
        sign = -1 if total < 0 else 1
        return {n: Decimal(v * sign) / factor for n, v in floors.items()}
