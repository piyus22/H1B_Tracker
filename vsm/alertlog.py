"""Append-only log of every alert, so accuracy can be measured, not assumed.

Nobody can tell you this monitor's precision in advance -- it depends on which
sources you enable, which Telegram channels you join, and how VisaGrader's
crowdsourced data behaves in the weeks you happen to be looking.

So: record every alert with its score and reasoning. After a week, mark which
ones were real, and compute the actual number.

    python -m vsm.alertlog list          # recent alerts with their IDs
    python -m vsm.alertlog mark 7 real   # you checked, the slot was there
    python -m vsm.alertlog mark 8 false  # you checked, nothing there
    python -m vsm.alertlog stats         # precision, by source and confidence
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional

from .models import SlotEvent

DEFAULT_PATH = "alerts.jsonl"


def record(events: Iterable[SlotEvent], path: str = DEFAULT_PATH,
           now: Optional[datetime] = None) -> int:
    """Append one line per alerted event. Returns how many were written."""
    from .scoring import explain

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with p.open("a", encoding="utf-8") as fh:
        for ev in events:
            row = ev.to_dict()
            row["alerted_at"] = (now or datetime.now()).isoformat(timespec="seconds")
            row["why"] = explain(ev, now)
            row["outcome"] = None       # you fill this in later
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


def load(path: str = DEFAULT_PATH) -> List[dict]:
    p = Path(path)
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def save(rows: List[dict], path: str = DEFAULT_PATH) -> None:
    Path(path).write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def mark(index: int, outcome: str, path: str = DEFAULT_PATH) -> bool:
    """Record whether alert #index turned out to be a real, bookable slot."""
    if outcome not in ("real", "false"):
        raise ValueError("outcome must be 'real' or 'false'")
    rows = load(path)
    if not 0 <= index < len(rows):
        return False
    rows[index]["outcome"] = outcome
    save(rows, path)
    return True


def stats(path: str = DEFAULT_PATH) -> dict:
    """Precision overall, by source, and by confidence band."""
    rows = load(path)
    judged = [r for r in rows if r.get("outcome") in ("real", "false")]
    out = {
        "total_alerts": len(rows),
        "judged": len(judged),
        "unjudged": len(rows) - len(judged),
        "precision": None,
        "by_source": {},
        "by_confidence": {},
    }
    if not judged:
        return out

    real = sum(1 for r in judged if r["outcome"] == "real")
    out["precision"] = real / len(judged)

    def bucket(rs):
        r = sum(1 for x in rs if x["outcome"] == "real")
        return {"n": len(rs), "real": r, "precision": r / len(rs) if rs else None}

    srcs = {}
    for r in judged:
        srcs.setdefault(r["source"].split(":")[0], []).append(r)
    out["by_source"] = {k: bucket(v) for k, v in sorted(srcs.items())}

    bands = {"0.0-0.4": [], "0.4-0.6": [], "0.6-0.8": [], "0.8-1.0": []}
    for r in judged:
        c = r.get("confidence", 0)
        key = ("0.0-0.4" if c < 0.4 else "0.4-0.6" if c < 0.6
               else "0.6-0.8" if c < 0.8 else "0.8-1.0")
        bands[key].append(r)
    out["by_confidence"] = {k: bucket(v) for k, v in bands.items() if v}
    return out


def _cli(argv: List[str]) -> int:
    cmd = argv[0] if argv else "stats"
    path = DEFAULT_PATH

    if cmd == "list":
        rows = load(path)
        if not rows:
            print("No alerts logged yet.")
            return 0
        for i, r in enumerate(rows[-40:], start=max(0, len(rows) - 40)):
            mark_ = {"real": "[REAL] ", "false": "[FALSE]"}.get(r.get("outcome"), "[  ?  ]")
            print(f"{i:4} {mark_} conf={r.get('confidence', 0):.2f} "
                  f"{r.get('consulate')} {r.get('visa_type')} {r.get('appt_kind')} "
                  f"{r.get('slot_date')}  <- {r.get('source')}")
            print(f"       {r.get('why', '')}")
        return 0

    if cmd == "mark":
        if len(argv) < 3:
            print("usage: mark <index> <real|false>")
            return 2
        ok = mark(int(argv[1]), argv[2], path)
        print("recorded" if ok else "no such alert index")
        return 0 if ok else 1

    s = stats(path)
    print(f"\nAlerts logged : {s['total_alerts']}")
    print(f"Judged by you : {s['judged']}   (unjudged: {s['unjudged']})")
    if s["precision"] is None:
        print("\nNothing judged yet. After an alert, check the official site and run:")
        print("  python -m vsm.alertlog mark <index> real|false\n")
        return 0
    print(f"\nPRECISION: {s['precision']:.0%} of alerts were real, bookable slots\n")
    print("By source:")
    for k, v in s["by_source"].items():
        print(f"  {k:14} {v['real']:3}/{v['n']:<3} = {v['precision']:.0%}")
    print("\nBy confidence band:")
    for k, v in s["by_confidence"].items():
        print(f"  {k:14} {v['real']:3}/{v['n']:<3} = {v['precision']:.0%}")
    print("\nIf a band's precision is poor, raise filters.min_confidence past it.\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_cli(sys.argv[1:]))
