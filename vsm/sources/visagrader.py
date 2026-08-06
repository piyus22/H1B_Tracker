"""VisaGrader crowdsourced slot table.

This is the highest-signal free source: server-rendered HTML with a structured
"Recent slot activity" table, no login, no JavaScript. It is crowdsourced, so it
lags real availability by minutes-to-hours and occasionally carries bad rows --
treat it as corroboration, not as a booking trigger.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import List, Optional

import requests
from bs4 import BeautifulSoup

from ..models import SlotEvent, canon_consulate

log = logging.getLogger(__name__)

URL = "https://visagrader.com/us-visa-time-slots-availability/india-ind"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}

_KIND_MAP = {"interview": "interview", "dropbox": "dropbox", "biometrics": "biometrics"}


def fetch(timeout: int = 25, fetcher=None) -> List[SlotEvent]:
    """Scrape the recent-activity table.

    Goes through PoliteFetcher: conditional GET, a minimum interval, and
    exponential backoff on 429/403. Returns [] when skipped, unchanged, or
    failed -- an empty result is never an error condition for the caller.
    """
    if fetcher is None:
        from ..politeness import PoliteFetcher
        fetcher = PoliteFetcher(min_interval=90.0)

    r = fetcher.get("visagrader", URL, HEADERS, timeout=timeout)
    if r is None:
        return []
    return parse(r.text)


def parse(html: str) -> List[SlotEvent]:
    """Parse the 'Recent slot activity' table out of the page HTML."""
    soup = BeautifulSoup(html, "lxml")
    events: List[SlotEvent] = []

    for table in soup.find_all("table"):
        headers = [th.get_text(strip=True).lower() for th in table.find_all("th")]
        # The activity table is the one with these columns; the per-consulate
        # link tables have Dropbox/Interview/Biometrics headers instead.
        if not ({"consulate", "type", "visa"} <= set(headers)):
            continue
        idx = {h: i for i, h in enumerate(headers)}

        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 4:
                continue
            cells = [td.get_text(" ", strip=True) for td in tds]

            def col(name: str) -> str:
                i = idx.get(name, -1)
                return cells[i] if 0 <= i < len(cells) else ""

            consulate = canon_consulate(col("consulate"))
            if not consulate:
                continue

            kind = _KIND_MAP.get(col("type").strip().lower())
            if not kind:
                continue

            visa = col("visa").strip().upper().replace("H1B", "H-1B") or "Unknown"
            slot_date = _parse_us_date(col("availability date"))
            reported = _parse_us_datetime(col("reported"))
            count = _to_int(col("count"))

            events.append(
                SlotEvent(
                    source="visagrader",
                    consulate=consulate,
                    visa_type=visa,
                    appt_kind=kind,
                    slot_date=slot_date,
                    count=count,
                    reported_at=reported,
                    raw=" | ".join(cells),
                    url=URL,
                    # Structured + moderated, so higher baseline trust than chat.
                    confidence=0.8,
                )
            )
    return events


def _to_int(s: str) -> Optional[int]:
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else None


def _parse_us_date(s: str) -> Optional[date]:
    """VisaGrader renders M/D/YYYY."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", s or "")
    if not m:
        return None
    mo, d, y = (int(x) for x in m.groups())
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def _parse_us_datetime(s: str) -> Optional[datetime]:
    m = re.search(
        r"(\d{1,2})/(\d{1,2})/(\d{4}),?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AP]M)?",
        s or "", re.I,
    )
    if not m:
        d = _parse_us_date(s)
        return datetime.combine(d, datetime.min.time()) if d else None
    mo, d, y, hh, mm = (int(m.group(i)) for i in range(1, 6))
    ss = int(m.group(6) or 0)
    ampm = (m.group(7) or "").upper()
    if ampm == "PM" and hh != 12:
        hh += 12
    if ampm == "AM" and hh == 12:
        hh = 0
    try:
        return datetime(y, mo, d, hh, mm, ss)
    except ValueError:
        return None
