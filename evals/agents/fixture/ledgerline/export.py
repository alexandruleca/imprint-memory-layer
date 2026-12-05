from .model import Line


def export_csv(lines: list[Line]) -> str:
    """Render reconciled lines as the accounting export file's text."""
    raise NotImplementedError
