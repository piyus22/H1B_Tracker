#!/usr/bin/env python3
"""Interactive setup for how alerts reach you.

    python setup_notifications.py

Walks through each channel, validates what you type, writes credentials to
.env (chmod 600), enables the channel in your config file, and offers to send
a real test message so you find out now rather than during a slot rush.

Re-run it any time to add a channel or change an address.
"""
from __future__ import annotations

import getpass
import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

ENV = Path(".env")
B, N, G, R, Y, D = "\033[1m", "\033[0m", "\033[32m", "\033[31m", "\033[33m", "\033[2m"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}$")
E164_RE = re.compile(r"^\+[1-9]\d{7,14}$")


# --------------------------------------------------------------------- helpers

def ask(prompt: str, default: str = "", secret: bool = False) -> str:
    suffix = f" {D}[{default}]{N}" if default else ""
    try:
        raw = (getpass.getpass if secret else input)(f"  {prompt}{suffix}: ")
    except (EOFError, KeyboardInterrupt):
        print("\n  Cancelled.")
        raise SystemExit(1)
    return (raw or default).strip()


def yes(prompt: str, default: bool = False) -> bool:
    d = "Y/n" if default else "y/N"
    while True:
        a = ask(f"{prompt} ({d})").lower()
        if not a:
            return default
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False
        print(f"  {Y}Please answer y or n.{N}")


def read_env() -> dict:
    out = {}
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def write_env(values: dict) -> None:
    """Merge values into .env, preserving comments and unrelated keys."""
    lines = ENV.read_text().splitlines() if ENV.exists() else []
    seen = set()
    out = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in values:
                out.append(f"{k}={values[k]}")
                seen.add(k)
                continue
        out.append(line)
    for k, v in values.items():
        if k not in seen:
            out.append(f"{k}={v}")
    ENV.write_text("\n".join(out).rstrip() + "\n")
    os.chmod(ENV, 0o600)


def set_config(path: str, dotted: str, value) -> None:
    """Flip a nested key in a YAML config, preserving comments where possible.

    Deliberately line-based rather than a yaml round-trip: PyYAML would strip
    every explanatory comment out of the config, and those comments are half
    the value of the file.
    """
    p = Path(path)
    if not p.exists():
        return
    parts = dotted.split(".")
    leaf = parts[-1]
    lines = p.read_text().splitlines()

    # Find the parent block, then the leaf within it.
    depth = 0
    for i, line in enumerate(lines):
        stripped = line.strip()
        if depth < len(parts) - 1 and stripped.startswith(parts[depth] + ":"):
            # Inline mapping, e.g.  sms:  { enabled: false }
            if depth == len(parts) - 2 and "{" in line:
                new = re.sub(rf"{leaf}\s*:\s*[^,}}]+",
                             f"{leaf}: {_yaml(value)}", line)
                lines[i] = new
                p.write_text("\n".join(lines) + "\n")
                return
            depth += 1
            continue
        if depth == len(parts) - 1 and stripped.startswith(leaf + ":"):
            indent = line[: len(line) - len(line.lstrip())]
            comment = ""
            if "#" in line:
                comment = "  " + line[line.index("#"):]
            lines[i] = f"{indent}{leaf}: {_yaml(value)}{comment}"
            p.write_text("\n".join(lines) + "\n")
            return


def _yaml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "[" + ", ".join(f'"{x}"' for x in v) + "]"
    return str(v)


CONFIGS = ["config.safe.yaml", "config.yaml"]


def enable_everywhere(dotted: str, value=True) -> None:
    for c in CONFIGS:
        set_config(c, dotted, value)


# ---------------------------------------------------------------- the channels

def setup_ntfy(env: dict) -> bool:
    print(f"\n{B}1. Phone push notification (ntfy){N}  {G}free, fastest (~2 seconds){N}")
    print("   The recommended primary channel.\n")

    existing = env.get("NTFY_TOPIC", "")
    if existing:
        print(f"   Already set up: {B}{existing}{N}")
        if not yes("   Generate a new one?", False):
            return True

    topic = "visa-" + secrets.token_urlsafe(12)
    print(f"""
   Your private channel name is:

       {B}{topic}{N}

   {Y}Treat this like a password{N} - anyone who knows it can read your alerts.

   On your phone:
     1. Install the free app "ntfy" (App Store / Play Store)
     2. Open it, tap "+", subscribe to a topic
     3. Enter exactly:  {B}{topic}{N}
     4. Allow notifications when prompted
""")
    ask("Press Return once you've subscribed")
    write_env({"NTFY_TOPIC": topic})
    enable_everywhere("ntfy.enabled", True)
    print(f"   {G}Saved.{N}")
    return True


def setup_email(env: dict) -> bool:
    print(f"\n{B}2. Email{N}  {G}free{N}, but phone email push can lag several minutes")
    print("   Good as a backup and for a written record.\n")

    if not yes("   Set up email alerts?", True):
        return False

    while True:
        addr = ask("Your Gmail address", env.get("SMTP_USER", ""))
        if EMAIL_RE.match(addr):
            break
        print(f"   {R}That doesn't look like an email address.{N}")

    to = ask("Send alerts TO (Return = same address)", addr)
    if not EMAIL_RE.match(to):
        to = addr

    if addr.endswith("@gmail.com"):
        print(f"""
   {Y}Gmail needs an App Password, NOT your normal password.{N}
   Your normal password will be rejected.

     1. Go to  myaccount.google.com/apppasswords
     2. (2-Step Verification must be on first)
     3. Create one named "visa monitor"
     4. Copy the 16-character code it shows you
""")
    pw = ask("App password (hidden as you type)", secret=True)
    pw = pw.replace(" ", "")          # Google displays it in groups of 4
    if not pw:
        print(f"   {Y}Skipped - no password entered. Email stays off.{N}")
        return False
    if addr.endswith("@gmail.com") and len(pw) != 16:
        print(f"   {Y}Warning: Gmail app passwords are 16 characters; "
              f"yours is {len(pw)}. Continuing, but expect an auth error.{N}")

    write_env({"SMTP_USER": addr, "SMTP_PASS": pw})
    for c in CONFIGS:
        set_config(c, "email.enabled", True)
        set_config(c, "email.to_addrs", [to])
    print(f"   {G}Saved.{N} Alerts will go to {to}")
    return True


