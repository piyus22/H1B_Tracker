"""Guardrails against getting the user's visa account banned.

The single worst failure mode of a tool like this is not "missed a slot" -- it
is "your usvisascheduling.com account got suspended two weeks before your
interview". These tests are a tripwire: if anyone (including a future me)
adds code that talks to the official booking portal, the suite goes red.
"""
import re
import time
from pathlib import Path

import pytest

from vsm.politeness import PoliteFetcher

SRC = Path(__file__).resolve().parent.parent / "vsm"

# Domains this project must never send a request to.
FORBIDDEN_DOMAINS = [
    "usvisascheduling.com",
    "ais.usvisa-info.com",
    "usvisa-info.com",
    "ustraveldocs.com",
    "cgifederal.com",
    "portal.ustraveldocs.com",
]

# Modules that are allowed to contain the string (docs/links only, no requests).
_LINK_ONLY = {"notify.py"}


def _python_files():
    return [p for p in SRC.rglob("*.py")]


@pytest.mark.parametrize("domain", FORBIDDEN_DOMAINS)
def test_no_requests_to_official_booking_portal(domain):
    """The portal may appear as a link for the human, never as a request target."""
    offenders = []
    for p in _python_files():
        text = p.read_text()
        if domain not in text:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if domain not in line:
                continue
            # A bare URL inside an alert body is fine -- it's for the human to
            # click. Anything that looks like an HTTP call is not.
            if re.search(r"(requests\.|session\.|\.get\(|\.post\(|urlopen|httpx|aiohttp)", line):
                offenders.append(f"{p.name}:{i}: {line.strip()}")
    assert not offenders, (
        f"Code appears to make requests to {domain}. This violates the portal's "
        f"terms of service and risks account suspension:\n" + "\n".join(offenders)
    )


def test_no_credential_fields_for_the_official_portal():
    """No config surface for portal login means no way to accidentally enable it."""
    cfg = (SRC / "config.py").read_text().lower()
    for bad in ("visa_username", "visa_password", "ds160", "portal_password",
                "usvisa_user", "schedule_id"):
        assert bad not in cfg, f"config exposes '{bad}' -- portal automation surface"


def test_no_booking_or_form_submission_helpers():
    """This tool alerts. It must not attempt to reschedule or book anything."""
    for p in _python_files():
        text = p.read_text().lower()
        for bad in ("def book_", "def reschedule", "def submit_appointment"):
            assert bad not in text, f"{p.name} contains booking logic: {bad}"


# ------------------------------------------------------- third-party politeness

def test_min_interval_is_enforced(tmp_path):
    f = PoliteFetcher(state_dir=str(tmp_path), min_interval=60.0)
    skip, _ = f.should_skip("x")
    assert skip is False              # never fetched -> allowed
    f._entry("x")["last"] = time.time()
    skip, remaining = f.should_skip("x")
    assert skip is True and remaining > 55


def test_backoff_grows_and_is_capped(tmp_path):
    f = PoliteFetcher(state_dir=str(tmp_path), min_interval=60.0)
    prev = 0.0
    for _ in range(12):
        f._penalise("x", "HTTP 429")
        cur = f._entry("x")["backoff"]
        assert cur >= prev * 0.5      # jitter can dip, but trend is upward
        prev = cur
    assert f._entry("x")["backoff"] <= 3600 * 1.3


def test_explicit_retry_after_is_honoured(tmp_path):
    f = PoliteFetcher(state_dir=str(tmp_path), min_interval=60.0)
    f._penalise("x", "HTTP 429", explicit=900.0)
    assert 800 <= f._entry("x")["backoff"] <= 1200


def test_backoff_decays_after_success(tmp_path):
    f = PoliteFetcher(state_dir=str(tmp_path), min_interval=60.0)
    f._penalise("x", "HTTP 429")
    high = f._entry("x")["backoff"]
    f._reward("x")
    assert f._entry("x")["backoff"] < high


def test_state_persists_across_processes(tmp_path):
    f1 = PoliteFetcher(state_dir=str(tmp_path), min_interval=60.0)
    f1._entry("visagrader")["last"] = time.time()
    f1._save()
    f2 = PoliteFetcher(state_dir=str(tmp_path), min_interval=60.0)
    skip, _ = f2.should_skip("visagrader")
    assert skip is True, "cron runs would ignore the interval without persistence"


def test_sources_default_to_conservative_intervals():
    """Defaults matter: most users never change them."""
    vg = (SRC / "sources" / "visagrader.py").read_text()
    rd = (SRC / "sources" / "reddit.py").read_text()
    assert "min_interval=90.0" in vg
    assert "min_interval=600.0" in rd


def test_telegram_handles_flood_wait():
    tg = (SRC / "sources" / "telegram.py").read_text()
    assert "FloodWaitError" in tg, "must back off when Telegram says slow down"
    assert "PER_CHANNEL_DELAY" in tg, "must space out per-channel history calls"
