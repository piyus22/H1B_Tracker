"""Filter + dispatch pipeline tests. No network."""
from datetime import date, datetime

import pytest

from vsm import notify
from vsm.config import Config, Filters, NtfyCfg, TwilioCfg
from vsm.main import apply_filters
from vsm.models import SlotEvent
from vsm.store import Store


def ev(consulate="Hyderabad", visa="H-1B", kind="interview",
       d=date(2026, 9, 12), conf=0.8, src="visagrader"):
    return SlotEvent(source=src, consulate=consulate, visa_type=visa,
                     appt_kind=kind, slot_date=d, count=1,
                     reported_at=datetime(2026, 8, 5), confidence=conf)


def cfg_with(**kw):
    c = Config()
    c.filters = Filters(**kw)
    return c


def test_visa_type_filter():
    c = cfg_with(visa_types=["H-1B"])
    out = apply_filters(c, [ev(), ev(visa="F-1"), ev(visa="H-4")])
    assert [e.visa_type for e in out] == ["H-1B"]


def test_all_indian_consulates_pass_when_unset():
    c = cfg_with(visa_types=["H-1B"], consulates=[])
    posts = ["Hyderabad", "Chennai", "Mumbai", "New Delhi", "Kolkata"]
    out = apply_filters(c, [ev(consulate=p) for p in posts])
    assert len(out) == 5


def test_consulate_filter_is_case_insensitive():
    c = cfg_with(visa_types=["H-1B"], consulates=["hyderabad", "CHENNAI"])
    out = apply_filters(c, [ev(consulate="Hyderabad"), ev(consulate="Chennai"),
                            ev(consulate="Mumbai")])
    assert {e.consulate for e in out} == {"Hyderabad", "Chennai"}


def test_confidence_threshold():
    c = cfg_with(visa_types=["H-1B"], min_confidence=0.6)
    out = apply_filters(c, [ev(conf=0.9), ev(conf=0.5, d=date(2026, 10, 1))])
    assert len(out) == 1 and out[0].confidence == 0.9


def test_date_window():
    c = cfg_with(visa_types=["H-1B"], earliest="2026-09-01", latest="2026-10-01")
    out = apply_filters(c, [
        ev(d=date(2026, 8, 15)),   # too early
        ev(d=date(2026, 9, 15)),   # in window
        ev(d=date(2026, 11, 1)),   # too late
    ])
    assert [e.slot_date for e in out] == [date(2026, 9, 15)]


def test_undated_events_survive_date_window():
    # A sighting with no parseable date is still worth knowing about.
    c = cfg_with(visa_types=["H-1B"], earliest="2026-09-01")
    assert len(apply_filters(c, [ev(d=None)])) == 1


def test_sorted_by_confidence_then_soonest():
    c = cfg_with(visa_types=["H-1B"], min_confidence=0.0)
    out = apply_filters(c, [
        ev(conf=0.5, d=date(2026, 9, 1)),
        ev(conf=0.9, d=date(2026, 12, 1)),
        ev(conf=0.9, d=date(2026, 10, 1)),
    ])
    assert [(e.confidence, e.slot_date) for e in out] == [
        (0.9, date(2026, 10, 1)), (0.9, date(2026, 12, 1)), (0.5, date(2026, 9, 1))]


def test_appt_kind_filter():
    c = cfg_with(visa_types=["H-1B"], appt_kinds=["interview"])
    out = apply_filters(c, [ev(kind="interview"), ev(kind="dropbox"),
                            ev(kind="biometrics")])
    assert [e.appt_kind for e in out] == ["interview"]


# ------------------------------------------------------------------ alert bodies

def test_title_and_body_render():
    evs = [ev(), ev(consulate="Chennai", d=date(2026, 10, 3))]
    title = notify.build_title(evs)
    body = notify.build_body(evs)
    assert "2 visa slots" in title
    assert "Chennai" in title and "Hyderabad" in title
    assert "H-1B Interview @ Hyderabad" in body
    assert "12 Sep 2026" in body


def test_single_event_title_is_the_headline():
    assert notify.build_title([ev()]).startswith("Visa slot: H-1B Interview @ Hyderabad")


# ---------------------------------------------------------------- dispatch rules

def test_dispatch_skips_low_confidence_for_expensive_channel(tmp_path, monkeypatch):
    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="t", min_confidence=0.3)
    c.notifications.call = TwilioCfg(enabled=True, account_sid="a", auth_token="b",
                                     from_number="+1", to_numbers=["+91"],
                                     min_confidence=0.85)
    monkeypatch.setattr(notify, "send_ntfy", lambda *a, **k: True)
    monkeypatch.setattr(notify, "send_call", lambda *a, **k: True)

    st = Store(str(tmp_path / "s.db"))
    res = notify.dispatch(c, st, [ev(conf=0.5)])
    assert res["ntfy"] == "sent"
    assert res["call"] == "skipped:low-confidence"


