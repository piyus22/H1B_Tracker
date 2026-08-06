"""Detect when the monitor has gone blind, and say so.

The worst failure mode for a tool like this is not a false alert -- it's
*silence you mistake for "no slots"*. A scraper whose selectors broke, a source
that started returning garbage, a Telegram session that expired: all of them
look exactly like a quiet week.

Two specific things this watches for:

  1. **A source that stopped producing usable rows.** N consecutive sweeps with
     nothing usable from a source that normally produces something.

  2. **A source whose data went systematically wrong.** On 2026-08-05, 13 of
     VisaGrader's 20 rows carried future-dated report timestamps. Per-row noise
     would be a few percent; 65% is a source-wide problem. When that happens,
     the freshness penalty correctly suppresses those rows -- but suppressing
     almost everything makes the monitor quiet, and quiet is indistinguishable
     from "no slots available". So it says so out loud instead.

The alert this produces is deliberately different in tone from a slot alert:
it means *go check whether this tool still works*, not *go book something*.
"""
from __future__ import annotations

import json
import logging
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .models import SlotEvent
from .scoring import FUTURE_TOLERANCE_HOURS, age_hours

log = logging.getLogger(__name__)

# Consecutive empty sweeps before we call a source dead.
DEAD_AFTER_EMPTY_SWEEPS = 20

# Fraction of future-dated rows that indicates a source-wide data problem
# rather than per-row noise.
SUSPECT_TIMESTAMP_FRACTION = 0.4

# Don't nag more than once a day per issue.
WARN_COOLDOWN_SECONDS = 86400


class HealthTracker:
    def __init__(self, path: str = "health.json"):
        self.path = Path(path)
        self.state = self._load()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {"sources": {}, "warned": {}}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.state, indent=2))
        except OSError as e:
            log.debug("could not persist health state: %s", e)

    def _src(self, name: str) -> dict:
        return self.state.setdefault("sources", {}).setdefault(
            name, {"empty_streak": 0, "total_sweeps": 0, "last_ok": None}
        )

    def observe(self, events: List[SlotEvent], enabled_sources: List[str],
                now: Optional[datetime] = None) -> List[str]:
        """Record one sweep. Returns human-readable warnings, if any."""
        by_source: Dict[str, List[SlotEvent]] = defaultdict(list)
        for ev in events:
            by_source[ev.source.split(":")[0]].append(ev)

        warnings: List[str] = []

        for name in enabled_sources:
            s = self._src(name)
            s["total_sweeps"] += 1
            rows = by_source.get(name, [])

            if rows:
                s["empty_streak"] = 0
                s["last_ok"] = time.time()
            else:
                s["empty_streak"] += 1
                if s["empty_streak"] == DEAD_AFTER_EMPTY_SWEEPS:
                    warnings.append(
                        f"Source '{name}' has returned nothing for "
                        f"{DEAD_AFTER_EMPTY_SWEEPS} consecutive checks. Its "
                        f"page layout may have changed, or it may be blocking "
                        f"us. Run: python -m vsm.main --once --dry-run"
                    )

            # Systematic timestamp corruption check.
            dated = [e for e in rows if e.reported_at is not None]
            if len(dated) >= 5:
                bad = sum(1 for e in dated
                          if (age_hours(e.reported_at, now) or 0) < -FUTURE_TOLERANCE_HOURS)
                frac = bad / len(dated)
                if frac >= SUSPECT_TIMESTAMP_FRACTION:
                    warnings.append(
                        f"Source '{name}': {bad}/{len(dated)} rows ({frac:.0%}) are "
                        f"dated in the future. Their data is unreliable right now, "
                        f"so those rows are being suppressed -- which means this "
                        f"monitor is much quieter than usual. Silence right now "
                        f"does NOT mean 'no slots'. Check the site manually."
                    )

        self._save()
        return [w for w in warnings if self._should_warn(w)]

    def _should_warn(self, message: str) -> bool:
        """Rate-limit each distinct warning to once per day."""
        key = str(abs(hash(message[:60])))
        warned = self.state.setdefault("warned", {})
        last = warned.get(key, 0)
        if time.time() - last < WARN_COOLDOWN_SECONDS:
            return False
        warned[key] = time.time()
        self._save()
        return True

    def summary(self) -> str:
        lines = []
        for name, s in sorted(self.state.get("sources", {}).items()):
            last = s.get("last_ok")
            ago = f"{(time.time() - last) / 3600:.1f}h ago" if last else "never"
            lines.append(f"  {name:14} last usable data: {ago:14} "
                         f"empty streak: {s.get('empty_streak', 0)}")
        return "\n".join(lines) or "  (no sweeps recorded yet)"
