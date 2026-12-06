def is_valid_iban(text: str) -> bool:
    """Validate an IBAN (ISO 13616).

    Ignore spaces and letter case. The IBAN must be 15 to 34 characters of
    letters and digits, starting with a two-letter country code and two check
    digits. Move the first four characters to the end, replace each letter
    with two digits (A=10 ... Z=35) and the result modulo 97 must be 1.
    """
    raise NotImplementedError
