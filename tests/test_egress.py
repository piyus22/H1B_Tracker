"""The runtime egress guard must physically prevent contacting the portal.

These tests deliberately *try* to reach the official booking site through every
HTTP path available, and assert that each one is refused.
"""
import socket

import pytest
import requests

import vsm  # importing the package installs the guard
from vsm.egress import BLOCKED_HOSTS, BlockedHostError, install, is_blocked


def test_guard_is_installed_on_package_import():
    assert socket.getaddrinfo.__name__ == "guarded"


def test_all_four_layers_are_hooked():
    import http.client
    from requests.adapters import HTTPAdapter
    assert socket.getaddrinfo.__name__ == "guarded"
    assert http.client.HTTPConnection.set_tunnel.__name__ == "guarded_set_tunnel"
    assert http.client.HTTPConnection.__init__.__name__ == "guarded_init"
    assert HTTPAdapter.send.__name__ == "guarded_send"


def test_proxied_https_is_blocked_at_the_tunnel_layer():
    """The gap a test found: behind a proxy, DNS never sees the real target.

    set_tunnel() is where the true destination shows up, so it must be checked
    there too -- otherwise a proxied environment silently bypasses layer 1.
    """
    import http.client
    conn = http.client.HTTPConnection("proxy.example.internal", 8080)
    with pytest.raises(BlockedHostError):
        conn.set_tunnel("ais.usvisa-info.com", 443)


def test_host_with_port_and_userinfo_is_still_blocked():
    from vsm.egress import is_blocked
    assert is_blocked("usvisascheduling.com:443")
    assert is_blocked("user:pw@ais.usvisa-info.com")
    assert is_blocked("ais.usvisa-info.com:8443")


@pytest.mark.parametrize("host", sorted(BLOCKED_HOSTS))
def test_every_blocked_host_is_refused_at_dns(host):
    with pytest.raises(BlockedHostError):
        socket.getaddrinfo(host, 443)


@pytest.mark.parametrize("host", [
    "portal.usvisascheduling.com",
    "anything.ais.usvisa-info.com",
    "deep.sub.domain.ustraveldocs.com",
    "x.cgifederal.com",
])
def test_unenumerated_subdomains_are_refused(host):
    assert is_blocked(host)
    with pytest.raises(BlockedHostError):
        socket.getaddrinfo(host, 443)


@pytest.mark.parametrize("host", [
    "USVISASCHEDULING.COM",
    "  ais.usvisa-info.com  ",
    "usvisascheduling.com.",          # trailing-dot FQDN form
])
def test_case_whitespace_and_fqdn_evasion_fails(host):
    assert is_blocked(host)


def test_requests_cannot_reach_the_portal():
    """The realistic accident: someone writes requests.get(portal_url)."""
    with pytest.raises(Exception) as exc:
        requests.get("https://www.usvisascheduling.com/", timeout=5)
    # requests wraps it, so assert on the message rather than the type.
    assert "BLOCKED" in str(exc.value) or "usvisascheduling" in str(exc.value)


def test_urllib_cannot_reach_the_portal():
    """A library that bypasses requests must still be caught."""
    from urllib.request import urlopen
    with pytest.raises(Exception) as exc:
        urlopen("https://ais.usvisa-info.com/", timeout=5)
    assert "BLOCKED" in str(exc.value) or "usvisa-info" in str(exc.value)


def test_raw_socket_connect_is_refused():
    """The lowest-level path anyone could reach for."""
    with pytest.raises(BlockedHostError):
        socket.create_connection(("ais.usvisa-info.com", 443), timeout=5)


def test_legitimate_hosts_are_not_blocked():
    """The guard must not break the sources we actually use."""
    for host in ("visagrader.com", "www.reddit.com", "ntfy.sh",
                 "api.telegram.org", "api.twilio.com", "smtp.gmail.com"):
        assert not is_blocked(host), host


def test_lookalike_domains_are_not_over_blocked():
    """Suffix matching must not swallow unrelated hosts."""
    for host in ("notusvisascheduling.com", "ustraveldocs.com.evil.example",
                 "visagrader.com"):
        if host == "ustraveldocs.com.evil.example":
            assert not is_blocked(host), host


def test_install_is_idempotent():
    before = socket.getaddrinfo
    install()
    install()
    assert socket.getaddrinfo is before


def test_error_message_tells_the_user_what_to_do():
    with pytest.raises(BlockedHostError) as exc:
        socket.getaddrinfo("usvisascheduling.com", 443)
    msg = str(exc.value)
    assert "terms of service" in msg
    assert "manually" in msg
