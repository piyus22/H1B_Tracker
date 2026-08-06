"""Reddit via public RSS.

Uses the ``.rss`` endpoints rather than ``.json``: Reddit now blocks most
unauthenticated JSON traffic from datacenter IPs, but the RSS feeds remain
reachable and need no OAuth app. Signal here is slow -- this is corroboration,
not a first-alert source.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import List, Optional
from xml.etree import ElementTree as ET

import requests

from ..models import SlotEvent
from ..textparse import parse_free_text

log = logging.getLogger(__name__)

ATOM = "{http://www.w3.org/2005/Atom}"
HEADERS = {"User-Agent": "visa-slot-monitor/1.0 (personal appointment alerting)"}


def fetch(subreddits: List[str], timeout: int = 20, fetcher=None) -> List[SlotEvent]:
    """Reddit is a slow source, so it gets a long minimum interval (10 min).

    Reddit rate-limits aggressively and will 429 a datacenter IP quickly; the
    PoliteFetcher backoff keeps us from turning that into a hard block.
    """
    if fetcher is None:
        from ..politeness import PoliteFetcher
        fetcher = PoliteFetcher(min_interval=600.0)

    out: List[SlotEvent] = []
    for sub in subreddits:
        url = f"https://www.reddit.com/r/{sub}/new/.rss?limit=40"
        r = fetcher.get(f"reddit:{sub}", url, HEADERS, timeout=timeout)
        if r is None:
            continue
        try:
            out.extend(parse(r.text, sub))
        except ET.ParseError as e:
            log.warning("reddit r/%s parse failed: %s", sub, e)
    return out


def parse(xml_text: str, sub: str) -> List[SlotEvent]:
    root = ET.fromstring(xml_text)
    out: List[SlotEvent] = []
    for entry in root.findall(f"{ATOM}entry"):
        title = (entry.findtext(f"{ATOM}title") or "").strip()
        content = _strip_html(entry.findtext(f"{ATOM}content") or "")
        link_el = entry.find(f"{ATOM}link")
        link = link_el.get("href", "") if link_el is not None else ""
        when = _parse_when(entry.findtext(f"{ATOM}updated"))

        out.extend(
            parse_free_text(
                f"{title}\n{content}",
                source=f"reddit:{sub}",
                url=link,
                reported_at=when,
            )
        )
    # Reddit posts age fast and are rarely a live signal; cap trust.
    for e in out:
        e.confidence = min(e.confidence, 0.55)
    return out


def _strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    s = (s.replace("&amp;", "&").replace("&lt;", "<")
          .replace("&gt;", ">").replace("&#39;", "'").replace("&quot;", '"'))
    return re.sub(r"\s+", " ", s).strip()


def _parse_when(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(s)
    except (TypeError, ValueError):
        return None
