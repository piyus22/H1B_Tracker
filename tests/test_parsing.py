"""Tests for the parsing and noise-filtering logic.

The Telegram cases are transcribed from the real shape of messages in these
channels: a mix of genuine sightings, agents advertising, and chatter.
"""
from datetime import date, datetime

import pytest

from vsm.models import SlotEvent, canon_appt_kind, canon_consulate, canon_visa_type
from vsm.store import Store
from vsm.textparse import extract_dates, parse_free_text, score_message


# ------------------------------------------------------------------ canonicalise

@pytest.mark.parametrize("text,expected", [
    ("Slots open in HYDERABAD now", "Hyderabad"),
    ("new delhi interview", "New Delhi"),
    ("delhi dropbox", "New Delhi"),
    ("chennai vac", "Chennai"),
    ("Bombay consulate", "Mumbai"),
    ("calcutta slots", "Kolkata"),
    ("Toronto slots open", None),
    ("", None),
])
def test_canon_consulate(text, expected):
    assert canon_consulate(text) == expected


def test_new_delhi_beats_delhi():
    # "new delhi" must not be shadowed by the shorter "delhi" key.
    assert canon_consulate("New Delhi embassy") == "New Delhi"


@pytest.mark.parametrize("text,expected", [
    ("h1b slot", "H-1B"), ("H1-B", "H-1B"), ("H 1 B visa", "H-1B"),
    ("h4 dependent", "H-4"), ("F1 student", "F-1"), ("b1/b2", "B1/B2"),
    ("no visa class here", None),
])
def test_canon_visa_type(text, expected):
    assert canon_visa_type(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("dropbox open", "dropbox"),
    ("drop box available", "dropbox"),
    ("interview waiver slot", "dropbox"),
    ("OFC appointment", "biometrics"),
    ("biometrics slot", "biometrics"),
    ("interview slot open", "interview"),
    ("random chatter", None),
])
def test_canon_appt_kind(text, expected):
    assert canon_appt_kind(text) == expected


def test_biometrics_wins_over_interview():
    # "OFC interview" is a biometrics appointment, not a consular interview.
    assert canon_appt_kind("OFC interview appointment") == "biometrics"


# ------------------------------------------------------------------ date parsing

def test_extract_dates_day_first():
    today = date(2026, 8, 5)
    assert date(2026, 9, 12) in extract_dates("slot on 12/09/2026", today)


def test_extract_dates_named_month():
    today = date(2026, 8, 5)
    got = extract_dates("Interview 15th September 2026 open", today)
    assert date(2026, 9, 15) in got


def test_extract_dates_infers_next_year():
    today = date(2026, 8, 5)
    # "Feb 12" with no year has already passed in 2026 -> should mean 2027.
    assert date(2027, 2, 12) in extract_dates("slot Feb 12", today)


def test_extract_dates_iso():
    today = date(2026, 8, 5)
    assert date(2026, 11, 3) in extract_dates("date 2026-11-03", today)


def test_extract_dates_rejects_far_future_and_deep_past():
    today = date(2026, 8, 5)
    assert extract_dates("expired 01/01/2020 and 01/01/2035", today) == []


def test_extract_dates_swaps_impossible_day_first():
    today = date(2026, 8, 5)
    # 25 can't be a month, so 09/25/2026 must be month-first.
    assert date(2026, 9, 25) in extract_dates("slot 09/25/2026", today)


# ---------------------------------------------------------------- noise scoring

GENUINE = [
    "H1B interview slots open in Hyderabad for 12/09/2026 go go go",
    "Chennai H1B interview slot available 15 Sept 2026, grab it",
    "Delhi dropbox just opened, 3 slots, 20/08/2026",
]

AGENT_SPAM = [
    "H1B slot booking service Hyderabad DM me for guaranteed slot, payment after booking +919876543210",
    "We book H1B interview slots Chennai. 100% guarantee. Charges apply. Contact me on whatsapp",
    "Trusted agent for Delhi slots. No advance payment. UPI accepted. Genuine work only.",
]

CHATTER = [
    "Anyone got H1B slots in Hyderabad? Looking for September dates",
    "No slots available in Chennai today, nothing available",
    "Got my slot finally in Delhi, thanks everyone!",
    "How to book H1B interview in Mumbai please help",
]


