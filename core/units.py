"""Units. Money is integer cents. Hours are integer quarter-hours ("q"; 8h = 32q).
Rates are integer cents per hour and always a whole-dollar multiple, so
amount = hours_q * rate / 4 is an exact number of cents."""
from __future__ import annotations


def amount_for(hours_q: int, rate: int) -> int:
    num = hours_q * rate
    if num % 4:
        raise ValueError("rate %d is not a whole-dollar rate" % rate)
    return num // 4


def usd(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    if cents % 100 == 0:
        return "%s$%s" % (sign, format(cents // 100, ","))
    return "%s$%s.%02d" % (sign, format(cents // 100, ","), cents % 100)


def usd2(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return "%s$%s.%02d" % (sign, format(cents // 100, ","), cents % 100)


def hrs(hours_q: int) -> str:
    whole, frac = divmod(hours_q, 4)
    return "%d%s" % (whole, {0: "", 1: ".25", 2: ".5", 3: ".75"}[frac])


def pct(bp: int) -> str:
    return ("%d%%" % (bp // 100)) if bp % 100 == 0 else ("%.2f%%" % (bp / 100.0))
