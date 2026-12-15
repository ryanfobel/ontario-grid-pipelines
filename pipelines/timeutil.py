"""Timezone helpers: all source timestamps are Eastern-local hour-starting.

Live sources emit ISO 8601 strings *with* a UTC offset so the loaded
TIMESTAMPTZ value is independent of the session timezone. Historical tables
store the naive Eastern wall clock (TIMESTAMP); staging models localize it with
``at time zone 'America/Toronto'``.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/Toronto")


def eastern_iso(naive: dt.datetime) -> str:
    """Attach America/Toronto to a naive wall-clock datetime → ISO 8601 with offset.

    Ambiguous fall-back hours resolve to the first (EDT) occurrence.
    """
    return naive.replace(tzinfo=EASTERN, fold=0).isoformat()
