# Contributing

- Money is always an `int` of minor units (cents). Never use `float` for amounts.
- Dates are ISO `YYYY-MM-DD` strings in this pilot copy.
- Keep functions pure; no network or database access in `ledgerline/`.
- Every change keeps the tests in `tests/` passing.
