# 33 — Monetary foundation

Input is a plain JSON **string**, not a JSON number. A sign (minus only), 1–16 ASCII integer digits and an optional decimal point followed by 1–8 digits are permitted. Leading zeroes count toward the limit. Reject commas, whitespace, exponent notation, extra fractional zeroes, empty values, hexadecimal, NaN and infinities. Normalize negative zero to zero. The account currency must exist and be enabled; require at most the currency’s minor-unit exponent. The physical magnitude limit is 9,999,999,999,999,999.99999999. A USD value tops out at 9,999,999,999,999,999.99, not a rounded value from a higher precision.

| Inputs | Result |
|---|---|
| USD `"1"`, `"0.10"` | `"1.00"`, `"0.10"` |
| USD `"1.230"` | Rejected; input is never rounded |
| JPY `"40"`, `"40.0"` | `"40"`; second input rejected |
| KWD `"0.007"` | `"0.007"` |
| `"1e3"`, `1.5` as JSON number | Both rejected |
| Negative cash; negative bank/processor | Rejected for cash, allowed for bank/processor; zero accepted everywhere |

[Module](../backend/apps/accounts/money.py): `parse_amount` checks the original string **before** casting to Decimal or the database; `amount_string` verifies exactness before returning fixed minor-unit strings; `add_native` accepts two (currency, finite Decimal) pairs with matching currencies, using sufficient local decimal precision. `round_for_reporting` is a separate explicit ROUND_HALF_EVEN helper for future approved arithmetic; it is not an input sanitizer. There are no Python float conversions or JavaScript Number-based financial computations. Browser formatting groups the integer with BigInt and leaves its fractional text intact. Summed opening stocks can exceed an individual row’s magnitude; the API aggregate schema intentionally permits longer integer strings.

## ISO reference and safe setup
The [SIX ISO 4217 Maintenance Agency list](https://www.six-group.com/dam/download/financial-information/data-center/iso-currrency/lists/list-one.xml) used for this edition declares publication 2026-09-17; SHA-256 `33139b438657d1cee116ba737807ea71d19d6de4b90f799a09c56f0cc6a1b0ff`. The vetted [local catalog](../backend/apps/fx/reference.py) is deterministic, not a runtime network dependency.

- 0: JPY.
- 2: AED, AUD, CAD, CHF, CNY, EUR, GBP, KGS, KZT, RUB, USD.
- 3: KWD.

After migrations run `python manage.py seed_currencies`. The transaction inserts missing rows and checks existing exponents without re-enabling currencies or overwriting names. Conflicting exponents abort the entire seed; investigate and migrate deliberately. PostgreSQL blocks exponent changes for an in-use currency. No exchange-rate or cash-rounding provider is configured.

## Storage and boundary
Each account has a single native currency. Stocks are PostgreSQL NUMERIC(24,8), never float. Composite keys tie stock evidence to the matching tenant, currency and, for openings, opening date. Public input must pass the service before PostgreSQL's normal numeric typmod cast; importing numbers already rounded by an upstream float cannot recover the original value. Report no implicit conversion, no cross-currency sum, and no consolidated stock. An observed balance and an opening balance may disagree without implying income, expense or reconciliation.

## Retry record maintenance
Run `python manage.py prune_financial_receipts` periodically to remove expired replay responses in bounded batches. These are not financial records; accounts, opening stocks, evidence and audit remain intact. A scheduler or production deployment is not configured by this stage.
