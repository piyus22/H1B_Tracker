"""Entry point.

    python -m vsm.main --once      # one sweep, then exit  (cron / GitHub Actions)
    python -m vsm.main --daemon    # poll forever          (always-on VM)
    python -m vsm.main --live      # daemon + real-time Telegram listener
    python -m vsm.main --test      # send a test alert through every channel
    python -m vsm.main --heartbeat # "still alive" summary, so silence is verifiable
    python -m vsm.main --dry-run   # sweep and print, notify nothing
"""
from __future__ import annotations

import argparse
import logging
import random
import sys
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import List

from . import config as configmod
from . import alertlog
from . import health as health_mod
from . import notify
from . import scoring
from .models import SlotEvent
from .sources import reddit as reddit_src
from .sources import telegram as tg_src
from .sources import visagrader as vg_src
from .store import Store

log = logging.getLogger("vsm")


def _fetchers(cfg) -> dict:
    """Build (and cache) polite HTTP clients rooted next to the state DB.

    Sharing them across sweeps keeps the backoff state and the connection pool
    alive, and puts http_state.json somewhere predictable rather than in cwd.
    """
    if not hasattr(cfg, "_fetcher_cache"):
        from .politeness import PoliteFetcher
        state_dir = str(Path(cfg.state_db).resolve().parent)
        cfg._fetcher_cache = {
            "visagrader": PoliteFetcher(state_dir, min_interval=90.0),
            "reddit": PoliteFetcher(state_dir, min_interval=600.0),
        }
    return cfg._fetcher_cache


def collect(cfg) -> List[SlotEvent]:
    """Run every enabled source. A broken source must not sink the sweep."""
    events: List[SlotEvent] = []
    s = cfg.sources
    fetchers = _fetchers(cfg)

    if s.visagrader.enabled:
        try:
            got = vg_src.fetch(fetcher=fetchers["visagrader"])
            log.info("visagrader: %d rows", len(got))
            events += got
        except Exception:
            log.exception("visagrader source failed")

    if s.reddit.enabled and s.reddit.subreddits:
        try:
            got = reddit_src.fetch(s.reddit.subreddits, fetcher=fetchers["reddit"])
            log.info("reddit: %d candidate posts", len(got))
            events += got
        except Exception:
            log.exception("reddit source failed")

    if s.telegram.enabled and s.telegram.channels:
        try:
            got = tg_src.poll_once_sync(s.telegram)
            log.info("telegram: %d candidate messages", len(got))
            events += got
        except Exception:
            log.exception("telegram source failed")

    return events


def apply_filters(cfg, events: List[SlotEvent]) -> List[SlotEvent]:
    f = cfg.filters
    want_visa = {v.upper() for v in f.visa_types}
    want_posts = {c.lower() for c in f.consulates}
    want_kinds = {k.lower() for k in f.appt_kinds}
    earliest = date.fromisoformat(f.earliest) if f.earliest else None
    latest = date.fromisoformat(f.latest) if f.latest else None

    out = []
    for ev in events:
        if ev.confidence < f.min_confidence:
            continue
        if want_visa and ev.visa_type.upper() not in want_visa:
            continue
        if want_posts and ev.consulate.lower() not in want_posts:
            continue
        if want_kinds and ev.appt_kind.lower() not in want_kinds:
            continue
        if ev.slot_date:
            if earliest and ev.slot_date < earliest:
                continue
            if latest and ev.slot_date > latest:
                continue
        out.append(ev)

    # Loudest first: confidence, then soonest appointment.
    out.sort(key=lambda e: (-e.confidence, e.slot_date or date.max))
    return out


def _enabled_source_names(cfg) -> List[str]:
    s, names = cfg.sources, []
    if s.visagrader.enabled:
        names.append("visagrader")
    if s.reddit.enabled and s.reddit.subreddits:
        names.append("reddit")
    if s.telegram.enabled and s.telegram.channels:
        names.append("telegram")
    return names


def sweep(cfg, store: Store, dry_run: bool = False) -> List[SlotEvent]:
    events = collect(cfg)

    # Health first, on the RAW events: a source that has gone blind or started
    # emitting corrupt timestamps must be reported, because silence from this
    # tool is otherwise indistinguishable from "no slots available".
    tracker = health_mod.HealthTracker(cfg.health_file)
    for warning in tracker.observe(events, _enabled_source_names(cfg)):
        log.warning("HEALTH: %s", warning)
        if not dry_run:
            notify.dispatch_health(cfg, store, warning)

    # Adjust confidence for report age, plausibility, and cross-source agreement
    # BEFORE filtering, so min_confidence acts on the corrected score. A row
    # whose "reported" timestamp is in the future gets heavily discounted here.
    scoring.rescore(events)

    matched = apply_filters(cfg, events)
    fresh = store.filter_new(matched)

    log.info("sweep: %d collected -> %d matched -> %d new",
             len(events), len(matched), len(fresh))

    if not fresh:
        return []

    batch = fresh[: cfg.filters.max_events_per_alert]
    if dry_run:
        print(notify.build_title(batch))
        print(notify.build_body(batch))
        return fresh

    results = notify.dispatch(cfg, store, batch)
    log.info("notified: %s", results)

    # Log what we sent so precision can be measured later, not guessed at.
    try:
        alertlog.record(batch, cfg.alert_log)
    except OSError as e:
        log.warning("could not write alert log: %s", e)
    return fresh