def test_dispatch_respects_rate_limit(tmp_path, monkeypatch):
    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="t",
                                   min_confidence=0.0, max_per_hour=1)
    monkeypatch.setattr(notify, "send_ntfy", lambda *a, **k: True)
    st = Store(str(tmp_path / "s.db"))
    assert notify.dispatch(c, st, [ev()])["ntfy"] == "sent"
    assert notify.dispatch(c, st, [ev()])["ntfy"] == "skipped:rate-limited"


def test_one_failing_channel_does_not_block_others(tmp_path, monkeypatch):
    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="t", min_confidence=0.0)
    c.notifications.sms = TwilioCfg(enabled=True, account_sid="a", auth_token="b",
                                    from_number="+1", to_numbers=["+91"],
                                    min_confidence=0.0)

    def boom(*a, **k):
        raise RuntimeError("twilio exploded")

    monkeypatch.setattr(notify, "send_sms", boom)
    monkeypatch.setattr(notify, "send_ntfy", lambda *a, **k: True)

    st = Store(str(tmp_path / "s.db"))
    res = notify.dispatch(c, st, [ev()])
    assert res["sms"] == "failed"
    assert res["ntfy"] == "sent"


def test_dispatch_on_empty_events_is_noop(tmp_path):
    st = Store(str(tmp_path / "s.db"))
    assert notify.dispatch(Config(), st, []) == {}


# ------------------------------------------------------- heartbeat / liveness

def test_heartbeat_reports_source_status(tmp_path, monkeypatch, capsys):
    """Silence must be verifiable: the heartbeat says what it last saw."""
    from vsm import alertlog, health as health_mod, main
    from vsm.config import NtfyCfg

    c = Config()
    c.state_db = str(tmp_path / "s.db")
    c.alert_log = str(tmp_path / "a.jsonl")
    c.health_file = str(tmp_path / "h.json")
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="t")

    health_mod.HealthTracker(c.health_file).observe([ev()], ["visagrader"])
    alertlog.record([ev()], c.alert_log)
    alertlog.mark(0, "real", c.alert_log)

    monkeypatch.setattr(notify, "send_ntfy", lambda *a, **k: True)
    main.send_heartbeat(c, Store(c.state_db))

    out = capsys.readouterr().out
    assert "still watching" in out.lower() or "is running" in out
    assert "visagrader" in out
    assert "Alerts sent so far : 1" in out
    assert "100%" in out          # measured precision surfaced


def test_heartbeat_flags_a_source_that_never_worked(tmp_path, monkeypatch, capsys):
    from vsm import health as health_mod, main
    from vsm.config import NtfyCfg

    c = Config()
    c.state_db = str(tmp_path / "s.db")
    c.alert_log = str(tmp_path / "a.jsonl")
    c.health_file = str(tmp_path / "h.json")
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="t")

    health_mod.HealthTracker(c.health_file).observe([], ["visagrader"])
    monkeypatch.setattr(notify, "send_ntfy", lambda *a, **k: True)
    main.send_heartbeat(c, Store(c.state_db))

    out = capsys.readouterr().out
    assert "never" in out
    assert "not actually watching" in out


def test_heartbeat_uses_a_quieter_priority_than_slot_alerts(monkeypatch):
    """A daily reassurance ping must not buzz like a real opening.

    Same urgency for both would teach you to swipe away the one that matters.
    """
    from vsm import main
    from vsm.config import NtfyCfg

    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="t", priority=5)
    seen = {}
    monkeypatch.setattr(notify, "send_ntfy",
                        lambda cfg_, t, b: seen.update(priority=cfg_.priority) or True)

    import tempfile
    with tempfile.TemporaryDirectory() as d:
        c.state_db = f"{d}/s.db"; c.alert_log = f"{d}/a.jsonl"; c.health_file = f"{d}/h.json"
        main.send_heartbeat(c, Store(c.state_db))
    assert seen["priority"] == 2, "heartbeat should be low priority"

    # ...while a real slot alert keeps max priority.
    seen.clear()
    with tempfile.TemporaryDirectory() as d:
        notify.dispatch(c, Store(f"{d}/s.db"), [ev()])
    assert seen["priority"] == 5


def test_heartbeat_can_be_disabled():
    from vsm.config import Config as C
    assert C().heartbeat_hours == 24
    c = C(); c.heartbeat_hours = 0
    assert c.heartbeat_hours == 0