def setup_sms(env: dict) -> bool:
    print(f"\n{B}3. SMS and phone call{N}  {R}PAID{N} - roughly 1-2 US cents each")
    print("   A phone call is the only channel that reliably wakes you at 3am.")
    print(f"   {D}Needs a Twilio account (twilio.com). Trial credit covers a few hundred.{N}\n")

    if not yes("   Set up SMS / phone calls?", False):
        print(f"   {D}Skipped. Push and email are already free and instant.{N}")
        return False

    sid = ask("Twilio Account SID (starts AC...)", env.get("TWILIO_SID", ""))
    if not sid.startswith("AC"):
        print(f"   {Y}That doesn't look like a Twilio SID. Skipping.{N}")
        return False
    token = ask("Twilio Auth Token (hidden)", secret=True)
    if not token:
        print(f"   {Y}No token entered. Skipping.{N}")
        return False

    frm = ask("Your Twilio phone number, e.g. +12025550123",
              env.get("TWILIO_FROM", ""))
    if not E164_RE.match(frm):
        print(f"   {Y}Must be in +country-code format. Skipping.{N}")
        return False

    while True:
        to = ask("YOUR mobile number, e.g. +919876543210")
        if E164_RE.match(to):
            break
        print(f"   {R}Must start with + and the country code (+91 for India).{N}")

    write_env({"TWILIO_SID": sid, "TWILIO_TOKEN": token, "TWILIO_FROM": frm})
    for c in CONFIGS:
        set_config(c, "sms.enabled", True)
        set_config(c, "sms.to_numbers", [to])
        set_config(c, "call.enabled", yes("   Also place a voice call for "
                                          "high-confidence slots?", True))
        set_config(c, "call.to_numbers", [to])
    print(f"   {G}Saved.{N} SMS to {to}")
    print(f"   {D}Note: SMS fires above 0.70 confidence, calls above 0.85, "
          f"capped per hour so a data burst can't cost you money.{N}")
    return True


def setup_telegram(env: dict) -> bool:
    print(f"\n{B}4. Telegram bot{N}  {G}free, instant{N}")
    print("   Alternative to ntfy if you already live in Telegram.\n")
    if not yes("   Set up a Telegram bot?", False):
        return False

    print(f"""
     1. Open Telegram, search for  {B}@BotFather{N}
     2. Send  /newbot  and follow the prompts
     3. Copy the token it gives you
     4. Message your new bot once (so it may reply to you)
     5. Search for  {B}@userinfobot{N}, send it anything, copy your Id
""")
    token = ask("Bot token", env.get("TG_BOT_TOKEN", ""))
    chat = ask("Your chat id (a number)", env.get("TG_BOT_CHAT_ID", ""))
    if not token or not chat:
        print(f"   {Y}Skipped.{N}")
        return False
    write_env({"TG_BOT_TOKEN": token, "TG_BOT_CHAT_ID": chat})
    enable_everywhere("telegram_bot.enabled", True)
    print(f"   {G}Saved.{N}")
    return True


# --------------------------------------------------------------------- driver

def main() -> int:
    print(f"""
{B}=========================================================={N}
{B}  How should the monitor reach you?{N}
{B}=========================================================={N}

  Pick as many as you like. You can re-run this any time.
  {D}Everything is stored in .env on this computer only.{N}
""")
    if not ENV.exists() and Path(".env.example").exists():
        ENV.write_text(Path(".env.example").read_text())
        os.chmod(ENV, 0o600)

    env = read_env()
    setup_ntfy(env)
    setup_email(read_env())
    setup_sms(read_env())
    setup_telegram(read_env())

    # Show the result, using the app's own validation so what we print is what
    # will actually happen at 3am -- not what this script hoped would happen.
    print(f"\n{B}=========================================================={N}")
    from vsm import config as cm
    cfg = cm.load("config.safe.yaml")
    notes = cm.validate(cfg)

    active = []
    for name in ("ntfy", "email", "telegram_bot", "sms", "call"):
        chan = getattr(cfg.notifications, name)
        if chan.enabled:
            active.append(name)
            detail = ""
            if name == "email":
                detail = " -> " + ", ".join(chan.to_addrs)
            elif name in ("sms", "call"):
                detail = " -> " + ", ".join(chan.to_numbers)
            print(f"  {G}ON {N} {name}{detail}")
    for name in ("ntfy", "email", "telegram_bot", "sms", "call"):
        if name not in active:
            print(f"  {D}off  {name}{N}")

    for note in notes:
        print(f"  {Y}! {note}{N}")

    if not active:
        print(f"\n  {R}Nothing is configured - no alert can reach you.{N}")
        print("  Re-run this and set up at least the ntfy push channel.\n")
        return 1

    print()
    if yes("  Send a real test message through all of these now?", True):
        from vsm.main import send_test
        from vsm.store import Store
        send_test(cfg, Store(cfg.state_db))
        print(f"\n  {B}Check your phone and inbox.{N} Anything showing 'failed' "
              f"above needs fixing before you rely on it.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
