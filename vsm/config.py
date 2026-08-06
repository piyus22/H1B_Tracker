"""Config loading.

Secrets never live in the YAML file. Anywhere a value may be sensitive, write
``${ENV_VAR}`` in config.yaml and the real value is read from the environment
(or a local .env). That keeps the repo safe to make public -- which matters,
because a public GitHub repo is what gets you unlimited free Actions minutes.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional

import yaml

_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)\}")


@dataclass
class TelegramSource:
    enabled: bool = False
    api_id: int = 0
    api_hash: str = ""
    phone: str = ""
    session_path: str = "tg.session"
    channels: List[str] = field(default_factory=list)
    history_limit: int = 60


@dataclass
class RedditSource:
    enabled: bool = False
    subreddits: List[str] = field(default_factory=list)


@dataclass
class VisaGraderSource:
    enabled: bool = True


@dataclass
class Sources:
    visagrader: VisaGraderSource = field(default_factory=VisaGraderSource)
    telegram: TelegramSource = field(default_factory=TelegramSource)
    reddit: RedditSource = field(default_factory=RedditSource)


@dataclass
class NtfyCfg:
    enabled: bool = False
    server: str = "https://ntfy.sh"
    topic: str = ""
    priority: int = 5
    min_confidence: float = 0.35
    max_per_hour: int = 40


@dataclass
class EmailCfg:
    enabled: bool = False
    host: str = "smtp.gmail.com"
    port: int = 465
    use_ssl: bool = True
    username: str = ""
    password: str = ""
    from_addr: str = ""
    to_addrs: List[str] = field(default_factory=list)
    min_confidence: float = 0.35
    max_per_hour: int = 20


@dataclass
class TwilioCfg:
    enabled: bool = False
    account_sid: str = ""
    auth_token: str = ""
    from_number: str = ""
    to_numbers: List[str] = field(default_factory=list)
    min_confidence: float = 0.7
    max_per_hour: int = 4


@dataclass
class TelegramBotCfg:
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    min_confidence: float = 0.35
    max_per_hour: int = 40


@dataclass
class Notifications:
    ntfy: NtfyCfg = field(default_factory=NtfyCfg)
    email: EmailCfg = field(default_factory=EmailCfg)
    sms: TwilioCfg = field(default_factory=TwilioCfg)
    call: TwilioCfg = field(default_factory=TwilioCfg)
    telegram_bot: TelegramBotCfg = field(default_factory=TelegramBotCfg)


@dataclass
class Filters:
    visa_types: List[str] = field(default_factory=lambda: ["H-1B"])
    consulates: List[str] = field(default_factory=list)   # empty = all
    appt_kinds: List[str] = field(default_factory=lambda: ["interview", "dropbox", "biometrics"])
    min_confidence: float = 0.35
    earliest: Optional[str] = None   # ISO date; ignore slots before this
    latest: Optional[str] = None     # ISO date; ignore slots after this
    max_events_per_alert: int = 12


@dataclass
class Config:
    poll_seconds: int = 90
    state_db: str = "state.db"
    alert_log: str = "alerts.jsonl"
    health_file: str = "health.json"
    heartbeat_hours: int = 24   # 0 disables the periodic "still alive" ping
    log_level: str = "INFO"
    sources: Sources = field(default_factory=Sources)
    filters: Filters = field(default_factory=Filters)
    notifications: Notifications = field(default_factory=Notifications)


def _expand(node: Any) -> Any:
    """Recursively replace ${VAR} with os.environ values."""
    if isinstance(node, str):
        def sub(m):
            return os.environ.get(m.group(1), "")
        return _ENV_RE.sub(sub, node)
    if isinstance(node, dict):
        return {k: _expand(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_expand(v) for v in node]
    return node


def _build(cls, data: Optional[dict]):
    """Shallow dataclass construction that ignores unknown keys."""
    if not data:
        return cls()
    known = {f.name for f in cls.__dataclass_fields__.values()}
    return cls(**{k: v for k, v in data.items() if k in known})


def load(path: str = "config.yaml") -> Config:
    _load_dotenv()
    raw = {}
    p = Path(path)
    if p.exists():
        raw = _expand(yaml.safe_load(p.read_text()) or {})

    s = raw.get("sources", {}) or {}
    n = raw.get("notifications", {}) or {}

    cfg = Config(
        poll_seconds=int(raw.get("poll_seconds", 90)),
        state_db=raw.get("state_db", "state.db"),
        alert_log=raw.get("alert_log", "alerts.jsonl"),
        health_file=raw.get("health_file", "health.json"),
        heartbeat_hours=int(raw.get("heartbeat_hours", 24)),
        log_level=raw.get("log_level", "INFO"),
        filters=_build(Filters, raw.get("filters")),
        sources=Sources(
            visagrader=_build(VisaGraderSource, s.get("visagrader")),
            telegram=_build(TelegramSource, s.get("telegram")),
            reddit=_build(RedditSource, s.get("reddit")),
        ),
        notifications=Notifications(
            ntfy=_build(NtfyCfg, n.get("ntfy")),
            email=_build(EmailCfg, n.get("email")),
            sms=_build(TwilioCfg, n.get("sms")),
            call=_build(TwilioCfg, n.get("call")),
            telegram_bot=_build(TelegramBotCfg, n.get("telegram_bot")),
        ),
    )
    if cfg.sources.telegram.api_id:
        cfg.sources.telegram.api_id = int(cfg.sources.telegram.api_id)
    return cfg


def _load_dotenv(path: str = ".env") -> None:
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), _clean_env_value(v))


def _clean_env_value(v: str) -> str:
    """Strip surrounding quotes and any trailing ` # comment`.

    The shipped .env.example annotates lines like::

        SMTP_PASS=          # Gmail APP PASSWORD, not your account password

    Without this, the password becomes the literal comment text and SMTP fails
    with a baffling authentication error. Quoted values are left untouched so a
    password containing '#' still works.
    """
    stripped = v.strip()
    if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in ("'", '"'):
        return stripped[1:-1]
    # Unquoted: '#' starts a comment when it opens the value or follows
    # whitespace. Scan the RAW value so a leading "   # note" is caught too;
    # scanning the stripped value would miss it. 'pa#ss' still survives.
    for i, ch in enumerate(v):
        if ch == "#" and (i == 0 or v[i - 1].isspace()):
            return v[:i].strip()
    return stripped


# Channels that cannot possibly work without these fields filled in. Enabling
# a channel with blank credentials produces a confusing "failed" on every sweep,
# so it is switched off with an explanation instead.
_REQUIRED_FIELDS = {
    "ntfy": ("topic",),
    "email": ("username", "password", "from_addr", "to_addrs"),
    "sms": ("account_sid", "auth_token", "from_number", "to_numbers"),
    "call": ("account_sid", "auth_token", "from_number", "to_numbers"),
    "telegram_bot": ("bot_token", "chat_id"),
}


def validate(cfg: "Config") -> List[str]:
    """Disable any channel missing required credentials. Returns notes."""
    notes = []
    for name, fields in _REQUIRED_FIELDS.items():
        chan = getattr(cfg.notifications, name, None)
        if not (chan and getattr(chan, "enabled", False)):
            continue
        missing = [f for f in fields if not getattr(chan, f, None)]
        if missing:
            chan.enabled = False
            notes.append(
                f"'{name}' notifications disabled - not configured yet "
                f"(missing: {', '.join(missing)})"
            )

    tg = cfg.sources.telegram
    if tg.enabled and not (tg.api_id and tg.api_hash and tg.channels):
        tg.enabled = False
        notes.append("telegram source disabled - needs api_id, api_hash and channels")

    if not any(getattr(getattr(cfg.notifications, n), "enabled", False)
               for n in _REQUIRED_FIELDS):
        notes.append(
            "WARNING: no notification channel is configured, so nothing can "
            "reach you. Run START_HERE.command, or set NTFY_TOPIC in .env"
        )
    return notes
