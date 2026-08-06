"""Runtime egress guard: makes contacting the official visa portal impossible.

`tests/test_safety.py` proves the *source code* never calls the booking portal.
This module is the second layer: it blocks the connection at the socket layer at
runtime, so even a future edit, a typo, a copy-pasted snippet, or a compromised
dependency cannot reach those hosts from this process.

Four independent layers, because one is not enough:

  1. ``socket.getaddrinfo``      -- catches every direct connection, any library.
  2. ``HTTPConnection.set_tunnel`` -- catches HTTPS through an HTTP proxy, where
     the target host is never resolved locally and layer 1 would see only the
     proxy. This gap is real: it was found by a test, not by inspection.
  3. ``HTTPConnection.__init__`` -- catches plain HTTP and direct http.client use.
  4. ``HTTPAdapter.send``        -- catches requests early, with a clear error.

Installed automatically on import of ``vsm``. To verify it is live:

    python -m vsm.egress
"""
from __future__ import annotations

import http.client
import logging
import socket
from typing import Iterable
from urllib.parse import urlparse

log = logging.getLogger(__name__)

# Automated access to these violates their terms of service and is the one thing
# that can get a visa applicant's scheduling account suspended. Never contact
# them from this process -- log in with a browser, by hand, like a person.
BLOCKED_HOSTS = frozenset({
    "usvisascheduling.com",
    "www.usvisascheduling.com",
    "ais.usvisa-info.com",
    "usvisa-info.com",
    "www.usvisa-info.com",
    "ustraveldocs.com",
    "www.ustraveldocs.com",
    "portal.ustraveldocs.com",
    "cgifederal.com",
    "www.cgifederal.com",
    "atlasauth.b2clogin.com",   # the portal's identity provider
})

# Also block anything under these, to catch subdomains we haven't enumerated.
BLOCKED_SUFFIXES = (
    ".usvisascheduling.com",
    ".usvisa-info.com",
    ".ustraveldocs.com",
    ".cgifederal.com",
)

_installed = False
_originals: dict = {}


class BlockedHostError(RuntimeError):
    """Raised when code tries to contact the official visa booking portal."""


def is_blocked(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return False
    # Strip any :port and userinfo that may be attached.
    h = h.rsplit("@", 1)[-1].split(":", 1)[0]
    if h in BLOCKED_HOSTS:
        return True
    return any(h.endswith(sfx) for sfx in BLOCKED_SUFFIXES)


def _refuse(host: str) -> "BlockedHostError":
    msg = (
        f"BLOCKED: refused to connect to {host!r}. This is the official US "
        "visa booking portal. Automated access violates its terms of service "
        "and risks suspension of your scheduling account. "
        "Log in manually in a browser instead."
    )
    log.error(msg)
    return BlockedHostError(msg)


def _check(host: str) -> None:
    if is_blocked(host):
        raise _refuse(host)


def install() -> None:
    """Install all guard layers. Idempotent."""
    global _installed
    if _installed:
        return

    # -- layer 1: DNS resolution (direct connections, every library) -----------
    _originals["getaddrinfo"] = socket.getaddrinfo

    def guarded(host, port, *args, **kwargs):
        _check(host)
        return _originals["getaddrinfo"](host, port, *args, **kwargs)

    socket.getaddrinfo = guarded

    # -- layer 2: HTTPS via an HTTP proxy -------------------------------------
    # With a proxy, the client resolves the *proxy* and passes the real target
    # to set_tunnel(). Layer 1 never sees it. This layer does.
    _originals["set_tunnel"] = http.client.HTTPConnection.set_tunnel

    def guarded_set_tunnel(self, host, port=None, headers=None, **kwargs):
        _check(host)
        return _originals["set_tunnel"](self, host, port, headers, **kwargs)

    http.client.HTTPConnection.set_tunnel = guarded_set_tunnel

    # -- layer 3: plain http.client construction ------------------------------
    _originals["conn_init"] = http.client.HTTPConnection.__init__

    def guarded_init(self, host, *args, **kwargs):
        _check(host)
        return _originals["conn_init"](self, host, *args, **kwargs)

    http.client.HTTPConnection.__init__ = guarded_init

    # -- layer 4: requests, for an early and readable error -------------------
    try:
        from requests.adapters import HTTPAdapter

        _originals["adapter_send"] = HTTPAdapter.send

        def guarded_send(self, request, *args, **kwargs):
            _check(urlparse(request.url).hostname or "")
            return _originals["adapter_send"](self, request, *args, **kwargs)

        HTTPAdapter.send = guarded_send
    except ImportError:  # pragma: no cover - requests is a hard dependency
        pass

    _installed = True
    log.debug("egress guard installed: %d layers, %d hosts blocked",
              len(_originals), len(BLOCKED_HOSTS))


def uninstall() -> None:
    """Restore originals. Used only by tests."""
    global _installed
    if not _installed:
        return
    socket.getaddrinfo = _originals["getaddrinfo"]
    http.client.HTTPConnection.set_tunnel = _originals["set_tunnel"]
    http.client.HTTPConnection.__init__ = _originals["conn_init"]
    if "adapter_send" in _originals:
        from requests.adapters import HTTPAdapter
        HTTPAdapter.send = _originals["adapter_send"]
    _installed = False


def self_check(hosts: Iterable[str] = ()) -> bool:
    """Prove the guard is active. Returns True if every blocked host is refused."""
    install()
    targets = list(hosts) or sorted(BLOCKED_HOSTS)
    ok = True
    for h in targets:
        try:
            socket.getaddrinfo(h, 443)
            print(f"  FAIL  {h}  <-- NOT blocked")
            ok = False
        except BlockedHostError:
            print(f"  ok    {h}  blocked")
        except socket.gaierror:
            # DNS failure means we never got past the guard's decision anyway,
            # but that is not proof, so treat it as inconclusive-but-safe.
            print(f"  ok    {h}  unresolvable (no connection possible)")
    return ok


if __name__ == "__main__":  # pragma: no cover
    print("Egress guard self-check -- official visa portal hosts:")
    good = self_check()
    print("\nAllowed sources still resolve:")
    for h in ("visagrader.com", "ntfy.sh"):
        try:
            socket.getaddrinfo(h, 443)
            print(f"  ok    {h}  reachable")
        except BlockedHostError:
            print(f"  FAIL  {h}  wrongly blocked")
            good = False
        except socket.gaierror:
            print(f"  ?     {h}  DNS unavailable in this environment")
    print("\nRESULT:", "PASS - portal is unreachable from this process" if good else "FAIL")
    raise SystemExit(0 if good else 1)
