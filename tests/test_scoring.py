"""Confidence scoring tests, anchored on the real data anomaly.

On 2026-08-05 VisaGrader's "Recent slot activity (last 2 days)" table contained
20 rows, 13 of which carried report timestamps in the future -- one 117 days
ahead. These tests pin the behaviour that keeps such rows from being alerted
with the same confidence as a genuinely fresh sighting.
"""
from datetime import date, datetime, timedelta

import pytest

from vsm import scoring
from vsm.models import SlotEvent

NOW = datetime(2026, 8, 5, 22, 0)


def ev(reported_at=NOW, conf=0.8, count=1, slot_date=date(2026, 9, 12),
       source="visagrader"):
    return SlotEvent(source=source, consulate="Hyderabad", visa_type="H-1B",
                     appt_kind="interview", slot_date=slot_date, count=count,
                     reported_at=reported_at, confidence=conf)


# ------------------------------------------------------------------- freshness

@pytest.mark.parametrize("minutes,expected", [
    (5, 1.00), (25, 1.00), (90, 0.85), (5 * 60, 0.60),
    (20 * 60, 0.40), (40 * 60, 0.25), (100 * 60, 0.15),
])
def test_freshness_decays_with_age(minutes, expected):
    r = NOW - timedelta(minutes=minutes)
    assert scoring.freshness_multiplier(r, NOW) == expected


def test_freshness_is_monotonic():
    ages = [0, 10, 60, 180, 600, 1500, 4000, 10000]
    mults = [scoring.freshness_multiplier(NOW - timedelta(minutes=m), NOW) for m in ages]
    assert mults == sorted(mults, reverse=True)


def test_future_timestamps_are_heavily_penalised():
    """The actual bug: 13/20 real rows were future-dated."""
    r = NOW + timedelta(days=117)      # the worst real row
    assert scoring.freshness_multiplier(r, NOW) == 0.35


def test_small_clock_skew_is_tolerated():
    # A 30-minute future timestamp is timezone/clock noise, not corrupt data.
    assert scoring.freshness_multiplier(NOW + timedelta(minutes=30), NOW) == 1.00


def test_unknown_report_time_is_neither_trusted_nor_discarded():
    assert scoring.freshness_multiplier(None, NOW) == 0.5


def test_naive_aware_mismatch_does_not_crash():
    from datetime import timezone
    aware = NOW.replace(tzinfo=timezone.utc)
    assert scoring.freshness_multiplier(aware, NOW) is not None
    assert scoring.age_hours(aware, NOW) is not None


# ---------------------------------------------------------------- plausibility

def test_huge_batch_is_discounted():
    """The real Chennai row claimed 199 slots at once."""
    assert scoring.plausibility_multiplier(ev(count=199), NOW) == 0.7
    assert scoring.plausibility_multiplier(ev(count=5), NOW) == 1.0


def test_past_appointment_date_is_almost_worthless():
    past = ev(slot_date=date(2026, 7, 1))
    assert scoring.plausibility_multiplier(past, NOW) == pytest.approx(0.1)


# --------------------------------------------------------------- corroboration

def test_independent_sources_agreeing_raises_confidence():
    a = ev(source="visagrader", conf=0.5)
    b = ev(source="telegram:chan", conf=0.5)
    scoring.rescore([a, b], NOW)
    assert a.confidence > 0.5 * 1.0   # got the corroboration bonus


def test_two_telegram_channels_are_not_independent():
    """Channels echo each other constantly; that isn't corroboration."""
    a = ev(source="telegram:one")
    b = ev(source="telegram:two")
    bonus = scoring.corroboration_bonus([a, b])
    assert bonus[a.fingerprint()] == 0.0


def test_corroboration_bonus_is_capped():
    evs = [ev(source=s) for s in ("visagrader", "telegram:a", "reddit:h1b")]
    bonus = scoring.corroboration_bonus(evs)
    assert max(bonus.values()) <= scoring.MAX_CORROBORATION


# --------------------------------------------------------------------- rescore

def test_rescore_ranks_fresh_above_future_dated():
    fresh = ev(reported_at=NOW - timedelta(minutes=10))
    future = ev(reported_at=NOW + timedelta(days=117),
                slot_date=date(2026, 9, 13))
    scoring.rescore([fresh, future], NOW)
    assert fresh.confidence > future.confidence
    assert fresh.confidence >= 0.75
    assert future.confidence <= 0.30


def test_future_dated_row_drops_below_default_threshold():
    """With min_confidence 0.35, the bad rows should stop alerting."""
    bad = ev(reported_at=NOW + timedelta(days=117))
    scoring.rescore([bad], NOW)
    assert bad.confidence < 0.35


def test_confidence_stays_in_range():
    for r in (NOW, NOW + timedelta(days=200), NOW - timedelta(days=200), None):
        e = ev(reported_at=r, conf=1.0)
        scoring.rescore([e], NOW)
        assert 0.0 <= e.confidence <= 1.0


def test_rescore_on_empty_list_is_safe():
    assert scoring.rescore([], NOW) == []


def test_explain_is_human_readable():
    assert "min ago" in scoring.explain(ev(reported_at=NOW - timedelta(minutes=8)), NOW)
    assert "FUTURE" in scoring.explain(ev(reported_at=NOW + timedelta(days=10)), NOW)
    assert "large batch" in scoring.explain(ev(count=199), NOW)


# ------------------------------------------------- the real table, end to end

REAL_ROWS = [   # (reported_at, is_future) exactly as published 2026-08-05
    (datetime(2026, 11, 30, 13, 19), True),
    (datetime(2026, 10, 14, 5, 22), True),
    (datetime(2026, 10, 1, 18, 7), True),
    (datetime(2026, 9, 24, 20, 11), True),
    (datetime(2026, 9, 19, 8, 36), True),
    (datetime(2026, 8, 31, 10, 56), True),
    (datetime(2026, 8, 20, 14, 17), True),
    (datetime(2026, 8, 20, 7, 30), True),
    (datetime(2026, 8, 8, 5, 0), True),
    (datetime(2026, 8, 6, 5, 15), True),
    (datetime(2026, 8, 5, 20, 3), False),
    (datetime(2026, 8, 5, 5, 24), False),
    (datetime(2026, 8, 4, 16, 46), False),
    (datetime(2026, 8, 4, 6, 21), False),
]


def test_real_table_future_rows_are_all_suppressed():
    evs = [ev(reported_at=r) for r, _ in REAL_ROWS]
    scoring.rescore(evs, NOW)
    for e, (r, is_future) in zip(evs, REAL_ROWS):
        if is_future:
            assert e.confidence < 0.35, f"{r} should be suppressed"
        else:
            assert e.confidence >= 0.10, f"{r} should survive"


def test_real_table_ordering_puts_freshest_first():
    evs = [ev(reported_at=r, slot_date=date(2026, 9, 1) + timedelta(days=i))
           for i, (r, _) in enumerate(REAL_ROWS)]
    scoring.rescore(evs, NOW)
    top = max(evs, key=lambda e: e.confidence)
    assert top.reported_at == datetime(2026, 8, 5, 20, 3)   # the 2h-old row
