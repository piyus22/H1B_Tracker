"""Turn messy free text (Telegram / Reddit posts) into SlotEvents.

Telegram slot channels are ~90% noise: agents selling booking services, scam
"guaranteed slot" offers, chatter, and people asking questions. The scoring here
is intentionally conservative -- a false negative costs you one missed alert, a
false positive at 3am costs you trust in the whole system.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Iterable, List, Optional

from .models import SlotEvent, canon_appt_kind, canon_consulate, canon_visa_type

# Phrases that mean "someone is selling something", not "a slot is open".
SCAM_MARKERS = (
    "dm me", "dm for", "inbox me", "contact me", "whatsapp me", "ping me",
    "paid service", "charges", "fees apply", "payment", "pay after",
    "guaranteed slot", "100% guarantee", "assured slot", "booking service",
    "we book", "i can book", "slot booking service", "agent", "commission",
    "advance payment", "upi", "paytm", "gpay", "price", "rs.", "₹",
    "no advance", "genuine work", "trusted", "refund",
)

# Phrases that mean "a slot was actually seen open right now".
POSITIVE_MARKERS = (
    "slot open", "slots open", "slot available", "slots available",
    "slot found", "slots found", "available now", "open now", "just opened",
    "grab it", "go go go", "hurry", "live now", "released", "dropped",
    "appointment available", "date available",
)

# Phrases that mean this is a question or a past-tense report, not a live slot.
NEGATIVE_MARKERS = (
    "any slot", "anyone got", "anyone find", "looking for", "need slot",
    "is there any", "when will", "how to", "please help", "no slots",
    "not available", "nothing available", "slots gone", "already booked",
    "booked it", "got my slot", "thanks", "congrats",
)

_DATE_PATTERNS = [
    # 12/02/2026, 12-02-2026
    (r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", "dmy"),
    # 2026-02-12
    (r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", "ymd"),
    # 12 Feb 2026 / 12th February 2026
    (r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
     r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*(20\d{2})?\b", "dMy"),
    # Feb 12 2026 / February 12th, 2026
    (r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
     r"(\d{1,2})(?:st|nd|rd|th)?,?\s*(20\d{2})?\b", "Mdy"),
]

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def extract_dates(text: str, today: Optional[date] = None) -> List[date]:
    """Pull plausible appointment dates out of free text.

    Assumes day-first for ambiguous numeric dates, since these channels are
    Indian. Years are inferred as "the next occurrence" when omitted.
    """
    today = today or date.today()
    out: List[date] = []
    t = text.lower()
    for pat, order in _DATE_PATTERNS:
        for m in re.finditer(pat, t):
            g = m.groups()
            try:
                if order == "dmy":
                    d, mo, y = int(g[0]), int(g[1]), int(g[2])
                    # If day-first is impossible but month-first works, swap.
                    if d > 31 or (d > 12 and mo > 12):
                        continue
                    if mo > 12 and d <= 12:
                        d, mo = mo, d
                elif order == "ymd":
                    y, mo, d = int(g[0]), int(g[1]), int(g[2])
                elif order == "dMy":
                    d, mo = int(g[0]), _MONTHS[g[1][:3]]
                    y = int(g[2]) if g[2] else _infer_year(mo, d, today)
                else:  # Mdy
                    mo, d = _MONTHS[g[0][:3]], int(g[1])
                    y = int(g[2]) if g[2] else _infer_year(mo, d, today)
                out.append(date(y, mo, d))
            except (ValueError, KeyError):
                continue
    # Dedupe, preserve order, and drop anything absurd (>2y out, >30d past).
    seen, keep = set(), []
    for d0 in out:
        if d0 in seen:
            continue
        seen.add(d0)
        delta = (d0 - today).days
        if -30 <= delta <= 760:
            keep.append(d0)
    return keep


def _infer_year(mo: int, d: int, today: date) -> int:
    """A bare 'Feb 12' means the next Feb 12 that hasn't passed."""
    try:
        cand = date(today.year, mo, d)
    except ValueError:
        return today.year
    return today.year if cand >= today else today.year + 1


def score_message(text: str) -> float:
    """Confidence 0..1 that this text reports a real, currently-open slot."""
    t = (text or "").lower()
    if not t.strip():
        return 0.0

    scam = sum(1 for w in SCAM_MARKERS if w in t)
    pos = sum(1 for w in POSITIVE_MARKERS if w in t)
    neg = sum(1 for w in NEGATIVE_MARKERS if w in t)

    # Any strong selling signal disqualifies the message outright.
    if scam >= 2:
        return 0.0
    # A phone number or @handle in a "slot" message is almost always an agent.
    if re.search(r"(\+91[\s-]?\d{5}|\b\d{10}\b)", t) and scam >= 1:
        return 0.0

    score = 0.25
    score += min(pos, 3) * 0.22
    score -= min(neg, 3) * 0.20
    score -= min(scam, 2) * 0.25

    # Structure bonuses: a real sighting names a place and a date.
    if canon_consulate(t):
        score += 0.15
    if extract_dates(t):
        score += 0.15
    if canon_appt_kind(t):
        score += 0.05

    return max(0.0, min(1.0, score))


def parse_free_text(
    text: str,
    source: str,
    url: str = "",
    reported_at: Optional[datetime] = None,
    default_visa: str = "H-1B",
    today: Optional[date] = None,
) -> List[SlotEvent]:
    """Best-effort extraction of SlotEvents from an unstructured post.

    Returns one event per (consulate x date) mentioned. Returns [] when the
    message doesn't look like a live slot report at all.
    """
    conf = score_message(text)
    if conf <= 0.0:
        return []

    consulate = canon_consulate(text)
    if not consulate:
        return []

    visa = canon_visa_type(text) or default_visa
    kind = canon_appt_kind(text) or "interview"
    dates = extract_dates(text, today=today) or [None]
    count = _extract_count(text)

    events = []
    for d in dates[:6]:  # cap: a message listing 30 dates is a digest, not an alert
        events.append(
            SlotEvent(
                source=source,
                consulate=consulate,
                visa_type=visa,
                appt_kind=kind,
                slot_date=d,
                count=count,
                reported_at=reported_at or datetime.now(),
                raw=text.strip()[:800],
                url=url,
                confidence=conf,
            )
        )
    return events


def _extract_count(text: str) -> Optional[int]:
    m = re.search(r"\b(\d{1,3})\s*(?:slots?|appointments?|seats?)\b", text, re.I)
    if m:
        n = int(m.group(1))
        return n if 1 <= n <= 500 else None
    return None
