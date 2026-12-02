"""Deterministic parsing of money and dates. Pure stdlib, no I/O.

The model transcribes text exactly as printed; this module turns that text into typed
values. Keeping it separate means a parse failure is a *validation issue* a human can fix,
not a crashed extraction.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


class ParseError(ValueError):
    pass


_NEG = re.compile(r"^[^\d]*[-\u2212]|-\s*$|^\s*\(|\)\s*$")


def parse_money(text: str) -> Decimal:
    """Parse '$1,234.50', '1.234,50 €', '(1,200.00)', '₹1,23,456.00' into a Decimal.

    Rule for a single separator type: exactly three digits after it => thousands separator
    ('1,234' -> 1234); otherwise it is the decimal point ('12,5' -> 12.5). When both appear,
    whichever comes last is the decimal point.
    """
    if text is None:
        raise ParseError("no value")
    negative = bool(_NEG.search(text))
    t = re.sub(r"[^\d.,]", "", text)
    if not re.search(r"\d", t):
        raise ParseError(f"no digits in {text!r}")

    last_dot, last_comma = t.rfind("."), t.rfind(",")
    decimal_sep: str | None
    if last_dot != -1 and last_comma != -1:
        decimal_sep = "." if last_dot > last_comma else ","
    elif last_dot != -1 or last_comma != -1:
        sep = "." if last_dot != -1 else ","
        digits_after = len(t) - t.rfind(sep) - 1
        decimal_sep = None if (t.count(sep) > 1 or digits_after == 3) else sep
    else:
        decimal_sep = None

    if decimal_sep:
        whole, frac = t.rsplit(decimal_sep, 1)
        num = f"{re.sub(r'[.,]', '', whole) or '0'}.{frac or '0'}"
    else:
        num = re.sub(r"[.,]", "", t)
    try:
        value = Decimal(num)
    except InvalidOperation as e:
        raise ParseError(f"cannot parse {text!r}") from e
    return -value if negative else value


_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_NUMERIC = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2}|\d{4})$")
_ORDINAL = re.compile(r"(?<=\d)(st|nd|rd|th)\b", re.IGNORECASE)
_TEXT_FORMATS = (
    "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
    "%d-%b-%Y", "%d-%B-%Y", "%d %b, %Y",
)  # fmt: skip


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(text: str, order: str = "DMY") -> tuple[date, bool]:
    """Return (date, ambiguous). `ambiguous` is True for e.g. 03/04/2024, where DMY and MDY
    give different valid dates; the caller should send those to a human."""
    t = " ".join(text.strip().split())
    if m := _ISO.match(t):
        d = _mk(int(m[1]), int(m[2]), int(m[3]))
        if d:
            return d, False
        raise ParseError(f"invalid date {text!r}")
    if m := _NUMERIC.match(t):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        y = y + 2000 if y < 100 else y
        first, second = (a, b) if order == "DMY" else (b, a)  # (day, month)
        d = _mk(y, second, first)
        if d is None:  # impossible in the configured order, try the other
            d = _mk(y, first, second)
            if d is None:
                raise ParseError(f"invalid date {text!r}")
            return d, False
        return d, a <= 12 and b <= 12 and a != b
    cleaned = _ORDINAL.sub("", t).replace("Sept", "Sep")
    for fmt in _TEXT_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date(), False
        except ValueError:
            continue
    raise ParseError(f"unrecognised date {text!r}")
