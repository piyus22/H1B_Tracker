"""Config loading and validation.

Both bugs pinned here were found by actually running the setup script rather
than by reading the code.
"""
import pytest

from vsm.config import (Config, EmailCfg, NtfyCfg, TwilioCfg, _clean_env_value,
                        _load_dotenv, load, validate)


# ------------------------------------------------- .env inline-comment bug

def test_inline_comment_is_stripped():
    """The shipped .env.example had:

        SMTP_PASS=          # Gmail APP PASSWORD, not your account password

    which silently made the password the literal comment text.
    """
    assert _clean_env_value("          # Gmail APP PASSWORD, not your password") == ""
    assert _clean_env_value("hunter2   # my password") == "hunter2"


def test_hash_inside_an_unquoted_value_survives():
    assert _clean_env_value("pa#ssword") == "pa#ssword"
    assert _clean_env_value("abc#123") == "abc#123"


def test_quoted_values_keep_everything():
    assert _clean_env_value('"pass # word"') == "pass # word"
    assert _clean_env_value("'trailing  '") == "trailing  "


def test_plain_values_unchanged():
    assert _clean_env_value("  simple  ") == "simple"
    assert _clean_env_value("") == ""


def test_dotenv_roundtrip_with_comments(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text(
        "# a comment line\n"
        "NTFY_TOPIC=visa-abc123\n"
        "SMTP_PASS=          # put your app password here\n"
        "SMTP_USER=me@example.com\n"
        "\n"
        "WEIRD=va#lue\n"
    )
    for k in ("NTFY_TOPIC", "SMTP_PASS", "SMTP_USER", "WEIRD"):
        monkeypatch.delenv(k, raising=False)
    _load_dotenv(str(p))
    import os
    assert os.environ["NTFY_TOPIC"] == "visa-abc123"
    assert os.environ["SMTP_PASS"] == ""
    assert os.environ["SMTP_USER"] == "me@example.com"
    assert os.environ["WEIRD"] == "va#lue"


# ------------------------------------------------------ credential validation

def test_email_without_credentials_is_disabled():
    c = Config()
    c.notifications.email = EmailCfg(enabled=True, username="", password="",
                                     from_addr="", to_addrs=[])
    notes = validate(c)
    assert c.notifications.email.enabled is False
    assert any("email" in n for n in notes)


def test_fully_configured_email_stays_enabled():
    c = Config()
    c.notifications.email = EmailCfg(enabled=True, username="u", password="p",
                                     from_addr="u@x.com", to_addrs=["a@b.com"])
    validate(c)
    assert c.notifications.email.enabled is True


def test_ntfy_without_topic_is_disabled():
    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="")
    validate(c)
    assert c.notifications.ntfy.enabled is False


def test_twilio_without_credentials_is_disabled():
    c = Config()
    c.notifications.sms = TwilioCfg(enabled=True, account_sid="", auth_token="",
                                    from_number="", to_numbers=[])
    validate(c)
    assert c.notifications.sms.enabled is False


def test_partial_credentials_still_disabled():
    """Half-configured is as broken as unconfigured, and fails more confusingly."""
    c = Config()
    c.notifications.sms = TwilioCfg(enabled=True, account_sid="sid",
                                    auth_token="tok", from_number="+1",
                                    to_numbers=[])
    notes = validate(c)
    assert c.notifications.sms.enabled is False
    assert any("to_numbers" in n for n in notes)


def test_warns_when_nothing_can_reach_you():
    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="")
    notes = validate(c)
    assert any("no notification channel" in n for n in notes)


def test_no_warning_when_a_channel_works():
    c = Config()
    c.notifications.ntfy = NtfyCfg(enabled=True, topic="visa-xyz")
    notes = validate(c)
    assert not any("no notification channel" in n for n in notes)


def test_telegram_source_without_credentials_is_disabled():
    c = Config()
    c.sources.telegram.enabled = True
    c.sources.telegram.channels = ["@x"]
    validate(c)
    assert c.sources.telegram.enabled is False


# ---------------------------------------------------------- shipped configs

@pytest.mark.parametrize("path", ["config.yaml", "config.safe.yaml"])
def test_shipped_configs_load(path, monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "visa-test")
    cfg = load(path)
    assert cfg.filters.visa_types == ["H-1B"]
    assert cfg.state_db and cfg.alert_log and cfg.health_file


def test_safe_config_uses_no_personal_accounts(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "visa-test")
    cfg = load("config.safe.yaml")
    validate(cfg)
    assert cfg.sources.telegram.enabled is False
    assert cfg.sources.reddit.enabled is False
    assert cfg.notifications.sms.enabled is False
    assert cfg.notifications.call.enabled is False
    assert cfg.notifications.ntfy.enabled is True
