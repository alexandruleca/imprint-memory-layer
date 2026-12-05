def parse_minor(text: str, decimal_sep: str = '.', thousands_sep: str = ',') -> int:
    """Parse a bank amount such as '1,234.56' into integer cents (123456).

    ``decimal_sep`` and ``thousands_sep`` come from the bank's adapter config.
    A leading '-' makes the amount negative.
    """
    text = text.strip()
    negative = text.startswith('-')
    text = text.lstrip('-').replace(decimal_sep, '.').replace(thousands_sep, '')
    whole, _, cents = text.partition('.')
    value = int(whole or '0') * 100 + int((cents + '00')[:2])
    return -value if negative else value
