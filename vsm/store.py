"""SQLite-backed seen-set and rate limiter.

Persisting to disk is what makes the cron mode work: each run is a fresh
process, and without this every run would re-alert on the same rows.
"""
from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Iterable, List

from .models import SlotEvent

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    fingerprint TEXT PRIMARY KEY,
    first_seen  REAL NOT NULL,
    headline    TEXT,
    source      TEXT
);
CREATE TABLE IF NOT EXISTS sent (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at   REAL NOT NULL,
    channel   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_seen_first ON seen(first_seen);
CREATE INDEX IF NOT EXISTS idx_sent_at    ON sent(sent_at);
"""


class Store:
    def __init__(self, path: str = "state.db", ttl_days: int = 21):
        self.path = str(path)
        self.ttl = ttl_days * 86400
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.executescript(SCHEMA)
            c.commit()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=15)
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def filter_new(self, events: Iterable[SlotEvent]) -> List[SlotEvent]:
        """Return only events never seen before, and record them as seen."""
        events = list(events)
        if not events:
            return []
        now = time.time()
        fresh: List[SlotEvent] = []
        with closing(self._conn()) as c:
            for ev in events:
                fp = ev.fingerprint()
                row = c.execute(
                    "SELECT 1 FROM seen WHERE fingerprint=?", (fp,)
                ).fetchone()
                if row:
                    continue
                c.execute(
                    "INSERT OR IGNORE INTO seen VALUES (?,?,?,?)",
                    (fp, now, ev.headline(), ev.source),
                )
                fresh.append(ev)
            c.execute("DELETE FROM seen WHERE first_seen < ?", (now - self.ttl,))
            c.commit()
        return fresh

    def can_send(self, channel: str, max_per_hour: int) -> bool:
        """Budget guard so a burst of 200 rows doesn't become 200 SMS."""
        if max_per_hour <= 0:
            return True
        cutoff = time.time() - 3600
        with closing(self._conn()) as c:
            (n,) = c.execute(
                "SELECT COUNT(*) FROM sent WHERE channel=? AND sent_at>?",
                (channel, cutoff),
            ).fetchone()
        return n < max_per_hour

    def record_send(self, channel: str) -> None:
        with closing(self._conn()) as c:
            c.execute("INSERT INTO sent (sent_at, channel) VALUES (?,?)",
                      (time.time(), channel))
            c.execute("DELETE FROM sent WHERE sent_at < ?", (time.time() - 7 * 86400,))
            c.commit()
