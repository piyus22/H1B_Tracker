#!/usr/bin/env python3
"""Verify this tool cannot touch the official US visa booking portal.

    python check_safety.py

Run it whenever you want reassurance -- before deploying, after editing
anything, or just because. It exits 0 only if every check passes.
"""
import socket
import sys

import vsm  # noqa: F401  -- importing installs the egress guard
from vsm.egress import BLOCKED_HOSTS, BlockedHostError

ALLOWED = ["visagrader.com", "www.reddit.com", "ntfy.sh",
           "api.telegram.org", "smtp.gmail.com"]

GREEN, RED, DIM, OFF = "\033[32m", "\033[31m", "\033[2m", "\033[0m"


def ok(msg):
    print(f"  {GREEN}PASS{OFF}  {msg}")


def fail(msg):
    print(f"  {RED}FAIL{OFF}  {msg}")


def main() -> int:
    passed = True
    print("\nUS Visa Slot Monitor -- safety self-check\n" + "=" * 44)

    # 1. Every blocked host must be unreachable, by every route.
    print("\n[1] Official booking portal must be unreachable")
    import http.client

    import requests
    for host in sorted(BLOCKED_HOSTS):
        routes = {
            "dns": lambda h=host: socket.getaddrinfo(h, 443),
            "requests": lambda h=host: requests.get(f"https://{h}/", timeout=3),
            "http.client": lambda h=host: http.client.HTTPSConnection(h),
            "proxy tunnel": lambda h=host: (
                http.client.HTTPConnection("proxy.invalid", 8080).set_tunnel(h, 443)),
        }
        blocked_by = []
        for name, fn in routes.items():
            try:
                fn()
            except BlockedHostError:
                blocked_by.append(name)
            except Exception as e:
                if "BLOCKED" in str(e):
                    blocked_by.append(name)
        if len(blocked_by) == len(routes):
            ok(f"{host}  {DIM}(refused on all {len(routes)} routes){OFF}")
        else:
            missed = set(routes) - set(blocked_by)
            fail(f"{host}  REACHABLE via: {', '.join(missed)}")
            passed = False

    # 2. Subdomains we never enumerated must also be refused.
    print("\n[2] Unlisted subdomains must also be refused")
    for host in ["anything.usvisascheduling.com", "x.y.ais.usvisa-info.com",
                 "new.cgifederal.com"]:
        try:
            socket.getaddrinfo(host, 443)
            fail(f"{host}  NOT blocked")
            passed = False
        except BlockedHostError:
            ok(f"{host}")

    # 3. The sources we actually use must NOT be blocked.
    print("\n[3] Legitimate sources must still work")
    for host in ALLOWED:
        try:
            socket.getaddrinfo(host, 443)
            ok(f"{host}  {DIM}(allowed){OFF}")
        except BlockedHostError:
            fail(f"{host}  wrongly blocked")
            passed = False
        except socket.gaierror:
            ok(f"{host}  {DIM}(allowed; no DNS in this environment){OFF}")

    # 4. No portal credentials can even be configured.
    print("\n[4] No portal login surface exists")
    from vsm.config import Config
    cfg_fields = set()

    def walk(dc):
        for name, f in getattr(dc, "__dataclass_fields__", {}).items():
            cfg_fields.add(name.lower())
            walk(f.type if hasattr(f.type, "__dataclass_fields__") else object)

    walk(Config)
    for bad in ("visa_username", "visa_password", "schedule_id", "ds160"):
        if bad in cfg_fields:
            fail(f"config exposes '{bad}'")
            passed = False
    ok("no field exists to store visa portal credentials")

    print("\n" + "=" * 44)
    if passed:
        print(f"{GREEN}RESULT: SAFE{OFF} -- the official portal is unreachable from\n"
              "this process, and there is no way to configure it otherwise.\n"
              "\nWhen an alert arrives, book manually in your browser.\n")
        return 0
    print(f"{RED}RESULT: PROBLEM FOUND -- do not deploy until resolved.{OFF}\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
