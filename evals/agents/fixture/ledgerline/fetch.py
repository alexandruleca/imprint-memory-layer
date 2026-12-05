def backoff_delays() -> list[float]:
    """The delays in seconds before each retry of a failed bank API call,
    one value per retry (so the number of attempts minus one), following
    the team's retry policy for bank fetchers."""
    raise NotImplementedError
