from .model import Line


def monthly_total(lines: list[Line], month: str) -> int:
    """Sum of the amounts of the lines dated in ``month`` ('YYYY-MM')."""
    raise NotImplementedError
