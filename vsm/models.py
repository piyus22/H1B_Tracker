"""Core data model: a normalized slot sighting from any source."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, date
from typing import Optional

# The five US posts in India that issue visas.
CONSULATES = {
    "new delhi": "New Delhi",
    "delhi": "New Delhi",
    "ndl": "New Delhi",
    "chennai": "Chennai",
    "madras": "Chennai",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "kolkata": "Kolkata",
    "calcutta": "Kolkata",
}

# Appointment kinds. Since 1 Oct 2025 H-1B is interview-only, but we still watch
# dropbox in case the interview-waiver program is reinstated, and biometrics/OFC
# because it is a separate mandatory appointment that also runs out.
APPT_KINDS = {"interview", "dropbox", "biometrics"}

_DROPBOX_WORDS = ("dropbox", "drop box", "drop-box", "iw", "interview waiver", "ivw")
_BIO_WORDS = ("biometric", "ofc", "vac", "asc")
_INTERVIEW_WORDS = ("interview", "consular", "ivr")


@dataclass
class SlotEvent:
    """One reported availability of an appointment slot."""

    source: str                      # "visagrader" | "telegram:<channel>" | "reddit:<sub>"
    consulate: str                   # canonical name, e.g. "Hyderabad"
    visa_type: str                   # e.g. "H-1B"
    appt_kind: str                   # interview | dropbox | biometrics
    slot_date: Optional[date]        # the appointment date being offered
    count: Optional[int]             # how many slots, if known
    reported_at: Optional[datetime]  # when the sighting was reported
    raw: str = ""                    # original text, for the alert body
    url: str = ""                    # link back to the source
    confidence: float = 0.5          # 0..1, how much we trust this sighting

    def slot_key(self) -> str:
        """Identity of the *appointment*, independent of who reported it.

        Source is deliberately excluded. Two consequences, both wanted:
          * one slot reported by three sources produces one alert, not three;
          * agreement between independent sources is detectable, which is the
            strongest accuracy signal available without touching the portal.

        `reported_at` and `raw` are excluded so a source re-publishing the same
        row doesn't re-alert; slot date and count are included so a genuinely
        new opening does.
        """
        key = "|".join(
            [
                self.consulate,
                self.visa_type,
                self.appt_kind,
                self.slot_date.isoformat() if self.slot_date else "?",
                str(self.count or "?"),
            ]
        )
        return hashlib.sha256(key.encode()).hexdigest()[:20]

    # Kept as the name used by the store and scoring code.
    fingerprint = slot_key

    def to_dict(self) -> dict:
        d = asdict(self)
        d["slot_date"] = self.slot_date.isoformat() if self.slot_date else None
        d["reported_at"] = self.reported_at.isoformat() if self.reported_at else None
        return d

    def headline(self) -> str:
        bits = [self.visa_type, self.appt_kind.title(), "@", self.consulate]
        if self.slot_date:
            bits.append(f"- {self.slot_date.strftime('%d %b %Y')}")
        if self.count:
            bits.append(f"({self.count} slot{'s' if self.count != 1 else ''})")
        return " ".join(bits)


def canon_consulate(text: str) -> Optional[str]:
    """Map free text to one of the five Indian posts, or None."""
    t = (text or "").lower()
    # Longest keys first so "new delhi" wins over "delhi".
    for key in sorted(CONSULATES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(key)}\b", t):
            return CONSULATES[key]
    return None


def canon_appt_kind(text: str) -> Optional[str]:
    """Classify the appointment kind from free text."""
    t = (text or "").lower()
    if any(w in t for w in _BIO_WORDS):
        return "biometrics"
    if any(w in t for w in _DROPBOX_WORDS):
        return "dropbox"
    if any(w in t for w in _INTERVIEW_WORDS):
        return "interview"
    return None


def canon_visa_type(text: str) -> Optional[str]:
    """Extract a visa class. Normalizes h1b / H1-B / H 1 B -> H-1B."""
    t = (text or "").upper()
    patterns = [
        (r"\bH[\s\-]?1[\s\-]?B\b", "H-1B"),
        (r"\bH[\s\-]?4\b", "H-4"),
        (r"\bL[\s\-]?1\b", "L-1"),
        (r"\bL[\s\-]?2\b", "L-2"),
        (r"\bF[\s\-]?1\b", "F-1"),
        (r"\bJ[\s\-]?1\b", "J-1"),
        (r"\bO[\s\-]?1\b", "O-1"),
        (r"\bB[\s\-]?1\s*/?\s*B?[\s\-]?2\b", "B1/B2"),
    ]
    for pat, name in patterns:
        if re.search(pat, t):
            return name
    return None
