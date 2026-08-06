"""Notification fan-out: ntfy push, email, Twilio SMS and voice call.

Latency, fastest to slowest, in practice:
  ntfy push  ~1-3s   (free)
  Telegram   ~1-3s   (free)
  SMS        ~5-30s  (paid)
  voice call ~10-40s (paid, but it actually wakes you up)
  email      ~10s-5m (free, but push delivery is at your mail app's mercy)

Every notifier is best-effort and isolated: one failing channel must never
prevent the others from firing.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import List

import requests

from .models import SlotEvent

log = logging.getLogger(__name__)


def build_body(events: List[SlotEvent]) -> str:
    lines = []
    for ev in events:
        lines.append(f"* {ev.headline()}")
        lines.append(f"    source: {ev.source}  confidence: {ev.confidence:.2f}")
        try:
            from .scoring import explain
            lines.append(f"    {explain(ev)}")
        except Exception:
            pass
        if ev.reported_at:
            lines.append(f"    reported: {ev.reported_at:%Y-%m-%d %H:%M}")
        if ev.url:
            lines.append(f"    {ev.url}")
        snippet = " ".join(ev.raw.split())[:200]
        if snippet:
            lines.append(f"    \"{snippet}\"")
        lines.append("")
    lines.append("Book at: https://www.usvisascheduling.com/  (verify before trusting)")
    return "\n".join(lines)


def build_title(events: List[SlotEvent]) -> str:
    if len(events) == 1:
        return f"Visa slot: {events[0].headline()}"
    posts = sorted({e.consulate for e in events})
    return f"{len(events)} visa slots: {', '.join(posts[:3])}"


# --------------------------------------------------------------------------- ntfy

def send_ntfy(cfg, title: str, body: str) -> bool:
    """Free push to phone. Topic names are public URLs -- use a random one."""
    try:
        r = requests.post(
            f"{cfg.server.rstrip('/')}/{cfg.topic}",
            data=body.encode("utf-8"),
            headers={
                "Title": title.encode("ascii", "ignore").decode(),
                "Priority": str(cfg.priority),
                "Tags": "rotating_light",
            },
            timeout=15,
        )
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        log.error("ntfy send failed: %s", e)
        return False


# -------------------------------------------------------------------------- email

def send_email(cfg, title: str, body: str) -> bool:
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = cfg.from_addr
    msg["To"] = ", ".join(cfg.to_addrs)
    msg.set_content(body)
    try:
        ctx = ssl.create_default_context()
        if cfg.use_ssl:
            with smtplib.SMTP_SSL(cfg.host, cfg.port, context=ctx, timeout=25) as s:
                s.login(cfg.username, cfg.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg.host, cfg.port, timeout=25) as s:
                s.starttls(context=ctx)
                s.login(cfg.username, cfg.password)
                s.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError) as e:
        log.error("email send failed: %s", e)
        return False


# ------------------------------------------------------------------------- twilio

def send_sms(cfg, text: str) -> bool:
    url = f"https://api.twilio.com/2010-04-01/Accounts/{cfg.account_sid}/Messages.json"
    ok = True
    for to in cfg.to_numbers:
        try:
            r = requests.post(
                url,
                auth=(cfg.account_sid, cfg.auth_token),
                data={"From": cfg.from_number, "To": to, "Body": text[:1500]},
                timeout=20,
            )
            r.raise_for_status()
        except requests.RequestException as e:
            log.error("sms to %s failed: %s", to, e)
            ok = False
    return ok


def send_call(cfg, text: str) -> bool:
    """Places a voice call that reads the alert aloud. This is the 3am channel."""
    url = f"https://api.twilio.com/2010-04-01/Accounts/{cfg.account_sid}/Calls.json"
    safe = (text.replace("&", " and ").replace("<", " ").replace(">", " "))[:600]
    twiml = f"<Response><Say voice='alice'>{safe}</Say><Pause length='1'/><Say voice='alice'>{safe}</Say></Response>"
    ok = True
    for to in cfg.to_numbers:
        try:
            r = requests.post(
                url,
                auth=(cfg.account_sid, cfg.auth_token),
                data={"From": cfg.from_number, "To": to, "Twiml": twiml},
                timeout=20,
            )
            r.raise_for_status()
        except requests.RequestException as e:
            log.error("call to %s failed: %s", to, e)
            ok = False
    return ok


# ----------------------------------------------------------------------- telegram

def send_telegram_bot(cfg, title: str, body: str) -> bool:
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{cfg.bot_token}/sendMessage",
            json={
                "chat_id": cfg.chat_id,
                "text": f"*{title}*\n\n```\n{body[:3500]}\n```",
                "parse_mode": "Markdown",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        log.error("telegram bot send failed: %s", e)
        return False


# ----------------------------------------------------------------------- dispatch

def dispatch(cfg, store, events: List[SlotEvent]) -> dict:
    """Fire every enabled channel, respecting per-channel hourly budgets."""
    if not events:
        return {}

    title = build_title(events)
    body = build_body(events)
    short = f"{title}. " + "; ".join(e.headline() for e in events[:3])
    results = {}

    n = cfg.notifications
    plan = [
        ("ntfy", n.ntfy, lambda: send_ntfy(n.ntfy, title, body)),
        ("telegram_bot", n.telegram_bot, lambda: send_telegram_bot(n.telegram_bot, title, body)),
        ("email", n.email, lambda: send_email(n.email, title, body)),
        ("sms", n.sms, lambda: send_sms(n.sms, short)),
        ("call", n.call, lambda: send_call(n.call, short)),
    ]

    for name, chan_cfg, fn in plan:
        if not (chan_cfg and chan_cfg.enabled):
            continue
        # High-cost channels only fire for high-confidence hits.
        best = max(e.confidence for e in events)
        if best < getattr(chan_cfg, "min_confidence", 0.0):
            results[name] = "skipped:low-confidence"
            continue
        if not store.can_send(name, getattr(chan_cfg, "max_per_hour", 0)):
            results[name] = "skipped:rate-limited"
            log.warning("%s rate limit hit; suppressing", name)
            continue
        ok = False
        try:
            ok = fn()
        except Exception:
            log.exception("%s notifier crashed", name)
        results[name] = "sent" if ok else "failed"
        if ok:
            store.record_send(name)

    return results


def dispatch_health(cfg, store, warning: str) -> dict:
    """Send a health warning through the free channels only.

    Deliberately never uses SMS or a phone call: this is "your monitor may be
    broken", not "there is a slot". Waking someone at 3am for a scraper problem
    would train them to ignore the alerts that matter.
    """
    title = "Visa monitor: SOURCE PROBLEM"
    body = (
        f"{warning}\n\n"
        "This is NOT a slot alert. It means this tool may not be seeing slots "
        "right now, so do not treat quiet as good news -- check the official "
        "site manually until this clears."
    )
    n = cfg.notifications
    results = {}
    for name, chan, fn in (
        ("ntfy", n.ntfy, lambda: send_ntfy(n.ntfy, title, body)),
        ("email", n.email, lambda: send_email(n.email, title, body)),
        ("telegram_bot", n.telegram_bot,
         lambda: send_telegram_bot(n.telegram_bot, title, body)),
    ):
        if not (chan and chan.enabled):
            continue
        if not store.can_send(f"health:{name}", 2):   # at most 2/hour
            results[name] = "skipped:rate-limited"
            continue
        ok = False
        try:
            ok = fn()
        except Exception:
            log.exception("health notifier %s crashed", name)
        results[name] = "sent" if ok else "failed"
        if ok:
            store.record_send(f"health:{name}")
    return results
