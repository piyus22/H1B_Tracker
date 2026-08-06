"""Rate discipline for third-party sources.

None of these sources are the US government booking portal, so nothing here can
affect your visa account. What it *can* affect is your IP getting blocked by a
small crowdsourced site, or your Telegram account getting flood-limited. Both
are avoidable by simply not hammering.

Three mechanisms:
  * per-source minimum interval, enforced across processes via the state dir
  * conditional GET (ETag / If-Modified-Since) so unchanged pages cost nothing
  * exponential backoff that *lengthens* on 429/403 and decays on success
"""
from __future__ import annotations

import json
import logging
import random
import time
from pathlib import Path
from typing import Optional, Tuple

import requests

log = logging.getLogger(__name__)

MAX_BACKOFF = 3600.0  # never sit out longer than an hour


class PoliteFetcher:
    """A conditional-GET HTTP client with persistent per-host backoff state."""

    def __init__(self, state_dir: str = ".", min_interval: float = 60.0):
        self.min_interval = min_interval
        self.path = Path(state_dir) / "http_state.json"
        self.session = requests.Session()
        self._state = self._load()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._state))
        except OSError as e:
            log.debug("could not persist http state: %s", e)

    def _entry(self, key: str) -> dict:
        return self._state.setdefault(
            key, {"last": 0.0, "backoff": 0.0, "etag": None, "modified": None}
        )

    def should_skip(self, key: str) -> Tuple[bool, float]:
        """True if we're inside the min interval or serving a backoff penalty."""
        e = self._entry(key)
        wait = max(self.min_interval, e.get("backoff", 0.0))
        elapsed = time.time() - e.get("last", 0.0)
        return (elapsed < wait, max(0.0, wait - elapsed))

    def get(self, key: str, url: str, headers: dict, timeout: int = 25
            ) -> Optional[requests.Response]:
        """Conditional GET. Returns None when skipped, not-modified, or failed."""
        skip, remaining = self.should_skip(key)
        if skip:
            log.debug("%s: skipping, %.0fs left on interval/backoff", key, remaining)
            return None

        e = self._entry(key)
        h = dict(headers)
        if e.get("etag"):
            h["If-None-Match"] = e["etag"]
        if e.get("modified"):
            h["If-Modified-Since"] = e["modified"]

        e["last"] = time.time()
        try:
            r = self.session.get(url, headers=h, timeout=timeout)
        except requests.RequestException as ex:
            self._penalise(key, f"network error: {ex}")
            self._save()
            return None

        if r.status_code in (429, 403, 503):
            # Honour Retry-After when the server bothers to send one.
            ra = r.headers.get("Retry-After")
            explicit = None
            if ra:
                try:
                    explicit = float(ra)
                except ValueError:
                    explicit = None
            self._penalise(key, f"HTTP {r.status_code}", explicit)
            self._save()
            return None

        if r.status_code == 304:
            self._reward(key)
            self._save()
            log.debug("%s: 304 not modified", key)
            return None

        if not r.ok:
            self._penalise(key, f"HTTP {r.status_code}")
            self._save()
            return None

        if r.headers.get("ETag"):
            e["etag"] = r.headers["ETag"]
        if r.headers.get("Last-Modified"):
            e["modified"] = r.headers["Last-Modified"]
        self._reward(key)
        self._save()
        return r

    def _penalise(self, key: str, why: str, explicit: Optional[float] = None) -> None:
        e = self._entry(key)
        cur = e.get("backoff", 0.0)
        nxt = explicit if explicit else max(self.min_interval * 2, cur * 2 or 120.0)
        # Jitter so parallel deployments don't retry in lockstep.
        e["backoff"] = min(MAX_BACKOFF, nxt) * random.uniform(0.9, 1.3)
        log.warning("%s: %s -> backing off %.0fs", key, why, e["backoff"])

    def _reward(self, key: str) -> None:
        e = self._entry(key)
        if e.get("backoff", 0.0):
            e["backoff"] = max(0.0, e["backoff"] * 0.5)
            if e["backoff"] < self.min_interval:
                e["backoff"] = 0.0
