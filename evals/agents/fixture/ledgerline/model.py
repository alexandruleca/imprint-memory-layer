from dataclasses import dataclass


@dataclass(frozen=True)
class Line:
    """One reconciled statement line."""
    date: str          # YYYY-MM-DD
    reference: str     # bank end-to-end reference or invoice number
    amount_minor: int  # signed amount in cents
