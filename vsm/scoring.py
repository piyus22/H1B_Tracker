"""Confidence adjustment: freshness, plausibility, and corroboration.

Motivation, from real data pulled on 2026-08-05. VisaGrader publishes a table
headed "Recent slot activity (last 2 days)". Of its 20 rows, 13 carried report
timestamps in the *future* -- one of them 117 days ahead. Only 7 were actually
within the claimed two days.

That is a data-integrity problem at the source, and it cannot be fixed from
here. What it can do is stop the monitor from treating a 117-day-old-or-future
row exactly like one reported four minutes ago, which is what a flat confidence
of 0.80 did.

None of this makes the data correct. It makes the *ranking* honest, so the
alerts you get at 3am are the ones most likely to be real.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import List, Optional

from .models import SlotEvent

log = logging.getLogger(__name__)

# A slot reported this far in the future is impossible; the source's clock,
# timezone handling, or data entry is wrong, so the row can't be trusted on
# timing. Small tolerance for clock skew and timezone confusion.
FUTURE_TOLERANCE_HOURS = 2.0

# (max_age_hours, multiplier). First match wins.
FRESHNESS_CURVE = [
    (0.5, 1.00),    # under 30 min: as good as it gets
    (2.0, 0.85),
    (6.0, 0.60),
    (24.0, 0.40),
    (48.0, 0.25),
    (float("inf"), 0.15),
]

IMPOSSIBLE_TIMESTAMP_MULTIPLIER = 0.35

# A consulate releasing this many slots at once is either a bulk data import or
# a batch release already gone by the time you read about it.
IMPLAUSIBLE_COUNT = 100
IMPLAUSIBLE_COUNT_MULTIPLIER = 0.7

# Independent agreement is the strongest signal available without the portal.
CORROBORATION_BONUS = 0.15
MAX_CORROBORATION = 0.30


def _now(tz_aware: bool) -> datetime:
    return datetime.now(timezone.utc) if tz_aware else datetime.now()


def age_hours(reported_at: Optional[datetime], now: Optional[datetime] = None
              ) -> Optional[float]:
    """Hours since the report. Negative means the timestamp is in the future."""
    if reported_at is None:
        return None
    ref = now or _now(reported_at.tzinfo is not None)
    # Don't let a naive/aware mismatch crash the sweep.
    if (ref.tzinfo is None) != (reported_at.tzinfo is None):
        ref = ref.replace(tzinfo=None)
        reported_at = reported_at.replace(tzinfo=None)
    return (ref - reported_at).total_seconds() / 3600.0


def freshness_multiplier(reported_at: Optional[datetime],
                         now: Optional[datetime] = None) -> float:
    """How much to trust a sighting given how old its report is."""
    age = age_hours(reported_at, now)
    if age is None:
        return 0.5                        # unknown age: neither trust nor discard
    if age < -FUTURE_TOLERANCE_HOURS:
        return IMPOSSIBLE_TIMESTAMP_MULTIPLIER
    age = max(0.0, age)
    for max_age, mult in FRESHNESS_CURVE:
        if age <= max_age:
            return mult
    return FRESHNESS_CURVE[-1][1]


def plausibility_multiplier(ev: SlotEvent, now: Optional[datetime] = None) -> float:
    """Penalise rows that don't describe a bookable appointment."""
    mult = 1.0
    if ev.count and ev.count >= IMPLAUSIBLE_COUNT:
        mult *= IMPLAUSIBLE_COUNT_MULTIPLIER
    if ev.slot_date:
        ref = (now or datetime.now()).date()
        if ev.slot_date < ref:
            mult *= 0.1                   # appointment date already passed
    return mult


def corroboration_bonus(events: List[SlotEvent]) -> dict:
    """Bonus per fingerprint when independent sources report the same slot.

    Sources are counted by family (visagrader / telegram / reddit), so two
    Telegram channels echoing one another do not count as agreement -- they
    usually *are* one another.
    """
    families = defaultdict(set)
    for ev in events:
        families[ev.fingerprint()].add(ev.source.split(":")[0])
    return {
        fp: min(MAX_CORROBORATION, (len(fams) - 1) * CORROBORATION_BONUS)
        for fp, fams in families.items()
    }


def rescore(events: List[SlotEvent], now: Optional[datetime] = None
            ) -> List[SlotEvent]:
    """Apply freshness, plausibility and corroboration. Mutates and returns."""
    bonuses = corroboration_bonus(events)
    for ev in events:
        base = ev.confidence
        f = freshness_multiplier(ev.reported_at, now)
        p = plausibility_multiplier(ev, now)
        bonus = bonuses.get(ev.fingerprint(), 0.0)
        ev.confidence = max(0.0, min(1.0, base * f * p + bonus))

        age = age_hours(ev.reported_at, now)
        if age is not None and age < -FUTURE_TOLERANCE_HOURS:
            log.debug("%s: report dated %.0fh in the future; confidence %.2f -> %.2f",
                      ev.headline(), -age, base, ev.confidence)
    return events


def explain(ev: SlotEvent, now: Optional[datetime] = None) -> str:
    """Human-readable reason for a score, for the alert body and --dry-run."""
    age = age_hours(ev.reported_at, now)
    if age is None:
        when = "report age unknown"
    elif age < -FUTURE_TOLERANCE_HOURS:
        when = f"report dated {-age:.0f}h in the FUTURE - source data suspect"
    elif age < 1:
        when = f"reported {max(0, age) * 60:.0f} min ago"
    else:
        when = f"reported {age:.0f}h ago"
    bits = [when]
    if ev.count and ev.count >= IMPLAUSIBLE_COUNT:
        bits.append(f"unusually large batch ({ev.count})")
    return "; ".join(bits)
