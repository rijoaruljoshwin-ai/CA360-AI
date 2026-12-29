"""Tax period validation for the authenticated pilot."""

import re

from fastapi import HTTPException

MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]


def financial_year(period: str) -> str:
    value = period.strip().lower()
    numeric = re.fullmatch(r"([1-9][0-9]{3})-(0[1-9]|1[0-2])", value)
    if numeric:
        year, month = map(int, numeric.groups())
    else:
        named = re.fullmatch(r"([a-z]+) ([1-9][0-9]{3})", value)
        month = next(
            (i for i, m in enumerate(MONTHS, 1) if named and named[1] in (m, m[:3])),
            None,
        )
        if not month:
            raise HTTPException(
                400, "Choose a valid tax month, for example 2026-11 or Nov 2026."
            )
        year = int(named[2])
    start = year - int(month < 4)
    return f"{start}-{(start + 1) % 100:02d}"