def run_daemon(cfg, store: Store, live_telegram: bool = False) -> None:
    if live_telegram and cfg.sources.telegram.enabled:
        _start_live_telegram(cfg, store)

    log.info("daemon started; polling every ~%ds", cfg.poll_seconds)
    last_heartbeat = 0.0
    while True:
        started = time.time()
        try:
            sweep(cfg, store)
        except Exception:
            log.exception("sweep failed; continuing")

        # Daily "still alive" ping, so a long quiet spell is distinguishable
        # from a monitor that died three weeks ago.
        if cfg.heartbeat_hours > 0 and \
                started - last_heartbeat >= cfg.heartbeat_hours * 3600:
            if last_heartbeat:      # skip the one at startup; --test covers that
                try:
                    send_heartbeat(cfg, store)
                except Exception:
                    log.exception("heartbeat failed; continuing")
            last_heartbeat = started
        # Jitter so we are not a perfectly periodic bot against these sites.
        nap = max(20, cfg.poll_seconds - (time.time() - started))
        time.sleep(nap + random.uniform(0, cfg.poll_seconds * 0.25))


def _start_live_telegram(cfg, store: Store) -> None:
    """Real-time Telegram listener on a background thread."""
    import asyncio

    def on_events(evs: List[SlotEvent]) -> None:
        scoring.rescore(evs)
        matched = apply_filters(cfg, evs)
        fresh = store.filter_new(matched)
        if fresh:
            log.info("live telegram hit: %d new", len(fresh))
            batch = fresh[: cfg.filters.max_events_per_alert]
            notify.dispatch(cfg, store, batch)
            alertlog.record(batch, cfg.alert_log)

    def runner() -> None:
        while True:
            try:
                asyncio.run(tg_src.run_live(cfg.sources.telegram, on_events))
            except Exception:
                log.exception("live telegram listener died; reconnecting in 60s")
                time.sleep(60)

    threading.Thread(target=runner, name="tg-live", daemon=True).start()


def send_heartbeat(cfg, store: Store) -> None:
    """Confirm the monitor is alive, and say when it last saw real data.

    Silence from a slot monitor is ambiguous: it means either "no slots" or
    "I stopped working weeks ago and nobody noticed". On GitHub Actions the
    second is a real risk -- scheduled workflows are auto-disabled after 60
    days without a commit. A weekly "still watching" message makes the
    difference observable.
    """
    from . import alertlog

    tracker = health_mod.HealthTracker(cfg.health_file)
    stats = alertlog.stats(cfg.alert_log)

    body = [
        "Your visa slot monitor is running.",
        "",
        f"Alerts sent so far : {stats['total_alerts']}",
    ]
    if stats["precision"] is not None:
        body.append(f"Your measured precision: {stats['precision']:.0%} "
                    f"({stats['judged']} judged)")
    body += ["", "Source status:", tracker.summary(), "",
             "If a source shows 'last usable data: never' or a very old time, "
             "this monitor is not actually watching anything -- investigate.",
             "",
             "You are receiving this weekly so that silence means "
             "'no slots', not 'the tool broke'."]

    text = "\n".join(body)
    n = cfg.notifications

    # A daily "still alive" ping must NOT buzz like a slot alert. Same urgency
    # for routine reassurance and a real opening would train you to ignore both.
    import dataclasses
    quiet_ntfy = dataclasses.replace(n.ntfy, priority=2) if n.ntfy.enabled else n.ntfy

    sent = {}
    for name, chan, fn in (
        ("ntfy", n.ntfy, lambda: notify.send_ntfy(quiet_ntfy, "Visa monitor: still watching", text)),
        ("email", n.email, lambda: notify.send_email(n.email, "Visa monitor: still watching", text)),
        ("telegram_bot", n.telegram_bot,
         lambda: notify.send_telegram_bot(n.telegram_bot, "Visa monitor: still watching", text)),
    ):
        if chan and chan.enabled:
            sent[name] = "sent" if fn() else "failed"
    print("Heartbeat:", sent or "(no channels enabled)")
    print(text)


def send_test(cfg, store: Store) -> None:
    demo = SlotEvent(
        source="self-test",
        consulate="Hyderabad",
        visa_type="H-1B",
        appt_kind="interview",
        slot_date=date.today(),
        count=2,
        reported_at=datetime.now(),
        raw="TEST ALERT - this is not a real slot. If you got this, your alerting works.",
        url="https://visagrader.com/us-visa-time-slots-availability/india-ind",
        confidence=1.0,
    )
    results = notify.dispatch(cfg, store, [demo])
    print("Test dispatch results:")
    for k, v in results.items():
        print(f"  {k:14s} {v}")
    if not results:
        print("  (no channels enabled -- check config.yaml)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="vsm", description="US visa slot monitor (India)")
    ap.add_argument("--config", default="config.yaml")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="single sweep then exit")
    mode.add_argument("--daemon", action="store_true", help="poll forever")
    mode.add_argument("--live", action="store_true", help="daemon + realtime telegram")
    mode.add_argument("--test", action="store_true", help="send a test alert")
    mode.add_argument("--heartbeat", action="store_true",
                      help="send a 'still alive' summary so silence is verifiable")
    ap.add_argument("--dry-run", action="store_true", help="collect and print, no alerts")
    args = ap.parse_args(argv)

    cfg = configmod.load(args.config)
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    # Switch off channels whose credentials are blank, so they don't fail
    # noisily on every sweep and drown the real signal.
    for note in configmod.validate(cfg):
        log.warning("%s", note)
    store = Store(cfg.state_db)

    if args.test:
        send_test(cfg, store)
    elif args.heartbeat:
        send_heartbeat(cfg, store)
    elif args.daemon or args.live:
        run_daemon(cfg, store, live_telegram=args.live)
    else:
        sweep(cfg, store, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