@pytest.mark.parametrize("text", GENUINE)
def test_genuine_messages_score_high(text):
    assert score_message(text) >= 0.5, text


@pytest.mark.parametrize("text", AGENT_SPAM)
def test_agent_spam_is_rejected(text):
    assert score_message(text) == 0.0, text


@pytest.mark.parametrize("text", CHATTER)
def test_chatter_scores_below_threshold(text):
    assert score_message(text) < 0.35, text


def test_empty_message_scores_zero():
    assert score_message("") == 0.0
    assert score_message("   ") == 0.0


# ------------------------------------------------------------- free text -> events

def test_parse_free_text_produces_event():
    evs = parse_free_text(
        "H1B interview slots open in Hyderabad for 12/09/2026, 2 slots",
        source="telegram:test", today=date(2026, 8, 5),
    )
    assert len(evs) == 1
    ev = evs[0]
    assert ev.consulate == "Hyderabad"
    assert ev.visa_type == "H-1B"
    assert ev.appt_kind == "interview"
    assert ev.slot_date == date(2026, 9, 12)
    assert ev.count == 2


def test_parse_free_text_drops_spam():
    assert parse_free_text(
        "DM me for guaranteed H1B slot Hyderabad, payment via UPI, charges apply",
        source="telegram:test",
    ) == []


def test_parse_free_text_needs_a_consulate():
    # A slot with no location is unactionable.
    assert parse_free_text("H1B slots open now, grab it!", source="telegram:test") == []


def test_parse_free_text_caps_date_explosion():
    text = ("Hyderabad H1B interview slots available: " +
            ", ".join(f"{d}/09/2026" for d in range(1, 26)))
    evs = parse_free_text(text, source="telegram:test", today=date(2026, 8, 5))
    assert len(evs) <= 6


# ------------------------------------------------------------------ fingerprints

def _ev(**kw):
    base = dict(source="visagrader", consulate="Hyderabad", visa_type="H-1B",
                appt_kind="interview", slot_date=date(2026, 9, 12), count=2,
                reported_at=datetime(2026, 8, 5, 10, 0))
    base.update(kw)
    return SlotEvent(**base)


def test_fingerprint_stable_across_reported_time_and_text():
    a = _ev(reported_at=datetime(2026, 8, 5, 10, 0), raw="first")
    b = _ev(reported_at=datetime(2026, 8, 5, 18, 0), raw="second")
    assert a.fingerprint() == b.fingerprint()


def test_fingerprint_changes_on_new_date_or_count():
    base = _ev()
    assert base.fingerprint() != _ev(slot_date=date(2026, 9, 13)).fingerprint()
    assert base.fingerprint() != _ev(count=5).fingerprint()
    assert base.fingerprint() != _ev(consulate="Chennai").fingerprint()


def test_fingerprint_ignores_telegram_channel_suffix():
    # Same slot reported in two channels shouldn't alert twice.
    a = _ev(source="telegram:chan_a")
    b = _ev(source="telegram:chan_b")
    assert a.fingerprint() == b.fingerprint()


def test_fingerprint_is_source_independent():
    """One appointment = one alert, however many sources report it.

    This also makes cross-source corroboration detectable; keying on source
    would silently prevent it.
    """
    keys = {_ev(source=s).fingerprint()
            for s in ("visagrader", "telegram:x", "reddit:h1b")}
    assert len(keys) == 1


# ------------------------------------------------------------------------- store

def test_store_dedupes(tmp_path):
    st = Store(str(tmp_path / "s.db"))
    evs = [_ev(), _ev(slot_date=date(2026, 9, 13))]
    assert len(st.filter_new(evs)) == 2
    assert st.filter_new(evs) == []          # second pass: nothing new
    assert len(st.filter_new([_ev(slot_date=date(2026, 9, 14))])) == 1


def test_store_rate_limit(tmp_path):
    st = Store(str(tmp_path / "s.db"))
    assert st.can_send("sms", max_per_hour=2)
    st.record_send("sms")
    st.record_send("sms")
    assert not st.can_send("sms", max_per_hour=2)
    assert st.can_send("ntfy", max_per_hour=2)   # budgets are per channel
    assert st.can_send("sms", max_per_hour=0)    # 0 = unlimited
