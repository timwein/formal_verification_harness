"""Date helpers. Dates are ISO strings ("YYYY-MM-DD"); periods are months ("YYYY-MM")."""
from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Iterator, List


def d(s: str) -> date:
    return date.fromisoformat(s)


def iso(dt: date) -> str:
    return dt.isoformat()


def ordinal(s: str) -> int:
    """Day number used inside Z3 formulas (proleptic Gregorian ordinal)."""
    return d(s).toordinal()


def from_ordinal(n: int) -> str:
    return date.fromordinal(n).isoformat()


def month_of(s: str) -> str:
    return s[:7]


def month_index(s: str) -> int:
    """Integer index of a month; accepts "YYYY-MM" or a full date."""
    return int(s[:4]) * 12 + int(s[5:7]) - 1


def month_from_index(i: int) -> str:
    return "%04d-%02d" % (i // 12, i % 12 + 1)


def month_start(month: str) -> str:
    return month[:7] + "-01"


def month_end(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return "%04d-%02d-%02d" % (y, m, calendar.monthrange(y, m)[1])


def add_months(month: str, n: int) -> str:
    return month_from_index(month_index(month) + n)


def months_between(first: str, last: str) -> List[str]:
    """Inclusive list of months from first to last (each "YYYY-MM" or a date)."""
    a, b = month_index(first), month_index(last)
    return [month_from_index(i) for i in range(a, b + 1)]


def add_days(s: str, n: int) -> str:
    return iso(d(s) + timedelta(days=n))


def days_between(a: str, b: str) -> int:
    return (d(b) - d(a)).days


def daterange(a: str, b: str) -> Iterator[str]:
    """Inclusive range of ISO dates."""
    cur, end = d(a), d(b)
    while cur <= end:
        yield iso(cur)
        cur += timedelta(days=1)


def monday_of(s: str) -> str:
    dt = d(s)
    return iso(dt - timedelta(days=dt.weekday()))


def weekday(s: str) -> int:
    """0 = Monday ... 6 = Sunday."""
    return d(s).weekday()


def long_date(s: str) -> str:
    dt = d(s)
    return "%s %d, %d" % (calendar.month_name[dt.month], dt.day, dt.year)


def month_label(month: str) -> str:
    return "%s %s" % (calendar.month_name[int(month[5:7])], month[:4])
