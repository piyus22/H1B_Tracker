"""Telegram channel monitoring.

Two modes:

  * ``poll_once``  -- log in, read the last N messages of each configured
    channel, disconnect. Suitable for cron / GitHub Actions.
  * ``run_live``   -- stay connected and react to new messages in real time.
    Suitable for an always-on VM. This is the low-latency path.

Requires a Telegram *user* account (not a bot), because bots cannot read
channels they do not administer. You must already be a member of each channel
you list -- this reads what you can already see, nothing more.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Optional

from ..models import SlotEvent
from ..textparse import parse_free_text

log = logging.getLogger(__name__)

try:
    from telethon import TelegramClient, events  # type: ignore
    from telethon.errors import FloodWaitError  # type: ignore
    HAVE_TELETHON = True
except ImportError:  # pragma: no cover - optional dependency
    TelegramClient = None  # type: ignore
    events = None  # type: ignore
    FloodWaitError = None  # type: ignore
    HAVE_TELETHON = False

# Telegram flood-limits accounts that make bursty API calls, and repeated
# violations escalate to a temporary account restriction. These two settings are
# the difference between "reading channels" and "looking like a scraper bot".
PER_CHANNEL_DELAY = 2.0    # seconds between channels in a single sweep
MAX_FLOOD_WAIT = 300       # if Telegram asks for longer than this, give up


def _client(cfg) -> "TelegramClient":
    if not HAVE_TELETHON:
        raise RuntimeError("telethon is not installed: pip install telethon")
    return TelegramClient(cfg.session_path, cfg.api_id, cfg.api_hash)


async def poll_once(cfg, lookback_minutes: int = 15) -> List[SlotEvent]:
    """Read recent history from each channel.

    Prefer ``run_live`` where possible: an idle open connection costs Telegram
    almost nothing, whereas repeated history fetches are what triggers flood
    limits. This path exists for cron deployments that can't hold a connection.
    """
    out: List[SlotEvent] = []
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=lookback_minutes)

    client = _client(cfg)
    await client.start(phone=cfg.phone)
    try:
        for i, channel in enumerate(cfg.channels):
            if i:
                await asyncio.sleep(PER_CHANNEL_DELAY)
            try:
                async for msg in client.iter_messages(channel, limit=cfg.history_limit):
                    if msg.date and msg.date < cutoff:
                        break
                    out.extend(_to_events(msg, channel))
            except FloodWaitError as e:
                # Telegram is explicitly telling us to slow down. Obey and stop
                # the sweep -- pushing through here is how accounts get limited.
                log.warning(
                    "telegram FLOOD_WAIT %ss on %s; aborting this sweep", e.seconds, channel
                )
                if e.seconds > MAX_FLOOD_WAIT:
                    break
                await asyncio.sleep(min(e.seconds, MAX_FLOOD_WAIT))
                break
            except Exception as e:
                log.warning("telegram channel %s failed: %s", channel, e)
    finally:
        await client.disconnect()
    return out


async def run_live(cfg, on_events: Callable[[List[SlotEvent]], None]) -> None:
    """Stay connected; call ``on_events`` as soon as a matching message lands."""
    client = _client(cfg)

    @client.on(events.NewMessage(chats=cfg.channels))
    async def _handler(event):  # pragma: no cover - needs a live connection
        try:
            found = _to_events(event.message, _chat_name(event))
            if found:
                on_events(found)
        except Exception:
            log.exception("telegram handler error")

    await client.start(phone=cfg.phone)
    log.info("telegram live listener attached to %d channels", len(cfg.channels))
    await client.run_until_disconnected()


def _chat_name(event) -> str:
    chat = getattr(event, "chat", None)
    return getattr(chat, "username", None) or str(getattr(event, "chat_id", "unknown"))


def _to_events(msg, channel: str) -> List[SlotEvent]:
    text = getattr(msg, "message", None) or getattr(msg, "text", None) or ""
    if not text.strip():
        return []
    url = ""
    ch = str(channel).lstrip("@")
    if getattr(msg, "id", None) and not ch.startswith("-"):
        url = f"https://t.me/{ch}/{msg.id}"
    return parse_free_text(
        text,
        source=f"telegram:{ch}",
        url=url,
        reported_at=getattr(msg, "date", None) or datetime.now(timezone.utc),
    )


def poll_once_sync(cfg, lookback_minutes: int = 15) -> List[SlotEvent]:
    """Blocking wrapper so the cron path doesn't have to care about asyncio."""
    if not HAVE_TELETHON:
        log.warning("telethon not installed; skipping telegram source")
        return []
    try:
        return asyncio.run(poll_once(cfg, lookback_minutes))
    except Exception as e:
        log.warning("telegram poll failed: %s", e)
        return []
