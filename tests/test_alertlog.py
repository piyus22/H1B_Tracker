"""Alert log: the mechanism that turns 'how accurate is it?' into a number."""
from datetime import date, datetime

import pytest

from vsm import alertlog
from vsm.models import SlotEvent

NOW = datetime(2026, 8, 5, 22, 0)


def ev(source="visagrader", conf=0.8, consulate="Hyderabad",
       slot_date=date(2026, 9, 12)):
    return SlotEvent(source=source, consulate=consulate, visa_type="H-1B",
                     appt_kind="interview", slot_date=slot_date, count=1,
                     reported_at=NOW, confidence=conf)


def test_records_one_line_per_event(tmp_path):
    p = str(tmp_path / "a.jsonl")
    assert alertlog.record([ev(), ev(consulate="Chennai")], p, NOW) == 2
    rows = alertlog.load(p)
    assert len(rows) == 2
    assert rows[0]["consulate"] == "Hyderabad"
    assert rows[0]["outcome"] is None
    assert "why" in rows[0] and rows[0]["why"]


def test_appends_rather_than_overwrites(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev()], p, NOW)
    alertlog.record([ev(consulate="Mumbai")], p, NOW)
    assert len(alertlog.load(p)) == 2


def test_load_missing_file_is_empty(tmp_path):
    assert alertlog.load(str(tmp_path / "nope.jsonl")) == []


def test_corrupt_lines_are_skipped(tmp_path):
    p = tmp_path / "a.jsonl"
    alertlog.record([ev()], str(p), NOW)
    with p.open("a") as fh:
        fh.write("this is not json\n")
    alertlog.record([ev(consulate="Mumbai")], str(p), NOW)
    assert len(alertlog.load(str(p))) == 2


def test_mark_and_stats(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev(), ev(consulate="Chennai"), ev(consulate="Mumbai")], p, NOW)
    assert alertlog.mark(0, "real", p)
    assert alertlog.mark(1, "false", p)

    s = alertlog.stats(p)
    assert s["total_alerts"] == 3
    assert s["judged"] == 2
    assert s["unjudged"] == 1
    assert s["precision"] == pytest.approx(0.5)


def test_mark_rejects_bad_outcome(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev()], p, NOW)
    with pytest.raises(ValueError):
        alertlog.mark(0, "maybe", p)


def test_mark_out_of_range_returns_false(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev()], p, NOW)
    assert alertlog.mark(99, "real", p) is False


def test_stats_breaks_down_by_source(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev(source="visagrader"),
                     ev(source="visagrader", consulate="Chennai"),
                     ev(source="telegram:x", consulate="Mumbai")], p, NOW)
    alertlog.mark(0, "real", p)
    alertlog.mark(1, "real", p)
    alertlog.mark(2, "false", p)

    s = alertlog.stats(p)
    assert s["by_source"]["visagrader"]["precision"] == 1.0
    assert s["by_source"]["telegram"]["precision"] == 0.0


def test_stats_breaks_down_by_confidence_band(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev(conf=0.9), ev(conf=0.3, consulate="Chennai")], p, NOW)
    alertlog.mark(0, "real", p)
    alertlog.mark(1, "false", p)
    s = alertlog.stats(p)
    assert s["by_confidence"]["0.8-1.0"]["precision"] == 1.0
    assert s["by_confidence"]["0.0-0.4"]["precision"] == 0.0


def test_stats_with_nothing_judged(tmp_path):
    p = str(tmp_path / "a.jsonl")
    alertlog.record([ev()], p, NOW)
    s = alertlog.stats(p)
    assert s["precision"] is None
    assert s["judged"] == 0


def test_stats_on_empty_log(tmp_path):
    s = alertlog.stats(str(tmp_path / "none.jsonl"))
    assert s["total_alerts"] == 0 and s["precision"] is None
