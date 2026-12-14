"""Deterministic air-date parsing from titles and descriptions."""

import re
from datetime import date

MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
         ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
         ("oct", "october"), ("nov", "november"), ("dec", "december")]
    )
    for m in names
}
# MTV Europe kept the Dial MTV name past 1993 (uploads show 1994-1995 editions).
FIRST_YEAR, LAST_YEAR = 1986, 1996
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))


def _year(y: str) -> int:
    v = int(y)
    return v + 1900 if v < 100 else v


def _valid(y: int, m: int, d: int | None) -> bool:
    if not FIRST_YEAR <= y <= LAST_YEAR:
        return False
    try:
        date(y, m, d or 1)
    except ValueError:
        return False
    return True


def parse_date(text: str) -> str | None:
    """Return YYYY-MM-DD, YYYY-MM or YYYY for the most specific in-range date in text."""
    t = text.lower()
    patterns = [
        # June 12, 1990 / June 12th 1990
        (rf"\b({_MON})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+'?(\d{{2,4}})\b", lambda g: (_year(g[2]), MONTHS[g[0]], int(g[1]))),
        # 12 June 1990
        (rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MON})\.?,?\s+'?(\d{{2,4}})\b", lambda g: (_year(g[2]), MONTHS[g[1]], int(g[0]))),
        # 1990-06-12
        (r"\b(19\d\d)[-./](\d{1,2})[-./](\d{1,2})\b", lambda g: (int(g[0]), int(g[1]), int(g[2]))),
        # 6/12/90 or 6-12-1990 (US order; Dial MTV US is the larger archive)
        (r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|19\d\d)\b", lambda g: (_year(g[2]), int(g[0]), int(g[1]))),
    ]
    for pattern, build in patterns:
        for match in re.finditer(pattern, t):
            y, m, d = build(match.groups())
            if _valid(y, m, d):
                return f"{y:04d}-{m:02d}-{d:02d}"
    for match in re.finditer(rf"\b({_MON})\.?,?\s+'?(\d{{2,4}})\b", t):
        y, m = _year(match.group(2)), MONTHS[match.group(1)]
        if _valid(y, m, None):
            return f"{y:04d}-{m:02d}"
    for match in re.finditer(r"\b(19\d\d)\b", t):
        if FIRST_YEAR <= int(match.group(1)) <= LAST_YEAR:
            return match.group(1)
    return None


def is_full_date(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))
