"""Timezone helpers: every raw timestamp is stored as a UTC instant (TIMESTAMPTZ).

Sources report hour-starting wall-clock times under different conventions:

* ``"eastern"``  — local Eastern time with DST (the Gridwatch page).
* ``"est_fixed"`` — Eastern *Standard* Time all year, no DST (IESO reports).

Both were verified against each other: live Gridwatch readings equal the matching IESO
hour exactly in winter and in summer only under these two rules. (ontario-grid-data's
scraper assumed Gridwatch was fixed EST, so its summer timestamps are an hour late.)

``to_utc_iso`` applies the source's rule and emits ISO 8601 with a ``+00:00``
offset, so the loaded TIMESTAMPTZ value never depends on a session timezone and
the repeated fall-back hour keeps two distinct keys.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/Toronto")
EST = dt.timezone(dt.timedelta(hours=-5), "EST")
UTC = dt.timezone.utc


def _eastern_to_utc(naive: dt.datetime, now: dt.datetime) -> dt.datetime:
    first = naive.replace(tzinfo=EASTERN, fold=0).astimezone(UTC)
    second = naive.replace(tzinfo=EASTERN, fold=1).astimezone(UTC)
    if first == second:                      # not a repeated (fall-back) hour
        return first
    # Ambiguous hour: the live reading is the candidate closest to now, never future.
    candidates = [c for c in (first, second) if c <= now] or [first]
    return max(candidates)


def to_utc_iso(naive: dt.datetime, rule: str = "eastern",
               now: dt.datetime | None = None) -> str:
    """Naive wall-clock datetime → UTC ISO 8601 string, using the source's ``rule``.

    ``now`` (UTC) only matters for ambiguous fall-back hours under ``"eastern"``.
    """
    if rule == "est_fixed":
        utc = naive.replace(tzinfo=EST).astimezone(UTC)
    elif rule == "eastern":
        utc = _eastern_to_utc(naive, now or dt.datetime.now(UTC))
    else:
        raise ValueError(f"Unknown timezone rule: {rule!r}")
    return utc.isoformat()
