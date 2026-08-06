"""Tests for the interactive notification setup: env merging + YAML editing."""
import os, sys
from pathlib import Path
import pytest

sys.path.insert(0, os.getcwd())
import setup_notifications as sn


def test_write_env_preserves_comments_and_other_keys(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sn.ENV = Path(".env")
    sn.ENV.write_text("# a comment\nNTFY_TOPIC=old\nSMTP_USER=me@x.com\n")
    sn.write_env({"NTFY_TOPIC": "new-topic"})
    txt = sn.ENV.read_text()
    assert "# a comment" in txt
    assert "NTFY_TOPIC=new-topic" in txt
    assert "SMTP_USER=me@x.com" in txt
    assert "old" not in txt


def test_write_env_appends_missing_keys(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sn.ENV = Path(".env"); sn.ENV.write_text("NTFY_TOPIC=t\n")
    sn.write_env({"TWILIO_SID": "AC123"})
    assert "TWILIO_SID=AC123" in sn.ENV.read_text()
    assert "NTFY_TOPIC=t" in sn.ENV.read_text()


def test_env_file_is_chmod_600(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sn.ENV = Path(".env"); sn.ENV.write_text("X=1\n")
    sn.write_env({"SMTP_PASS": "hunter2"})
    assert oct(sn.ENV.stat().st_mode)[-3:] == "600"


def test_read_env_ignores_comments(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sn.ENV = Path(".env")
    sn.ENV.write_text("# note\n\nA=1\nB=2\n")
    assert sn.read_env() == {"A": "1", "B": "2"}


# ---------------------------------------------------------- YAML manipulation

CFG = """notifications:
  ntfy:
    enabled: false
    topic: ${NTFY_TOPIC}
  email:
    enabled: false
    to_addrs: ["old@x.com"]
    min_confidence: 0.35   # keep this comment
  sms:          { enabled: false }
  call:         { enabled: false }
"""


def test_set_config_flips_nested_bool(tmp_path):
    p = tmp_path / "c.yaml"; p.write_text(CFG)
    sn.set_config(str(p), "email.enabled", True)
    assert "enabled: true" in p.read_text()


def test_set_config_replaces_a_list(tmp_path):
    p = tmp_path / "c.yaml"; p.write_text(CFG)
    sn.set_config(str(p), "email.to_addrs", ["new@y.com"])
    assert '"new@y.com"' in p.read_text()
    assert "old@x.com" not in p.read_text()


def test_set_config_preserves_trailing_comments(tmp_path):
    p = tmp_path / "c.yaml"; p.write_text(CFG)
    sn.set_config(str(p), "email.min_confidence", 0.9)
    txt = p.read_text()
    assert "min_confidence: 0.9" in txt
    assert "# keep this comment" in txt


def test_set_config_handles_inline_mappings(tmp_path):
    """sms: { enabled: false } is a different shape and must still work."""
    p = tmp_path / "c.yaml"; p.write_text(CFG)
    sn.set_config(str(p), "sms.enabled", True)
    line = [l for l in p.read_text().splitlines() if l.strip().startswith("sms:")][0]
    assert "enabled: true" in line


def test_set_config_result_is_valid_yaml(tmp_path):
    import yaml
    p = tmp_path / "c.yaml"; p.write_text(CFG)
    sn.set_config(str(p), "email.enabled", True)
    sn.set_config(str(p), "email.to_addrs", ["a@b.com"])
    sn.set_config(str(p), "sms.enabled", True)
    d = yaml.safe_load(p.read_text())
    assert d["notifications"]["email"]["enabled"] is True
    assert d["notifications"]["email"]["to_addrs"] == ["a@b.com"]
    assert d["notifications"]["sms"]["enabled"] is True


def test_set_config_missing_file_is_safe(tmp_path):
    sn.set_config(str(tmp_path / "nope.yaml"), "email.enabled", True)   # no raise


# ------------------------------------------------------------- input validation

@pytest.mark.parametrize("addr,ok", [
    ("amrita661m@gmail.com", True), ("a@b.co", True),
    ("not-an-email", False), ("@gmail.com", False), ("a@b", False), ("", False),
])
def test_email_validation(addr, ok):
    assert bool(sn.EMAIL_RE.match(addr)) is ok


@pytest.mark.parametrize("num,ok", [
    ("+919876543210", True), ("+12025550123", True),
    ("9876543210", False),        # missing +country code
    ("+0123456789", False),       # can't start +0
    ("+91 98765 43210", False),   # spaces
    ("", False),
])
def test_phone_validation(num, ok):
    assert bool(sn.E164_RE.match(num)) is ok


def test_yaml_serialisation():
    assert sn._yaml(True) == "true"
    assert sn._yaml(False) == "false"
    assert sn._yaml(["a@b.com"]) == '["a@b.com"]'
    assert sn._yaml(0.35) == "0.35"
