"""Health tracking: the monitor must tell you when it has gone blind.

Silence from a slot monitor is ambiguous -- it means either "no slots" or
"I'm broken". These tests pin the behaviour that disambiguates it.
"""
from datetime import date, datetime, timedelta

import pytest

from vsm import health as health_mod
from vsm.models import SlotEvent

NOW = datetime(2026, 8, 5, 22, 0)


def ev(source="visagrader", reported_at=NOW, slot_date=date(2026, 9, 12)):
    return SlotEvent(source=source, consulate="Hyderabad", visa_type="H-1B",
                     appt_kind="interview", slot_date=slot_date, count=1,
                     reported_at=reported_at, confidence=0.8)


def tracker(tmp_path):
    return health_mod.HealthTracker(str(tmp_path / "h.json"))


def test_healthy_source_produces_no_warning(tmp_path):
    t = tracker(tmp_path)
    assert t.observe([ev()], ["visagrader"], NOW) == []


def test_dead_source_warns_after_threshold(tmp_path):
    t = tracker(tmp_path)
    warns = []
    for _ in range(health_mod.DEAD_AFTER_EMPTY_SWEEPS):
        warns += t.observe([], ["visagrader"], NOW)
    assert len(warns) == 1
    assert "returned nothing" in warns[0]
    assert "visagrader" in warns[0]


def test_no_warning_before_threshold(tmp_path):
    t = tracker(tmp_path)
    for _ in range(health_mod.DEAD_AFTER_EMPTY_SWEEPS - 1):
        assert t.observe([], ["visagrader"], NOW) == []


def test_streak_resets_when_data_returns(tmp_path):
    t = tracker(tmp_path)
    for _ in range(health_mod.DEAD_AFTER_EMPTY_SWEEPS - 1):
        t.observe([], ["visagrader"], NOW)
    t.observe([ev()], ["visagrader"], NOW)          # recovered
    assert t.observe([], ["visagrader"], NOW) == []  # streak restarted


def test_systematic_future_timestamps_warn(tmp_path):
    """The real 2026-08-05 condition: 13 of 20 rows dated in the future."""
    t = tracker(tmp_path)
    rows = ([ev(reported_at=NOW + timedelta(days=30)) for _ in range(13)] +
            [ev(reported_at=NOW - timedelta(hours=2)) for _ in range(7)])
    warns = t.observe(rows, ["visagrader"], NOW)
    assert len(warns) == 1
    assert "dated in the future" in warns[0]
    assert "does NOT mean 'no slots'" in warns[0]


def test_a_little_timestamp_noise_does_not_warn(tmp_path):
    t = tracker(tmp_path)
    rows = ([ev(reported_at=NOW + timedelta(days=30))] +
            [ev(reported_at=NOW - timedelta(hours=2)) for _ in range(9)])
    assert t.observe(rows, ["visagrader"], NOW) == []


def test_small_samples_do_not_trigger_the_check(tmp_path):
    """Two bad rows out of three is not evidence of a systemic problem."""
    t = tracker(tmp_path)
    rows = [ev(reported_at=NOW + timedelta(days=30)) for _ in range(2)]
    rows.append(ev(reported_at=NOW - timedelta(hours=1)))
    assert t.observe(rows, ["visagrader"], NOW) == []


def test_warnings_are_rate_limited(tmp_path):
    t = tracker(tmp_path)
    rows = [ev(reported_at=NOW + timedelta(days=30)) for _ in range(10)]
    assert len(t.observe(rows, ["visagrader"], NOW)) == 1
    assert t.observe(rows, ["visagrader"], NOW) == []   # same day, suppressed


def test_state_persists_across_processes(tmp_path):
    p = str(tmp_path / "h.json")
    t1 = health_mod.HealthTracker(p)
    for _ in range(5):
        t1.observe([], ["visagrader"], NOW)
    t2 = health_mod.HealthTracker(p)
    assert t2._src("visagrader")["empty_streak"] == 5


def test_per_source_tracking_is_independent(tmp_path):
    t = tracker(tmp_path)
    for _ in range(health_mod.DEAD_AFTER_EMPTY_SWEEPS):
        warns = t.observe([ev(source="visagrader")], ["visagrader", "telegram"], NOW)
    assert any("telegram" in w for w in warns)
    assert not any("visagrader" in w for w in warns)


def test_summary_is_readable(tmp_path):
    t = tracker(tmp_path)
    t.observe([ev()], ["visagrader"], NOW)
    s = t.summary()
    assert "visagrader" in s and "last usable data" in s


def test_health_alerts_never_use_sms_or_voice(tmp_path):
    """A scraper problem must not ring your phone at 3am."""
    import inspect

    from vsm import notify
    src = inspect.getsource(notify.dispatch_health)
    assert "send_sms" not in src
    assert "send_call" not in src
    assert "send_ntfy" in src and "send_email" in src
